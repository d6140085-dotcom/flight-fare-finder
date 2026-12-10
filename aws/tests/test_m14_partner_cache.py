"""B6-3D: persistent Partner Links cache (offline).

Contract: docs/m1.4-b6-3d-safety-contract.md section 5; module farecheck/linkcache.py. Every test
is offline: an in-memory atomic fake of DynamoDB GetItem/PutItem (with the module's exact
condition expressions, a lock and failure injection) layered on the rate limiter's atomic
UpdateItem fake, DynamoDB Local via moto for the real expression semantics, fake clocks and fake
HTTP transports. All values are synthetic (marker 100001, trs 200002, campaign_id/p made up);
no real API, link, credential or address is used.

Run: python3 -m unittest aws/tests/test_m14_partner_cache.py
(The file name sorts after test_m14_notify_dedup.py for the boto3-stub reason given in
test_m14_notify_month_guard.py.)
"""
import copy
import dataclasses
import importlib
import json
import sys
import threading
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sqs_fake = importlib.import_module(f"{__package__}.sqs_fake" if __package__ else "sqs_fake")
prod = importlib.import_module(f"{__package__}.test_m14_partner_producer" if __package__ else "test_m14_partner_producer")
rl = importlib.import_module(f"{__package__}.test_m14_partner_ratelimit" if __package__ else "test_m14_partner_ratelimit")
fmt = importlib.import_module(f"{__package__}.test_m14_partner_format" if __package__ else "test_m14_partner_format")
dedup = prod.dedup
ddb_local = dedup.ddb_local
from farecheck import effects, linkcache, partnerapi, partnerlinks as fpl, ratelimit, runner  # noqa: E402

MARKER, TRS, TOKEN, SUB = prod.MARKER, prod.TRS, prod.TOKEN, "fff-alert-v1"
TABLE = "partner_link_state"
NOW = prod.NOW.timestamp()                                    # 2026-11-06 13:00 UTC (synthetic)
DEPART = "2026-12-11T07:30:00+08:00"
EXPIRES = int(datetime(2026, 12, 18, tzinfo=timezone.utc).timestamp())      # departure date + 7 days
FormatErr = fpl.PartnerLinkError
FakeClientError, ReadTimeoutError, EndpointConnectionError = rl.FakeClientError, rl.ReadTimeoutError, rl.EndpointConnectionError


def body(**kw):
    b = {"email": "user@example.com", "route": "TPE-TYO", "target_price": 9000, "month": "2026-12", "as_of": prod.AS_OF,
         "cheapest": {"price": 8000, "currency": "TWD", "airline": "BR", "depart_date": DEPART,
                      "return_date": "2026-12-18T19:00:00+09:00"}}
    b.update(kw)
    return b


DEST = partnerapi.expected_destination(body(), marker=MARKER)


def request(**kw):
    v = dict(destination=DEST, depart_day="2026-12-11", return_day="2026-12-18", marker=MARKER, trs=TRS, sub_id=SUB,
             formats=fpl.APPROVED_FORMATS)
    v.update(kw)
    return linkcache.Request(**v)


def link(campaign="123", **kw):
    return fmt.tp_link(dest=kw.pop("dest", DEST), campaign_id=campaign, **kw)


def api(campaign="123"):
    return fmt.tp_api(campaign=campaign)


class Store(rl.FakeDdb):
    """rl.FakeDdb (atomic rate counters) plus atomic GetItem/PutItem with the cache's exact
    condition expressions. Failure hooks: get_fail / put_fail (exception, raised before the
    write), put_fail_after (exception raised AFTER the write is applied: unknown outcome),
    before_put (callable run under no lock just before the conditional check: a racing writer)."""
    def __init__(self):
        super().__init__()
        self.links, self.gets, self.puts = {}, 0, 0
        self.get_fail = self.put_fail = self.put_fail_after = self.before_put = None

    def get_item(self, TableName, Key, ConsistentRead=False):
        assert TableName == TABLE and ConsistentRead is True and list(Key) == ["pk"]
        pk = Key["pk"]["S"]
        assert pk.startswith("link#"), "the cache never reads rate# items"
        self.gets += 1
        if self.get_fail:
            e = self.get_fail.pop(0) if isinstance(self.get_fail, list) else self.get_fail
            if e is not None:
                raise e
        with self.lock:
            item = self.links.get(pk)
            return {"Item": copy.deepcopy(item)} if item is not None else {}

    def put_item(self, TableName, Item, ConditionExpression, ReturnValuesOnConditionCheckFailure,
                 ExpressionAttributeValues=None):
        assert TableName == TABLE and ReturnValuesOnConditionCheckFailure == "ALL_OLD"
        pk = Item["pk"]["S"]
        assert pk.startswith("link#")
        self.puts += 1
        if self.before_put:
            hook, self.before_put = self.before_put, None
            hook(pk)
        if self.put_fail:
            raise self.put_fail
        with self.lock:
            old = self.links.get(pk)
            if ConditionExpression == "attribute_not_exists(pk)":
                ok = old is None
            elif ConditionExpression == "rev = :old":
                ok = old is not None and old.get("rev") == ExpressionAttributeValues[":old"]
            elif ConditionExpression == "attribute_exists(pk) AND attribute_not_exists(rev)":
                ok = old is not None and "rev" not in old
            else:
                raise AssertionError(ConditionExpression)
            if not ok:
                raise FakeClientError("ConditionalCheckFailedException", item=copy.deepcopy(old) if old else None)
            self.links[pk] = copy.deepcopy(Item)
        if self.put_fail_after:
            raise self.put_fail_after
        return {}


