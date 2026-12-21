"""Wrapper and parser logic with every dependency injected (handlers in ../wrapper.py and
../parser.py wire in boto3). Offline tests and the dry-run tool call these directly.

Dry run is an isolated, in-process path: the wrapper evaluates every selected work item itself
(Travelpayouts lookup + matching against rows read without email) and returns a report. It
never invokes the parser or any other Lambda, never creates an SQS client and never writes.
Live mode fans out to the parser, passing the resolved month and the scheduler's `as_of`.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import enqueue, fanout, linkcache, matching, months, partnerapi, ratelimit, status, workitems
from .config import ConfigError
from .effects import DryRunPublisher, DryRunViolation, SqsPublisher
from .travelpayouts import OK, Client

MAX_AS_OF_AGE = timedelta(hours=24)     # async retries happen within hours; older payloads are refused
MAX_AS_OF_SKEW = timedelta(minutes=10)  # clock skew allowance for an as_of slightly in the future


@dataclass
class Evaluation:
    item: workitems.WorkItem
    record: dict
    offer: object = None
    usd_offer: object = None
    matched: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)


def evaluate(item, *, client, rows, as_of, now, catalog, fetch_usd):
    """One work item: TWD lookup, fare-check record, and (if a fare exists) matching rows.
    `rows` is a zero-argument callable, so subscriptions are read only when there is a fare."""
    twd = client.fetch(item.origin, item.destination, item.month, "twd")
    ev = Evaluation(item, status.record(item, twd, now))
    if twd.kind != OK:
        return ev
    usd = client.fetch(item.origin, item.destination, item.month, "usd") if fetch_usd else None
    ev.offer, ev.usd_offer = twd.offer, (usd.offer if usd and usd.kind == OK else None)
    ev.matched, ev.skipped = matching.match(rows(), item, twd.offer, as_of, catalog)
    return ev


class DryRunEvaluator:
    """In-process evaluation for the wrapper's dry run. Holds no AWS client at all."""
    def __init__(self, *, settings, catalog, client, as_of, log=print):
        if not settings.dry_run:
            raise DryRunViolation("dry-run evaluator used in live mode")
        self.settings, self.catalog, self.client, self.as_of, self.log = settings, catalog, client, as_of, log

    def __call__(self, item, rows):
        ev = evaluate(item, client=self.client, rows=lambda: [r for r in rows if workitems.route_pair(r) == item.route],
                      as_of=self.as_of, now=self.client.now, catalog=self.catalog, fetch_usd=self.settings.fetch_usd)
        out = {"key": item.key, "fare_check": status.api_view(ev.record), "rejected": ev.record["rejected"],
               "would_alert": len(ev.matched), "would_alert_targets": sorted(int(matching.target_of(r)) for r in ev.matched),
               "skipped": ev.skipped}
        self.log(f"DRY_RUN {item.key}: {ev.record['kind']} {ev.record.get('price', '-')} TWD, "
                 f"would alert {len(ev.matched)} subscription(s)")
        return out


def run_wrapper(*, settings, catalog, reader, now, invoker=None, dry_evaluator=None, log=print, remaining_ms=None):
    """`now` is the scheduler's single as_of instant for this run. `remaining_ms`: the Lambda
    context's remaining-time callback (None offline). Live fan-out: one Invoke attempt per work
    item, classified (fanout.py); raises fanout.FanOutIncomplete after the loop if any item was
    not confirmed. Its message is the recovery record (work-item keys only, no personal data)."""
    if settings.dry_run:
        if dry_evaluator is None or invoker is not None:
            raise DryRunViolation("dry run requires the in-process evaluator and no invoker; refusing to run")
    elif invoker is None or dry_evaluator is not None:
        raise ConfigError("live mode requires the parser invoker and no dry-run evaluator")
    rows = list(reader.rows_without_email())
    plan = workitems.build(rows, now, catalog)
    items, window = workitems.select_window(plan.items, settings.item_cap, now, settings.schedule_minutes)
    if window["windows"] > 1:
        log(f"WARNING {window['total']} work items exceed the cap {settings.item_cap}: checking window "
            f"{window['window'] + 1}/{window['windows']} ({window['selected']} items); every item is "
            f"checked once per {window['windows']} scheduled runs")
    out = {"ok": True, "dry_run": settings.dry_run, "as_of": workitems.iso_utc(now), "counts": plan.counts,
           "window": window, "work_items": [i.key for i in items]}
    if settings.dry_run:
        out["dry_run_report"] = [dry_evaluator(item, rows) for item in items]
        log(f"DRY_RUN evaluated {len(items)} work item(s) in-process {plan.counts}; nothing was sent")
        return out
    keys = [item.key for item in items]
    # Run-start line: the full intended set, so even a wrapper that dies mid-loop (timeout, OOM)
    # leaves its intended set in the log (the destination record then has only Lambda's error).
    log(f"fan-out start as_of={out['as_of']} window={window['window'] + 1}/{window['windows']} "
        f"intended_count={len(keys)} intended_sha256={fanout.key_set_sha256(keys)} keys={','.join(keys)}")
    result = fanout.run([item.payload(now) for item in items], invoker.invoke, keys=keys,
                        remaining_ms=remaining_ms, log=log, reraise=(DryRunViolation,))
    out["fanout"] = result.counters()
    if not result.complete:
        # Summary LOG line (metric filter, people; key lists capped) vs the complete recovery
        # record raised as the error message (-> wrapper OnFailure destination, B3 Stage 0-C).
        log(f"fan-out incomplete: {result.summary()} as_of={out['as_of']} {result.item_summary()}")
        raise fanout.FanOutIncomplete(fanout.recovery_message(
            result.recovery_record(as_of=out["as_of"], window=window, intended=keys)))
    log(f"fanned out {len(items)} work item(s) {plan.counts}: {', '.join(out['work_items'])}")
    return out


