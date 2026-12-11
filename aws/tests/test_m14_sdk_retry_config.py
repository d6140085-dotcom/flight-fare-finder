"""B6-3D: the parser's DynamoDB and SQS clients make exactly ONE SDK HTTP attempt per call.

Uses the real boto3/botocore client stack built by parser.make_client (actual config
normalisation, signing, retry handler and error parsing). The HTTP layer is short-circuited with
a `before-send` hook that counts every attempt and returns a canned response or raises a
botocore transport error, so nothing leaves the machine. Credentials and values are synthetic.

Run: python3 -m unittest aws/tests/test_m14_sdk_retry_config.py
"""
import importlib
import importlib.util
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
cachet = importlib.import_module(f"{__package__}.test_m14_partner_cache" if __package__ else "test_m14_partner_cache")


def _sdk_names():
    return [n for n in sys.modules if n.split(".")[0] in ("boto3", "botocore")]


def _is_real(module):
    return isinstance(module, types.ModuleType) and isinstance(getattr(module, "__file__", None), str)


def real_sdk():
    """Other test modules may replace boto3/botocore in sys.modules with stubs (MagicMocks).
    Remove the stubs, import the real packages, and return what was removed so it can be put
    back afterwards."""
    stubs = {n: sys.modules[n] for n in _sdk_names() if not _is_real(sys.modules[n])}
    for n in stubs:
        del sys.modules[n]
    importlib.import_module("boto3")
    return stubs


boto3 = AWSResponse = Config = ClientError = EndpointConnectionError = ReadTimeoutError = None


def _bind_sdk():
    """Bind the SDK names used below to the modules currently in sys.modules (after real_sdk)."""
    global boto3, AWSResponse, Config, ClientError, EndpointConnectionError, ReadTimeoutError
    boto3 = importlib.import_module("boto3")
    AWSResponse = importlib.import_module("botocore.awsrequest").AWSResponse
    Config = importlib.import_module("botocore.config").Config
    exc = importlib.import_module("botocore.exceptions")
    ClientError, EndpointConnectionError, ReadTimeoutError = exc.ClientError, exc.EndpointConnectionError, exc.ReadTimeoutError

from farecheck import linkcache, ratelimit  # noqa: E402

ENV = {"AWS_ACCESS_KEY_ID": "AKIASYNTHETICTEST000", "AWS_SECRET_ACCESS_KEY": "synthetic-secret-not-real",
       "AWS_DEFAULT_REGION": "ap-southeast-2", "AWS_EC2_METADATA_DISABLED": "true"}
DDB_URL = "https://dynamodb.ap-southeast-2.amazonaws.com/"
TABLE = "partner_link_state"
MARKER = cachet.MARKER