def cache(store, now=NOW, revs=None):
    it = iter(revs or [f"rev{i}" for i in range(10_000)])
    return linkcache.LinkCache(store, TABLE, wall=lambda: now, new_rev=lambda: next(it))


def record(campaign="123", **override):
    """A valid stored record for request() (synthetic), with attribute overrides (None deletes)."""
    r = {"pk": {"S": linkcache.cache_key(request())}, "schema": {"N": "1"}, "destination": {"S": DEST},
         "sub_id": {"S": SUB}, "format": {"S": request().format_version}, "partner_url": {"S": link(campaign)},
         "expires_at": {"N": str(EXPIRES)}, "created_at": {"N": str(int(NOW) - 60)}, "rev": {"S": "old-rev"}}
    for k, v in override.items():
        if v is None:
            r.pop(k, None)
        else:
            r[k] = v
    return r


def get(store, lim=None, c=None, transport=None, **kw):
    """approved_partner_link with the real limiter and the real cache over `store` (shipped format)."""
    return partnerapi.approved_partner_link(
        kw.pop("body", body()), token=TOKEN, marker=MARKER, trs=TRS, sub_id=SUB,
        limiter=lim or rl.limiter(store), cache=c or cache(store), transport=transport or prod.FakeApi(api()),
        auth_header="X-Access-Token", sleep=lambda s: None, **kw)


def permits(store):
    return sum(int(v["n"]) for v in store.items.values())


