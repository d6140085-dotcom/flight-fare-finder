"""B3 Stage 0-B: explicit AWS SDK retry/timeout profiles and classified wrapper fan-out (offline).

Real boto3/botocore clients are built exactly as the handlers build them (wrapper.make_client,
wrapper.subscriptions_table, parser configs, the notification handler's module-level clients);
HTTP is intercepted by a first-registered `before-send` hook that counts attempts and returns a
canned response or raises a botocore transport error, so nothing leaves the machine.
Notification-history lost-acknowledgement behaviour is replayed against DynamoDB Local (moto) by
applying a write and then sending the identical request again, which is exactly what an SDK
retry after a lost acknowledgement does. All values and credentials are synthetic.

Run: python3 -m unittest aws/tests/test_m14_aws_client_hardening.py
"""
import importlib
import importlib.util
import json
import os
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
sys.path.insert(0, str(HERE))
sdkt = importlib.import_module(f"{__package__}.test_m14_sdk_retry_config" if __package__ else "test_m14_sdk_retry_config")
dedup = importlib.import_module(f"{__package__}.test_m14_notify_dedup" if __package__ else "test_m14_notify_dedup")
from farecheck import effects, fanout, runner, sdkconfig  # noqa: E402

LAMBDA_URL = "https://lambda.ap-southeast-2.amazonaws.com/"
SSM_URL = "https://ssm.ap-southeast-2.amazonaws.com/"


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, AWS / "lambdas" / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def json_response(url, status=200, body=None, headers=None):
    h = {"content-type": "application/x-amz-json-1.1", "x-amzn-requestid": "synthetic", **(headers or {})}
    return sdkt.AWSResponse(url, status, h, sdkt.Raw(json.dumps(body if body is not None else {}).encode()))


def lambda_error(code, status):
    return sdkt.AWSResponse(LAMBDA_URL, status, {"content-type": "application/json", "x-amzn-requestid": "synthetic",
                                                 "x-amzn-ErrorType": f"{code}:http://internal.amazon.com/"},
                            sdkt.Raw(json.dumps({"Type": "User", "message": "synthetic"}).encode()))


class ReadTimeoutError(Exception):
    """Offline stand-in for botocore's class of the same name (classified by name)."""


class Hook:
    """before-send: records attempts and answers from a list (exception -> raised)."""
    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def __call__(self, request, **kw):
        body = request.body
        self.sent.append(body if isinstance(body, (bytes, type(None))) else body.encode())
        a = self.answers.pop(0)
        if isinstance(a, BaseException):
            raise a
        return a


