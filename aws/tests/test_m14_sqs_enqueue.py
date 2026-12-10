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
        return {"MessageId": f"m{n}", "MD5OfMessageBody": "x"}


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
        self.assertEqual(out["enqueue"], {"enqueue_success": 5, "enqueue_retry": 0, "enqueue_failure": 0,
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
        self.assertIn("sqs_no_message_id:1", msg)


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


@unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
class RoundTripTests(dedup.Base):
    """Parser (partner_api, real cache + limiter fakes) -> scripted SQS -> async retry ->
    notification on DynamoDB Local with a fake Resend."""

    def setUp(self):
        super().setUp()
        self.store = cachet.Store()
        self.api_calls = 0

    def produce(self, sqs, n=3):
        api = prod.FakeApi(fmt.tp_api(sub_id=None))
        try:
            runner.run_parser(dict(prod.EVENT), settings=prod.settings(), catalog=prod.CATALOG, token=prod.TOKEN,
                              reader=effects.ListReader(rows(n)), now=prod.NOW,
                              transport=lambda u, h, t: prod.fare(), client_factory=lambda name: sqs,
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