class KeyTests(unittest.TestCase):
    def test_key_is_deterministic_hex_without_secrets(self):
        k = linkcache.cache_key(request())
        self.assertEqual(k, linkcache.cache_key(request()))
        self.assertRegex(k, r"^link#v1#[0-9a-f]{64}$")
        for secret in (MARKER, TRS, TOKEN, "aviasales", SUB):
            self.assertNotIn(secret, k)

    def test_canonical_encoding_is_exact(self):
        self.assertEqual(linkcache.canonical(request()),
                         json.dumps(["fff-partner-link", 1, DEST, "2026-12-11", "2026-12-18", MARKER, TRS, SUB,
                                     ["tp-media-r-2026-12"]], separators=(",", ":")))
        uni = request(destination="https://www.aviasales.com/search/é")
        self.assertIn("é", linkcache.canonical(uni))                     # UTF-8, not \\u escapes
        self.assertEqual(linkcache.cache_key(uni), linkcache.cache_key(request(destination=uni.destination)))

    def test_every_component_separates_keys(self):
        other_fmt = dataclasses.replace(fpl.APPROVED_FORMATS[0], name="tp-media-r-2027-01")
        variants = {
            "base": request(),
            "destination (other itinerary)": request(destination=DEST.replace("TPE1112", "TPE1212")),
            "passengers": request(destination=DEST + "2"),
            "departure year": request(depart_day="2027-12-11", return_day="2027-12-18"),
            "return year": request(return_day="2027-12-18"),
            "return day": request(return_day="2026-12-19"),
            "marker (other project)": request(marker="100002"),
            "trs (other project)": request(trs="200003"),
            "sub_id": request(sub_id="fff-alert-v2"),
            "format version": request(formats=(other_fmt,)),
            "format set": request(formats=fpl.APPROVED_FORMATS + (other_fmt,)),
        }
        keys = {name: linkcache.cache_key(r) for name, r in variants.items()}
        self.assertEqual(len(set(keys.values())), len(keys), keys)

    def test_no_separator_ambiguity(self):
        a = request(marker="1001", trs="12002")
        b = request(marker="10011", trs="2002")
        self.assertNotEqual(linkcache.cache_key(a), linkcache.cache_key(b))
        f = lambda name: dataclasses.replace(fpl.APPROVED_FORMATS[0], name=name)
        self.assertNotEqual(linkcache.cache_key(request(formats=(f("a,b"),))),          # names are a JSON list
                            linkcache.cache_key(request(formats=(f("a"), f("b")))))

    def test_same_ddmm_one_year_apart_never_shares_a_record(self):
        """Aviasales' path has no year. Reproduces the overlap found in review: on 2026-12-14 a
        2027-12-11..13 fare builds the same destination as 2026-12-11..13, whose record is still
        logically valid until 2026-12-18. The dates in the key keep them apart."""
        mk = lambda as_of, dep, ret, month: body(as_of=as_of, month=month,
                                                 cheapest={"price": 8000, "currency": "TWD", "airline": "BR",
                                                           "depart_date": dep, "return_date": ret})
        old = mk("2026-12-01T01:00:00Z", "2026-12-11", "2026-12-13", "2026-12")
        new = mk("2026-12-14T01:00:00Z", "2027-12-11", "2027-12-13", "2027-12")
        self.assertEqual(partnerapi.expected_destination(old, marker=MARKER),
                         partnerapi.expected_destination(new, marker=MARKER))          # identical URL
        store = Store()
        now = datetime(2026, 12, 14, 1, tzinfo=timezone.utc).timestamp()
        get(store, c=cache(store, now=now), body=old, transport=prod.FakeApi(api("111")))
        tr = prod.FakeApi(api("222"))
        got = get(store, c=cache(store, now=now), body=new, transport=tr)
        self.assertEqual((len(tr.calls), len(store.links)), (1, 2))                    # a miss, not a hit
        exp = {i["expires_at"]["N"] for i in store.links.values()}
        self.assertEqual(exp, {str(int(datetime(2026, 12, 18, tzinfo=timezone.utc).timestamp())),
                               str(int(datetime(2027, 12, 18, tzinfo=timezone.utc).timestamp()))})
        self.assertIn("campaign_id=222", got)

    def offer(self, as_of, dep, ret, month):
        return body(as_of=as_of, month=month, cheapest={"price": 8000, "currency": "TWD", "airline": "BR",
                                                        "depart_date": dep, "return_date": ret})

    def test_cross_year_return_itinerary_miss_then_hit(self):
        b = self.offer("2026-12-06T01:00:00Z", "2026-12-28", "2027-01-04", "2026-12")
        self.assertTrue(partnerapi.expected_destination(b, marker=MARKER).endswith("/TPE2812TYO04011"))
        store, tr = Store(), prod.FakeApi(api("111"), api("222"))
        first = get(store, body=b, transport=tr)
        self.assertEqual(get(store, body=b, transport=tr), first)
        (item,) = store.links.values()
        self.assertEqual(item["expires_at"]["N"], str(int(datetime(2027, 1, 4, tzinfo=timezone.utc).timestamp())))
        self.assertEqual((len(tr.calls), permits(store)), (1, 1))

    def test_beyond_12_months_is_the_general_page_keyed_by_its_own_dates(self):
        """The year-safe rule: a return on/after the same day next year gets the Aviasales general
        page (no DDMM path, so no year to misread). Each such itinerary still has its own key."""
        far = [self.offer("2026-12-06T01:00:00Z", d, d, "2027-12") for d in ("2027-12-06", "2027-12-07")]
        for b in far:
            self.assertEqual(partnerapi.expected_destination(b, marker=MARKER), "https://www.aviasales.com/")
        store = Store()
        for b in far:
            get(store, body=b, transport=prod.FakeApi(api()))
        self.assertEqual(len(store.links), 2)

    def test_missing_or_invalid_dates_fail_before_any_cache_access_or_permit(self):
        for dep, ret in (("2026-12-11", None), ("2026-12-11", "18/12/2026"), ("2026-12-11", "2026-02-30")):
            with self.subTest(ret):
                store, tr = Store(), prod.FakeApi(api())
                with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
                    get(store, body=self.offer(prod.AS_OF, dep, ret, "2026-12"), transport=tr)
                self.assertEqual(e.exception.reason, "cache_itinerary_invalid")
                self.assertEqual((store.gets, tr.calls, permits(store), store.puts), (0, [], 0, 0))

    def test_request_dates_are_strict(self):
        for kw in (dict(depart_day="2026-12-32"), dict(depart_day="20261211"), dict(depart_day=None),
                   dict(return_day="2026-12-10"), dict(depart_day="2026-12-11T00:00:00Z")):
            with self.subTest(kw), self.assertRaises(linkcache.CacheError) as e:
                request(**kw)
            self.assertEqual(e.exception.reason, "cache_itinerary_invalid")
        r = linkcache.for_offer(DEST, DEPART, "2026-12-18T19:00:00+09:00", marker=MARKER, trs=TRS, sub_id=SUB,
                                formats=fpl.APPROVED_FORMATS)
        self.assertEqual((r.depart_day, r.return_day), ("2026-12-11", "2026-12-18"))     # local calendar date
        for dep, ret in ((None, "2026-12-18"), ("2026-12-11", ""), ("11/12/2026", "2026-12-18")):
            with self.subTest(dep), self.assertRaises(linkcache.CacheError) as e:
                linkcache.for_offer(DEST, dep, ret, marker=MARKER, trs=TRS, sub_id=SUB, formats=fpl.APPROVED_FORMATS)
            self.assertEqual(e.exception.reason, "cache_itinerary_invalid")

    def test_expiry_is_departure_plus_7_days_utc(self):
        utc = lambda *a: int(datetime(*a, tzinfo=timezone.utc).timestamp())
        self.assertEqual(linkcache.expiry_for(DEPART), EXPIRES)
        self.assertEqual(linkcache.expiry_for("2026-12-11"), EXPIRES)
        self.assertEqual(linkcache.expiry_for("2026-12-28"), utc(2027, 1, 4))           # year rollover
        self.assertEqual(linkcache.expiry_for("2028-02-26"), utc(2028, 3, 4))           # leap year
        # the departure's LOCAL calendar date, then 00:00 UTC (+7 days): explicit, offset-independent
        self.assertEqual(linkcache.expiry_for("2026-12-11T23:30:00-10:00"), EXPIRES)
        self.assertEqual(linkcache.expiry_for("2026-12-11T00:10:00+14:00"), EXPIRES)
        self.assertEqual(request(depart_day="2026-12-28", return_day="2027-01-04").expires_at, utc(2027, 1, 4))
        for bad in (None, "", "11/12/2026", "2026-13-01", "2026-02-30"):
            with self.subTest(bad), self.assertRaises(linkcache.CacheError) as e:
                linkcache.expiry_for(bad)
            self.assertEqual(e.exception.reason, "cache_itinerary_invalid")