class Base(sdkt.Base):
    """Real SDK, synthetic credentials; time.sleep (SDK retry backoff) is recorded, not slept."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with mock.patch.dict(os.environ, sdkt.ENV):
            cls.wrapper = load("farecheck_wrapper_under_test", "flight-fare-check/wrapper.py")
            cls.notify = load("notify_handler_under_test", "flight-fare-notification-v2/handler.py")

    def setUp(self):
        super().setUp()
        self.sleeps = []
        s = mock.patch("time.sleep", side_effect=self.sleeps.append)
        s.start()
        self.addCleanup(s.stop)

    def hooked(self, client, service, hook):
        client.meta.events.register_first(f"before-send.{service}", hook)
        return client


class NormalisationTests(Base):
    """Every client the handlers create has an explicit profile (botocore's own normalisation)."""
    def eff(self, client):
        c = client.meta.config
        return (c.connect_timeout, c.read_timeout, c.retries)

    def test_profiles(self):
        self.assertEqual(sdkconfig.PROFILES, {"ssm_read": (2, 3, 2), "ddb_subscriptions_read": (2, 3, 2),
                                              "ddb_notification_history": (2, 2, 2), "lambda_invoke_event": (2, 3, 1)})
        for name in sdkconfig.PROFILES:
            self.assertEqual(sdkconfig.config(name).retries["mode"], "standard")
            self.assertNotIn("max_attempts", sdkconfig.config(name).retries)

    def test_fare_check_clients(self):
        w, p = self.wrapper, self.parser
        std = lambda n: {"total_max_attempts": n, "mode": "standard"}
        self.assertEqual(self.eff(w.make_client("ssm")), (2, 3, std(2)))
        self.assertEqual(self.eff(w.make_client("lambda")), (2, 3, std(1)))
        self.assertEqual(self.eff(w.subscriptions_table().meta.client), (2, 3, std(2)))
        self.assertEqual(self.eff(p.make_client("ssm")), (2, 3, std(2)))
        self.assertEqual(self.eff(p.make_client("dynamodb")), (2, 2, std(1)))         # limiter/cache: unchanged
        self.assertEqual(self.eff(p.make_client("sqs")), (2, 3, std(1)))              # #41: unchanged
        self.assertEqual(p._SUBSCRIPTIONS_CONFIG.retries, std(2))

    def test_notification_clients(self):
        n = self.notify
        std = lambda k: {"total_max_attempts": k, "mode": "standard"}
        self.assertEqual(self.eff(n._ssm), (2, 3, std(2)))
        self.assertEqual(self.eff(n._ddb.meta.client), (2, 2, std(2)))
        self.assertEqual(self.eff(n._subs.meta.client), (2, 3, std(2)))
        src = (AWS / "lambdas" / "flight-fare-notification-v2" / "handler.py").read_text(encoding="utf-8")
        self.assertIn('boto3.client("dynamodb", config=sdkconfig.config("ddb_notification_history"))', src)
        self.assertNotIn('boto3.client("dynamodb")', src)
        for f in ("flight-fare-check/wrapper.py", "flight-fare-check/parser.py", "flight-fare-notification-v2/handler.py"):
            text = (AWS / "lambdas" / f).read_text(encoding="utf-8")
            self.assertNotIn('boto3.client("ssm")', text, f)
            self.assertNotIn('boto3.resource("dynamodb")', text, f)

    def test_mirrors_identical_and_packaged(self):
        a = (AWS / "lambdas" / "flight-fare-check" / "farecheck" / "sdkconfig.py").read_bytes()
        b = (AWS / "lambdas" / "flight-fare-notification-v2" / "notify2" / "sdkconfig.py").read_bytes()
        self.assertEqual(a, b)
        import tempfile
        import zipfile
        for script, names in (("package_fare_check.py", ("farecheck/sdkconfig.py", "farecheck/fanout.py")),
                              ("package_notification_v2.py", ("notify2/sdkconfig.py",))):
            pkg = load(f"pkg_{script}", f"../scripts/{script}")
            with tempfile.TemporaryDirectory() as d:
                listing = zipfile.ZipFile(pkg.build(Path(d))["zip"]).namelist()
            for name in names:
                self.assertIn(name, listing)

    def test_planning_budgets(self):
        self.assertEqual(sdkconfig.planning_budget_s("ssm_read"), 11.0)
        self.assertEqual(sdkconfig.planning_budget_s("ssm_read", retry_after=True), 16.0)
        self.assertEqual(sdkconfig.planning_budget_s("ddb_notification_history"), 9.0)
        self.assertEqual(sdkconfig.planning_budget_s("lambda_invoke_event"), 5.0)


class ReadTimeoutTests(Base):
    def test_ssm_read_timeout_is_one_bounded_retry_then_fails(self):
        hook = Hook(sdkt.ReadTimeoutError(endpoint_url=SSM_URL), sdkt.ReadTimeoutError(endpoint_url=SSM_URL), json_response(SSM_URL, body={"Parameter": {"Value": "t"}}))
        client = self.hooked(self.wrapper.make_client("ssm"), "ssm", hook)
        with self.assertRaises(sdkt.ReadTimeoutError):
            effects.get_token("/flight/travelpayouts", lambda s: client)
        self.assertEqual(len(hook.sent), 2)
        self.assertEqual(len(self.sleeps), 1)
        self.assertLessEqual(self.sleeps[0], sdkconfig.MAX_RETRY_DELAY_S)

    def test_ssm_success_after_one_retry(self):
        hook = Hook(sdkt.ReadTimeoutError(endpoint_url=SSM_URL), json_response(SSM_URL, body={"Parameter": {"Value": "synthetic-token"}}))
        client = self.hooked(self.parser.make_client("ssm"), "ssm", hook)
        self.assertEqual(effects.get_token("/flight/travelpayouts", lambda s: client), "synthetic-token")
        self.assertEqual(len(hook.sent), 2)

    def test_subscription_scan_timeout_and_pagination(self):
        table = self.wrapper.subscriptions_table()
        hook = Hook(sdkt.timeout(), sdkt.timeout(), sdkt.ddb_response())
        self.hooked(table.meta.client, "dynamodb", hook)
        with self.assertRaises(sdkt.ReadTimeoutError):
            list(effects.TableReader(effects.ReadOnlyTable(table)).rows_without_email())
        self.assertEqual(len(hook.sent), 2)
        item = {"route": {"S": "TPE-TYO"}, "origin": {"S": "TPE"}, "destination": {"S": "TYO"}}
        page1 = sdkt.ddb_response(200, {"Items": [item], "Count": 1, "LastEvaluatedKey": {"email": {"S": "k"}, "route": {"S": "TPE-TYO"}}})
        page2 = sdkt.ddb_response(200, {"Items": [dict(item, route={"S": "TPE-OSA"})], "Count": 1})
        table = self.wrapper.subscriptions_table()
        hook = Hook(page1, sdkt.timeout(), page2)                # page 2 needs its one retry
        self.hooked(table.meta.client, "dynamodb", hook)
        rows = list(effects.TableReader(effects.ReadOnlyTable(table)).rows_without_email())
        self.assertEqual([r["route"] for r in rows], ["TPE-TYO", "TPE-OSA"])
        reqs = [json.loads(b) for b in hook.sent]
        self.assertNotIn("ExclusiveStartKey", reqs[0])
        self.assertEqual(reqs[1]["ExclusiveStartKey"], reqs[2]["ExclusiveStartKey"])
        for r in reqs:
            self.assertNotIn("email", r["ProjectionExpression"] + json.dumps(r.get("ExpressionAttributeNames")))


class InvokeTests(Base):
    """The wrapper's Lambda client: one attempt, every outcome classified, no duplicate attempt."""
    def invoker(self, *answers):
        self.hook = Hook(*answers)
        client = self.hooked(self.wrapper.make_client("lambda"), "lambda", self.hook)
        return effects.LambdaInvoker("flight-parser", lambda s: client, dry_run=False)

    def run_one(self, *answers):
        inv = self.invoker(*answers)
        return fanout.run([{"route": "TPE-TYO", "month": "2026-12"}], inv.invoke, log=lambda m: None)

    def test_confirmed_acceptance(self):
        out = self.run_one(sdkt.AWSResponse(LAMBDA_URL, 202, {"x-amzn-requestid": "synthetic"}, sdkt.Raw(b"")))
        self.assertEqual((out.accepted, out.complete, len(self.hook.sent)), (1, True, 1))
        req = json.loads(self.hook.sent[0])
        self.assertEqual(req, {"route": "TPE-TYO", "month": "2026-12"})

    def test_definite_rejections_are_not_retried(self):
        for resp, reason, fatal in ((lambda_error("TooManyRequestsException", 429), "lambda_throttled", False),
                                    (lambda_error("ResourceConflictException", 409), "lambda_not_ready", False),
                                    (sdkt.EndpointConnectionError(endpoint_url=LAMBDA_URL), "lambda_connection_failed", False),
                                    (lambda_error("ResourceNotFoundException", 404), "lambda_config_error", True),
                                    (lambda_error("AccessDeniedException", 403), "lambda_config_error", True)):
            with self.subTest(reason=reason, fatal=fatal):
                inv = self.invoker(resp, resp, resp)
                out = fanout.run([{"n": 1}, {"n": 2}], inv.invoke, log=lambda m: None)
                self.assertEqual(out.reasons.get(reason), 1 if fatal else 2)
                self.assertEqual(out.rejected, 1 if fatal else 2)
                self.assertEqual(out.not_attempted, 1 if fatal else 0)
                self.assertEqual(len(self.hook.sent), 1 if fatal else 2)          # one attempt per item
                self.assertEqual(self.sleeps, [])                                 # no SDK retry backoff

    def test_ambiguous_outcomes_are_never_retried_or_accepted(self):
        for resp, reason in ((sdkt.ReadTimeoutError(endpoint_url=LAMBDA_URL), "lambda_timeout"),
                             (lambda_error("ServiceException", 500), "lambda_service_error"),
                             (lambda_error("SomethingNew", 500), "lambda_unknown_error"),
                             (sdkt.AWSResponse(LAMBDA_URL, 200, {"x-amzn-requestid": "s"}, sdkt.Raw(b"")), "lambda_unconfirmed_response")):
            with self.subTest(reason=reason):
                out = self.run_one(resp, resp)
                self.assertEqual((out.accepted, out.ambiguous, out.reasons, len(self.hook.sent)), (0, 1, {reason: 1}, 1))

    def test_accepted_requires_status_202(self):
        self.assertTrue(fanout.accepted({"StatusCode": 202}))
        for r in (None, {}, {"StatusCode": 200}, {"StatusCode": "202"}, {"StatusCode": True}, [202], "202"):
            self.assertFalse(fanout.accepted(r))


class FanOutTests(unittest.TestCase):
    def test_remaining_time_boundaries(self):
        need = fanout.ATTEMPT_BUDGET_MS + fanout.SHUTDOWN_MARGIN_MS
        self.assertEqual(need, 11_000)
        calls = []
        out = fanout.run([1, 2], lambda p: calls.append(p) or {"StatusCode": 202}, remaining_ms=lambda: need - 1, log=lambda m: None)
        self.assertEqual((calls, out.not_attempted, out.reasons), ([], 2, {"not_attempted_no_time": 2}))
        out = fanout.run([1, 2], lambda p: calls.append(p) or {"StatusCode": 202}, remaining_ms=lambda: need, log=lambda m: None)
        self.assertEqual((calls, out.accepted), ([1, 2], 2))

    def test_shrinking_budget_stops_cleanly(self):
        clock = {"left": 30_000}
        def invoke(p):
            clock["left"] -= fanout.ATTEMPT_BUDGET_MS
            raise ReadTimeoutError()
        out = fanout.run(list(range(10)), invoke, remaining_ms=lambda: clock["left"], log=lambda m: None)
        c = out.counters()
        self.assertEqual(c["items_total"], c["invoke_accepted"] + c["invoke_rejected"] + c["invoke_ambiguous"]
                         + c["invoke_not_attempted"])
        self.assertEqual((out.accepted, out.ambiguous), (0, 4))
        self.assertGreater(out.not_attempted, 0)

    def test_run_wrapper_continues_past_one_failure_and_raises_after(self):
        fc = importlib.import_module(f"{__package__}.test_m14_fare_check" if __package__ else "test_m14_fare_check")
        sent = []
        def invoke(p):
            sent.append(p)
            if len(sent) == 2:
                raise ReadTimeoutError()
            return {"StatusCode": 202}
        inv = type("Inv", (), {"invoke": staticmethod(invoke)})()
        rows = fc.BOUNDARY_ROWS
        logs = []
        with self.assertRaises(fanout.FanOutIncomplete) as e:
            runner.run_wrapper(settings=fc.settings(), catalog=fc.CATALOG, reader=effects.ListReader(rows), now=fc.BEFORE,
                               invoker=inv, log=logs.append)
        self.assertGreater(len(sent), 2)                      # later items still invoked
        record = fanout.parse_recovery_message(str(e.exception))   # B3 Stage 0-C recovery record
        self.assertEqual(record["counters"]["invoke_ambiguous"], 1)
        self.assertEqual(record["counters"]["reasons"], {"lambda_timeout": 1})
        self.assertTrue(fanout.reconstruct(record)["exact"])
        summary = [x for x in logs if x.startswith("fan-out incomplete:")]
        self.assertEqual(len(summary), 1)
        self.assertIn("invoke_ambiguous=1", summary[0])
        self.assertIn("lambda_timeout:1", summary[0])
        self.assertNotIn("fan-out incomplete", str(e.exception))   # metric filter counts the log line once
        for x in logs + [str(e.exception)]:
            self.assertNotIn("@", x)

    def test_dry_run_violation_propagates_and_dry_run_never_invokes(self):
        def refuse(p):
            raise effects.DryRunViolation("x")
        with self.assertRaises(effects.DryRunViolation):
            fanout.run([1], refuse, reraise=(effects.DryRunViolation,), log=lambda m: None)
        with self.assertRaises(effects.DryRunViolation):
            effects.LambdaInvoker("flight-parser", lambda s: None, dry_run=True)


@unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
class HistoryRetrySafetyTests(dedup.Base):
    """A lost acknowledgement followed by the SDK's one retry: the write is applied, then the
    identical request is sent again. Replayed on DynamoDB Local (real condition semantics)."""

    class Replay:
        """Proxy: the `nth` call of `method` is applied and then sent again (the SDK retry)."""
        def __init__(self, target, method, nth=1):
            self.target, self.method, self.nth, self.calls = target, method, nth, 0

        def __getattr__(self, name):
            fn = getattr(self.target, name)
            if name != self.method:
                return fn
            def call(*a, **kw):
                self.calls += 1
                if self.calls != self.nth:
                    return fn(*a, **kw)
                fn(*a, **kw)                                   # applied; acknowledgement lost
                return fn(*a, **kw)                            # the SDK's identical retry
            return call

    def deps_with(self, table_method=None, nth=1, client_method=None):
        d = self.deps()
        h = d.history
        table = self.Replay(h.table, table_method, nth) if table_method else h.table
        client = self.Replay(h.client, client_method, nth) if client_method else h.client
        h2 = type(h)(table, client, h.name)
        import dataclasses
        return dataclasses.replace(d, history=h2)

    def log_rows(self):
        return [i for i in self.items() if i["sent_at"] != "STATE" and "event_id" in i]     # v2 log rows

    def test_claim_lost_ack_waits_then_sends_once(self):
        m = dedup.msg()
        d = self.deps_with("update_item", nth=1)               # the claim
        from notify2 import service
        with self.assertRaises(service.Retry):
            self.run_msg(m, dedup.NOW, d=d)
        self.assertEqual(self.resend.deliveries, [])
        st = self.state()
        self.assertIsNotNone(st.get("claim_event"))            # held by our own attempt, not doubled
        later = dedup.NOW + timedelta(seconds=self.deps().settings.claim_seconds + 1)
        self.assertEqual(self.run_msg(m, later), "sent")
        self.assertEqual((len(self.resend.deliveries), len(self.log_rows())), (1, 1))

    def test_pin_target_lost_ack_is_idempotent(self):
        d = self.deps_with("update_item", nth=2)               # claim, then pin_target
        self.assertEqual(self.run_msg(dedup.msg(), dedup.NOW, d=d), "sent")
        self.assertEqual((len(self.resend.deliveries), len(self.log_rows())), (1, 1))
        self.assertIsNone(self.state().get("claim_event"))

    def test_commit_transaction_retried_without_token_still_records_one_send(self):
        """Worst case (a retry WITHOUT the ClientRequestToken): the second transaction finds the
        claim gone, the fallback path records the send idempotently. One email, one log row."""
        d = self.deps_with(client_method="transact_write_items")
        r = self.run_msg(dedup.msg(), dedup.NOW, delivery="delivery-1", d=d)
        self.assertTrue(r.startswith("sent"), r)
        self.assertEqual((len(self.resend.deliveries), len(self.log_rows())), (1, 1))
        self.assertEqual(self.state()["last_price"], 8000)
        self.assertEqual(self.run_msg(dedup.msg(), dedup.NOW + timedelta(minutes=1), delivery="delivery-1"),
                         "skipped:duplicate_event")                    # the SQS redelivery of that message

    def test_release_lost_ack_is_idempotent(self):
        h = self.deps().history
        pk, eid = "stream-pk-synthetic", "event-synthetic"
        h.claim(pk, None, eid, dedup.NOW, 120)
        replay = type(h)(self.Replay(h.table, "update_item"), h.client, h.name)
        replay.release(pk, eid)                                # applied + identical retry: no error
        self.assertNotIn("claim_event", h.state(pk))


class TransactTokenTests(Base):
    def test_sdk_retry_reuses_the_client_request_token(self):
        """botocore fills ClientRequestToken once per call (before-parameter-build) and resends it
        on its retry, so DynamoDB treats the retried transaction as the same request."""
        ok = sdkt.ddb_response(200, {})
        hook = Hook(sdkt.timeout(), ok)
        with mock.patch.dict(os.environ, sdkt.ENV):
            client = self.hooked(sdkt.boto3.client("dynamodb", config=sdkconfig.config("ddb_notification_history")),
                                 "dynamodb", hook)
        client.transact_write_items(TransactItems=[{"Put": {"TableName": "notification_history",
                                                            "Item": {"pk": {"S": "p"}, "sent_at": {"S": "t"}}}}])
        t1, t2 = (json.loads(b)["ClientRequestToken"] for b in hook.sent)
        self.assertEqual(t1, t2)
        self.assertRegex(t1, r"^[0-9a-f-]{36}$")


if __name__ == "__main__":
    unittest.main()
