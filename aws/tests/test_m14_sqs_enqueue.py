"""B6-3D: SQS enqueue hardening (offline).

Contract: docs/m1.4-b6-3d-safety-contract.md section 4.3; module farecheck/enqueue.py. Every test
is offline: a scripted fake SQS client (it can accept a message and still raise, to model a lost
acknowledgement), fake sleep/jitter/remaining-time, synthetic recipients (user<n>@example.com),
synthetic marker/trs, and for the round trips the in-memory partner-link cache and limiter fakes
plus the notification service on DynamoDB Local (moto) with a fake Resend. No real AWS, Resend
or Travelpayouts service is used.

Run: python3 -m unittest aws/tests/test_m14_sqs_enqueue.py
(The file name sorts after test_m14_notify_dedup.py for the boto3-stub reason given in
test_m14_notify_month_guard.py.)
"""
import dataclasses
import importlib
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
prod = importlib.import_module(f"{__package__}.test_m14_partner_producer" if __package__ else "test_m14_partner_producer")
rl = importlib.import_module(f"{__package__}.test_m14_partner_ratelimit" if __package__ else "test_m14_partner_ratelimit")
fmt = importlib.import_module(f"{__package__}.test_m14_partner_format" if __package__ else "test_m14_partner_format")
cachet = importlib.import_module(f"{__package__}.test_m14_partner_cache" if __package__ else "test_m14_partner_cache")
dedup = prod.dedup
from farecheck import effects, enqueue, runner  # noqa: E402
from unittest import mock  # noqa: E402

if dedup.AVAILABLE:
    from notify2 import keys  # noqa: E402

FakeClientError, ReadTimeoutError, EndpointConnectionError = rl.FakeClientError, rl.ReadTimeoutError, rl.EndpointConnectionError
MARKER, TRS, SUB = prod.MARKER, prod.TRS, "fff-alert-v1"


class ConnectTimeoutError(Exception):        # botocore class names, offline stand-ins
    pass


class ConnectionClosedError(Exception):
    pass


class ParamValidationError(Exception):
    pass


ACCEPT = object()                            # marker: queue the message, then raise the next item


class FakeSqs:
    """send_message answers from `script`, a dict {call_number (1-based): answer} or a callable
    (n, body) -> answer. An answer is None/"ok" (accepted), an exception (not accepted), or
    (ACCEPT, exception) (accepted, then the acknowledgement is lost)."""
    def __init__(self, script=None):
        self.script, self.calls, self.queue = script or {}, [], []

    def send_message(self, QueueUrl, MessageBody):
        assert QueueUrl == "https://sqs.example.test/q"
        self.calls.append(MessageBody)
        n = len(self.calls)
        a = self.script(n, MessageBody) if callable(self.script) else self.script.get(n)
        if isinstance(a, tuple) and a[0] is ACCEPT:
            self.queue.append(MessageBody)
            raise a[1]
        if isinstance(a, BaseException):
            raise a
        self.queue.append(MessageBody)
        return {"MessageId": f"m{n}", "MD5OfMessageBody": "0" * 32, "ResponseMetadata": {"HTTPStatusCode": 200}}


def rows(n):
    return [prod.row(f"user{i}@example.com") for i in range(n)]


class Base(prod.Offline):
    def parse(self, sqs, n=5, mode="disabled", remaining=None, rand=lambda: 1.0, partner=None, event_kw=None):
        self.sleeps, self.logs = [], []
        kw = dict(settings=prod.settings(mode), catalog=prod.CATALOG, token=prod.TOKEN,
                  reader=effects.ListReader(rows(n)), now=prod.NOW, transport=lambda u, h, t: prod.fare(),
                  client_factory=lambda name: sqs if name == "sqs" else (_ for _ in ()).throw(AssertionError(name)),
                  log=self.logs.append, remaining_ms=remaining,
                  enqueue_opts={"sleep": self.sleeps.append, "rand": rand})
        if partner is not None:
            kw["partner"] = partner
        return runner.run_parser(dict(prod.EVENT, **(event_kw or {})), **kw)

    def incomplete(self, sqs, **kw):
        with self.assertRaises(enqueue.EnqueueIncomplete) as e:
            self.parse(sqs, **kw)
        self.assert_clean(str(e.exception))
        return str(e.exception)

    def assert_clean(self, *extra):
        text = "\n".join(map(str, self.logs)) + "\n".join(extra)
        for secret in ("@example.com", "user0", MARKER, TRS, prod.TOKEN, "tp.media", "aviasales.com", "MessageBody",
                       '"email"'):
            self.assertNotIn(secret, text)

    def emails(self, bodies):
        return [json.loads(b)["email"] for b in bodies]

    def counters(self, msg):
        return dict(kv.split("=", 1) for kv in msg.split("enqueue incomplete: ")[1].split(" "))


