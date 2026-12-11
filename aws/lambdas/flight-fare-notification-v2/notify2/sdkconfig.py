"""B3 Stage 0-B: explicit AWS SDK retry and timeout profiles (offline; nothing deployed).

Mirrored module: farecheck/sdkconfig.py and notify2/sdkconfig.py are byte-identical (a parity
test checks it). Without an explicit Config, a Lambda's boto3 client uses botocore's LEGACY
retry mode: up to 5 attempts for most services and up to 11 for DynamoDB, with the default
60 s read timeout, so one call could take minutes and silently repeat a write.

Each profile is (connect_timeout s, read_timeout s, total_max_attempts) in botocore "standard"
mode. `total_max_attempts` counts the initial request (the client-config key `max_attempts`
counts RETRIES; it is never used here). With 2 attempts the single standard-mode retry waits at
most 1 s (rand(0,1) * min(scale * 2**0, 20), scale <= 1), or up to 5 s more when AWS sends an
`x-amz-retry-after` header.

Planning budget per call = attempts * (connect + read) + retry delays. botocore timeouts apply
per socket operation (DNS, TLS, slow trickled responses can exceed them), so a budget is a
PLANNING bound, not a hard wall-clock deadline; the callers keep their own Lambda remaining-time
guards.

Profiles and why (the parser's single-attempt DynamoDB client for the rate limiter and link
cache, and its SQS client, keep their reviewed configs in parser.py):
  ssm_read                 GetParameter: a read with no side effect; one SDK retry.
  ddb_subscriptions_read   Scan / GetItem on `subscriptions` (fare check read-only; notification
                           re-check): reads with no side effect; one SDK retry.
  ddb_notification_history notification_history reads, conditional writes and the commit
                           transaction: every write is retry-safe after a lost acknowledgement
                           (conditional + idempotent re-read, a CCF that the code already treats
                           as "not ours / already done", or TransactWriteItems with the
                           ClientRequestToken that botocore fills once per call and reuses on
                           its retries); one SDK retry, down from legacy's 10.
  lambda_invoke_event      Lambda Invoke (InvocationType=Event): NOT retry-safe, a retry after a
                           lost acknowledgement can queue the work item twice; one attempt only.
"""

RETRY_MODE = "standard"
MAX_RETRY_DELAY_S = 1.0               # one standard-mode retry, no retry-after header
MAX_RETRY_AFTER_EXTRA_S = 5.0         # extra wait if AWS sends x-amz-retry-after

PROFILES = {
    "ssm_read": (2, 3, 2),
    "ddb_subscriptions_read": (2, 3, 2),
    "ddb_notification_history": (2, 2, 2),
    "lambda_invoke_event": (2, 3, 1),
}


def planning_budget_s(profile, retry_after=False):
    """Conservative planning bound for one call (not a hard deadline, see the module doc)."""
    connect, read, attempts = PROFILES[profile]
    delay = MAX_RETRY_DELAY_S + (MAX_RETRY_AFTER_EXTRA_S if retry_after else 0.0)
    return attempts * (connect + read) + (attempts - 1) * delay


def config(profile):
    """botocore Config for `profile` (imported lazily so offline code needs no botocore)."""
    from botocore.config import Config
    connect, read, attempts = PROFILES[profile]
    return Config(connect_timeout=connect, read_timeout=read,
                  retries={"total_max_attempts": attempts, "mode": RETRY_MODE})
