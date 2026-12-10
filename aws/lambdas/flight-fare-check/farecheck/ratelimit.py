"""Global Partner Links API rate limiter (B6-3D, offline; nothing deployed).

Contract: docs/m1.4-b6-3d-safety-contract.md section 6. One DynamoDB item per fixed 60-second
window per marker, acquired with ONE atomic conditional UpdateItem (no read-modify-write):

    Key       pk = "rate#" + sha256(marker)[:16] + "#" + window      (window = floor(t / 60))
    Update    ADD n :one  SET expires_at = if_not_exists(expires_at, :expiry)
    Condition attribute_not_exists(pk) OR n IN (:c0, :c1, ..., :c<budget-1>)
    DynamoDB's Number type holds integers AND decimals, and condition expressions have no integer
    test, so a range check (0 <= n < budget) would accept 12.5. The condition therefore lists the
    exact valid counts 0..budget-1 (IN takes up to 100 operands; budget <= 30): it is true only for
    an integer-valued count below the budget. Only a window record that does not exist at all is
    initialised (ADD creates n = 1); an existing record with `n` missing, fractional, negative, a
    string or any other type fails, so it never grants and never restarts the count. On a failed
    condition DynamoDB returns the existing item (ReturnValuesOnConditionCheckFailure ALL_OLD); it
    is "budget exhausted" only if that item holds an integer-valued count >= budget. Anything else
    (including no item returned) is rate_counter_invalid; so is DynamoDB rejecting the update
    because `n` has a type ADD can't add to (a boolean, for example).

`:expiry` is the window's end plus one hour. DynamoDB TTL is asynchronous cleanup only: a window
key is an absolute epoch minute and is never reused, so whether or when an old item is deleted
never adds capacity to the current window.

Three times, kept apart:
  * permit acquisition time  - when the conditional update succeeded (the caller's wall clock
    picks the window; the monotonic clock stamps the permit);
  * HTTP request start time   - when the transport is called; the permit must be used within
    MAX_PERMIT_AGE_SECONDS (2 s) of acquisition, measured with the MONOTONIC clock, or it is
    discarded (`rate_permit_expired`) and never reused;
  * API arrival time          - when Travelpayouts receives the request (not observable here; the
    tests simulate it as start + up to the 5 s client timeout).

Every HTTP attempt needs a NEW permit (first attempt and the client retry; a Lambda async retry
is a new execution and acquires again). Permits are never refunded (a timed-out request may have
been counted). Any doubt fails closed with a data-free reason:

  rate_budget_exhausted   the window's budget is used (condition failed on a valid counter)
  rate_counter_invalid    the condition failed on a counter that isn't a valid count
  rate_store_unavailable  DynamoDB refused or is unreachable before the update was applied
                          (throttling, service errors, missing table, access denied, ...)
  rate_acquire_unknown    the outcome is unknown (timeout after sending, unexpected error)
  rate_permit_expired     the permit was not used within 2 s, or was used twice
  rate_config_invalid     table name, budget or marker missing/invalid

The conditional bound (at most 3 x budget = 90 arrivals in any 60 s) holds only under the
contract's assumptions L1-L6 (every consumer of the marker uses this counter; clock skew <= 10 s;
the 2 s permit rule; arrival within the 5 s timeout; DynamoDB atomicity; no early deletion). It is
a conservative operational policy, not an unconditional guarantee.

Future cache (B6-3D #39, not implemented): a cache hit returns a link without any HTTP request,
so it must not acquire a permit; only `partnerapi.create_link` attempts acquire.
"""
import hashlib
import re
import time
from decimal import Decimal
from dataclasses import dataclass, field

WINDOW_SECONDS = 60
DEFAULT_BUDGET = 30
MAX_BUDGET = 30                # the contract's bound needs 3 x budget < 100; raising it is a contract change
MAX_PERMIT_AGE_SECONDS = 2.0
EXPIRY_MARGIN_SECONDS = 3600   # counter item expires at window end + 1 h
TABLE_RE = re.compile(r"^[A-Za-z0-9_.-]{3,255}$")
MARKER_RE = re.compile(r"^[1-9][0-9]{2,11}$")

REASONS = ("rate_budget_exhausted", "rate_counter_invalid", "rate_store_unavailable", "rate_acquire_unknown",
           "rate_permit_expired", "rate_config_invalid")
def condition(budget):
    """The exact acquisition condition and its count placeholders for `budget` (1..MAX_BUDGET)."""
    names = [f":c{i}" for i in range(budget)]
    return "attribute_not_exists(pk) OR n IN (" + ", ".join(names) + ")", {k: {"N": str(i)} for i, k in enumerate(names)}

