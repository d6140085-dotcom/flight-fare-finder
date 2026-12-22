"""B3 Stage 0-B: bounded, classified wrapper fan-out (Lambda Invoke, InvocationType=Event).

An asynchronous Invoke is a write: if Lambda accepted the event but the acknowledgement was lost,
another attempt queues the same work item twice. So the Lambda client makes ONE SDK attempt
(sdkconfig "lambda_invoke_event") and this module never retries. Each work item ends as:

  accepted       Lambda answered 202 for the Event invocation (the only confirmation);
  rejected       definitely not queued: connection never established, throttled (429),
                 function updating, or a configuration error (missing function, access denied,
                 bad request, bad credentials). A configuration error stops the loop: every
                 later item would fail the same way (they are counted `not_attempted`);
  ambiguous      may or may not be queued: read timeout, connection closed, 5xx/ServiceException,
                 any unknown error or an unexpected response. Never counted as accepted, never
                 retried here;
  not_attempted  skipped after a configuration error, or because the Lambda time budget can't
                 fit another bounded attempt plus the shutdown margin.

After the loop the wrapper raises FanOutIncomplete if anything is not accepted, so the failure is
visible (Lambda Errors) and, with the wrapper's async OnFailure destination (B3 Stage 0-C,
`flight-wrapper-failures`), durably recorded. Two different outputs:

  summary log     "fan-out incomplete: ..." (Outcome.summary + item_summary): counters, reason
                  codes and at most MAX_LOG_KEYS keys per class. For people and the
                  WrapperFanOutIncomplete metric filter only; NOT a recovery record.
  recovery record the exception message (recovery_message): a versioned JSON document listing
                  EVERY work-item key of the run, by class (accepted / rejected / ambiguous /
                  not_attempted), with the run's as_of, window, counters and a SHA-256 over the
                  sorted intended key set. Lambda copies the exception's errorMessage into the
                  invocation record it sends to the OnFailure destination (responsePayload);
                  the wrapper's requestPayload is only the schedule event and holds no work
                  items. `parse_recovery_message` + `reconstruct` rebuild and check the exact set.
                  The record is bounded (RECOVERY_MAX_BYTES); if it would not fit it says so
                  (`complete: false`) and never presents a partial list as complete.

Keys are "ORIG-DEST#YYYY-MM" (no personal data). Nothing is replayed automatically: rejected and
not-attempted items may be re-invoked deliberately by an operator; an ambiguous item may already
be queued, so it is replayed only after checking that the parser never ran for it (a duplicate is
still suppressed downstream). The wrapper's own async retry must be 0 (B3-B design): a retried
wrapper run is a new run with a new as_of. A work item queued twice, or re-run by a retried
wrapper, is handled downstream as before (cache hit, same or new event id, notification claims,
dedup floor); this is not exactly-once invocation.

Not covered by the record: a wrapper that dies before raising (Lambda timeout, out of memory,
runtime crash). Its destination record carries only Lambda's error text. The run-start log line
("fan-out start", the full intended key set and its SHA-256) and the per-item failure log lines
then let an operator reconstruct the intended set; items without a per-item line are of UNKNOWN
outcome and are handled like ambiguous ones (docs/b3-stage0c-infrastructure.md §4).
"""
import hashlib
import json
from dataclasses import dataclass, field

from . import sdkconfig

ACCEPTED, REJECTED, AMBIGUOUS, FATAL = "accepted", "rejected", "ambiguous", "config"
_c, _r, _ = sdkconfig.PROFILES["lambda_invoke_event"]
ATTEMPT_BUDGET_MS = (_c + _r + 1) * 1000        # one bounded Invoke attempt + 1 s slack (planning)
SHUTDOWN_MARGIN_MS = 5_000                      # log the counters and raise
MAX_LOG_KEYS = 50                               # per class, in the summary LOG line only
RECOVERY_MAX_BYTES = 64 * 1024                  # recovery record cap (far below the 256 KiB-1 MiB destination limits)
RECOVERY_PREFIX = "FANOUT_RECOVERY_RECORD "
RECOVERY_VERSION = 1
CLASSES = ("accepted", "rejected", "ambiguous", "not_attempted")

THROTTLED = frozenset({"TooManyRequestsException", "ThrottlingException", "Throttling", "RequestLimitExceeded",
                       "EC2ThrottledException"})
TRANSIENT_NOT_QUEUED = frozenset({"ResourceConflictException", "ResourceNotReadyException"})
CONFIG = frozenset({"ResourceNotFoundException", "AccessDeniedException", "AccessDenied",
                    "InvalidParameterValueException", "UnrecognizedClientException", "InvalidSignatureException",
                    "ExpiredTokenException", "RequestTooLargeException", "UnsupportedMediaTypeException",
                    "InvalidRequestContentException", "InvalidClientTokenId"})
