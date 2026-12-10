"""B6-3D SQS enqueue hardening (offline; nothing deployed). Contract:
docs/m1.4-b6-3d-safety-contract.md section 4.3.

`deliver(bodies, send, ...)` sends one message per recipient and never stops the loop because
ONE recipient hit a transient failure:

  * each body is sent with `send(body)` (the publisher serialises it the same way every time,
    so a retry carries the identical payload and therefore the same event id downstream);
  * an attempt is CONFIRMED only when SendMessage returns a dict with a non-empty string
    `MessageId` and `ResponseMetadata.HTTPStatusCode == 200` (`confirmed`); any other return
    value (None, a string, a list, {}, a missing/empty/mistyped id, no metadata, another status)
    is AMBIGUOUS (`sqs_unconfirmed_response`), never a success. Dry run never comes here: the
    runner uses `record_dry_run`, which only accepts the in-memory DryRunPublisher;
  * retryable failures (throttling, service unavailable, connection failure) and ambiguous
    outcomes (timeout, lost acknowledgement, InternalError, an unknown error) are retried at most
    MAX_RETRIES (2) more times, with full-jitter exponential backoff (base 200 ms, cap 1 s);
  * time budget (`remaining_ms`, the Lambda context callback): a first attempt starts only if
    ATTEMPT_BUDGET_MS (one bounded SQS attempt, see SQS_* below) plus SHUTDOWN_MARGIN_MS remain,
    otherwise that recipient and every later one is `not_attempted`; a retry starts only if,
    after its backoff delay, at least MIN_REMAINING_MS (15 s) remain AND the next attempt plus
    the shutdown margin still fit. No attempt is started that the budget can't finish;
  * a per-message non-retryable failure (invalid message) is not retried; the loop continues;
  * a configuration failure (access denied, missing or invalid queue, KMS key problem,
    unsupported operation, bad credentials) is not retried and stops the loop: every later
    recipient would fail the same way. Those recipients are counted `not_attempted`.

A timeout or lost acknowledgement is AMBIGUOUS: the message may have been queued. It is never
counted as a success and never assumed to be lost; a recipient whose final state is ambiguous
is reported as such.

After the loop the caller gets an `Outcome` (data-free counters and reason codes). The runner
raises `EnqueueIncomplete` when anything was not confirmed, so Lambda's bounded asynchronous
retry re-runs the work item; already-queued messages are duplicates with the same event id and
are skipped by the notification (claims, link pinning, Resend idempotency keys).
"""
import random
import time
from dataclasses import dataclass, field

MAX_RETRIES = 2                 # additional attempts after the first
BASE_DELAY_S = 0.2
MAX_DELAY_S = 1.0
MIN_REMAINING_MS = 15_000       # never start a retry with less Lambda time left (after its delay)

# The parser's SQS client (parser.py): ONE SDK attempt per SendMessage call (no botocore retry;
# `total_max_attempts` counts the initial request, unlike client-config `max_attempts`, which
# counts retries), so the only retries are the bounded ones below.
SQS_CONNECT_TIMEOUT_S = 2
SQS_READ_TIMEOUT_S = 3
SQS_TOTAL_MAX_ATTEMPTS = 1
# Worst case of one attempt: connect + read timeouts plus 1 s of slack (DNS, TLS, signing).
# botocore timeouts are per socket operation, so this is a planning bound, not a hard limit.
ATTEMPT_BUDGET_MS = (SQS_CONNECT_TIMEOUT_S + SQS_READ_TIMEOUT_S + 1) * 1000
SHUTDOWN_MARGIN_MS = 2_000      # left after the last attempt: log the counters and raise

THROTTLED = frozenset({"ThrottlingException", "Throttling", "RequestThrottled", "KmsThrottled",
                       "KMS.ThrottlingException", "AWS.SimpleQueueService.RequestThrottled", "OverLimit",
                       "RequestLimitExceeded", "TooManyRequestsException"})
UNAVAILABLE = frozenset({"ServiceUnavailable", "ServiceUnavailableException", "AWS.SimpleQueueService.ServiceUnavailable"})
INTERNAL = frozenset({"InternalError", "InternalFailure", "InternalServerError", "AWS.SimpleQueueService.InternalError"})
ACCESS_DENIED = frozenset({"AccessDenied", "AccessDeniedException", "InvalidSecurity", "UnrecognizedClientException",
                           "InvalidClientTokenId", "SignatureDoesNotMatch", "ExpiredToken", "MissingAuthenticationToken"})
