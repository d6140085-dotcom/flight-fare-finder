"""flight-fare-notification v2 (M1.4 Phase 2B-1): SQS -> month-aware dedup -> Resend.

Handler: handler.handler. Same trigger contract as M1 (batch, partial-batch failures).
NOT DEPLOYED: replacing the M1 Lambda needs a reviewed change set
(docs/m1.4-phase2b1-month-dedup.md, "Deployment").
"""
import json
import os
from datetime import datetime, timezone

import boto3

from notify2 import config, history, keys, partnerlinks, searchlinks, sdkconfig, service

# B3 Stage 0-B: explicit SDK retry/timeout profiles (notify2/sdkconfig.py). The history writes
# are retry-safe after a lost acknowledgement (conditional + idempotent re-read, or the
# transaction's ClientRequestToken), so one bounded SDK retry replaces legacy mode's 10.
_ssm = boto3.client("ssm", config=sdkconfig.config("ssm_read"))
_ddb = boto3.resource("dynamodb", config=sdkconfig.config("ddb_notification_history"))
_subs = boto3.resource("dynamodb", config=sdkconfig.config("ddb_subscriptions_read"))
_deps = None


def _param(name):
    return _ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"].strip()


def deps():
    global _deps
    if _deps is None:
        # B6-3A: a deployment must choose AFFILIATE_LINK_MODE; unset means `disabled` (no
        # reference-fare email at all), never an affiliate mode nobody approved
        settings = config.Settings.from_env(link_mode_default="disabled")
        config.require_delivery_scope(settings)     # B3 Stage 0-A: no delivery outside the canary scope
        if settings.email_template == "m1":
            print("template: ERROR EMAIL_TEMPLATE=m1 selects the legacy M1 email, which is disabled; "
                  "every email will be blocked (a previous Lambda version is not automatically compliant: "
                  "suspend delivery by disabling the SQS trigger unless a verified compliant version exists)")
        link_mode_notice(settings.affiliate_link_mode)
        cfg = {}

        def resend_cfg():
            if not cfg:
                raw = _param(settings.resend_param)
                v = json.loads(raw) if raw.startswith("{") else {"api_key": raw}
                cfg.update(key=v["api_key"], **{"from": v.get("from") or "onboarding@resend.dev"})
            return cfg
        _deps = service.Deps(
            settings=settings,
            history=history.History(_ddb.Table(history.TABLE),
                                    boto3.client("dynamodb", config=sdkconfig.config("ddb_notification_history"))),
            pepper=_param(settings.pepper_param),          # fail closed: no pepper -> exception -> retry
            resend_cfg=resend_cfg,
            subscriptions=_subs.Table("subscriptions") if settings.recheck_subscription else None,
            cities=json.loads(os.environ.get("CITIES") or "{}"), airlines=json.loads(os.environ.get("AIRLINES") or "{}"),
            **link_deps(os.environ))
    return _deps


def link_mode_notice(mode, formats=None, log=print):
    """Cold-start log of the affiliate-link mode. Never logs a marker, project id or link."""
    formats = partnerlinks.APPROVED_FORMATS if formats is None else formats
    if mode == "disabled":
        log("links: ERROR AFFILIATE_LINK_MODE=disabled (or unset); every reference-fare email will be blocked")
    elif mode == "direct":
        log("links: WARNING AFFILIATE_LINK_MODE=direct appends the marker to Aviasales URLs; Travelpayouts "
            "recommends partner links and doesn't guarantee attribution for these (ticket #257588)")
    elif not formats:
        log("links: ERROR AFFILIATE_LINK_MODE=partner_api but no partner-link format is approved; "
            "every reference-fare email will be blocked")