AMBIGUOUS_CODES = frozenset({"ServiceException", "InternalFailure", "InternalServerError", "ServiceUnavailable",
                             "ServiceUnavailableException"})


class FanOutIncomplete(RuntimeError):
    """Raised by the wrapper after the loop; the message is the recovery record (work-item keys,
    counters, reason codes; no personal data)."""


def _code(e):
    return ((getattr(e, "response", None) or {}).get("Error") or {}).get("Code")


def classify_error(e):
    name = type(e).__name__
    if name in ("EndpointConnectionError", "ConnectTimeoutError", "ProxyConnectionError"):
        return REJECTED, "lambda_connection_failed"
    if name in ("ReadTimeoutError", "ConnectionClosedError", "TimeoutError"):
        return AMBIGUOUS, "lambda_timeout"
    code = _code(e)
    if code in THROTTLED:
        return REJECTED, "lambda_throttled"
    if code in TRANSIENT_NOT_QUEUED:
        return REJECTED, "lambda_not_ready"
    if code in CONFIG:
        return FATAL, "lambda_config_error"
    if code in AMBIGUOUS_CODES:
        return AMBIGUOUS, "lambda_service_error"
    return AMBIGUOUS, "lambda_unknown_error"


def accepted(resp):
    """True only for Lambda's documented answer to an accepted Event invocation."""
    return isinstance(resp, dict) and type(resp.get("StatusCode")) is int and resp["StatusCode"] == 202


def time_for_attempt(remaining_ms):
    return remaining_ms is None or remaining_ms() - ATTEMPT_BUDGET_MS >= SHUTDOWN_MARGIN_MS


@dataclass
class Outcome:
    total: int = 0
    accepted: int = 0
    rejected: int = 0
    ambiguous: int = 0
    not_attempted: int = 0
    reasons: dict = field(default_factory=dict)
    items: dict = field(default_factory=lambda: {c: [] for c in CLASSES})

    @property
    def complete(self):
        return self.accepted == self.total

    def counters(self):
        """items_total = invoke_accepted + invoke_rejected + invoke_ambiguous + invoke_not_attempted."""
        return {"items_total": self.total, "invoke_accepted": self.accepted, "invoke_rejected": self.rejected,
                "invoke_ambiguous": self.ambiguous, "invoke_not_attempted": self.not_attempted,
                "reasons": dict(sorted(self.reasons.items()))}

    def summary(self):
        c = self.counters()
        reasons = ",".join(f"{k}:{v}" for k, v in c.pop("reasons").items()) or "-"
        return " ".join(f"{k}={v}" for k, v in c.items()) + f" reasons={reasons}"

    def item_summary(self):
        """LOG ONLY: keys of the items that were not accepted, by class, at most MAX_LOG_KEYS per
        class. Truncated by design; the recovery record (recovery_message) is the complete one."""
        parts = []
        for cls in ("rejected", "ambiguous", "not_attempted"):
            keys = self.items[cls]
            if keys:
                shown = ",".join(keys[:MAX_LOG_KEYS])
                more = f",+{len(keys) - MAX_LOG_KEYS} more" if len(keys) > MAX_LOG_KEYS else ""
                parts.append(f"{cls}_items={shown}{more}")
        return " ".join(parts)

    def recovery_record(self, *, as_of, window=None, intended=None):
        """The complete, classified work-item set of this run (see the module docstring)."""
        intended = list(intended) if intended is not None else [k for c in CLASSES for k in self.items[c]]
        return {"kind": "wrapper_fanout_incomplete", "v": RECOVERY_VERSION, "as_of": as_of,
                "window": dict(window or {}), "counters": self.counters(),
                "intended_count": len(intended), "intended_sha256": key_set_sha256(intended),
                "complete": True, "items": {c: list(self.items[c]) for c in CLASSES}}

    def _reason(self, r, n=1):
        self.reasons[r] = self.reasons.get(r, 0) + n