class HitMissTests(unittest.TestCase):
    def test_miss_calls_api_once_with_one_permit_and_writes_exact_record(self):
        store, tr = Store(), prod.FakeApi(api())
        self.assertEqual(get(store, transport=tr), link())
        self.assertEqual((len(tr.calls), permits(store), store.gets, store.puts), (1, 1, 1, 1))
        (item,) = store.links.values()
        self.assertEqual(set(item), set(linkcache.ATTRIBUTES))
        self.assertEqual(item["expires_at"], {"N": str(EXPIRES)})
        self.assertEqual(item["partner_url"], {"S": link()})
        self.assertNotIn(TOKEN, json.dumps(item))
        self.assertTrue(item["pk"]["S"].startswith("link#v1#") and MARKER not in item["pk"]["S"])

    def test_valid_hit_makes_no_api_call_and_takes_no_permit(self):
        store = Store()
        store.links[record()["pk"]["S"]] = record()
        tr = prod.FakeApi(api("999"))
        self.assertEqual(get(store, transport=tr), link("123"))
        self.assertEqual((tr.calls, permits(store), store.calls, store.puts), ([], 0, 0, 0))

    def test_second_run_hits(self):
        store, tr = Store(), prod.FakeApi(api(), api("999"))
        first = get(store, transport=tr)
        self.assertEqual(get(store, transport=tr), first)
        self.assertEqual((len(tr.calls), permits(store)), (1, 1))

    def test_api_retry_takes_a_new_permit_per_attempt(self):
        store, tr = Store(), prod.FakeApi(partnerapi.HttpError(503), api())
        self.assertEqual(get(store, transport=tr), link())
        self.assertEqual((len(tr.calls), permits(store)), (2, 2))

    def test_budget_exhausted_miss_makes_no_api_call_and_no_write(self):
        store = Store()
        lim = rl.limiter(store, budget=1)
        lim.acquire()
        tr = prod.FakeApi(api())
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            get(store, lim=lim, transport=tr)
        self.assertEqual((e.exception.reason, tr.calls, store.links), ("rate_budget_exhausted", [], {}))

    def test_invalid_api_link_is_never_written(self):
        store = Store()
        for bad in (fmt.tp_api(sub_id="fff-dryrun-1"), lambda req: prod.api_ok(req, url="https://example.com/x")):
            with self.subTest(), self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
                get(store, transport=prod.FakeApi(bad))
            self.assertTrue(e.exception.reason.startswith("partner_link_invalid"))
        self.assertEqual((store.links, store.puts), ({}, 0))

    def test_no_cache_fails_closed_before_any_api_call(self):
        store, tr = Store(), prod.FakeApi(api())
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            partnerapi.approved_partner_link(body(), token=TOKEN, marker=MARKER, trs=TRS, sub_id=SUB,
                                             limiter=rl.limiter(store), cache=None, transport=tr,
                                             auth_header="X-Access-Token")
        self.assertEqual((e.exception.reason, tr.calls, permits(store)), ("cache_config_invalid", [], 0))

    def test_month_guard_runs_before_the_cache(self):
        store, tr = Store(), prod.FakeApi(api())
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            get(store, transport=tr, body=body(month="2027-01"))
        self.assertEqual(e.exception.reason, "fare_outside_subscribed_month")
        self.assertEqual((store.gets, tr.calls, permits(store)), (0, [], 0))

    def test_bad_cache_config(self):
        for client, table in ((None, TABLE), (Store(), "x"), (Store(), None), (Store(), "bad table!")):
            with self.subTest(table), self.assertRaises(linkcache.CacheError) as e:
                linkcache.LinkCache(client, table)
            self.assertEqual(e.exception.reason, "cache_config_invalid")

    def test_store_refuses_to_write_a_link_it_would_reject(self):
        store = Store()
        with self.assertRaises(linkcache.CacheError) as e:
            cache(store).store(request(), link(sub_id="other"), None)
        self.assertEqual((e.exception.reason, store.puts), ("cache_config_invalid", 0))