class PerRecipientTests(Base):
    def test_all_recipients_succeed(self):
        sqs = FakeSqs()
        out = self.parse(sqs)
        self.assertEqual(out["enqueue"], {"recipients_total": 5, "enqueue_confirmed": 5, "enqueue_unconfirmed": 0,
                                          "enqueue_success": 5, "enqueue_retry": 0, "enqueue_failure": 0,
                                          "enqueue_ambiguous": 0, "enqueue_not_attempted": 0, "reasons": {}})
        self.assertEqual(sorted(self.emails(sqs.queue)), [f"user{i}@example.com" for i in range(5)])
        self.assertEqual(self.sleeps, [])
        self.assert_clean()

    def test_first_middle_last_failure_does_not_stop_the_others(self):
        n = 5
        for pos in (0, 2, 4):
            with self.subTest(pos):
                bad = f"user{pos}@example.com"
                sqs = FakeSqs(lambda k, body, bad=bad: FakeClientError("RequestThrottled")
                              if json.loads(body)["email"] == bad else None)
                msg = self.incomplete(sqs, n=n)
                self.assertEqual(sorted(self.emails(sqs.queue)),
                                 sorted(f"user{i}@example.com" for i in range(n) if i != pos))
                self.assertEqual(self.emails(sqs.calls).count(bad), 3)                 # 1 + 2 retries
                c = self.counters(msg)
                self.assertEqual((c["enqueue_success"], c["enqueue_failure"], c["enqueue_ambiguous"],
                                  c["enqueue_retry"], c["reasons"]), ("4", "1", "0", "2", "sqs_throttled:1"))

    def test_retryable_error_succeeds_on_retry(self):
        sqs = FakeSqs({2: FakeClientError("ServiceUnavailable")})
        out = self.parse(sqs)
        self.assertEqual((out["enqueue"]["enqueue_success"], out["enqueue"]["enqueue_retry"]), (5, 1))
        self.assertEqual(len(sqs.queue), 5)
        self.assertEqual(self.sleeps, [0.2])                                           # rand=1: the cap of retry 1
        self.assertTrue(any("sqs_unavailable (retryable)" in x for x in self.logs))

    def test_backoff_is_bounded_full_jitter(self):
        sqs = FakeSqs(lambda k, b: FakeClientError("ThrottlingException"))
        self.incomplete(sqs, n=1, rand=lambda: 0.999)
        self.assertEqual(len(sqs.calls), 3)
        self.assertAlmostEqual(self.sleeps[0], 0.1998)
        self.assertAlmostEqual(self.sleeps[1], 0.3996)
        self.assertEqual([enqueue.backoff(k, lambda: 1.0) for k in (1, 2, 3, 4, 10)], [0.2, 0.4, 0.8, 1.0, 1.0])
        self.assertEqual(enqueue.backoff(1, lambda: 0.0), 0.0)

    def test_non_retryable_message_error_is_not_retried_and_others_continue(self):
        sqs = FakeSqs({2: FakeClientError("InvalidMessageContents")})
        msg = self.incomplete(sqs)
        self.assertEqual((len(sqs.calls), len(sqs.queue), self.sleeps), (5, 4, []))
        self.assertIn("reasons=sqs_invalid_message:1", msg)
        self.assertTrue(any("sqs_invalid_message (non_retryable)" in x for x in self.logs))

    def test_configuration_error_stops_without_retry(self):
        for code, reason in (("AccessDenied", "sqs_access_denied"), ("QueueDoesNotExist", "sqs_invalid_queue"),
                             ("AWS.SimpleQueueService.NonExistentQueue", "sqs_invalid_queue"),
                             ("InvalidAddress", "sqs_invalid_queue"), ("KmsAccessDenied", "sqs_kms_error"),
                             ("UnsupportedOperation", "sqs_unsupported_operation")):
            with self.subTest(code):
                sqs = FakeSqs({2: FakeClientError(code)})
                msg = self.incomplete(sqs)
                self.assertEqual((len(sqs.calls), len(sqs.queue), self.sleeps), (2, 1, []))
                c = self.counters(msg)
                self.assertEqual((c["enqueue_failure"], c["enqueue_not_attempted"]), ("1", "3"))
                self.assertIn(f"{reason}:1", c["reasons"])
                self.assertTrue(any(f"{reason} (config)" in x for x in self.logs))

    def test_missing_message_id_is_ambiguous(self):
        class NoId(FakeSqs):
            def send_message(self, **kw):
                super().send_message(**kw)
                return {}
        msg = self.incomplete(NoId(), n=1)
        self.assertIn("enqueue_ambiguous=1", msg)
        self.assertIn("sqs_unconfirmed_response:1", msg)