def load_parser():
    path = HERE.parent / "lambdas" / "flight-fare-check" / "parser.py"
    spec = importlib.util.spec_from_file_location("farecheck_parser_sdk_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Raw:
    def __init__(self, body):
        self.body = body

    def stream(self, **kw):
        yield self.body


def ddb_response(status=200, body=None):
    return AWSResponse(DDB_URL, status, {"content-type": "application/x-amz-json-1.0",
                                         "x-amzn-requestid": "synthetic"}, Raw(json.dumps(body or {}).encode()))


def ddb_error(code, status=400, **extra):
    return ddb_response(status, {"__type": f"com.amazonaws.dynamodb.v20120810#{code}", "message": "synthetic", **extra})


class Wire:
    """before-send hook: records (operation, parsed JSON body) per HTTP attempt and answers from
    `answers[operation]`, a list consumed in order (an exception is raised, a response returned)."""
    def __init__(self, **answers):
        self.answers, self.sent = {k: list(v) for k, v in answers.items()}, []

    def __call__(self, request, **kw):
        target = request.headers.get("X-Amz-Target", b"")
        op = (target.decode() if isinstance(target, bytes) else target).split(".")[-1]
        self.sent.append((op, json.loads(request.body or b"{}")))
        answer = self.answers[op].pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def count(self, op):
        return sum(1 for o, _ in self.sent if o == op)


def timeout():
    return ReadTimeoutError(endpoint_url=DDB_URL)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._stubs = real_sdk()
        _bind_sdk()                                 # the exact objects the parser will see
        cls.parser = load_parser()
        assert cls.parser.boto3 is boto3 and _is_real(cls.parser.boto3), "parser must use the real boto3"

    @classmethod
    def tearDownClass(cls):
        sys.modules.update(cls._stubs)              # restore other modules' stubs

    def setUp(self):
        p = mock.patch.dict(os.environ, ENV)
        p.start()
        self.addCleanup(p.stop)
        for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN", "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"):
            os.environ.pop(var, None)
        s = mock.patch("time.sleep", side_effect=AssertionError("an SDK retry backoff happened"))
        s.start()
        self.addCleanup(s.stop)

    def client(self, wire, service="dynamodb", config=None):
        self.assertIs(self.parser.boto3, boto3)
        c = boto3.client(service, config=config) if config else self.parser.make_client(service)
        self.assertEqual(type(c).__module__, "botocore.client")         # a real client, not a stub
        # first: an earlier test module's moto mock may still hook before-send; ours answers first
        c.meta.events.register_first(f"before-send.{service}", wire)
        return c


class NormalisationTests(Base):
    def test_effective_total_attempts(self):
        ddb, sqs = self.parser.make_client("dynamodb"), self.parser.make_client("sqs")
        self.assertEqual(ddb.meta.config.retries, {"total_max_attempts": 1, "mode": "standard"})
        self.assertEqual(sqs.meta.config.retries, {"total_max_attempts": 1, "mode": "standard"})
        self.assertEqual((ddb.meta.config.connect_timeout, ddb.meta.config.read_timeout), (2, 2))
        self.assertEqual((sqs.meta.config.connect_timeout, sqs.meta.config.read_timeout), (2, 3))

    def test_the_old_key_meant_one_retry(self):
        """Documents the corrected bug with botocore's own normalisation and a real retry."""
        old = Config(connect_timeout=2, read_timeout=2, retries={"max_attempts": 1, "mode": "standard"})
        self.assertEqual(boto3.client("dynamodb", config=old).meta.config.retries,
                         {"total_max_attempts": 2, "mode": "standard"})
        wire = Wire(GetItem=[timeout(), timeout()])
        with mock.patch("time.sleep"), self.assertRaises(ReadTimeoutError):
            self.client(wire, config=old).get_item(TableName=TABLE, Key={"pk": {"S": "link#x"}})
        self.assertEqual(wire.count("GetItem"), 2)                     # the hidden second attempt


class NoHiddenRetryTests(Base):
    """Every transient failure that standard mode would retry reaches the caller after ONE send."""
    CASES = {
        "read timeout": lambda: timeout(),
        "connection failure": lambda: EndpointConnectionError(endpoint_url=DDB_URL),
        "throttling": lambda: ddb_error("ProvisionedThroughputExceededException"),
        "throttling (generic)": lambda: ddb_error("ThrottlingException"),
        "internal error": lambda: ddb_error("InternalServerError", status=500),
        "service unavailable": lambda: ddb_error("ServiceUnavailable", status=503),
    }

    def test_one_attempt_for_each_operation(self):
        calls = {
            "UpdateItem": lambda c: c.update_item(TableName=TABLE, Key={"pk": {"S": "rate#x#1"}},
                                                  UpdateExpression="ADD n :one", ExpressionAttributeValues={":one": {"N": "1"}}),
            "GetItem": lambda c: c.get_item(TableName=TABLE, Key={"pk": {"S": "link#x"}}, ConsistentRead=True),
            "PutItem": lambda c: c.put_item(TableName=TABLE, Item={"pk": {"S": "link#x"}},
                                            ConditionExpression="attribute_not_exists(pk)"),
        }
        for op, call in calls.items():
            for name, make in self.CASES.items():
                with self.subTest(op=op, case=name):
                    wire = Wire(**{op: [make(), ddb_response()]})          # a 2nd answer would succeed
                    with self.assertRaises((ReadTimeoutError, EndpointConnectionError, ClientError)):
                        call(self.client(wire))
                    self.assertEqual(len(wire.sent), 1)


class RateLimiterTests(Base):
    def limiter(self, wire):
        return ratelimit.RateLimiter(self.client(wire), TABLE, MARKER, 30)

    def test_unknown_update_outcome_fails_closed_with_one_attempt(self):
        for exc, reason in ((timeout(), "rate_acquire_unknown"),
                            (ddb_error("InternalServerError", status=500), "rate_acquire_unknown"),
                            (ddb_error("ProvisionedThroughputExceededException"), "rate_store_unavailable"),
                            (EndpointConnectionError(endpoint_url=DDB_URL), "rate_store_unavailable")):
            with self.subTest(reason=reason, exc=type(exc).__name__):
                wire = Wire(UpdateItem=[exc, ddb_response()])
                with self.assertRaises(ratelimit.RateLimitDenied) as e:
                    self.limiter(wire).acquire()
                self.assertEqual((e.exception.reason, wire.count("UpdateItem")), (reason, 1))

    def test_one_permit_is_one_atomic_conditional_update(self):
        wire = Wire(UpdateItem=[ddb_response()])
        permit = self.limiter(wire).acquire()
        self.assertIsInstance(permit, ratelimit.Permit)
        ((op, body),) = wire.sent
        cond, vals = ratelimit.condition(30)
        self.assertEqual(body["ConditionExpression"], cond)              # unchanged counter logic
        self.assertTrue(body["Key"]["pk"]["S"].startswith("rate#") and MARKER not in body["Key"]["pk"]["S"])
        self.assertEqual(body["UpdateExpression"], "ADD n :one SET expires_at = if_not_exists(expires_at, :expiry)")
        self.assertEqual(body["ReturnValuesOnConditionCheckFailure"], "ALL_OLD")

    def test_exhausted_budget_is_still_classified_from_all_old(self):
        wire = Wire(UpdateItem=[ddb_error("ConditionalCheckFailedException", Item={"pk": {"S": "rate#x"}, "n": {"N": "30"}})])
        with self.assertRaises(ratelimit.RateLimitDenied) as e:
            self.limiter(wire).acquire()
        self.assertEqual((e.exception.reason, len(wire.sent)), ("rate_budget_exhausted", 1))


class CacheTests(Base):
    def cache(self, wire, rev="rev-synthetic"):
        return linkcache.LinkCache(self.client(wire), TABLE, wall=lambda: cachet.NOW, new_rev=lambda: rev)

    def test_unknown_write_reads_back_once_and_fails_closed(self):
        wire = Wire(GetItem=[ddb_response(), ddb_response()], PutItem=[timeout(), ddb_response()])
        c = self.cache(wire)
        hit, prev = c.lookup(cachet.request())
        self.assertEqual((hit, prev), (None, None))
        with self.assertRaises(linkcache.CacheError) as e:
            c.store(cachet.request(), cachet.link(), prev)
        self.assertEqual(e.exception.reason, "cache_write_unknown")
        self.assertEqual((wire.count("PutItem"), wire.count("GetItem")), (1, 2))
        for op, body in wire.sent:
            if op == "GetItem":
                self.assertIs(body["ConsistentRead"], True)

    def test_unknown_write_that_was_applied_is_confirmed_by_the_read_back(self):
        ours = cachet.record(rev={"S": "rev-synthetic"})
        wire = Wire(GetItem=[ddb_response(), ddb_response(200, {"Item": ours})], PutItem=[timeout()])
        c = self.cache(wire)
        _, prev = c.lookup(cachet.request())
        self.assertEqual(c.store(cachet.request(), cachet.link("123"), prev), cachet.link("123"))
        self.assertEqual(wire.count("PutItem"), 1)

    def test_conditional_writes_are_sent_once_and_first_writer_wins(self):
        winner = cachet.record("789", rev={"S": "winner"})
        wire = Wire(GetItem=[ddb_response()],
                    PutItem=[ddb_error("ConditionalCheckFailedException", Item=winner)])
        c = self.cache(wire)
        _, prev = c.lookup(cachet.request())
        self.assertEqual(c.store(cachet.request(), cachet.link("456"), prev), cachet.link("789"))
        put = [b for o, b in wire.sent if o == "PutItem"]
        self.assertEqual(len(put), 1)
        self.assertEqual((put[0]["ConditionExpression"], put[0]["ReturnValuesOnConditionCheckFailure"]),
                         ("attribute_not_exists(pk)", "ALL_OLD"))

    def test_cas_replacement_condition_is_unchanged(self):
        old = cachet.record(expires_at={"N": "1"}, rev={"S": "old-rev"})
        wire = Wire(GetItem=[ddb_response(200, {"Item": old})], PutItem=[ddb_response()])
        c = self.cache(wire)
        _, prev = c.lookup(cachet.request())
        self.assertEqual(c.store(cachet.request(), cachet.link("456"), prev), cachet.link("456"))
        put = [b for o, b in wire.sent if o == "PutItem"][0]
        self.assertEqual((put["ConditionExpression"], put["ExpressionAttributeValues"]),
                         ("rev = :old", {":old": {"S": "old-rev"}}))


if __name__ == "__main__":
    unittest.main()