class InvalidEntryTests(unittest.TestCase):
    """Every invalid record is a miss: fresh link (1 permit), then a CAS replacement."""
    CASES = {
        "expired (TTL not yet run)": dict(expires_at={"N": str(int(NOW) - 1)}),
        "expires exactly now": dict(expires_at={"N": str(int(NOW))}),
        "missing partner_url": dict(partner_url=None),
        "missing expires_at": dict(expires_at=None),
        "extra attribute": dict(token={"S": "x"}),
        "wrong schema": dict(schema={"N": "2"}),
        "schema as string": dict(schema={"S": "1"}),
        "non-integer expiry": dict(expires_at={"N": "1.5e12"}),
        "wrong destination": dict(destination={"S": DEST + "2"}),
        "wrong sub_id": dict(sub_id={"S": "fff-alert-v2"}),
        "wrong format": dict(format={"S": "old-format"}),
        "link with wrong marker": dict(partner_url={"S": link(marker="100009")}),
        "link with wrong trs": dict(partner_url={"S": link(trs="200009")}),
        "link with wrong sub_id": dict(partner_url={"S": link(sub_id="fff-dryrun-1")}),
        "link to another itinerary": dict(partner_url={"S": link(dest=DEST.replace("TPE1112", "TPE1212"))}),
        "invalid url": dict(partner_url={"S": "https://example.com/r?u=x"}),
        "corrupted url": dict(partner_url={"S": "\x00garbage"}),
        "empty rev": dict(rev={"S": ""}),
        "pk mismatch": dict(pk={"S": "link#v1#" + "0" * 64}),
        "corrupted typed value": dict(destination={"S": 5}),
        "multi-typed value": dict(destination={"S": DEST, "N": "1"}),
    }

    def test_each_invalid_record_is_replaced_by_cas(self):
        for name, override in self.CASES.items():
            with self.subTest(name):
                store, tr = Store(), prod.FakeApi(api("456"))
                key = record()["pk"]["S"]
                store.links[key] = record(**override)
                self.assertEqual(get(store, transport=tr), link("456"))
                self.assertEqual((len(tr.calls), permits(store)), (1, 1))
                new = store.links[key]
                self.assertEqual(new["partner_url"], {"S": link("456")})
                self.assertEqual(linkcache.valid_link(new, key, request(), NOW), link("456"))

    def test_record_without_rev_is_replaced_only_if_still_without_rev(self):
        store = Store()
        key = record()["pk"]["S"]
        store.links[key] = record(rev=None, schema={"N": "0"})
        self.assertEqual(get(store, transport=prod.FakeApi(api("456"))), link("456"))
        self.assertEqual(store.links[key]["rev"], {"S": "rev0"})

    def test_corrupted_rev_types_are_still_replaced_by_exact_cas(self):
        for rev in ({"N": "5"}, {"BOOL": True}, {"S": ""}):
            with self.subTest(rev):
                store = Store()
                key = record()["pk"]["S"]
                store.links[key] = {"pk": {"S": key}, "rev": rev}
                self.assertEqual(get(store, transport=prod.FakeApi(api("456"))), link("456"))

    def test_untyped_rev_is_never_blindly_overwritten(self):
        store = Store()
        key = record()["pk"]["S"]
        store.links[key] = {"pk": {"S": key}, "rev": "not-a-dynamodb-value"}
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            get(store)
        self.assertEqual((e.exception.reason, store.puts), ("cache_winner_invalid", 0))

    def test_cas_race_valid_concurrent_winner_is_used_not_overwritten(self):
        store = Store()
        key = record()["pk"]["S"]
        store.links[key] = record(expires_at={"N": "1"})                    # expired
        winner = record("789", rev={"S": "winner-rev"})
        store.before_put = lambda pk: store.links.__setitem__(pk, copy.deepcopy(winner))
        self.assertEqual(get(store, transport=prod.FakeApi(api("456"))), link("789"))
        self.assertEqual(store.links[key], winner)                          # never overwritten

    def test_cas_race_invalid_concurrent_write_fails_closed_without_retry(self):
        store = Store()
        key = record()["pk"]["S"]
        store.links[key] = record(expires_at={"N": "1"})
        other = record("789", rev={"S": "other-rev"}, sub_id={"S": "fff-alert-v9"})
        store.before_put = lambda pk: store.links.__setitem__(pk, copy.deepcopy(other))
        tr = prod.FakeApi(api("456"))
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            get(store, transport=tr)
        self.assertEqual((e.exception.reason, len(tr.calls), store.puts), ("cache_winner_invalid", 1, 1))
        self.assertEqual(store.links[key], other)                           # not overwritten

    def test_cas_race_record_deleted_by_ttl_fails_closed(self):
        store = Store()
        key = record()["pk"]["S"]
        store.links[key] = record(expires_at={"N": "1"})
        store.before_put = lambda pk: store.links.pop(pk)
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            get(store)
        self.assertEqual((e.exception.reason, store.links), ("cache_winner_invalid", {}))