class AmbiguousTests(Base):
    def test_timeout_after_acceptance_is_retried_with_the_same_payload(self):
        sqs = FakeSqs({1: (ACCEPT, ReadTimeoutError())})
        out = self.parse(sqs, n=2)
        self.assertEqual(out["enqueue"]["enqueue_success"], 2)                    # confirmed by the retry
        self.assertEqual(sqs.calls[0], sqs.calls[1])                                # identical bytes
        self.assertEqual(len(sqs.queue), 3)                                         # a duplicate, harmless
        self.assertTrue(any("sqs_timeout (ambiguous)" in x for x in self.logs))

    def test_final_ambiguous_is_never_a_success(self):
        for script in ({k: (ACCEPT, ReadTimeoutError()) for k in (1, 2, 3)},
                       {k: ReadTimeoutError() for k in (1, 2, 3)},
                       {1: ConnectionClosedError(), 2: FakeClientError("RequestThrottled"), 3: FakeClientError("RequestThrottled")},
                       {k: FakeClientError("InternalError") for k in (1, 2, 3)},
                       {k: FakeClientError("SomethingNew") for k in (1, 2, 3)}):
            with self.subTest(script):
                msg = self.incomplete(FakeSqs(script), n=1)
                self.assertIn("enqueue_success=0", msg)
                self.assertIn("enqueue_ambiguous=1", msg)                            # once maybe queued, stays maybe

    def test_classification_table(self):
        cases = {
            FakeClientError("ThrottlingException"): ("retryable", "sqs_throttled"),
            FakeClientError("RequestThrottled"): ("retryable", "sqs_throttled"),
            FakeClientError("KmsThrottled"): ("retryable", "sqs_throttled"),
            FakeClientError("ServiceUnavailable"): ("retryable", "sqs_unavailable"),
            EndpointConnectionError(): ("retryable", "sqs_connection_failed"),
            ConnectTimeoutError(): ("retryable", "sqs_connection_failed"),
            ReadTimeoutError(): ("ambiguous", "sqs_timeout"),
            ConnectionClosedError(): ("ambiguous", "sqs_timeout"),
            TimeoutError(): ("ambiguous", "sqs_timeout"),
            FakeClientError("InternalError"): ("ambiguous", "sqs_internal_error"),
            OSError("reset"): ("ambiguous", "sqs_network_error"),
            FakeClientError("Unexpected"): ("ambiguous", "sqs_unknown_error"),
            RuntimeError(): ("ambiguous", "sqs_unknown_error"),
            FakeClientError("AccessDenied"): ("config", "sqs_access_denied"),
            FakeClientError("AccessDeniedException"): ("config", "sqs_access_denied"),
            FakeClientError("QueueDoesNotExist"): ("config", "sqs_invalid_queue"),
            FakeClientError("InvalidAddress"): ("config", "sqs_invalid_queue"),
            FakeClientError("KMS.AccessDeniedException"): ("config", "sqs_kms_error"),
            FakeClientError("UnsupportedOperation"): ("config", "sqs_unsupported_operation"),
            FakeClientError("InvalidParameterValue"): ("non_retryable", "sqs_invalid_message"),
            FakeClientError("InvalidMessageContents"): ("non_retryable", "sqs_invalid_message"),
            ParamValidationError(): ("non_retryable", "sqs_invalid_message"),
            TypeError("not serialisable"): ("non_retryable", "sqs_invalid_message"),
        }
        for e, want in cases.items():
            with self.subTest(type(e).__name__, code=enqueue._code(e)):
                self.assertEqual(enqueue.classify(e), want)


