"""B6-3D: global Partner Links API rate limiter (offline).

Contract: docs/m1.4-b6-3d-safety-contract.md section 6. Every test is offline: an in-memory
atomic fake of DynamoDB's conditional UpdateItem (with a lock), DynamoDB Local via moto for the
real expression semantics, fake wall/monotonic clocks and fake HTTP transports. No sleeps are
used to establish correctness. All values are synthetic (marker 100001, trs 200002).

The rolling-window tests record ACTUAL HTTP request start times (from the transport) and simulated
arrival times; they check the conditional bound (<= 90 arrivals in any 60 s) under the contract's
assumptions (skew <= 10 s, permit-to-request <= 2 s, arrival <= 5 s after start), and show that
the bound does NOT hold when the skew assumption is broken.

Run: python3 -m unittest aws/tests/test_m14_partner_ratelimit.py
(The file name sorts after test_m14_notify_dedup.py for the boto3-stub reason given in
test_m14_notify_month_guard.py.)
"""
import importlib
import json
import random
import sys
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
sys.path.insert(0, str(HERE))
sqs_fake = importlib.import_module(f"{__package__}.sqs_fake" if __package__ else "sqs_fake")
prod = importlib.import_module(f"{__package__}.test_m14_partner_producer" if __package__ else "test_m14_partner_producer")
dedup = prod.dedup
ddb_local = dedup.ddb_local
from farecheck import config, effects, linkcache, partnerapi, ratelimit, runner  # noqa: E402

MARKER, TRS, TOKEN = prod.MARKER, prod.TRS, prod.TOKEN
DEST = "https://www.aviasales.com/search/TPE1112TYO18121"
T0 = 1_796_000_000.0            # an arbitrary epoch second (synthetic), not aligned to a window


class FakeClientError(Exception):
    def __init__(self, code, item=None, message=None):
        super().__init__(code)
        self.response = {"Error": {"Code": code, **({"Message": message} if message else {})}}
        if item is not None:
            self.response["Item"] = item


class ReadTimeoutError(Exception):            # same class name botocore uses
    pass


class EndpointConnectionError(Exception):
    pass


class FakeDdb:
    """Atomic in-memory UpdateItem with the limiter's exact expression (checked), including the
    counter type/sign checks and ALL_OLD on a failed condition. Items: {"n": (type, value)}."""
    def __init__(self):
        self.items, self.lock, self.calls, self.fail = {}, threading.Lock(), 0, None

    def update_item(self, **kw):
        assert kw["UpdateExpression"] == "ADD n :one SET expires_at = if_not_exists(expires_at, :expiry)"
        vals = kw["ExpressionAttributeValues"]
        counts = sorted((k for k in vals if k.startswith(":c")), key=lambda k: int(k[2:]))
        assert kw["ConditionExpression"] == "attribute_not_exists(pk) OR n IN (" + ", ".join(counts) + ")"
        assert [vals[k] for k in counts] == [{"N": str(i)} for i in range(len(counts))]
        assert kw["ReturnValuesOnConditionCheckFailure"] == "ALL_OLD"
        with self.lock:
            self.calls += 1
            if self.fail is not None:
                raise self.fail() if callable(self.fail) else self.fail
            pk = kw["Key"]["pk"]["S"]
            budget, expiry = len(counts), int(vals[":expiry"]["N"])
            item = self.items.get(pk)
            n = item.get("n") if item else None
            if item is not None:                       # only a missing RECORD initialises
                if isinstance(n, bool):                # like DynamoDB: ADD can't add to a boolean
                    raise FakeClientError("ValidationException", message="An operand in the update expression "
                                                                         "has an incorrect data type")
                # n IN (0..budget-1): integer-valued numbers only (12.0 == 12; 12.5 is not listed)
                valid = isinstance(n, (int, float)) and float(n).is_integer() and 0 <= n < budget
                if not valid:
                    old = {"pk": {"S": pk}}
                    if n is not None:
                        old["n"] = ({"N": repr(n) if isinstance(n, float) else str(n)}
                                    if isinstance(n, (int, float)) and not isinstance(n, bool) else {"S": str(n)})
                    raise FakeClientError("ConditionalCheckFailedException", old)
            self.items[pk] = {"n": (n or 0) + 1, "expires_at": item.get("expires_at", expiry) if item else expiry}
            return {}

    # minimal link-cache surface so the production path (real limiter + real cache) can run:
    # an empty cache that accepts writes (the cache itself is tested in test_m14_partner_cache.py)
    def get_item(self, **kw):
        return {}

    def put_item(self, **kw):
        return {}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def limiter(store, wall=None, mono=None, budget=30, marker=MARKER):
    return ratelimit.RateLimiter(store, "partner_link_state", marker, budget,
                                 wall=wall or Clock(T0), mono=mono or Clock(0.0))