class FailureTests(unittest.TestCase):
    def fails(self, store, reason, api_calls, **kw):
        tr = prod.FakeApi(api())
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            get(store, transport=tr, **kw)
        self.assertEqual((e.exception.reason, len(tr.calls)), (reason, api_calls))
        return e.exception

    def test_read_failures_before_the_api_call(self):
        for exc in (ReadTimeoutError(), EndpointConnectionError(), FakeClientError("ThrottlingException"),
                    FakeClientError("ProvisionedThroughputExceededException"),
                    FakeClientError("AccessDeniedException"), FakeClientError("InternalServerError"), ValueError()):
            with self.subTest(type(exc).__name__):
                store = Store()
                store.get_fail = exc
                self.fails(store, "cache_store_unavailable", 0)
                self.assertEqual((permits(store), store.puts), (0, 0))

    def test_write_not_applied_fails_closed(self):
        for code in sorted(linkcache.NOT_APPLIED_CODES):
            with self.subTest(code):
                store = Store()
                store.put_fail = FakeClientError(code)
                self.fails(store, "cache_store_unavailable", 1)
                self.assertEqual((store.links, store.gets), ({}, 1))          # no read-back needed
        store = Store()
        store.put_fail = EndpointConnectionError()
        self.fails(store, "cache_store_unavailable", 1)

    def test_unknown_outcome_not_applied_is_cache_write_unknown(self):
        for exc in (ReadTimeoutError(), FakeClientError("InternalServerError"), RuntimeError()):
            with self.subTest(type(exc).__name__):
                store = Store()
                store.put_fail = exc
                self.fails(store, "cache_write_unknown", 1)
                self.assertEqual(store.gets, 2)                               # one read-back, no loop

    def test_unknown_outcome_applied_is_confirmed_by_read_back(self):
        store = Store()
        store.put_fail_after = ReadTimeoutError()
        self.assertEqual(get(store), link())
        self.assertEqual(store.gets, 2)

    def test_unknown_outcome_with_another_valid_writer_uses_it(self):
        store = Store()
        winner = record("789", rev={"S": "w"})
        def race(pk):
            store.links[pk] = copy.deepcopy(winner)
            store.put_fail = ReadTimeoutError()
        store.before_put = race
        self.assertEqual(get(store, transport=prod.FakeApi(api("456"))), link("789"))
        self.assertEqual(store.links[winner["pk"]["S"]], winner)

    def test_unknown_outcome_and_read_back_failure(self):
        store = Store()
        store.put_fail = ReadTimeoutError()
        store.get_fail = [None, ReadTimeoutError()]
        self.fails(store, "cache_write_unknown", 1)

    def test_unknown_outcome_read_back_invalid(self):
        store = Store()
        store.before_put = lambda pk: (store.links.__setitem__(pk, record(sub_id={"S": "x"})),
                                       setattr(store, "put_fail", ReadTimeoutError()))
        self.fails(store, "cache_write_unknown", 1)

    def test_conditional_failure_uses_the_returned_item_without_another_read(self):
        """Decision A: the item returned with ConditionalCheckFailed is the item the condition was
        evaluated against (as fresh as a consistent read at that instant); it is fully validated
        and no second read is made. An invalid returned item fails closed even if a valid record
        appears afterwards (conservative: the next run reads it)."""
        store, winner = Store(), record("789", rev={"S": "w"})
        store.before_put = lambda pk: store.links.__setitem__(pk, copy.deepcopy(winner))
        self.assertEqual(get(store, transport=prod.FakeApi(api("456"))), link("789"))
        self.assertEqual(store.gets, 1)                                     # the initial lookup only
        store2 = Store()
        def invalid_then_valid(pk):
            store2.links[pk] = record(sub_id={"S": "x"}, rev={"S": "i"})
            store2.put_fail = FakeClientError("ConditionalCheckFailedException", item=copy.deepcopy(store2.links[pk]))
            store2.links[pk] = copy.deepcopy(winner)                        # becomes valid right after
        store2.before_put = invalid_then_valid
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            get(store2)
        self.assertEqual((e.exception.reason, store2.gets), ("cache_winner_invalid", 1))
        self.assertEqual(store2.links[winner["pk"]["S"]], winner)            # nothing overwritten
        self.assertEqual(get(store2, transport=prod.FakeApi()), link("789"))  # next run: a hit

    def test_conditional_failure_without_returned_item_reads_back(self):
        store, winner = Store(), record("789", rev={"S": "w"})
        def race(pk):
            store.links[pk] = copy.deepcopy(winner)
            store.put_fail = FakeClientError("ConditionalCheckFailedException")       # no Item returned
        store.before_put = race
        self.assertEqual(get(store), link("789"))
        self.assertEqual(store.gets, 2)

    def test_conditional_failure_read_back_unavailable(self):
        store = Store()
        store.put_fail = FakeClientError("ConditionalCheckFailedException")
        store.get_fail = [None, FakeClientError("ThrottlingException")]
        self.fails(store, "cache_store_unavailable", 1)

    def test_failure_reasons_carry_no_data(self):
        for reason in linkcache.REASONS:
            self.assertRegex(reason, r"^cache_[a-z_]+$")