INVALID_QUEUE = frozenset({"QueueDoesNotExist", "AWS.SimpleQueueService.NonExistentQueue", "InvalidAddress",
                           "NonExistentQueue"})
KMS = frozenset({"KmsAccessDenied", "KmsDisabled", "KmsInvalidKeyUsage", "KmsInvalidState", "KmsNotFound",
                 "KmsOptInRequired", "KMS.AccessDeniedException", "KMS.DisabledException", "KMS.NotFoundException",
                 "KMS.InvalidStateException", "KMS.KMSInvalidStateException", "KMS.OptInRequired"})
UNSUPPORTED = frozenset({"UnsupportedOperation", "AWS.SimpleQueueService.UnsupportedOperation"})
INVALID_MESSAGE = frozenset({"InvalidParameterValue", "InvalidMessageContents", "MessageTooLong",
                             "InvalidAttributeValue", "InvalidAttributeName", "MissingParameter", "ValidationError",
                             "ValidationException", "InvalidParameterCombination"})

# kinds
SENT, RETRYABLE, AMBIGUOUS, INVALID, FATAL = "sent", "retryable", "ambiguous", "non_retryable", "config"


def _code(e):
    return ((getattr(e, "response", None) or {}).get("Error") or {}).get("Code")


def classify(e):
    """(kind, reason) for an exception from SendMessage. Reasons are data-free codes."""
    name = type(e).__name__
    if name in ("EndpointConnectionError", "ConnectTimeoutError", "ProxyConnectionError"):
        return RETRYABLE, "sqs_connection_failed"            # the request never reached SQS
    if name in ("ReadTimeoutError", "ConnectionClosedError", "TimeoutError"):
        return AMBIGUOUS, "sqs_timeout"                     # may have been accepted
    if name == "ParamValidationError" or (isinstance(e, (TypeError, ValueError)) and _code(e) is None):
        return INVALID, "sqs_invalid_message"               # serialisation: deterministic
    code = _code(e)
    if code in THROTTLED:
        return RETRYABLE, "sqs_throttled"
    if code in UNAVAILABLE:
        return RETRYABLE, "sqs_unavailable"
    if code in INTERNAL:
        return AMBIGUOUS, "sqs_internal_error"
    if code in ACCESS_DENIED:
        return FATAL, "sqs_access_denied"
    if code in INVALID_QUEUE:
        return FATAL, "sqs_invalid_queue"
    if code in KMS:
        return FATAL, "sqs_kms_error"
    if code in UNSUPPORTED:
        return FATAL, "sqs_unsupported_operation"
    if code in INVALID_MESSAGE:
        return INVALID, "sqs_invalid_message"
    if isinstance(e, OSError):
        return AMBIGUOUS, "sqs_network_error"
    return AMBIGUOUS, "sqs_unknown_error"                   # unknown outcome: never assumed lost


class EnqueueIncomplete(RuntimeError):
    """Raised by the runner after the loop when any recipient was not confirmed. The message is
    data-free (counters and reason codes only)."""


@dataclass
class Outcome:
    total: int = 0
    success: int = 0
    retry: int = 0                  # retry attempts made (not recipients)
    failure: int = 0                # final: definitely not queued (retryable exhausted, invalid, config)
    ambiguous: int = 0              # final: may or may not have been queued
    not_attempted: int = 0          # skipped after a configuration failure
    reasons: dict = field(default_factory=dict)

    @property
    def complete(self):
        return self.total == self.success and not (self.failure or self.ambiguous or self.not_attempted)

    def counters(self):
        """Data-free aggregates. recipients_total = enqueue_confirmed + enqueue_unconfirmed, and
        enqueue_unconfirmed = enqueue_failure + enqueue_ambiguous + enqueue_not_attempted."""
        return {"recipients_total": self.total, "enqueue_confirmed": self.success,
                "enqueue_unconfirmed": self.failure + self.ambiguous + self.not_attempted,
                "enqueue_success": self.success, "enqueue_retry": self.retry, "enqueue_failure": self.failure,
                "enqueue_ambiguous": self.ambiguous, "enqueue_not_attempted": self.not_attempted,
                "reasons": dict(sorted(self.reasons.items()))}

    def summary(self):
        c = self.counters()
        reasons = ",".join(f"{k}:{v}" for k, v in c.pop("reasons").items()) or "-"
        return " ".join(f"{k}={v}" for k, v in c.items()) + f" reasons={reasons}"