# DynamoDB error codes meaning "not applied" (safe to call unavailable). Everything else -
# InternalServerError (DynamoDB documents that the request may have succeeded), timeouts, unknown
# exceptions - is rate_acquire_unknown. Both fail closed.
STORE_UNAVAILABLE_CODES = frozenset({
    "ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded",
    "ServiceUnavailable", "ResourceNotFoundException", "AccessDeniedException",
    "UnrecognizedClientException", "ValidationException", "ResourceInUseException",
})


class RateLimitDenied(Exception):
    """No permit. `reason` is one of REASONS (data-free, safe to log)."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Permit:
    window: int
    acquired_mono: float
    used: bool = field(default=False)


def counter_key(marker, window):
    """Marker-isolated, never the raw marker, one key per absolute window."""
    digest = hashlib.sha256(str(marker).encode("utf-8")).hexdigest()[:16]
    return f"rate#{digest}#{int(window)}"


def _error_code(e):
    return ((getattr(e, "response", None) or {}).get("Error") or {}).get("Code")


def _exhausted_counter(e, budget):
    """True only if the failed condition's returned item holds an integer-valued count >= budget."""
    item = (getattr(e, "response", None) or {}).get("Item")
    raw = ((item or {}).get("n") or {}).get("N") if isinstance(item, dict) else None
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{1,15}(\.0+)?", raw):
        return False                                   # missing, negative, fractional, non-numeric
    return int(Decimal(raw)) >= budget


def _wrong_counter_type(e):
    """DynamoDB rejects `ADD n :one` when `n` exists with a non-number type (e.g. a boolean)."""
    msg = ((getattr(e, "response", None) or {}).get("Error") or {}).get("Message") or ""
    return _error_code(e) == "ValidationException" and "incorrect data type" in msg


def _is_timeout(e):
    name = type(e).__name__
    return isinstance(e, TimeoutError) or name in {"ReadTimeoutError", "ConnectTimeoutError", "ConnectionClosedError"}


def _is_unreachable(e):
    return type(e).__name__ in {"EndpointConnectionError", "NoCredentialsError"}


class RateLimiter:
    """Atomic fixed-window permits. `client` is a low-level DynamoDB client (boto3.client
    ("dynamodb")) or a fake with the same `update_item` signature; `wall` and `mono` are injected
    for tests (defaults: time.time and time.monotonic)."""

    def __init__(self, client, table, marker, budget=DEFAULT_BUDGET, *, wall=time.time, mono=time.monotonic):
        if client is None or not isinstance(table, str) or not TABLE_RE.match(table):
            raise RateLimitDenied("rate_config_invalid")
        if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= MAX_BUDGET:
            raise RateLimitDenied("rate_config_invalid")
        if not isinstance(marker, str) or not MARKER_RE.match(marker):
            raise RateLimitDenied("rate_config_invalid")
        self._client, self._table, self._marker, self._budget = client, table, marker, budget
        self._wall, self._mono = wall, mono
        self._condition, self._counts = condition(budget)

    def acquire(self):
        """One atomic conditional update. Returns a Permit or raises RateLimitDenied."""
        now = self._wall()
        window = int(now // WINDOW_SECONDS)
        expiry = (window + 1) * WINDOW_SECONDS + EXPIRY_MARGIN_SECONDS
        try:
            self._client.update_item(
                TableName=self._table,
                Key={"pk": {"S": counter_key(self._marker, window)}},
                UpdateExpression="ADD n :one SET expires_at = if_not_exists(expires_at, :expiry)",
                ConditionExpression=self._condition,
                ExpressionAttributeValues={":one": {"N": "1"}, ":expiry": {"N": str(expiry)}, **self._counts},
                ReturnValuesOnConditionCheckFailure="ALL_OLD")
        except Exception as e:                                       # noqa: BLE001 - classify, never leak
            code = _error_code(e)
            if code == "ConditionalCheckFailedException":
                reason = "rate_budget_exhausted" if _exhausted_counter(e, self._budget) else "rate_counter_invalid"
                raise RateLimitDenied(reason) from None
            if _wrong_counter_type(e):
                raise RateLimitDenied("rate_counter_invalid") from None
            if code in STORE_UNAVAILABLE_CODES or _is_unreachable(e):
                raise RateLimitDenied("rate_store_unavailable") from None
            if _is_timeout(e):
                raise RateLimitDenied("rate_acquire_unknown") from None
            raise RateLimitDenied("rate_acquire_unknown") from None
        return Permit(window=window, acquired_mono=self._mono())

    def use(self, permit):
        """Call immediately before the HTTP request starts. Raises `rate_permit_expired` if the
        permit is older than 2 s (monotonic) or was already used; never reacquires."""
        if not isinstance(permit, Permit) or permit.used:
            raise RateLimitDenied("rate_permit_expired")
        permit.used = True                                            # single use, even if expired
        if self._mono() - permit.acquired_mono > MAX_PERMIT_AGE_SECONDS:
            raise RateLimitDenied("rate_permit_expired")
        return True