class ConcurrencyTests(unittest.TestCase):
    def test_two_concurrent_misses_first_writer_wins(self):
        store, barrier, results = Store(), threading.Barrier(2), {}
        def worker(name, campaign):
            def answer(req):
                barrier.wait()                                     # both have missed and called the API
                return api(campaign)(req)
            results[name] = get(store, transport=prod.FakeApi(answer))
        ts = [threading.Thread(target=worker, args=(n, c)) for n, c in (("a", "111"), ("b", "222"))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        (item,) = store.links.values()
        self.assertEqual(results["a"], results["b"])
        self.assertEqual(results["a"], item["partner_url"]["S"])
        self.assertEqual((permits(store), store.puts), (2, 2))

    def test_high_concurrency_same_itinerary(self):
        """200 parsers race on one itinerary with the real limiter (budget 30) and the real cache.
        Invariants: one record; every success returns the stored winner; HTTP requests == permits
        <= 30; every failure is a rate denial (fail closed, nothing used)."""
        store, n = Store(), 200
        barrier, lock = threading.Barrier(n), threading.Lock()
        out, sent, counter = [], [], iter(range(10**6))
        def answer(req):
            with lock:
                c = str(100 + next(counter))
                sent.append(c)
            return api(c)(req)
        def worker():
            barrier.wait()
            try:
                r = get(store, transport=prod.FakeApi(answer))
            except partnerapi.PartnerLinkUnavailable as e:
                r = "denied:" + e.reason
            with lock:
                out.append(r)
        ts = [threading.Thread(target=worker) for _ in range(n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        (item,) = store.links.values()
        winner = item["partner_url"]["S"]
        ok = [r for r in out if not r.startswith("denied:")]
        self.assertEqual(len(out), n)
        self.assertTrue(ok and set(ok) == {winner}, set(ok))
        self.assertEqual(set(r for r in out if r.startswith("denied:")) - {"denied:rate_budget_exhausted"}, set())
        self.assertEqual(len(sent), permits(store))
        self.assertLessEqual(permits(store), 30)
        self.assertEqual(linkcache.valid_link(item, item["pk"]["S"], request(), NOW), winner)
        # and afterwards every request is a hit with no permit
        before = permits(store)
        self.assertEqual(get(store, transport=prod.FakeApi(answer)), winner)
        self.assertEqual(permits(store), before)


class LimiterIntegrityTests(unittest.TestCase):
    def test_cache_never_touches_rate_items_and_counter_logic_is_unchanged(self):
        store = Store()
        get(store)
        self.assertTrue(all(k.startswith("rate#") for k in store.items))
        self.assertTrue(all(k.startswith("link#") for k in store.links))
        cond, vals = ratelimit.condition(30)
        self.assertTrue(cond.startswith("attribute_not_exists(pk) OR n IN (:c0, :c1"))
        self.assertEqual(len(vals), 30)

    def test_rate_and_link_keys_cannot_collide(self):
        self.assertNotEqual(ratelimit.counter_key(MARKER, 1)[:5], linkcache.cache_key(request())[:5])


class RunnerTests(prod.Offline):
    """run_parser: cache failures enqueue nothing; a hit enqueues the cached link with no API call."""
    def produce(self, store, c=None, api_answer=None):
        sqs, logs = sqs_fake.client(), []
        tr = prod.FakeApi(api_answer or api())
        out = runner.run_parser(dict(prod.EVENT), settings=prod.settings(), catalog=prod.CATALOG, token=TOKEN,
                                reader=effects.ListReader([prod.row("user@example.com")]), now=prod.NOW,
                                transport=lambda u, h, t: prod.fare(), client_factory=lambda name: sqs,
                                log=logs.append,
                                partner={"transport": tr, "sleep": lambda s: None, "limiter": rl.limiter(store),
                                         "cache": c or cache(store)})
        return out, [json.loads(x.kwargs["MessageBody"]) for x in sqs.send_message.call_args_list], tr, logs

    def test_cache_failures_enqueue_nothing(self):
        setups = {
            "cache_store_unavailable": lambda s: setattr(s, "get_fail", ReadTimeoutError()),
            "cache_write_unknown": lambda s: setattr(s, "put_fail", ReadTimeoutError()),
            "cache_winner_invalid": lambda s: setattr(s, "before_put", lambda pk: s.links.__setitem__(
                pk, record(sub_id={"S": "x"}))),
        }
        for reason, setup in setups.items():
            with self.subTest(reason):
                store = Store()
                setup(store)
                out, msgs, _, logs = self.produce(store)
                self.assertEqual(msgs, [])
                self.assertEqual(out.get("partner_link"), reason)
                self.assertNotIn(MARKER, json.dumps(out) + "".join(map(str, logs)))

    def test_hit_enqueues_cached_link_without_api_call(self):
        store = Store()
        _, (m1,), tr1, _ = self.produce(store)
        _, (m2,), tr2, _ = self.produce(store, api_answer=api("999"))
        self.assertEqual(m1["aviasales_partner_url"], m2["aviasales_partner_url"])
        self.assertEqual((len(tr1.calls), len(tr2.calls), permits(store)), (1, 0, 1))

    def test_runner_builds_cache_from_settings(self):
        c = runner.partner_cache(prod.settings(), lambda name: Store())
        self.assertIsInstance(c, linkcache.LinkCache)
        broken = mock.Mock(partner_state_table=None)                      # config validation bypassed
        for name, st, factory in (("client error", prod.settings(), lambda n: (_ for _ in ()).throw(RuntimeError())),
                                  ("no table", broken, lambda n: Store())):
            with self.subTest(name):
                with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
                    runner.partner_cache(st, factory)
                self.assertEqual(e.exception.reason, "cache_config_invalid")


@unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
class NotificationCompatibilityTests(fmt.TrustBoundaryRoundTripTests):
    """The cached link (2nd run: hit, no API call) is byte-identical to the first run's, so the
    notification's event id, pinning, dedup and month guard behave exactly as before."""
    def produce(self, settings_kw=None, api=None):                       # same signature as the base
        sqs = sqs_fake.client()
        self.store = getattr(self, "store", None) or Store()
        runner.run_parser(dict(prod.EVENT), settings=prod.settings(**(settings_kw or {})), catalog=prod.CATALOG,
                          token=TOKEN, reader=effects.ListReader([prod.row("user@example.com")]), now=prod.NOW,
                          transport=lambda u, h, t: prod.fare(), client_factory=lambda n: sqs, log=lambda m: None,
                          partner={"transport": prod.FakeApi(api or fmt.tp_api(sub_id=None)),
                                   "sleep": lambda s: None, "limiter": rl.limiter(self.store),
                                   "cache": cache(self.store)})
        return [json.loads(c.kwargs["MessageBody"]) for c in sqs.send_message.call_args_list]

    def test_cached_rerun_is_same_event_and_deduped(self):
        (m1,) = self.produce()
        (m2,) = self.produce(api=fmt.tp_api(campaign="999"))                  # hit: API not called
        self.assertEqual(m1, m2)
        d = self.consumer()
        self.assertEqual(self.run_msg(m1, self.at(), d=d), "sent")
        self.assertEqual(self.run_msg(m2, self.at(2), d=d), "skipped:duplicate_event")
        self.assertEqual(len(self.resend.deliveries), 1)


@unittest.skipUnless(ddb_local.available(), "DynamoDB Local (moto) not available")
class DynamoDbLocalTests(unittest.TestCase):
    """The real GetItem/PutItem conditions against DynamoDB Local (moto)."""

    @classmethod
    def setUpClass(cls):
        cls.client = ddb_local.client()
        cls.table = f"test-partner-link-cache-{datetime.now(timezone.utc).strftime('%H%M%S%f')}"
        cls.client.create_table(TableName=cls.table, BillingMode="PAY_PER_REQUEST",
                                AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
                                KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}])

    @classmethod
    def tearDownClass(cls):
        cls.client.delete_table(TableName=cls.table)

    def c(self, revs):
        return linkcache.LinkCache(self.client, self.table, wall=lambda: NOW, new_rev=iter(revs).__next__)

    def req(self, n):
        return request(destination=DEST + str(n))

    def test_miss_write_hit(self):
        r = self.req(1)
        c = self.c(["a"])
        self.assertEqual(c.lookup(r), (None, None))
        url = link(dest=r.destination)
        self.assertEqual(c.store(r, url, None), url)
        self.assertEqual(c.lookup(r), (url, None))

    def test_first_writer_wins_with_all_old(self):
        r = self.req(2)
        a, b = link("111", dest=r.destination), link("222", dest=r.destination)
        self.assertEqual(self.c(["a"]).store(r, a, None), a)
        self.assertEqual(self.c(["b"]).store(r, b, None), a)     # loser gets the validated winner
        self.assertEqual(self.c([]).lookup(r)[0], a)

    def test_cas_replacement_and_stale_cas(self):
        r = self.req(3)
        key = linkcache.cache_key(r)
        self.client.put_item(TableName=self.table, Item={"pk": {"S": key}, "rev": {"S": "old"}, "junk": {"S": "x"}})
        hit, prev = self.c([]).lookup(r)
        self.assertIsNone(hit)
        new = link("333", dest=r.destination)
        self.assertEqual(self.c(["n1"]).store(r, new, prev), new)
        with self.assertRaises(linkcache.CacheError) as e:             # stale CAS on an invalid record
            self.client.put_item(TableName=self.table, Item={"pk": {"S": key}, "rev": {"S": "n2"}})
            self.c(["n3"]).store(r, link("444", dest=r.destination), {"rev": {"S": "n1"}})
        self.assertEqual(e.exception.reason, "cache_winner_invalid")
        self.assertEqual(self.client.get_item(TableName=self.table, Key={"pk": {"S": key}})["Item"]["rev"], {"S": "n2"})

    def test_cas_without_rev(self):
        r = self.req(4)
        key = linkcache.cache_key(r)
        self.client.put_item(TableName=self.table, Item={"pk": {"S": key}})
        _, prev = self.c([]).lookup(r)
        new = link("555", dest=r.destination)
        self.assertEqual(self.c(["z"]).store(r, new, prev), new)


if __name__ == "__main__":
    unittest.main()