class BudgetTests(Base):
    def test_no_retry_with_less_than_15_seconds_left(self):
        # rand=1: delays 0.2 s and 0.4 s; a retry starts only if >= 15 s remain AFTER its delay
        for left, calls in ((14_000, 1), (15_100, 1), (15_200, 2), (15_399, 2), (15_400, 3), (60_000, 3)):
            with self.subTest(left):
                sqs = FakeSqs(lambda k, b: FakeClientError("RequestThrottled"))
                msg = self.incomplete(sqs, n=1, remaining=lambda left=left: left)
                self.assertEqual((len(sqs.calls), len(self.sleeps)), (calls, calls - 1))
                self.assertIn("sqs_throttled_no_time_to_retry:1" if calls < 3 else "sqs_throttled:1", msg)

    def test_attempts_are_bounded_for_every_recipient(self):
        sqs = FakeSqs(lambda k, b: ReadTimeoutError())
        msg = self.incomplete(sqs, n=7)
        self.assertEqual(len(sqs.calls), 7 * 3)
        self.assertEqual(len(self.sleeps), 7 * 2)
        self.assertLessEqual(sum(self.sleeps), 7 * (0.2 + 0.4))
        self.assertIn("enqueue_ambiguous=7", msg)

    def test_dry_run_violation_is_never_swallowed(self):
        def refuse(n, b):
            raise effects.DryRunViolation("x")
        with self.assertRaises(effects.DryRunViolation):
            self.parse(FakeSqs(refuse))

    def test_dry_run_unchanged(self):
        sqs = FakeSqs()
        out = self.parse(sqs, event_kw={"dry_run": True})
        self.assertTrue(out["dry_run"])
        self.assertEqual((sqs.calls, out["enqueue"]["enqueue_success"]), ([], 5))


OK = {"MessageId": "m-1", "ResponseMetadata": {"HTTPStatusCode": 200}}


