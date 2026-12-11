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
`flight-wrapper-failures`), durably recorded. Its message holds counters, reason codes and the
work-item keys ("ORIG-DEST#YYYY-MM", no personal data) of every item that was not accepted,
grouped by class (at most MAX_LISTED_KEYS per class), so an operator can replay rejected or
not-attempted items deliberately; an ambiguous item may already be queued, so it is replayed
only after checking that the parser never ran for it (a duplicate is still suppressed
downstream). Nothing is replayed automatically. The wrapper's own async retry must be 0 (B3-B
design): a retried wrapper run is a new run with a new as_of. A work item queued twice, or
re-run by a retried wrapper, is handled downstream as before (cache hit, same or new event id,
notification claims, dedup floor); this is not exactly-once invocation.
"""
from dataclasses import dataclass, field

from . import sdkconfig

ACCEPTED, REJECTED, AMBIGUOUS, FATAL = "accepted", "rejected", "ambiguous", "config"
_c, _r, _ = sdkconfig.PROFILES["lambda_invoke_event"]
ATTEMPT_BUDGET_MS = (_c + _r + 1) * 1000        # one bounded Invoke attempt + 1 s slack (planning)
SHUTDOWN_MARGIN_MS = 5_000                      # log the counters and raise
MAX_LISTED_KEYS = 50                            # per class, in FanOutIncomplete (bounded record size)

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
    """Raised by the wrapper after the loop; the message holds counters and reason codes only."""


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
    items: dict = field(default_factory=lambda: {"rejected": [], "ambiguous": [], "not_attempted": []})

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
        """Work-item keys (no personal data) of the items that were not accepted, by class."""
        parts = []
        for cls in ("rejected", "ambiguous", "not_attempted"):
            keys = self.items[cls]
            if keys:
                shown = ",".join(keys[:MAX_LISTED_KEYS])
                more = f",+{len(keys) - MAX_LISTED_KEYS} more" if len(keys) > MAX_LISTED_KEYS else ""
                parts.append(f"{cls}_items={shown}{more}")
        return " ".join(parts)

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
            log(f"fan-out: item {i + 1}/{out.total}: {reason} ({kind})")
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
        else:
            out.ambiguous += 1
            out.items["ambiguous"].append(keys[i])
            out._reason("lambda_unconfirmed_response")
            log(f"fan-out: item {i + 1}/{out.total}: lambda_unconfirmed_response (ambiguous)")
    return out
