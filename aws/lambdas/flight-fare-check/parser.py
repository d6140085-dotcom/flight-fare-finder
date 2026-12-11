"""flight-parser (M1.4 Phase 2A): one work item -> Travelpayouts (v1 or v3) -> matching rows
-> SQS. Month rules use the wrapper's `as_of` from the payload (not this function's clock).

In dry run (FARECHECK_MODE=dry_run, or a payload with "dry_run": true) only `ssm` can be
created: no SQS client exists and nothing is sent. A missing or conflicting mode refuses to run.
Never logs the token or email addresses.

Handler: parser.handler. NOT DEPLOYED (docs/m1.4-plan.md Phase 2A).
"""
from datetime import datetime, timezone

import boto3
from botocore.config import Config

from farecheck import config, effects, enqueue, runner, sdkconfig

_token = None

# One conditional update per permit: short timeouts and no SDK retry (a retried update could be
# applied twice; an unknown outcome fails closed as rate_acquire_unknown instead). Exactly ONE SDK
# HTTP attempt per call: "total_max_attempts" counts the initial request. (The client-config key
# "max_attempts" counts RETRIES, so {"max_attempts": 1} meant up to 2 attempts; fixed in B6-3D.)
_DDB_CONFIG = Config(connect_timeout=2, read_timeout=2, retries={"total_max_attempts": 1, "mode": "standard"})

# B6-3D SQS: exactly one SDK attempt per SendMessage call ("total_max_attempts" includes the
# initial request), short explicit timeouts; enqueue.deliver owns the bounded retries and the
# Lambda time budget (enqueue.ATTEMPT_BUDGET_MS is derived from these same constants).
_SQS_CONFIG = Config(connect_timeout=enqueue.SQS_CONNECT_TIMEOUT_S, read_timeout=enqueue.SQS_READ_TIMEOUT_S,
                     retries={"total_max_attempts": enqueue.SQS_TOTAL_MAX_ATTEMPTS, "mode": "standard"})
# B3 Stage 0-B: the Travelpayouts token read (SSM) gets an explicit profile too; the
# subscriptions scan uses its own read profile (subscriptions_table below)
_SSM_CONFIG = sdkconfig.config("ssm_read")
_SUBSCRIPTIONS_CONFIG = sdkconfig.config("ddb_subscriptions_read")
_CONFIGS = {"dynamodb": _DDB_CONFIG, "sqs": _SQS_CONFIG, "ssm": _SSM_CONFIG}


def make_client(service):
    config_ = _CONFIGS.get(service)
    return boto3.client(service, config=config_) if config_ else boto3.client(service)


def handler(event, context):
    global _token
    settings = config.Settings.from_env()          # ConfigError before any AWS client
    config.require_delivery_scope(settings)        # B3 Stage 0-A: live partner_api only in the canary scope
    dry_run = settings.dry_run or event.get("dry_run") is True
    # B6-3D: DynamoDB (the rate-limit counter) only in live partner_api mode
    allowed = {"ssm"} if dry_run else {"ssm", "sqs"}
    if not dry_run and settings.affiliate_link_mode == "partner_api":
        allowed = allowed | {"dynamodb"}
    factory = effects.guarded_factory(make_client, allowed)
    if _token is None:
        _token = effects.get_token(settings.tp_param, factory)
    table = effects.ReadOnlyTable(boto3.resource("dynamodb", config=_SUBSCRIPTIONS_CONFIG).Table("subscriptions"))
    return runner.run_parser(event, settings=settings, catalog=config.load_catalog(), token=_token,
                             reader=effects.TableReader(table), now=datetime.now(timezone.utc),
                             client_factory=factory,
                             remaining_ms=getattr(context, "get_remaining_time_in_millis", None))