class ResponseValidationTests(unittest.TestCase):
    """Finding 1: only the documented shape of an accepted SendMessage counts as confirmed."""
    UNCONFIRMED = {
        "None": None, "string": "unexpected", "list": [], "list of dicts": [OK], "empty dict": {},
        "missing MessageId": {"ResponseMetadata": {"HTTPStatusCode": 200}},
        "empty MessageId": {"MessageId": "", "ResponseMetadata": {"HTTPStatusCode": 200}},
        "blank MessageId": {"MessageId": "  ", "ResponseMetadata": {"HTTPStatusCode": 200}},
        "int MessageId": {"MessageId": 123, "ResponseMetadata": {"HTTPStatusCode": 200}},
        "None MessageId": {"MessageId": None, "ResponseMetadata": {"HTTPStatusCode": 200}},
        "no metadata": {"MessageId": "m-1"},
        "metadata not a dict": {"MessageId": "m-1", "ResponseMetadata": "200"},
        "status 500": {"MessageId": "m-1", "ResponseMetadata": {"HTTPStatusCode": 500}},
        "status 202": {"MessageId": "m-1", "ResponseMetadata": {"HTTPStatusCode": 202}},
        "status string": {"MessageId": "m-1", "ResponseMetadata": {"HTTPStatusCode": "200"}},
        "status bool": {"MessageId": "m-1", "ResponseMetadata": {"HTTPStatusCode": True}},
        "MagicMock": mock.MagicMock(),
    }

    def test_only_a_valid_response_is_confirmed(self):
        self.assertTrue(enqueue.confirmed(OK))
        self.assertTrue(enqueue.confirmed(dict(OK, MD5OfMessageBody="0" * 32, SequenceNumber="1")))
        for name, resp in self.UNCONFIRMED.items():
            with self.subTest(name):
                self.assertFalse(enqueue.confirmed(resp))

    def test_unconfirmed_responses_never_count_as_success(self):
        for name, resp in self.UNCONFIRMED.items():
            with self.subTest(name):
                calls, logs = [], []
                out = enqueue.deliver([{"n": 1}], lambda b: calls.append(b) or resp, sleep=lambda s: None,
                                      rand=lambda: 1.0, log=logs.append)
                self.assertEqual((out.success, out.ambiguous, len(calls), out.complete), (0, 1, 3, False))
                self.assertEqual(out.reasons, {"sqs_unconfirmed_response": 1})
                self.assertTrue(all("sqs_unconfirmed_response (ambiguous)" in x for x in logs))

    def test_valid_response_after_unconfirmed_one_is_success(self):
        answers = iter([None, OK])
        out = enqueue.deliver([{"n": 1}], lambda b: next(answers), sleep=lambda s: None, rand=lambda: 0.0,
                              log=lambda m: None)
        self.assertEqual((out.success, out.ambiguous, out.retry, out.complete), (1, 0, 1, True))

    def test_dry_run_path_is_explicit(self):
        pub = effects.DryRunPublisher(log=lambda m: None)
        out = enqueue.record_dry_run([{"route": "TPE-TYO", "email": "user0@example.com", "target_price": 9000,
                                       "cheapest": {"price": 8000}}], pub)
        self.assertEqual((out.success, out.complete, len(pub.messages)), (1, True, 1))
        sqs_like = mock.MagicMock()                    # anything else is refused, never counted
        with self.assertRaises(effects.DryRunViolation):
            enqueue.record_dry_run([{"n": 1}], sqs_like)
        sqs_like.send.assert_not_called()

    def test_live_send_returning_none_like_dry_run_is_not_success(self):
        pub = effects.DryRunPublisher(log=lambda m: None)                     # returns None
        out = enqueue.deliver([{"route": "TPE-TYO", "email": "user0@example.com", "target_price": 9000,
                                "cheapest": {"price": 8000}}], pub.send, sleep=lambda s: None, log=lambda m: None)
        self.assertEqual((out.success, out.ambiguous), (0, 1))


class SdkConfigTests(unittest.TestCase):
    """Finding 2: the parser's SQS client makes exactly one SDK attempt with explicit timeouts;
    the DynamoDB config is unchanged."""
    @classmethod
    def setUpClass(cls):
        for name in [n for n in sys.modules if (n == "boto3" or n.startswith("boto3."))
                     and not getattr(sys.modules[n], "__file__", None)]:
            del sys.modules[name]
        import boto3  # noqa: F401
        cls.parser = _load_parser()

    def test_sqs_config_is_explicit(self):
        c = self.parser._SQS_CONFIG
        self.assertEqual((c.connect_timeout, c.read_timeout, c.retries), (2, 3, {"total_max_attempts": 1, "mode": "standard"}))
        self.assertEqual(enqueue.ATTEMPT_BUDGET_MS, (2 + 3 + 1) * 1000)

    def test_dynamodb_config_is_unchanged(self):
        c = self.parser._DDB_CONFIG
        self.assertEqual((c.connect_timeout, c.read_timeout, c.retries), (2, 2, {"max_attempts": 1, "mode": "standard"}))

    def test_make_client_uses_the_service_config(self):
        with mock.patch.object(self.parser.boto3, "client") as client:
            self.parser.make_client("sqs")
            self.parser.make_client("dynamodb")
            self.parser.make_client("ssm")
        self.assertIs(client.call_args_list[0].kwargs["config"], self.parser._SQS_CONFIG)
        self.assertIs(client.call_args_list[1].kwargs["config"], self.parser._DDB_CONFIG)
        self.assertEqual(client.call_args_list[2].kwargs, {})

    def test_effective_sdk_attempts(self):
        """Built offline (no request is made): botocore normalises the configs to total attempts."""
        import boto3
        kw = dict(region_name="ap-southeast-2", aws_access_key_id="AKIASYNTHETIC", aws_secret_access_key="synthetic")
        sqs = boto3.client("sqs", config=self.parser._SQS_CONFIG, **kw)
        ddb = boto3.client("dynamodb", config=self.parser._DDB_CONFIG, **kw)
        self.assertEqual(sqs.meta.config.retries, {"total_max_attempts": 1, "mode": "standard"})
        # pre-existing, deliberately unchanged here: client-config max_attempts counts RETRIES, so
        # the DynamoDB client makes up to 2 attempts (reported in the PR, not changed)
        self.assertEqual(ddb.meta.config.retries, {"total_max_attempts": 2, "mode": "standard"})
        self.assertEqual((sqs.meta.config.connect_timeout, sqs.meta.config.read_timeout), (2, 3))

    def test_amplification_is_bounded(self):
        per_recipient = enqueue.SQS_TOTAL_MAX_ATTEMPTS * (1 + enqueue.MAX_RETRIES)
        self.assertEqual(per_recipient, 3)
        calls = []
        enqueue.deliver([{"n": i} for i in range(4)], lambda b: calls.append(b) or (_ for _ in ()).throw(ReadTimeoutError()),
                        sleep=lambda s: None, log=lambda m: None)
        self.assertEqual(len(calls), 4 * per_recipient)


