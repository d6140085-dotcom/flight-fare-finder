"""Persistent Partner Links cache (B6-3D, offline; nothing deployed).

Contract: docs/m1.4-b6-3d-safety-contract.md section 5. Table `partner_link_state` (shared with the
rate limiter's `rate#...` counters, which this module never touches). Travelpayouts Support
confirmed that API-generated links don't expire and may be reused for the same itinerary.

Key (no credential, no raw marker in the partition key):

    pk = "link#v1#" + sha256(canonical JSON of
           ["fff-partner-link", SCHEMA, destination, depart_day, return_day, marker, trs, sub_id,
            [sorted approved format names]]).hex
    canonical JSON = json.dumps(..., separators=(",", ":"), ensure_ascii=False), UTF-8

`destination` is the exact Aviasales URL built by searchlinks (route, DDMM dates, passengers).
Its path has NO YEAR, so the full ISO departure and return dates are part of the key too: the
same day/month one year apart is a different itinerary and never shares a record. The approved
format NAMES are the format version: any material change to an approved format's rules
(host, path, keys or value rules) MUST come with a new format name, which gives new keys (every
hit is also revalidated against the current rules, so a missed rename fails closed rather than
serving a link the current rules reject). Any difference in destination, dates, marker, trs,
Sub ID or approved formats gives a different key.

Record attributes (exactly these): pk (S), schema (N = SCHEMA), destination (S), sub_id (S),
format (S), partner_url (S), expires_at (N, epoch s), created_at (N, epoch s), rev (S, random per
write). `marker` and `trs` are not stored as attributes; they are checked inside partner_url.

A record is a HIT only if every attribute is present with the right type, schema/destination/
sub_id/format equal the request, expires_at is in the future (logical expiry: DynamoDB TTL is
asynchronous cleanup only), and partner_url passes the full approved-format validator for the
current destination, marker, trs and Sub ID. A hit makes no API request and takes no permit.

Writes (after a miss and a fully validated API link):
  * no record     -> PutItem, condition attribute_not_exists(pk) (first writer wins);
  * invalid record -> compare-and-swap PutItem on the exact `rev` value we read (rev = :old), or
                      attribute_exists(pk) AND attribute_not_exists(rev) for a record without
                      rev: data written by another parser after our read (always with a new
                      random rev) is never overwritten.
Outcome:
  * written                       -> our link;
  * condition failed              -> the current record (returned with the failure, or read back
                                     consistently) is validated; if valid, the winner's link is
                                     used; otherwise `cache_winner_invalid` (no retry loop);
  * outcome unknown (timeout,     -> one consistent read-back: our rev -> our link; another valid
    InternalServerError, ...)        record -> that link; anything else `cache_write_unknown`;
  * not applied (throttling,      -> `cache_store_unavailable`.
    unavailable, denied, ...)
Every failure fails closed: the caller enqueues nothing for the offer, so a link is never used
unless the cache is known to hold it (or a valid winner). A read error before the API call is
`cache_store_unavailable` too (no API call, no permit).
"""
import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import partnerlinks, searchlinks

SCHEMA = 1
KEY_PREFIX = "link#v1#"
EXPIRY_DAYS_AFTER_DEPARTURE = 7
TABLE_RE = re.compile(r"^[A-Za-z0-9_.-]{3,255}$")
ATTRIBUTES = {"pk": "S", "schema": "N", "destination": "S", "sub_id": "S", "format": "S",
              "partner_url": "S", "expires_at": "N", "created_at": "N", "rev": "S"}
REASONS = ("cache_store_unavailable", "cache_write_unknown", "cache_winner_invalid", "cache_config_invalid",
           "cache_itinerary_invalid")
NOT_APPLIED_CODES = frozenset({
    "ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded",
    "ServiceUnavailable", "ResourceNotFoundException", "AccessDeniedException",
    "UnrecognizedClientException", "ValidationException",
})