def link_deps(env, log=print):
    """Search-link inputs (spec docs/m1.4-multi-platform-search-links.md). A bad bundled config or
    a missing/invalid TP_MARKER blocks reference-fare emails (service.render); the M1 template is
    unaffected. TP_MARKER is the public Travelpayouts partner ID, not the API token, and is never
    logged."""
    try:
        out = {"links_config": searchlinks.load_config(), "catalog": searchlinks.load_catalog()}
    except (OSError, ValueError, KeyError, TypeError) as e:
        log(f"links: ERROR config unavailable ({type(e).__name__}); reference-fare emails will be blocked")
        out = {"links_config": None, "catalog": None}
    marker = (env.get("TP_MARKER") or "").strip() or None
    if not searchlinks.valid_marker(marker):
        # The value is never logged: only whether it was set.
        log("links: ERROR TP_MARKER " + ("has an unexpected format" if marker else "is not set")
            + "; reference-fare emails will be blocked (EMAIL_TEMPLATE=reference)")
        marker = None
    out["marker"] = marker
    # TP_TRS: Travelpayouts project id, only for partner-link formats with a `trs` rule. Not a
    # secret, but an account identifier: never logged; a malformed value is dropped (fail closed).
    trs = (env.get("TP_TRS") or "").strip() or None
    if trs is not None and not partnerlinks.TRS_RE.match(trs):
        log("links: ERROR TP_TRS has an unexpected format; partner links requiring it will be rejected")
        trs = None
    out["partner_trs"] = trs
    # PARTNER_SUB_ID (B6-3C): the Sub ID this Lambda expects in partner links. Its own trusted
    # configuration, never taken from the message; must equal the fare check's PARTNER_SUB_ID.
    # A malformed value is dropped, so partner links fail closed.
    sub_id = (env.get("PARTNER_SUB_ID") or DEFAULT_SUB_ID).strip()
    if not partnerlinks.SUB_ID_RE.match(sub_id):
        log("links: ERROR PARTNER_SUB_ID has an unexpected format; partner links will be rejected")
        sub_id = None
    out["partner_sub_id"] = sub_id
    return out


DEFAULT_SUB_ID = "fff-alert-v1"     # = the fare check's PARTNER_SUB_ID default


RESERVE_MS = 15_000   # stop starting new messages when less than this is left (Resend timeout 10 s + DB)


def sent_timestamp(rec):
    raw = (rec.get("attributes") or {}).get("SentTimestamp")
    try:
        return datetime.fromtimestamp(int(raw) / 1000, timezone.utc)
    except (TypeError, ValueError):
        return None


def handle(event, d, now_fn=lambda: datetime.now(timezone.utc), remaining_ms=None):
    """Partial-batch semantics as M1. Messages not started because the invocation is about to
    time out are reported as failures, so SQS redelivers them instead of the whole batch."""
    failures = []
    for rec in event.get("Records", []):
        if remaining_ms is not None and remaining_ms() < RESERVE_MS:
            d.log(f"retry {rec.get('messageId')}: not started, invocation time almost used")
            failures.append({"itemIdentifier": rec["messageId"]})
            continue
        try:
            m = json.loads(rec["body"])
            service.process(m, rec.get("messageId"), now_fn(), d, enqueued_at=sent_timestamp(rec))
        except keys.InvalidMessage as e:
            d.log(f"dropped {rec.get('messageId')}: invalid message ({e})")   # never retried forever
        except Exception as e:
            d.log(f"retry {rec.get('messageId')}: {type(e).__name__}: {e}")
            failures.append({"itemIdentifier": rec["messageId"]})
    return {"batchItemFailures": failures}


def handler(event, context):
    try:
        d = deps()
    except Exception as e:  # configuration or pepper problem: fail closed, retry the whole batch
        print(f"retry batch: setup failed: {type(e).__name__}")
        return {"batchItemFailures": [{"itemIdentifier": r["messageId"]} for r in event.get("Records", [])]}
    remaining = getattr(context, "get_remaining_time_in_millis", None)
    return handle(event, d, remaining_ms=remaining)