def _load_parser():
    import importlib.util
    path = HERE.parent / "lambdas" / "flight-fare-check" / "parser.py"
    spec = importlib.util.spec_from_file_location("farecheck_parser_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TimeBudgetTests(unittest.TestCase):
    def run_budget(self, start_ms, per_attempt_ms, n=5, fail=lambda b: True):
        clock = {"left": start_ms}
        calls, logs = [], []
        def send(body):
            calls.append(body)
            clock["left"] -= per_attempt_ms
            if fail(body):
                raise FakeClientError("RequestThrottled")
            return OK
        out = enqueue.deliver([{"n": i} for i in range(n)], send, remaining_ms=lambda: clock["left"],
                              sleep=lambda s: clock.__setitem__("left", clock["left"] - s * 1000), rand=lambda: 1.0,
                              log=logs.append)
        return out, calls, logs

    def assert_invariant(self, out):
        c = out.counters()
        self.assertEqual(c["recipients_total"], c["enqueue_confirmed"] + c["enqueue_unconfirmed"])
        self.assertEqual(c["enqueue_unconfirmed"],
                         c["enqueue_failure"] + c["enqueue_ambiguous"] + c["enqueue_not_attempted"])

    def test_first_attempt_needs_one_attempt_plus_margin(self):
        need = enqueue.ATTEMPT_BUDGET_MS + enqueue.SHUTDOWN_MARGIN_MS
        self.assertEqual(need, 8_000)
        out, calls, logs = self.run_budget(need - 1, 0, fail=lambda b: False)
        self.assertEqual((len(calls), out.not_attempted, out.success, out.reasons), (0, 5, 0, {"not_attempted_no_time": 5}))
        self.assert_invariant(out)
        out, calls, _ = self.run_budget(need, 0, fail=lambda b: False)
        self.assertEqual((len(calls), out.success), (5, 5))

    def test_retry_needs_15s_after_delay_and_room_for_the_attempt(self):
        self.assertGreaterEqual(enqueue.MIN_REMAINING_MS, enqueue.ATTEMPT_BUDGET_MS + enqueue.SHUTDOWN_MARGIN_MS)
        self.assertFalse(enqueue.time_for_retry(lambda: 15_199, 0.2))
        self.assertTrue(enqueue.time_for_retry(lambda: 15_200, 0.2))
        self.assertFalse(enqueue.time_for_retry(lambda: 15_999, 1.0))
        self.assertTrue(enqueue.time_for_retry(None, 1.0))

    def test_shrinking_budget_stops_cleanly_with_consistent_counters(self):
        """30 s budget, each attempt uses its full 6 s budget, SQS keeps throttling: no attempt is
        started that can't finish; later recipients are not_attempted; nothing is confirmed."""
        out, calls, logs = self.run_budget(30_000, enqueue.ATTEMPT_BUDGET_MS, n=5)
        self.assertEqual(out.success, 0)
        self.assertLessEqual(len(calls), 30_000 // enqueue.ATTEMPT_BUDGET_MS)
        self.assertGreater(out.not_attempted, 0)
        self.assertIn("not_attempted_no_time", out.reasons)
        self.assert_invariant(out)

    def test_invariant_across_exits(self):
        cases = [
            ({1: FakeClientError("AccessDenied")}, None),                                   # config stop
            ({1: ReadTimeoutError(), 2: ReadTimeoutError(), 3: ReadTimeoutError()}, None),  # ambiguous
            ({}, lambda: 7_000),                                                            # no time at all
            ({k: FakeClientError("RequestThrottled") for k in range(1, 20)}, None),         # all failed
        ]
        for script, budget in cases:
            with self.subTest(script=list(script.values())[:1], budget=budget):
                sqs = FakeSqs(script)
                out = enqueue.deliver([{"email": f"user{i}@example.com"} for i in range(4)],
                                      lambda b: sqs.send_message(QueueUrl="https://sqs.example.test/q",
                                                                 MessageBody=json.dumps(b)),
                                      remaining_ms=budget, sleep=lambda s: None, log=lambda m: None)
                self.assert_invariant(out)
                self.assertFalse(out.complete)


@unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
class RoundTripTests(dedup.Base):
    """Parser (partner_api, real cache + limiter fakes) -> scripted SQS -> async retry ->
    notification on DynamoDB Local with a fake Resend."""

    def setUp(self):
        super().setUp()
        self.store = cachet.Store()
        self.api_calls = 0

    def produce(self, sqs, n=3, price=8000):
        api = prod.FakeApi(fmt.tp_api(sub_id=None))
        try:
            runner.run_parser(dict(prod.EVENT), settings=prod.settings(), catalog=prod.CATALOG, token=prod.TOKEN,
                              reader=effects.ListReader(rows(n)), now=prod.NOW,
                              transport=lambda u, h, t: prod.fare(price), client_factory=lambda name: sqs,
                              log=lambda m: None, enqueue_opts={"sleep": lambda s: None},
                              partner={"transport": api, "sleep": lambda s: None,
                                       "limiter": rl.limiter(self.store), "cache": cachet.cache(self.store)})
            return True
        except enqueue.EnqueueIncomplete:
            return False
        finally:
            self.api_calls += len(api.calls)

    def consumer(self):
        d = self.deps(affiliate_link_mode="partner_api")
        return dataclasses.replace(d, partner_trs=TRS, marker=MARKER, partner_sub_id=SUB)

    def test_async_retry_after_partial_enqueue_sends_one_email_per_recipient(self):
        sqs = FakeSqs()
        bad = "user1@example.com"
        sqs.script = lambda k, body: FakeClientError("RequestThrottled") if json.loads(body)["email"] == bad else None
        self.assertFalse(self.produce(sqs))                       # invocation fails -> Lambda async retry
        first = list(sqs.queue)
        sqs.script = {}
        self.assertTrue(self.produce(sqs))                        # the async retry
        self.assertEqual(len(sqs.queue), 2 + 3)                   # two duplicates already queued
        for dup in first:                                          # same event, byte-identical payload
            self.assertEqual(sqs.queue.count(dup), 2)
        self.assertEqual(self.api_calls, 1)                                                 # cache hit on retry
        self.assertEqual(cachet.permits(self.store), 1)
        msgs = [json.loads(b) for b in sqs.queue]
        self.assertEqual(len({m["aviasales_partner_url"] for m in msgs}), 1)               # stable pinned link
        d, results = self.consumer(), []
        for i, m in enumerate(msgs):
            results.append(self.run_msg(m, prod.NOW + timedelta(minutes=1 + i), d=d))
        self.assertEqual(sorted(results), ["sent"] * 3 + ["skipped:duplicate_event"] * 2)
        self.assertEqual(sorted(self.resend.deliveries), sorted(f"user{i}@example.com" for i in range(3)))

    def test_ambiguous_duplicate_is_suppressed_downstream(self):
        sqs = FakeSqs({1: (ACCEPT, ReadTimeoutError())})
        self.assertTrue(self.produce(sqs, n=1))
        self.assertEqual(len(sqs.queue), 2)
        d = self.consumer()
        r = [self.run_msg(json.loads(b), prod.NOW + timedelta(minutes=1 + i), d=d) for i, b in enumerate(sqs.queue)]
        self.assertEqual(r, ["sent", "skipped:duplicate_event"])
        self.assertEqual(len(self.resend.deliveries), 1)

    def partial_then_retry(self, new_price):
        """Run 1 (8000 TWD): user1's send keeps failing -> EnqueueIncomplete. The fare changes before
        Lambda's async retry (same payload, same as_of); run 2 sees `new_price`."""
        sqs = FakeSqs()
        bad = "user1@example.com"
        sqs.script = lambda k, body: FakeClientError("RequestThrottled") if json.loads(body)["email"] == bad else None
        self.assertFalse(self.produce(sqs))
        first = list(sqs.queue)
        sqs.script = {}
        ok = self.produce(sqs, price=new_price)
        return sqs, first, sqs.queue[len(first):], ok

    def eid(self, m):
        pk = keys.stream_pk(keys.subscriber_id(m["email"], dedup.PEPPER), m["route"], m["month"])
        return keys.event_id(pk, m, "unused-for-v2")

    def deliver_all(self, bodies):
        d = self.consumer()
        return [(json.loads(b)["email"], self.run_msg(json.loads(b), prod.NOW + timedelta(minutes=1 + i), d=d))
                for i, b in enumerate(bodies)]

    def test_changed_fare_small_drop_is_a_new_event_under_the_floor(self):
        sqs, first, second, ok = self.partial_then_retry(7900)
        self.assertTrue(ok)
        self.assertEqual((len(first), len(second)), (2, 3))
        a1, a2 = (json.loads(b) for b in (first[0], second[0]))
        self.assertEqual(a1["as_of"], a2["as_of"])                                  # same schedule
        self.assertNotEqual(first[0], second[0])                                    # NOT byte-identical
        self.assertNotEqual(self.eid(a1), self.eid(a2))                             # a different event
        self.assertEqual(a1["aviasales_partner_url"], a2["aviasales_partner_url"])  # same itinerary link
        self.assertEqual(self.eid(a1), self.eid(json.loads(first[0])))              # deterministic
        results = self.deliver_all(sqs.queue)
        self.assertEqual(sorted(results), sorted([
            ("user0@example.com", "sent"), ("user2@example.com", "sent"),
            ("user0@example.com", "skipped:deduped"), ("user1@example.com", "sent"),
            ("user2@example.com", "skipped:deduped")]))
        self.assertEqual(sorted(self.resend.deliveries), [f"user{i}@example.com" for i in range(3)])

    def test_changed_fare_large_drop_re_alerts_by_the_m1_rule(self):
        sqs, first, second, ok = self.partial_then_retry(5500)                     # >= 2000 TWD lower
        self.assertTrue(ok)
        results = self.deliver_all(sqs.queue)
        self.assertEqual(sorted(self.resend.deliveries),
                         ["user0@example.com", "user0@example.com", "user1@example.com",
                          "user2@example.com", "user2@example.com"])                 # a legitimate re-alert
        self.assertNotIn("skipped:duplicate_event", [r for _, r in results])

    def test_changed_fare_no_longer_qualifies_and_the_failed_recipient_misses_it(self):
        sqs, first, second, ok = self.partial_then_retry(9500)                     # above every target (9000)
        self.assertTrue(ok)                                                         # nothing to send: completes
        self.assertEqual(second, [])
        self.deliver_all(sqs.queue)
        self.assertEqual(sorted(self.resend.deliveries), ["user0@example.com", "user2@example.com"])  # user1 missed

    def test_month_guard_and_dedup_floor_unchanged(self):
        sqs = FakeSqs()
        self.assertTrue(self.produce(sqs, n=1))
        (m,) = [json.loads(b) for b in sqs.queue]
        d = self.consumer()
        with self.assertRaises(keys.InvalidMessage):
            self.run_msg(dict(m, month="2027-01"), prod.NOW + timedelta(minutes=1), d=d)
        self.assertEqual(self.run_msg(m, prod.NOW + timedelta(minutes=2), d=d), "sent")
        later = dict(m, as_of="2026-11-06T13:30:00Z")              # a new event inside the floor
        self.assertEqual(self.run_msg(later, prod.NOW + timedelta(minutes=31), d=d), "skipped:deduped")


if __name__ == "__main__":
    unittest.main()
