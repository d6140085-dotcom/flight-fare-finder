"""Settings for the v2 notification Lambda (environment variables).

The M1 re-alert thresholds keep their M1 names and defaults, so the deployed values carry over.
"""
import os
from dataclasses import dataclass
from decimal import Decimal

from . import canary

FALSE_WORDS = {"0", "false", "no", "off"}
# AFFILIATE_LINK_MODE (B6-3A): how the labelled Aviasales affiliate link is produced.
#   disabled     no affiliate link: every reference-fare email is blocked (condition 3)
#   direct       marker appended to the Aviasales URL (TP_MARKER). Travelpayouts recommends the
#                Link Generator / Partner Links API instead and doesn't guarantee attribution for
#                these links (ticket #257588, 2026-11-27): not for production attribution.
#   partner_api  official partner link carried in the message (aviasales_partner_url), validated
#                by notify2.partnerlinks; never falls back to `direct`. Fails closed while no link
#                format is approved (partnerlinks.APPROVED_FORMATS is empty).
LINK_MODES = ("disabled", "direct", "partner_api")


class ConfigError(ValueError):
    """Unsafe or incomplete configuration; nothing is sent."""


def flag(env, name, default):
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() not in FALSE_WORDS


@dataclass(frozen=True)
class Settings:
    floor_hours: Decimal = Decimal("24")        # NOTIFY_FLOOR_HOURS (M1)
    realert_pct: Decimal = Decimal("20")        # REALERT_PCT (M1)
    realert_abs_twd: Decimal = Decimal("2000")  # REALERT_ABS_TWD (M1)
    claim_seconds: int = 120                    # CLAIM_SECONDS: Lambda timeout < claim < queue visibility
    legacy_read: bool = True                    # LEGACY_HISTORY_READ: honour M1 rows (pk "{email}#{route}")
    legacy_dual_write: bool = True              # LEGACY_DUAL_WRITE: also write the M1 row (rollback safety)
    recheck_subscription: bool = True           # RECHECK_SUBSCRIPTION: re-read the row before sending
    pepper_param: str = "/flight/dedup-pepper"  # DEDUP_PEPPER_PARAM: SSM SecureString for subscriber ids
    resend_param: str = "/flight/resend"        # RESEND_PARAM (M1)
    lambda_timeout_seconds: int = 30            # LAMBDA_TIMEOUT_SECONDS: for the claim sanity check
    queue_visibility_seconds: int = 180         # QUEUE_VISIBILITY_SECONDS: for the claim sanity check
    max_message_age_hours: Decimal = Decimal("20")  # MAX_MESSAGE_AGE_HOURS: never send for older fare events;
                                                    # must stay below Resend's 24 h idempotency window
    email_template: str = "reference"           # EMAIL_TEMPLATE: reference (Phase 2B-2) | m1 (legacy: every email blocked)
    affiliate_link_mode: str = "direct"         # AFFILIATE_LINK_MODE: see LINK_MODES. The default keeps offline
                                                # callers unchanged; the deployed handler defaults to `disabled`
    delivery_scope: object = canary.DISABLED_SCOPE  # DELIVERY_SCOPE + CANARY_* (B3 Stage 0-A; canary.py)

    def __post_init__(self):
        if not Decimal("0") < self.max_message_age_hours < Decimal("24"):
            raise ConfigError("MAX_MESSAGE_AGE_HOURS must be above 0 and below 24 (Resend keeps idempotency keys "
                              "for 24 hours; every retry must stay inside that window)")
        if self.email_template not in ("reference", "m1"):
            raise ConfigError("EMAIL_TEMPLATE must be `reference` or `m1`")
        if self.affiliate_link_mode not in LINK_MODES:
            raise ConfigError("AFFILIATE_LINK_MODE must be one of " + ", ".join(LINK_MODES))
        if not isinstance(self.delivery_scope, canary.Scope):
            raise ConfigError("delivery_scope must be a canary.Scope")
        if not self.lambda_timeout_seconds < self.claim_seconds < self.queue_visibility_seconds:
            raise ConfigError("CLAIM_SECONDS must be above the Lambda timeout and below the queue visibility "
                              "timeout, so a crashed claim expires before SQS redelivers the message")
        if not self.lambda_timeout_seconds + self.claim_seconds < self.queue_visibility_seconds:
            # a claim is exclusive until it expires (history.claim); it can be taken up to one
            # Lambda timeout after the message was received, so it must expire before the message
            # becomes visible again, or the redelivery of an interrupted attempt has to wait for
            # one more visibility timeout
            raise ConfigError("LAMBDA_TIMEOUT_SECONDS + CLAIM_SECONDS must stay below QUEUE_VISIBILITY_SECONDS")

    @classmethod
    def from_env(cls, env=None, *, link_mode_default="direct"):
        """`link_mode_default` applies when AFFILIATE_LINK_MODE is unset. The deployed handler
        passes "disabled", so a deployment that doesn't choose a mode sends no affiliate link
        (and so no reference-fare email); offline callers keep "direct"."""
        env = os.environ if env is None else env
        try:
            scope = canary.from_env(env)
        except canary.CanaryConfigError as e:
            raise ConfigError(str(e)) from None
        try:
            return cls(floor_hours=Decimal(env.get("NOTIFY_FLOOR_HOURS") or "24"),
                       realert_pct=Decimal(env.get("REALERT_PCT") or "20"),
                       realert_abs_twd=Decimal(env.get("REALERT_ABS_TWD") or "2000"),
                       claim_seconds=int(env.get("CLAIM_SECONDS") or 120),
                       legacy_read=flag(env, "LEGACY_HISTORY_READ", True),
                       legacy_dual_write=flag(env, "LEGACY_DUAL_WRITE", True),
                       recheck_subscription=flag(env, "RECHECK_SUBSCRIPTION", True),
                       pepper_param=env.get("DEDUP_PEPPER_PARAM") or "/flight/dedup-pepper",
                       resend_param=env.get("RESEND_PARAM") or "/flight/resend",
                       lambda_timeout_seconds=int(env.get("LAMBDA_TIMEOUT_SECONDS") or 30),
                       queue_visibility_seconds=int(env.get("QUEUE_VISIBILITY_SECONDS") or 180),
                       max_message_age_hours=Decimal(env.get("MAX_MESSAGE_AGE_HOURS") or "20"),
                       email_template=(env.get("EMAIL_TEMPLATE") or "reference").strip().lower(),
                       affiliate_link_mode=(env.get("AFFILIATE_LINK_MODE") or link_mode_default).strip().lower(),
                       delivery_scope=scope)
        except (ArithmeticError, ValueError) as e:
            if isinstance(e, ConfigError):
                raise
            raise ConfigError(f"invalid setting: {e}") from None


def require_delivery_scope(settings):
    """Deployed notification lock (B3 Stage 0-A): an affiliate mode other than `disabled` can
    deliver reference-fare emails, and is refused unless DELIVERY_SCOPE=canary."""
    try:
        canary.require_scope_for_delivery(settings.delivery_scope, settings.affiliate_link_mode != "disabled")
    except canary.CanaryConfigError as e:
        raise ConfigError(str(e)) from None