def ok_response(destination):
    return {"code": "success", "status": 200,
            "result": {"trs": int(TRS), "marker": int(MARKER), "shorten": False,
                       "links": [{"url": destination, "code": "success", "partner_url": "https://p.example.test/x"}]}}


class Transport:
    """Records every real HTTP attempt; answers from a list."""
    def __init__(self, *answers, on_call=None):
        self.answers, self.calls, self.on_call = list(answers), 0, on_call

    def __call__(self, url, headers, body, timeout):
        self.calls += 1
        if self.on_call:
            self.on_call()
        a = self.answers.pop(0) if self.answers else ok_response(body["links"][0]["url"])
        if isinstance(a, BaseException):
            raise a
        return a


def create(lim, transport, **kw):
    return partnerapi.create_link(DEST, token=TOKEN, marker=MARKER, trs=TRS, sub_id="fff-alert-v1", limiter=lim,
                                  transport=transport, auth_header="X-Access-Token", sleep=lambda s: None, **kw)


class AcquisitionTests(unittest.TestCase):
    def test_A_B_exactly_30_per_window_then_denied_and_next_window_fresh(self):
        store, wall = FakeDdb(), Clock(T0)
        lim = limiter(store, wall)
        for _ in range(30):
            lim.acquire()
        with self.assertRaises(ratelimit.RateLimitDenied) as e:
            lim.acquire()
        self.assertEqual(e.exception.reason, "rate_budget_exhausted")
        wall.t = (int(T0 // 60) + 1) * 60                      # next window
        for _ in range(30):
            lim.acquire()
        self.assertEqual(sorted(i["n"] for i in store.items.values()), [30, 30])

    def test_C_100_concurrent_attempts_with_a_barrier(self):
        store = FakeDdb()
        granted, denied, barrier, lock = [], [], threading.Barrier(100), threading.Lock()

        def go():
            lim = limiter(store)
            barrier.wait()
            try:
                lim.acquire()
                with lock:
                    granted.append(1)
            except ratelimit.RateLimitDenied as e:
                with lock:
                    denied.append(e.reason)
        threads = [threading.Thread(target=go) for _ in range(100)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((len(granted), len(denied), set(denied)), (30, 70, {"rate_budget_exhausted"}))

    def test_D_500_parser_invocations_across_two_windows(self):
        store = FakeDdb()
        base = (int(T0 // 60) + 1) * 60
        results, lock = [], threading.Lock()
        barrier = threading.Barrier(500)

        def go(i):
            lim = limiter(store, wall=Clock(base - 0.5 + (i % 2)))          # half just before, half after
            barrier.wait()
            try:
                p = lim.acquire()
                with lock:
                    results.append(p.window)
            except ratelimit.RateLimitDenied:
                pass
        threads = [threading.Thread(target=go, args=(i,)) for i in range(500)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted({w: results.count(w) for w in set(results)}.values()), [30, 30])

    def test_keys_isolated_by_marker_and_window_without_the_raw_marker(self):
        k1, k2, k3 = ratelimit.counter_key(MARKER, 10), ratelimit.counter_key(MARKER, 11), ratelimit.counter_key("100002", 10)
        self.assertEqual(len({k1, k2, k3}), 3)
        for k in (k1, k2, k3):
            self.assertTrue(k.startswith("rate#"))
            self.assertNotIn(MARKER, k)
            self.assertNotIn("100002", k)
        self.assertTrue(k1.endswith("#10"))

    def test_expiry_is_window_end_plus_one_hour_and_never_moves(self):
        store, wall = FakeDdb(), Clock(T0)
        lim = limiter(store, wall)
        lim.acquire()
        wall.t = T0 + 30 if (T0 + 30) // 60 == T0 // 60 else T0
        lim.acquire()
        (item,) = store.items.values()
        self.assertEqual(item["expires_at"], (int(T0 // 60) + 1) * 60 + 3600)

    def test_ttl_deletion_of_old_windows_never_adds_capacity(self):
        store, wall = FakeDdb(), Clock(T0)
        lim = limiter(store, wall)
        for _ in range(30):
            lim.acquire()
        old = [k for k in store.items]
        wall.t = T0 + 120
        for _ in range(30):
            lim.acquire()
        for k in old:                                      # TTL cleanup of the past window
            del store.items[k]
        with self.assertRaises(ratelimit.RateLimitDenied):
            lim.acquire()                                  # current window still full

    def test_M_store_failures_fail_closed_with_distinct_reasons(self):
        cases = {
            "rate_store_unavailable": [FakeClientError(c) for c in (
                "ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded",
                "ServiceUnavailable", "ResourceNotFoundException", "AccessDeniedException")] + [EndpointConnectionError()],
            "rate_acquire_unknown": [ReadTimeoutError(), TimeoutError(), FakeClientError("InternalServerError"),
                                     RuntimeError("x"), FakeClientError("SomethingNew")],
            "rate_budget_exhausted": [FakeClientError("ConditionalCheckFailedException", {"n": {"N": "30"}})],
            "rate_counter_invalid": [FakeClientError("ConditionalCheckFailedException")],
        }
        for reason, errors in cases.items():
            for err in errors:
                with self.subTest(reason, err=type(err).__name__):
                    store = FakeDdb()
                    store.fail = err
                    with self.assertRaises(ratelimit.RateLimitDenied) as e:
                        limiter(store).acquire()
                    self.assertEqual(e.exception.reason, reason)
                    self.assertNotIn(MARKER, str(e.exception))

    def test_missing_record_initialises_safely(self):
        store, wall = FakeDdb(), Clock(T0)
        limiter(store, wall).acquire()
        self.assertEqual(store.items[ratelimit.counter_key(MARKER, int(T0 // 60))]["n"], 1)

    def test_invalid_counters_never_grant_and_are_not_called_exhaustion(self):
        missing = object()
        for bad in (missing, -5, -1, "x", True, 12.5, 29.5, -0.5, 30.5, 31.25):
            with self.subTest(bad=bad):
                store, wall = FakeDdb(), Clock(T0)
                lim = limiter(store, wall)
                record = {"expires_at": 0}
                if bad is not missing:
                    record["n"] = bad                  # missing `n` on an existing record must not reset
                store.items[ratelimit.counter_key(MARKER, int(T0 // 60))] = record
                with self.assertRaises(ratelimit.RateLimitDenied) as e:
                    lim.acquire()
                self.assertEqual(e.exception.reason, "rate_counter_invalid")
                self.assertEqual(store.items[ratelimit.counter_key(MARKER, int(T0 // 60))].get("n", missing),
                                 bad)                  # untouched: no grant, no reset
        store = FakeDdb()                                  # a failed condition with no item returned
        store.fail = FakeClientError("ConditionalCheckFailedException")
        with self.assertRaises(ratelimit.RateLimitDenied) as e:
            limiter(store).acquire()
        self.assertEqual(e.exception.reason, "rate_counter_invalid")
        store = FakeDdb()                                  # a valid full counter is ordinary exhaustion
        store.fail = FakeClientError("ConditionalCheckFailedException", {"n": {"N": "30"}})
        with self.assertRaises(ratelimit.RateLimitDenied) as e:
            limiter(store).acquire()
        self.assertEqual(e.exception.reason, "rate_budget_exhausted")

    def test_config_invalid(self):
        for kw in (dict(table=None), dict(table=""), dict(table="a b"), dict(budget=0), dict(budget=31),
                   dict(budget=True), dict(budget="30"), dict(marker=None), dict(marker="000123"), dict(marker="abc"),
                   dict(client=None)):
            args = dict(client=FakeDdb(), table="partner_link_state", marker=MARKER, budget=30)
            args.update(kw)
            with self.subTest(kw), self.assertRaises(ratelimit.RateLimitDenied) as e:
                ratelimit.RateLimiter(args["client"], args["table"], args["marker"], args["budget"])
            self.assertEqual(e.exception.reason, "rate_config_invalid")


class PermitTimingTests(unittest.TestCase):
    def test_J_permit_older_than_2s_is_never_used_and_never_reacquired(self):
        store, mono = FakeDdb(), Clock(100.0)
        lim = limiter(store, mono=mono)
        p = lim.acquire()
        mono.t = 102.0
        self.assertTrue(lim.use(p))                       # exactly 2 s: allowed
        p2 = lim.acquire()
        mono.t = 104.001
        with self.assertRaises(ratelimit.RateLimitDenied) as e:
            lim.use(p2)
        self.assertEqual(e.exception.reason, "rate_permit_expired")
        with self.assertRaises(ratelimit.RateLimitDenied):
            lim.use(p2)                                   # never usable again
        with self.assertRaises(ratelimit.RateLimitDenied):
            lim.use(p)                                    # single use

    def test_J_expired_permit_blocks_the_http_request(self):
        store, mono = FakeDdb(), Clock(0.0)
        lim = limiter(store, mono=mono)
        real_acquire = lim.acquire

        def slow_acquire():
            p = real_acquire()
            mono.t += 2.5                                 # 2.5 s between permit and request
            return p
        lim.acquire = slow_acquire
        tr = Transport()
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            create(lim, tr)
        self.assertEqual((e.exception.reason, tr.calls, store.calls), ("rate_permit_expired", 0, 1))

    def test_three_times_are_distinct(self):
        """Acquisition (wall+mono at the update), request start (transport call) and simulated
        arrival are recorded separately; the request starts after the permit is checked."""
        store, mono, events = FakeDdb(), Clock(0.0), []
        lim = limiter(store, mono=mono)
        real_acquire, real_use = lim.acquire, lim.use
        lim.acquire = lambda: (events.append("acquired"), real_acquire())[1]
        lim.use = lambda p: (events.append("permit_checked"), real_use(p))[1]
        create(lim, Transport(on_call=lambda: events.append("request_started")))
        self.assertEqual(events, ["acquired", "permit_checked", "request_started"])


class RetryIntegrationTests(unittest.TestCase):
    def test_K_every_attempt_takes_a_new_permit(self):
        for first in (partnerapi.HttpError(429), partnerapi.HttpError(500), partnerapi.HttpError(503), TimeoutError(),
                      OSError("reset")):
            with self.subTest(type(first).__name__):
                store = FakeDdb()
                tr = Transport(first)
                self.assertEqual(create(limiter(store), tr), "https://p.example.test/x")
                self.assertEqual((tr.calls, store.calls, list(store.items.values())[0]["n"]), (2, 2, 2))

    def test_K_retry_without_a_permit_sends_nothing(self):
        store = FakeDdb()
        lim = limiter(store, budget=1)
        tr = Transport(partnerapi.HttpError(429))
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            create(lim, tr)
        self.assertEqual((e.exception.reason, tr.calls), ("rate_budget_exhausted", 1))

    def test_timeout_never_refunds(self):
        store = FakeDdb()
        tr = Transport(TimeoutError(), TimeoutError())
        with self.assertRaises(partnerapi.PartnerLinkUnavailable):
            create(limiter(store), tr)
        self.assertEqual(list(store.items.values())[0]["n"], 2)

    def test_no_limiter_no_request(self):
        tr = Transport()
        with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
            partnerapi.create_link(DEST, token=TOKEN, marker=MARKER, trs=TRS, sub_id="fff-alert-v1", transport=tr,
                                   auth_header="X-Access-Token")
        self.assertEqual((e.exception.reason, tr.calls), ("rate_config_invalid", 0))

    def test_permit_comes_before_any_request_for_every_failure_mode(self):
        for err, reason in ((FakeClientError("ThrottlingException"), "rate_store_unavailable"),
                            (ReadTimeoutError(), "rate_acquire_unknown"),
                            (FakeClientError("ConditionalCheckFailedException", {"n": {"N": "30"}}),
                             "rate_budget_exhausted")):
            store = FakeDdb()
            store.fail = err
            tr = Transport()
            with self.assertRaises(partnerapi.PartnerLinkUnavailable) as e:
                create(limiter(store), tr)
            self.assertEqual((e.exception.reason, tr.calls), (reason, 0))

    def test_O_concurrent_failures_never_produce_unpermitted_requests(self):
        rnd = random.Random(7)
        store, lock = FakeDdb(), threading.Lock()
        real = store.update_item
        sent, permits, barrier = [], [], threading.Barrier(120)

        def flaky(**kw):
            with lock:
                bad = rnd.random() < 0.3
            if bad:
                raise rnd.choice([FakeClientError("ThrottlingException"), ReadTimeoutError(), RuntimeError()])
            r = real(**kw)
            with lock:
                permits.append(1)
            return r
        store.update_item = flaky

        def go():
            tr = Transport(partnerapi.HttpError(503), on_call=lambda: sent.append(1))
            barrier.wait()
            try:
                create(limiter(store), tr)
            except partnerapi.PartnerLinkUnavailable:
                pass
        threads = [threading.Thread(target=go) for _ in range(120)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(sent), len(permits))                     # one request per granted permit
        self.assertLessEqual(len(permits), 30)

    def test_N_no_permit_without_an_http_attempt(self):
        """Interface for the future cache (#39): only create_link attempts acquire. A step that
        needs no HTTP request (here: a fare outside its month gets no link at all) acquires
        nothing; a cache hit will follow the same rule."""
        store = FakeDdb()
        body = {"email": "a@example.com", "route": "TPE-TYO", "target_price": 9000, "month": "2027-01",
                "as_of": prod.AS_OF, "cheapest": {"price": 8000, "currency": "TWD", "airline": "BR",
                                                  "depart_date": "2026-12-11", "return_date": "2026-12-18"}}
        with self.assertRaises(partnerapi.PartnerLinkUnavailable):
            partnerapi.approved_partner_link(body, token=TOKEN, marker=MARKER, trs=TRS, sub_id="fff-alert-v1",
                                             limiter=limiter(store), cache=prod.NullCache(), transport=Transport(),
                                             auth_header="X-Access-Token")
        self.assertEqual(store.calls, 0)
        self.assertIn("cache hit returns a link without any HTTP request", ratelimit.__doc__)


class RunnerIntegrationTests(prod.Offline):
    ROWS = [prod.row("a@example.com"), prod.row("b@example.com")]

    def run_with(self, lim, factory=None, s=None):
        return runner.run_parser(dict(prod.EVENT), settings=s or prod.settings(), catalog=prod.CATALOG, token=TOKEN,
                                 reader=effects.ListReader(self.ROWS), now=prod.NOW,
                                 transport=lambda u, h, t: prod.fare(), client_factory=factory or (lambda n: self.sqs),
                                 log=self.logs.append,
                                 partner={"transport": prod.FakeApi(), "auth_header": prod.HEADER, "sleep": lambda s: None,
                                          "formats": (prod.link_format(prod.fpl),), **({"limiter": lim} if lim else {}),
                                          **({"cache": prod.NullCache()} if lim else {})})

    def test_L_lambda_async_retry_acquires_again(self):
        store = FakeDdb()
        self.run_with(limiter(store))
        self.sqs = sqs_fake.client()
        self.run_with(limiter(store))                                 # the re-run of the same payload
        self.assertEqual(list(store.items.values())[0]["n"], 2)

    def test_denied_permit_enqueues_nothing(self):
        for reason, err in (("rate_budget_exhausted", FakeClientError("ConditionalCheckFailedException",
                                                                       {"n": {"N": "30"}})),
                            ("rate_store_unavailable", FakeClientError("ThrottlingException")),
                            ("rate_acquire_unknown", ReadTimeoutError())):
            with self.subTest(reason):
                self.sqs, store = sqs_fake.client(), FakeDdb()
                store.fail = err
                out = self.run_with(limiter(store))
                self.assert_nothing_enqueued(out, reason)
                self.assert_no_secrets_logged()

    def test_production_path_builds_the_real_limiter_and_fails_closed_without_dynamodb(self):
        refused = effects.guarded_factory(lambda n: self.sqs, {"sqs"})     # dynamodb not allowed
        out = self.run_with(None, factory=refused)
        self.assert_nothing_enqueued(out, "rate_config_invalid")
        store = FakeDdb()
        # The real cache judges expiry by its wall clock; pin it to the fixture's NOW, or the fixed
        # fare (departing 2026-12-11) is already expired on any later test date.
        real_cache = linkcache.LinkCache
        pinned = lambda client, table, **kw: real_cache(client, table, wall=lambda: prod.NOW.timestamp(), **kw)  # noqa: E731
        with mock.patch.object(linkcache, "LinkCache", pinned):
            out = self.run_with(None, factory=lambda n: store if n == "dynamodb" else self.sqs)
        self.assertEqual(out["matched"], 2)
        self.assertEqual(store.calls, 1)

    def test_disabled_and_direct_modes_never_touch_dynamodb(self):
        def factory(name):
            if name == "dynamodb":
                raise AssertionError("DynamoDB must not be used outside partner_api")
            return self.sqs
        for mode in ("disabled", "direct"):
            with self.subTest(mode):
                self.sqs = sqs_fake.client()
                out = self.run_with(None, factory=factory, s=prod.settings(mode=mode))
                self.assertEqual(out["matched"], 2)


class ConfigTests(unittest.TestCase):
    ENV = {"FARECHECK_MODE": "live", "NOTIFY_MESSAGE_VERSION": "2", "AFFILIATE_LINK_MODE": "partner_api",
           "TP_MARKER": MARKER, "TP_TRS": TRS, "PARTNER_STATE_TABLE": "partner_link_state"}

    def test_partner_api_requires_a_valid_table_and_budget(self):
        s = config.Settings.from_env(self.ENV)
        self.assertEqual((s.partner_state_table, s.partner_rate_budget), ("partner_link_state", 30))
        self.assertEqual(config.Settings.from_env(dict(self.ENV, PARTNER_RATE_BUDGET="12")).partner_rate_budget, 12)
        for bad in (dict(PARTNER_STATE_TABLE=""), dict(PARTNER_STATE_TABLE="x y"), dict(PARTNER_RATE_BUDGET="0"),
                    dict(PARTNER_RATE_BUDGET="31"), dict(PARTNER_RATE_BUDGET="abc"), dict(PARTNER_RATE_BUDGET="-5"),
                    dict(PARTNER_RATE_BUDGET="30.5")):
            with self.subTest(bad), self.assertRaises(config.ConfigError) as e:
                config.Settings.from_env(dict(self.ENV, **bad))
            self.assertNotIn(MARKER, str(e.exception))

    def test_disabled_needs_no_table(self):
        s = config.Settings.from_env({"FARECHECK_MODE": "live"})
        self.assertEqual((s.affiliate_link_mode, s.partner_state_table), ("disabled", None))
        config.Settings.from_env({"FARECHECK_MODE": "live", "PARTNER_RATE_BUDGET": "abc"})   # ignored when disabled

    def test_parser_allows_dynamodb_only_in_live_partner_api_with_short_timeouts(self):
        src = (AWS / "lambdas" / "flight-fare-check" / "parser.py").read_text(encoding="utf-8")
        self.assertIn('allowed = {"ssm"} if dry_run else {"ssm", "sqs"}', src)
        self.assertIn('if not dry_run and settings.affiliate_link_mode == "partner_api":', src)
        self.assertIn('Config(connect_timeout=2, read_timeout=2, retries={"total_max_attempts": 1, "mode": "standard"})', src)
        self.assertNotIn('retries={"max_attempts"', src)        # client-config max_attempts counts retries


class InfrastructureTests(unittest.TestCase):
    def load(self):
        spec = importlib.util.spec_from_file_location("b63d_stack", AWS / "stacks" / "build_b6_partner_link_state.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_table_template(self):
        t = self.load().template()
        (res,) = t["Resources"].values()
        p = res["Properties"]
        self.assertEqual(res["Type"], "AWS::DynamoDB::Table")
        self.assertEqual(p["TableName"], "partner_link_state")
        self.assertEqual(p["KeySchema"], [{"AttributeName": "pk", "KeyType": "HASH"}])
        self.assertEqual(p["AttributeDefinitions"], [{"AttributeName": "pk", "AttributeType": "S"}])
        self.assertEqual(p["BillingMode"], "PAY_PER_REQUEST")
        self.assertEqual(p["TimeToLiveSpecification"], {"AttributeName": "expires_at", "Enabled": True})
        self.assertNotIn("SSESpecification", p)                       # default encryption
        self.assertNotIn("notification_history", json.dumps(t))

    def test_parser_statement_is_minimal(self):
        mod = self.load()
        rate, cache = mod.parser_statements("123456789012")             # synthetic account id
        self.assertEqual((cache["Action"], cache["Condition"]),
                         (["dynamodb:GetItem", "dynamodb:PutItem"],
                          {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["link#*"]},
                           "Null": {"dynamodb:LeadingKeys": "false"}}))     # Stage 4Q-4C
        self.assertEqual(cache["Resource"], rate["Resource"])
        st = mod.parser_statement("123456789012")
        self.assertEqual(st, rate)
        self.assertEqual(st["Action"], ["dynamodb:UpdateItem"])
        self.assertEqual(st["Resource"], "arn:aws:dynamodb:ap-southeast-2:123456789012:table/partner_link_state")
        self.assertEqual(st["Condition"], {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["rate#*"]},
                                           "Null": {"dynamodb:LeadingKeys": "false"}})   # Stage 4Q-4C
        for bad in ("", "12345", "abc", None):
            with self.assertRaises(ValueError):
                mod.parser_statement(bad)


def simulate(seed, *, skew, permit_delay, arrival_delay, n=4000, span_windows=12, adversarial=False, budget=30):
    """Drive the REAL limiter (shared atomic store) with many callers in true-time order. Each
    attempt: true acquisition time a; the caller's wall clock = a + offset (|offset| <= skew)
    picks the window; the monotonic clock advances by the permit-to-request delay before `use`;
    the HTTP request starts at a + delay (recorded by the transport); arrival = start + network
    delay. Returns the arrival times of requests actually sent."""
    rnd = random.Random(seed)
    base = (int(T0 // 60) + 1) * 60
    attempts = []
    for _ in range(n):
        if adversarial:
            # bursts straddling window boundaries, with clocks at the extremes
            b = base + 60 * rnd.randrange(span_windows)
            a = b + rnd.uniform(-skew - 1, skew + 1)
            off = rnd.choice([-skew, skew])
            d = rnd.choice([0.0, permit_delay])
            net = rnd.choice([0.0, arrival_delay])
        else:
            a = base + rnd.uniform(0, 60 * span_windows)
            off, d, net = rnd.uniform(-skew, skew), rnd.uniform(0, permit_delay), rnd.uniform(0, arrival_delay)
        attempts.append((a, off, d, net))
    return drive(attempts, budget)


def drive(attempts, budget=30):
    """Run (true acquisition time, clock offset, permit-to-request delay, network delay) attempts
    through the real limiter in true-time order; returns (sorted arrivals, request starts)."""
    store, arrivals, starts = FakeDdb(), [], []
    for a, off, d, net in sorted(attempts):
        mono = Clock(a)
        lim = ratelimit.RateLimiter(store, "partner_link_state", MARKER, budget, wall=Clock(a + off), mono=mono)
        try:
            p = lim.acquire()
        except ratelimit.RateLimitDenied:
            continue
        mono.t = a + d
        try:
            lim.use(p)
        except ratelimit.RateLimitDenied:
            continue
        starts.append(a + d)                                  # actual HTTP request start
        arrivals.append(a + d + net)
    return sorted(arrivals), starts


def max_in_any_60s(times):
    best, j = 0, 0
    for i, t in enumerate(times):
        while times[j] <= t - 60:
            j += 1
        best = max(best, i - j + 1)
    return best


class RollingWindowTests(unittest.TestCase):
    """E-I: the conditional bound, checked on simulated arrival times of real requests."""

    def test_E_F_G_H_I_bound_holds_under_the_documented_assumptions(self):
        worst = 0
        for seed in range(25):
            for adversarial in (False, True):
                arrivals, starts = simulate(seed, skew=10, permit_delay=2.0, arrival_delay=5.0, adversarial=adversarial)
                m = max_in_any_60s(arrivals)
                worst = max(worst, m)
                with self.subTest(seed=seed, adversarial=adversarial):
                    self.assertLessEqual(m, 90)
                    self.assertLessEqual(max_in_any_60s(sorted(starts)), 90)
        self.assertGreater(worst, 60, "the adversarial bursts must exercise more than two windows' worth")
        RollingWindowTests.observed_worst = worst

    def test_constructed_worst_case_reaches_but_never_exceeds_90(self):
        """Three windows' grants packed into one minute of arrivals, within the assumptions:
        window W by callers 10 s behind acquiring at the very end of W (+2 s to the request,
        +5 s to arrival), window W+1 in its middle, window W+2 by callers 10 s ahead at its very
        start (no delays). The bound is tight: exactly 90, and extra attempts are denied."""
        b = (int(T0 // 60) + 1) * 60 + 600                      # start of window W+1 (true time)
        attempts = []
        for i in range(40):                                     # 40 tries per group; 30 succeed each
            attempts.append((b + 9.9 - i * 1e-4, -10.0, 2.0, 5.0))   # caller time b - 0.1: window W
            attempts.append((b + 30 + i * 1e-4, 0.0, 0.0, 0.0))       # window W+1
            attempts.append((b + 50 + i * 1e-4, 10.0, 0.0, 0.0))      # caller time b + 60: window W+2
        arrivals, starts = drive(attempts)
        self.assertEqual(len(arrivals), 90)
        self.assertEqual(max_in_any_60s(arrivals), 90)
        self.assertLessEqual(arrivals[-1] - arrivals[0], 60)

    def test_permit_rule_drops_late_permits_in_the_simulation(self):
        arrivals, starts = simulate(3, skew=10, permit_delay=3.0, arrival_delay=5.0)
        self.assertLessEqual(max_in_any_60s(arrivals), 90)            # late permits were refused, not sent

    def test_bound_fails_when_the_skew_assumption_is_broken(self):
        """Not a guarantee beyond the assumptions: with clocks ±45 s off, more than 90 requests
        can arrive within 60 s (four windows can overlap one minute)."""
        worst = max(max_in_any_60s(simulate(s, skew=45, permit_delay=2.0, arrival_delay=5.0, adversarial=True)[0])
                    for s in range(25))
        self.assertGreater(worst, 90)


@unittest.skipUnless(ddb_local.available(), "DynamoDB Local (moto) not available")
class DynamoDbLocalTests(unittest.TestCase):
    """The real conditional-update expression against DynamoDB Local (moto)."""

    @classmethod
    def setUpClass(cls):
        cls.client = ddb_local.client()
        cls.table = f"test-partner-link-state-{datetime.now(timezone.utc).strftime('%H%M%S%f')}"
        cls.client.create_table(TableName=cls.table, BillingMode="PAY_PER_REQUEST",
                                AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
                                KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}])

    @classmethod
    def tearDownClass(cls):
        cls.client.delete_table(TableName=cls.table)

    def test_real_expression_30_then_denied(self):
        wall = Clock(T0 + 600)
        lim = ratelimit.RateLimiter(self.client, self.table, MARKER, 30, wall=wall, mono=Clock(0.0))
        for _ in range(30):
            lim.acquire()
        with self.assertRaises(ratelimit.RateLimitDenied) as e:
            lim.acquire()
        self.assertEqual(e.exception.reason, "rate_budget_exhausted")
        window = int(wall.t // 60)
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": ratelimit.counter_key(MARKER, window)}},
                                    ConsistentRead=True)["Item"]
        self.assertEqual(item["n"]["N"], "30")
        self.assertEqual(int(item["expires_at"]["N"]), (window + 1) * 60 + 3600)

    def test_counter_values_on_dynamodb_local(self):
        """Every stored counter value from the contract, each in its own window. Expected: grant
        (and the stored count afterwards), or the denial reason with the record left unchanged."""
        MISSING_RECORD, MISSING_N = "missing record", "missing n"
        cases = [
            ({"N": "12.5"}, "rate_counter_invalid"), ({"N": "29.5"}, "rate_counter_invalid"),
            ({"N": "-0.5"}, "rate_counter_invalid"), ({"N": "-5"}, "rate_counter_invalid"),
            ({"N": "0"}, "1"), ({"N": "29"}, "30"), ({"N": "30"}, "rate_budget_exhausted"),
            ({"N": "31"}, "rate_budget_exhausted"), (MISSING_N, "rate_counter_invalid"),
            (MISSING_RECORD, "1"), ({"S": "12"}, "rate_counter_invalid"), ({"S": "x"}, "rate_counter_invalid"),
            ({"BOOL": True}, "rate_counter_invalid"),
        ]
        for i, (value, expected) in enumerate(cases):
            with self.subTest(value=value):
                wall = Clock(T0 + 3600 + 60 * i)              # a fresh window per case
                key = {"pk": {"S": ratelimit.counter_key(MARKER, int(wall.t // 60))}}
                if value != MISSING_RECORD:
                    item = dict(key, expires_at={"N": "1"})
                    if value != MISSING_N:
                        item["n"] = value
                    self.client.put_item(TableName=self.table, Item=item)
                before = self.client.get_item(TableName=self.table, Key=key, ConsistentRead=True).get("Item")
                lim = ratelimit.RateLimiter(self.client, self.table, MARKER, 30, wall=wall, mono=Clock(0.0))
                if expected.startswith("rate_"):
                    with self.assertRaises(ratelimit.RateLimitDenied) as e:
                        lim.acquire()
                    self.assertEqual(e.exception.reason, expected)
                    after = self.client.get_item(TableName=self.table, Key=key, ConsistentRead=True).get("Item")
                    self.assertEqual(after, before)            # never granted, never reset
                else:
                    lim.acquire()
                    after = self.client.get_item(TableName=self.table, Key=key, ConsistentRead=True)["Item"]
                    self.assertEqual(after["n"]["N"], expected)

    def test_C_100_concurrent_on_dynamodb_local(self):
        wall = Clock(T0 + 1200)
        granted, lock, barrier = [], threading.Lock(), threading.Barrier(100)

        def go():
            lim = ratelimit.RateLimiter(self.client, self.table, MARKER, 30, wall=wall, mono=Clock(0.0))
            barrier.wait()
            try:
                lim.acquire()
                with lock:
                    granted.append(1)
            except ratelimit.RateLimitDenied:
                pass
        threads = [threading.Thread(target=go) for _ in range(100)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(granted), 30)


if __name__ == "__main__":
    unittest.main()