def parse_event(event, catalog, now):
    """(WorkItem, as_of). M1 wrapper payloads have no `month`/`as_of`: next month at `now`."""
    o, d = event.get("origin"), event.get("destination")
    route = event.get("route") or f"{o}-{d}"
    if not isinstance(o, str) or not isinstance(d, str) or route != f"{o}-{d}" or not catalog.known_route(o, d):
        raise ValueError("unknown or inconsistent route")
    as_of = now
    if event.get("as_of") is not None:
        try:
            as_of = datetime.strptime(event["as_of"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            raise ValueError("invalid as_of") from None
        if not now - MAX_AS_OF_AGE <= as_of <= now + MAX_AS_OF_SKEW:
            raise ValueError("as_of outside the accepted window")
    month = event.get("month") or months.effective_month(None, as_of)
    if not months.valid_month(month):
        raise ValueError("invalid month")
    if months.is_expired(month, as_of):
        raise ValueError("month already expired at as_of")
    return workitems.WorkItem(o, d, month), as_of


def run_parser(event, *, settings, catalog, token, reader, now, transport=None, client_factory=None, log=print,
               partner=None, remaining_ms=None, enqueue_opts=None):
    """`partner`: test injection for the Partner Links API (dict of approved_partner_link keyword
    arguments, e.g. transport, auth_header, formats, sleep). `enqueue_opts`: test injection for
    enqueue.deliver (sleep, rand). Production passes neither.

    Raises enqueue.EnqueueIncomplete (data-free) after trying every recipient when any message
    was not confirmed by SQS, so Lambda's bounded async retry re-runs the work item (B6-3D)."""
    dry_run = settings.dry_run or event.get("dry_run") is True   # a payload can only turn it on
    try:
        item, as_of = parse_event(event, catalog, now)
    except ValueError as e:  # returned, not raised: an async retry can't fix a bad payload
        log(f"rejected parser event: {e}")
        return {"ok": False, "dry_run": dry_run, "error": str(e), "matched": 0}
    kw = {"transport": transport} if transport else {}
    client = Client(token, catalog, now, api=settings.fare_api, v3_limit=settings.v3_limit, log=log, **kw)
    ev = evaluate(item, client=client, rows=lambda: reader.rows_for_route(item.route), as_of=as_of, now=now,
                  catalog=catalog, fetch_usd=settings.fetch_usd)
    out = {"ok": True, "dry_run": dry_run, "route": item.route, "month": item.month,
           "as_of": workitems.iso_utc(as_of), "source": ev.record["source"], "matched": 0,
           "fare_check": status.api_view(ev.record), "rejected": ev.record["rejected"], "api_requests": client.requests}
    if ev.offer is None:
        log(f"{item.key}: no TWD fare ({ev.record['kind']}: {ev.record.get('reason')}; "
            f"seen {ev.record['offers_seen']}, rejected {ev.record['rejected']}), skipping")
        return out
    o = ev.offer
    log(f"{item.key}: {o.price} TWD ({o.airline}) {o.depart_date}..{o.return_date} "
        f"{o.origin_airport or '-'}->{o.destination_airport or '-'} via {ev.record['source']}"
        + (f", {ev.usd_offer.price} USD" if ev.usd_offer else ", no USD"))
    publisher = DryRunPublisher(log) if dry_run else SqsPublisher(settings.queue_url, client_factory, dry_run)
    v2_as_of = as_of if settings.message_version == 2 else None
    # One message per user and stream: overlapping rolling + fixed rows of one user that both
    # match produce one alert listing both subscriptions (R-MM-1 overlap policy).
    bodies = matching.messages(ev.matched, item, o, ev.usd_offer, v2_as_of)
    scope = settings.delivery_scope
    if scope.is_canary:
        # B3 Stage 0-A producer gate: only the approved route, month and recipient may be
        # enqueued, BEFORE any partner link, permit or cache access. Counts only in the log.
        kept = [b for b in bodies
                if b.get("route") == item.route and b.get("month") == item.month
                and scope.check(route=b.get("route"), month=b.get("month"), email=b.get("email")) is None]
        out["canary_rejected"] = len(bodies) - len(kept)
        if out["canary_rejected"]:
            log(f"{item.key}: canary gate rejected {out['canary_rejected']} of {len(bodies)} recipient(s)")
        bodies = kept
    if bodies and settings.affiliate_link_mode == "partner_api":
        # B6-3B: one partner link per fare offer, created after matching and BEFORE anything is
        # enqueued; every recipient gets the same link. Any failure enqueues nothing.
        if dry_run:
            log(f"{item.key}: DRY_RUN partner link not requested (the Partner Links API is never called in dry run)")
        else:
            try:
                opts = dict(partner or {})
                limiter = opts.pop("limiter", None) or partner_limiter(settings, client_factory)
                cache = opts.pop("cache", None) or partner_cache(settings, client_factory)
                link = partnerapi.approved_partner_link(
                    bodies[0], token=token, marker=settings.tp_marker, trs=settings.tp_trs,
                    sub_id=settings.partner_sub_id, limiter=limiter, cache=cache, remaining_ms=remaining_ms, **opts)
            except partnerapi.PartnerLinkUnavailable as e:
                log(f"{item.key}: partner link unavailable ({e.reason}); enqueued nothing for "
                    f"{len(bodies)} matched recipient(s); the next scheduled fare check retries")
                out.update({"cheapest_twd": o.price, "matched": 0, "skipped": ev.skipped,
                            "partner_link": e.reason, "not_enqueued": len(bodies)})
                return out
            bodies = [dict(b, aviasales_partner_url=link) for b in bodies]
    if dry_run:
        result = enqueue.record_dry_run(bodies, publisher)
    else:
        result = enqueue.deliver(bodies, publisher.send, remaining_ms=remaining_ms, log=log, label=f"{item.key}: ",
                                 reraise=(DryRunViolation,), **(enqueue_opts or {}))
    out.update({"cheapest_twd": o.price, "matched": len(bodies), "skipped": ev.skipped,
                "enqueue": result.counters()})
    if not result.complete:
        log(f"{item.key}: enqueue incomplete: {result.summary()}")
        raise enqueue.EnqueueIncomplete(f"{item.key}: enqueue incomplete: {result.summary()}")
    log(f"{item.key}: enqueued {len(bodies)}{' (DRY_RUN, nothing sent)' if dry_run else ''}, skipped {ev.skipped}"
        + ("" if dry_run else f" ({result.summary()})"))
    return out


def partner_limiter(settings, client_factory):
    """The global Partner Links API rate limiter (B6-3D), created only when a link is needed in
    partner_api mode: disabled/direct modes and dry run never touch DynamoDB. Any setup problem is
    rate_config_invalid (fail closed: no API call, nothing enqueued)."""
    try:
        client = client_factory("dynamodb")
    except Exception:                                   # noqa: BLE001 - e.g. a guarded factory refusing
        raise partnerapi.PartnerLinkUnavailable("rate_config_invalid") from None
    try:
        return ratelimit.RateLimiter(client, settings.partner_state_table, settings.tp_marker,
                                     settings.partner_rate_budget)
    except ratelimit.RateLimitDenied as e:
        raise partnerapi.PartnerLinkUnavailable(e.reason) from None


def partner_cache(settings, client_factory):
    """The persistent partner-link cache (B6-3D), same table and same partner_api-only rule as
    the limiter. Any setup problem is cache_config_invalid (fail closed)."""
    try:
        client = client_factory("dynamodb")
    except Exception:                                   # noqa: BLE001
        raise partnerapi.PartnerLinkUnavailable("cache_config_invalid") from None
    try:
        return linkcache.LinkCache(client, settings.partner_state_table)
    except linkcache.CacheError as e:
        raise partnerapi.PartnerLinkUnavailable(e.reason) from None