class CacheError(Exception):
    """The cache can't establish a consistent link. `reason` is one of REASONS (data-free)."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Request:
    """What a cached link must match: all from the caller's own trusted configuration and the
    destination and itinerary dates it validated itself, never from the API response.
    `depart_day`/`return_day` are ISO dates (YYYY-MM-DD)."""
    destination: str
    depart_day: str
    return_day: str
    marker: str
    trs: str
    sub_id: str
    formats: tuple

    def __post_init__(self):
        for day in (self.depart_day, self.return_day):
            if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) \
                    or searchlinks.parse_day(day) is None:
                raise CacheError("cache_itinerary_invalid")
        if self.return_day < self.depart_day:
            raise CacheError("cache_itinerary_invalid")

    @property
    def format_names(self):
        return sorted(f.name for f in self.formats)

    @property
    def format_version(self):
        return ",".join(self.format_names)          # stored/compared attribute; the key uses the list

    @property
    def expires_at(self):
        return expiry_for(self.depart_day)


def for_offer(destination, depart_date, return_date, *, marker, trs, sub_id, formats):
    """Request from the offer's own fare dates (ISO date or date-time; the local calendar date is
    used, as for the destination). Unparseable dates: cache_itinerary_invalid."""
    days = [searchlinks.parse_day(v) for v in (depart_date, return_date)]
    if None in days:
        raise CacheError("cache_itinerary_invalid")
    return Request(destination=destination, depart_day=days[0].isoformat(), return_day=days[1].isoformat(),
                   marker=marker, trs=trs, sub_id=sub_id, formats=tuple(formats))


def canonical(request):
    return json.dumps(["fff-partner-link", SCHEMA, request.destination, request.depart_day, request.return_day,
                       request.marker, request.trs, request.sub_id, request.format_names],
                      separators=(",", ":"), ensure_ascii=False)


def cache_key(request):
    return KEY_PREFIX + hashlib.sha256(canonical(request).encode("utf-8")).hexdigest()


def expiry_for(depart_date):
    """Departure date + 7 days, 00:00 UTC, as epoch seconds (logical expiry and TTL cleanup)."""
    day = searchlinks.parse_day(depart_date)
    if day is None:
        raise CacheError("cache_itinerary_invalid")
    at = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=EXPIRY_DAYS_AFTER_DEPARTURE)
    return int(at.timestamp())


def _code(e):
    return ((getattr(e, "response", None) or {}).get("Error") or {}).get("Code")


def valid_link(item, key, request, now):
    """The record's partner_url if the record is a full, valid hit for `request` at `now`; else None."""
    if not isinstance(item, dict) or set(item) != set(ATTRIBUTES):
        return None
    vals = {}
    for name, typ in ATTRIBUTES.items():
        v = item[name]
        if not isinstance(v, dict) or list(v) != [typ] or not isinstance(v[typ], str):
            return None
        vals[name] = v[typ]
    for name in ("schema", "expires_at", "created_at"):
        if not re.fullmatch(r"[0-9]{1,15}", vals[name]):
            return None
    if (vals["pk"] != key or int(vals["schema"]) != SCHEMA or vals["destination"] != request.destination
            or vals["sub_id"] != request.sub_id or vals["format"] != request.format_version
            or int(vals["expires_at"]) <= now or not vals["rev"]):
        return None
    try:
        partnerlinks.check_format(vals["partner_url"], expected_destination=request.destination,
                                  marker=request.marker, trs=request.trs, sub_id=request.sub_id,
                                  formats=request.formats)
    except partnerlinks.PartnerLinkError:
        return None
    return vals["partner_url"]


class LinkCache:
    """`client` is a low-level DynamoDB client (boto3.client("dynamodb")) or a fake with the same
    get_item/put_item signatures. `wall` (epoch seconds) is injected for tests."""

    def __init__(self, client, table, *, wall=time.time, new_rev=lambda: uuid.uuid4().hex):
        if client is None or not isinstance(table, str) or not TABLE_RE.match(table):
            raise CacheError("cache_config_invalid")
        self._client, self._table, self._wall, self._new_rev = client, table, wall, new_rev

    def _read(self, key):
        try:
            return self._client.get_item(TableName=self._table, Key={"pk": {"S": key}}, ConsistentRead=True).get("Item")
        except Exception:                                   # noqa: BLE001 - any read failure: fail closed
            raise CacheError("cache_store_unavailable") from None

    def lookup(self, request):
        """(link, None) on a hit; (None, current_record_or_None) on a miss. Raises CacheError."""
        key = cache_key(request)
        item = self._read(key)
        link = valid_link(item, key, request, self._wall())
        return (link, None) if link else (None, item)

    def store(self, request, partner_url, previous):
        """Write our validated `partner_url` (first writer wins / compare-and-swap on `previous`)
        and return the link the cache now holds for `request`: ours, or a validated winner's."""
        key, now = cache_key(request), int(self._wall())
        rev = self._new_rev()
        item = {"pk": {"S": key}, "schema": {"N": str(SCHEMA)}, "destination": {"S": request.destination},
                "sub_id": {"S": request.sub_id}, "format": {"S": request.format_version},
                "partner_url": {"S": partner_url}, "expires_at": {"N": str(request.expires_at)},
                "created_at": {"N": str(now)}, "rev": {"S": rev}}
        if valid_link(item, key, request, now) != partner_url:
            raise CacheError("cache_config_invalid")      # never write what we wouldn't accept on read
        args = {"TableName": self._table, "Item": item, "ReturnValuesOnConditionCheckFailure": "ALL_OLD"}
        if previous is None:
            args["ConditionExpression"] = "attribute_not_exists(pk)"
        elif "rev" not in previous:
            args["ConditionExpression"] = "attribute_exists(pk) AND attribute_not_exists(rev)"
        elif isinstance(previous["rev"], dict) and len(previous["rev"]) == 1:
            # compare-and-swap on the exact typed value we read (even a corrupted one, e.g. "" or N)
            args.update(ConditionExpression="rev = :old", ExpressionAttributeValues={":old": previous["rev"]})
        else:
            raise CacheError("cache_winner_invalid")      # not a DynamoDB value: can't replace safely
        try:
            self._client.put_item(**args)
            return partner_url
        except Exception as e:                              # noqa: BLE001 - classify
            code = _code(e)
            if code == "ConditionalCheckFailedException":
                current = (getattr(e, "response", None) or {}).get("Item") or self._read(key)
                winner = valid_link(current, key, request, self._wall())
                if winner:
                    return winner
                raise CacheError("cache_winner_invalid") from None
            if code in NOT_APPLIED_CODES or type(e).__name__ == "EndpointConnectionError":
                raise CacheError("cache_store_unavailable") from None
        # unknown outcome (timeout, InternalServerError, unexpected): resolve with one read-back
        try:
            current = self._read(key)
        except CacheError:
            raise CacheError("cache_write_unknown") from None
        if isinstance(current, dict) and (current.get("rev") or {}).get("S") == rev \
                and valid_link(current, key, request, self._wall()) == partner_url:
            return partner_url
        winner = valid_link(current, key, request, self._wall())
        if winner:
            return winner
        raise CacheError("cache_write_unknown")
