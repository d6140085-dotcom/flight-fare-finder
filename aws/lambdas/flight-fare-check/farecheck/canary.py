"""B3 Stage 0-A canary safety gate (offline; nothing deployed).

Mirrored module: farecheck/canary.py and notify2/canary.py are byte-identical (a parity test
checks it). The fare check (producer) and the notification (consumer) each enforce the gate
independently with their own configuration; neither trusts the other or the message.

Delivery scopes (DELIVERY_SCOPE, an explicit setting; nothing is inferred from other variables):
  disabled  default (unset or empty). No canary restriction is applied, and the deployed
            handlers refuse every configuration that could deliver a reference-fare email
            (`require_scope_for_delivery`): the parser's AFFILIATE_LINK_MODE=partner_api and the
            notification's AFFILIATE_LINK_MODE direct/partner_api. So nothing can reach a real
            subscriber's inbox in this scope.
  canary    exactly one route, one departure month and one recipient may pass. Every other
            message is rejected before it is enqueued (producer) and again before Resend is
            called (consumer). Missing, malformed or inconsistent settings fail closed.
  general   future production delivery: NOT available in this release (ConfigError). Widening
            delivery needs a separately approved, reviewed change; nothing falls back to it.

Canary settings (only with DELIVERY_SCOPE=canary; a non-empty value in another scope is an
error). An empty or whitespace-only value counts as UNSET in every scope: with DELIVERY_SCOPE=canary
that means "missing" (ConfigError, fail closed); in the disabled scope it carries no information
and is accepted, so a deployment template may pass empty parameters. Route and month alone never
suffice: CANARY_RECIPIENT_SHA256 is always required in the canary scope.
  CANARY_ROUTE                 "AAA-BBB" (upper-case IATA codes, as in messages)
  CANARY_MONTH                 "YYYY-MM" (the departure month of the message stream)
  CANARY_RECIPIENT_SHA256      64 lower-case hex: recipient_digest(test address), computed
                               offline (aws/scripts/canary_recipient_digest.py). The address
                               itself is never configured, committed or logged.

Canary mode intentionally DROPS every other recipient's alert on the consumer side
(`rejected:canary_*`: no Resend call, no history record, removed from the queue, never retried)
and enqueues nothing for them on the producer side. It is a controlled test mode, not a general
production delivery mode.

Errors and reasons never contain the configured values or the recipient address.
"""
import hashlib
import hmac
import re
from dataclasses import dataclass, field

DISABLED, CANARY, GENERAL = "disabled", "canary", "general"
SCOPES = (DISABLED, CANARY)                     # GENERAL is recognised only to refuse it clearly
CANARY_VARS = ("CANARY_ROUTE", "CANARY_MONTH", "CANARY_RECIPIENT_SHA256")
ROUTE_RE = re.compile(r"^[A-Z]{3}-[A-Z]{3}$")
MONTH_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
DIGEST_PREFIX = "fff-canary-recipient-v1:"

REASONS = ("canary_route_mismatch", "canary_month_mismatch", "canary_recipient_mismatch",
           "canary_message_unsupported")


class CanaryConfigError(ValueError):
    """A data-free configuration error (the caller re-raises it as its ConfigError)."""


def normalise_address(address):
    return address.strip().lower()


def recipient_digest(address):
    """SHA-256 (hex) of the domain-separated, normalised address."""
    return hashlib.sha256((DIGEST_PREFIX + normalise_address(address)).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Scope:
    mode: str = DISABLED
    route: str = field(default=None, repr=False)
    month: str = field(default=None, repr=False)
    recipient_sha256: str = field(default=None, repr=False)

    def __post_init__(self):
        if self.mode == GENERAL:
            raise CanaryConfigError("DELIVERY_SCOPE=general is not available in this release; widening delivery "
                                    "needs a separately approved, reviewed change")
        if self.mode not in SCOPES:
            raise CanaryConfigError("DELIVERY_SCOPE must be `disabled` or `canary`")
        values = (self.route, self.month, self.recipient_sha256)
        if self.mode == DISABLED:
            if any(v is not None for v in values):
                raise CanaryConfigError("CANARY_* settings are only allowed with DELIVERY_SCOPE=canary")
            return
        if not isinstance(self.route, str) or not ROUTE_RE.match(self.route):
            raise CanaryConfigError("DELIVERY_SCOPE=canary requires a valid CANARY_ROUTE (AAA-BBB)")
        if not isinstance(self.month, str) or not MONTH_RE.match(self.month):
            raise CanaryConfigError("DELIVERY_SCOPE=canary requires a valid CANARY_MONTH (YYYY-MM)")
        if not isinstance(self.recipient_sha256, str) or not DIGEST_RE.match(self.recipient_sha256):
            raise CanaryConfigError("DELIVERY_SCOPE=canary requires a valid CANARY_RECIPIENT_SHA256 "
                                    "(64 lower-case hex characters)")

    @property
    def is_canary(self):
        return self.mode == CANARY

    def check(self, *, route, month, email):
        """None if the message may pass; otherwise a data-free reason. In the disabled scope
        nothing is restricted here (the deployed handlers refuse delivery-capable configurations
        instead, see require_scope_for_delivery)."""
        if not self.is_canary:
            return None
        if not isinstance(route, str) or not isinstance(month, str) or not isinstance(email, str) or not email.strip():
            return "canary_message_unsupported"
        if route != self.route:
            return "canary_route_mismatch"
        if month != self.month:
            return "canary_month_mismatch"
        if not hmac.compare_digest(recipient_digest(email), self.recipient_sha256):
            return "canary_recipient_mismatch"
        return None


DISABLED_SCOPE = Scope()


def from_env(env):
    """Parse DELIVERY_SCOPE and CANARY_* strictly. Unset/empty DELIVERY_SCOPE is `disabled`; an
    empty or whitespace-only CANARY_* value is unset (missing in the canary scope -> error)."""
    mode = (env.get("DELIVERY_SCOPE") or "").strip().lower() or DISABLED
    def opt(name):
        raw = env.get(name)
        return None if raw is None or not str(raw).strip() else str(raw).strip()
    return Scope(mode=mode, route=opt("CANARY_ROUTE"), month=opt("CANARY_MONTH"),
                 recipient_sha256=opt("CANARY_RECIPIENT_SHA256"))


def require_scope_for_delivery(scope, delivery_capable):
    """Deployed-handler lock: a configuration that could deliver a reference-fare email is
    refused unless the scope is canary (general delivery does not exist in this release)."""
    if delivery_capable and not scope.is_canary:
        raise CanaryConfigError("this configuration can deliver email, which requires DELIVERY_SCOPE=canary "
                                "in this release (general delivery is not available)")