def run(payloads, invoke, *, keys=None, remaining_ms=None, log=print, reraise=()):
    """Invoke once per payload (no retry); return an Outcome. `keys`: the work-item keys of the
    payloads (same order), recorded per class for the items that were not accepted."""
    out = Outcome(total=len(payloads))
    keys = list(keys) if keys is not None else [str(i + 1) for i in range(len(payloads))]
    for i, payload in enumerate(payloads):
        if not time_for_attempt(remaining_ms):
            out.not_attempted = out.total - i
            out._reason("not_attempted_no_time", out.not_attempted)
            out.items["not_attempted"].extend(keys[i:])
            log(f"fan-out: not enough Lambda time for another invoke; {out.not_attempted} item(s) not attempted")
            return out
        try:
            resp = invoke(payload)
        except reraise:
            raise
        except Exception as e:                              # noqa: BLE001 - classified, data-free
            kind, reason = classify_error(e)
            log(f"fan-out: item {i + 1}/{out.total} {keys[i]}: {reason} ({kind})")
            out._reason(reason)
            if kind == AMBIGUOUS:
                out.ambiguous += 1
                out.items["ambiguous"].append(keys[i])
                continue
            out.rejected += 1
            out.items["rejected"].append(keys[i])
            if kind == FATAL:
                out.not_attempted = out.total - i - 1
                if out.not_attempted:
                    out._reason("not_attempted_after_config_error", out.not_attempted)
                    out.items["not_attempted"].extend(keys[i + 1:])
                return out
            continue
        if accepted(resp):
            out.accepted += 1
            out.items["accepted"].append(keys[i])
        else:
            out.ambiguous += 1
            out.items["ambiguous"].append(keys[i])
            out._reason("lambda_unconfirmed_response")
            log(f"fan-out: item {i + 1}/{out.total} {keys[i]}: lambda_unconfirmed_response (ambiguous)")
    return out


# ---- recovery record ---------------------------------------------------------------------------
def key_set_sha256(keys):
    """SHA-256 (hex) over the sorted, newline-joined key set: order-independent integrity check."""
    return hashlib.sha256("\n".join(sorted(keys)).encode("utf-8")).hexdigest()


def _dump(record):
    return RECOVERY_PREFIX + json.dumps(record, separators=(",", ":"), sort_keys=True, ensure_ascii=True)


def recovery_message(record, max_bytes=RECOVERY_MAX_BYTES):
    """The FanOutIncomplete message: the full record when it fits in max_bytes. Otherwise the
    accepted list is dropped first (complete=false, omitted=["accepted"]); if it still does not
    fit, every list is cut and the record says so (complete=false, truncated=true). Counters,
    intended_count and intended_sha256 are always kept, so a partial record is never mistaken
    for a complete one."""
    msg = _dump(record)
    if len(msg.encode("utf-8")) <= max_bytes:
        return msg
    r = json.loads(json.dumps(record))
    r["complete"], r["omitted"] = False, ["accepted"]
    r["items"]["accepted"] = []
    msg = _dump(r)
    if len(msg.encode("utf-8")) <= max_bytes:
        return msg
    r["truncated"] = True
    listed = {c: list(r["items"][c]) for c in CLASSES}
    while len(_dump(r).encode("utf-8")) > max_bytes and any(listed.values()):
        longest = max(CLASSES, key=lambda c: len(listed[c]))
        listed[longest] = listed[longest][: len(listed[longest]) // 2]
        r["items"] = listed
    r["listed_counts"] = {c: len(listed[c]) for c in CLASSES}
    return _dump(r)


def parse_recovery_message(message):
    """The record from a FanOutIncomplete errorMessage (as found in the destination's invocation
    record `responsePayload.errorMessage`), or None if it is not one (timeout, crash, other)."""
    if not isinstance(message, str) or not message.startswith(RECOVERY_PREFIX):
        return None
    try:
        record = json.loads(message[len(RECOVERY_PREFIX):])
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("kind") != "wrapper_fanout_incomplete" or record.get("v") != RECOVERY_VERSION:
        return None
    return record


def reconstruct(record):
    """Rebuild and verify the run's intended set from a record. Returns a dict:
      exact      True only if the record is complete, every class list matches its counter, no key
                 is in two classes, and the union's SHA-256 equals intended_sha256;
      intended   the reconstructed key set (sorted) when exact, else None;
      by_class   the listed keys per class;
      problems   why it is not exact (empty when exact).
    Never decides a replay: ambiguous items always need the manual parser-log check."""
    items = record.get("items") or {}
    by_class = {c: list(items.get(c) or []) for c in CLASSES}
    counters = record.get("counters") or {}
    problems = []
    if record.get("complete") is not True:
        problems.append("record is not complete (" + ",".join(record.get("omitted") or [])
                        + (",truncated" if record.get("truncated") else "") + ")")
    names = {"accepted": "invoke_accepted", "rejected": "invoke_rejected", "ambiguous": "invoke_ambiguous",
             "not_attempted": "invoke_not_attempted"}
    for c in CLASSES:
        if counters.get(names[c]) != len(by_class[c]):
            problems.append(f"{c}: {len(by_class[c])} listed, counter {counters.get(names[c])}")
    union = [k for c in CLASSES for k in by_class[c]]
    if len(set(union)) != len(union):
        problems.append("a key is listed in more than one class")
    if len(union) != record.get("intended_count"):
        problems.append(f"{len(union)} keys listed, intended_count {record.get('intended_count')}")
    if key_set_sha256(union) != record.get("intended_sha256"):
        problems.append("intended_sha256 does not match the listed keys")
    exact = not problems
    return {"exact": exact, "intended": sorted(union) if exact else None, "by_class": by_class, "problems": problems}