def backoff(retry_number, rand=random.random):
    """Full jitter: uniform in [0, min(cap, base * 2**(n-1))] for the n-th retry (1-based)."""
    return rand() * min(MAX_DELAY_S, BASE_DELAY_S * (2 ** (retry_number - 1)))


def confirmed(resp):
    """True only for the documented shape of an accepted SendMessage (boto3 low-level client)."""
    if not isinstance(resp, dict):
        return False
    mid, meta = resp.get("MessageId"), resp.get("ResponseMetadata")
    if not isinstance(mid, str) or not mid.strip() or not isinstance(meta, dict):
        return False
    status = meta.get("HTTPStatusCode")
    return type(status) is int and status == 200


def time_for_first_attempt(remaining_ms):
    return remaining_ms is None or remaining_ms() - ATTEMPT_BUDGET_MS >= SHUTDOWN_MARGIN_MS


def time_for_retry(remaining_ms, delay_s):
    if remaining_ms is None:
        return True
    after_delay = remaining_ms() - delay_s * 1000
    return after_delay >= MIN_REMAINING_MS and after_delay - ATTEMPT_BUDGET_MS >= SHUTDOWN_MARGIN_MS


def record_dry_run(bodies, publisher):
    """The explicit dry-run path: the in-memory DryRunPublisher keeps and logs (without addresses)
    every would-be message. Nothing reaches SQS, so nothing is a confirmed send of a real queue;
    the counters report the would-be messages as confirmed dry-run records."""
    from .effects import DryRunPublisher, DryRunViolation
    if not isinstance(publisher, DryRunPublisher):
        raise DryRunViolation("record_dry_run needs the in-memory DryRunPublisher")
    for body in bodies:
        publisher.send(body)
    return Outcome(total=len(bodies), success=len(bodies))


def deliver(bodies, send, *, remaining_ms=None, sleep=time.sleep, rand=random.random, log=print, label="",
            reraise=()):
    """Send every body to SQS (live only); return an Outcome. `remaining_ms` is the Lambda
    context's get_remaining_time_in_millis (None only in offline tests: no time limit).
    Exceptions in `reraise` (e.g. a dry-run violation) propagate immediately, never retried or
    counted."""
    out = Outcome(total=len(bodies))
    n = len(bodies)
    for i, body in enumerate(bodies):
        if not time_for_first_attempt(remaining_ms):
            out.not_attempted = n - i
            out.reasons["not_attempted_no_time"] = out.not_attempted
            log(f"{label}not enough Lambda time for another SQS attempt; {out.not_attempted} recipient(s) not attempted")
            break
        maybe_queued, kind, reason = False, None, None
        for attempt in range(MAX_RETRIES + 1):
            if attempt:
                delay = backoff(attempt, rand)
                if not time_for_retry(remaining_ms, delay):
                    reason += "_no_time_to_retry"
                    break
                out.retry += 1
                sleep(delay)
            try:
                resp = send(body)
            except reraise:
                raise
            except Exception as e:                       # noqa: BLE001 - classified, data-free
                kind, reason = classify(e)
                maybe_queued = maybe_queued or kind == AMBIGUOUS
                log(f"{label}recipient {i + 1}/{n} attempt {attempt + 1}: {reason} ({kind})")
                if kind in (RETRYABLE, AMBIGUOUS):
                    continue
                break
            if not confirmed(resp):
                kind, reason, maybe_queued = AMBIGUOUS, "sqs_unconfirmed_response", True
                log(f"{label}recipient {i + 1}/{n} attempt {attempt + 1}: {reason} ({kind})")
                continue
            kind = SENT
            break
        if kind == SENT:
            out.success += 1
            continue
        final = "ambiguous" if maybe_queued else "failure"
        if final == "ambiguous":
            out.ambiguous += 1
        else:
            out.failure += 1
        out.reasons[reason] = out.reasons.get(reason, 0) + 1
        if kind == FATAL:
            out.not_attempted = n - i - 1
            if out.not_attempted:
                out.reasons["not_attempted_after_config_error"] = out.not_attempted
            log(f"{label}configuration failure ({reason}); {out.not_attempted} later recipient(s) not attempted")
            break
    return out
