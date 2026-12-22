"""B3 Stage 0-C review fixes (PR #45): artifact provenance gate, complete wrapper recovery record,
fare-queue import contract, plus cross-stack and CloudFormation-Rules checks.

Offline only: synthetic account 123456789012, synthetic read-back JSON shaped like AWS CLI output,
no AWS API call (deploy_verify never imports boto3).

Run: python3 -m unittest aws/tests/test_m14_b3_stage0c_review.py
"""
import copy
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
for p in (AWS / "stacks", AWS / "scripts", AWS / "lambdas" / "flight-fare-check", HERE):
    sys.path.insert(0, str(p))
import build_b3_stage0c as b3  # noqa: E402
import collect_runtime_attestation as cra  # noqa: E402
import deploy_verify as dv  # noqa: E402
from farecheck import fanout  # noqa: E402

ACCT = "123456789012"
SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "f" * 40
SUPA = ("https://synthetic-ref.supabase.co", "sb_publishable_synthetic")
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def synthetic_keys(n):
    """n distinct keys in the real format ORIG-DEST#YYYY-MM (sorted, like workitems.build)."""
    out = []
    for i in range(n):
        o = LETTERS[i % 26] + LETTERS[(i // 26) % 26] + "X"
        out.append(f"TPE-{o}#{2027 + i // 300}-{(i % 12) + 1:02d}")
    return sorted(out)


class Timeout(Exception):
    pass


Timeout.__name__ = "ReadTimeoutError"


class Throttle(Exception):
    response = {"Error": {"Code": "TooManyRequestsException"}}


def mixed_run(n, time_left_after=None):
    """Fan out n items: every 7th throttled (rejected), every 11th timed out (ambiguous), the
    rest accepted; optionally the time budget runs out after `time_left_after` items."""
    keys = synthetic_keys(n)
    calls = {"i": 0}

    def invoke(p):
        i = calls["i"]
        calls["i"] += 1
        if i % 7 == 3:
            raise Throttle()
        if i % 11 == 5:
            raise Timeout()
        return {"StatusCode": 202}
    state = {"n": 0}

    def remaining():
        state["n"] += 1
        return 1_000 if time_left_after is not None and state["n"] > time_left_after else 600_000
    logs = []
    out = fanout.run([{} for _ in keys], invoke, keys=keys, remaining_ms=remaining, log=logs.append)
    return keys, out, logs


def invocation_record(message):
    """What Lambda sends to the OnFailure SQS destination (shape per the Lambda developer guide):
    the original request payload (here the EventBridge schedule event) and the function error."""
    return {"version": "1.0", "timestamp": "2026-12-21T00:00:05.000Z",
            "requestContext": {"requestId": "00000000-0000-0000-0000-000000000000",
                               "functionArn": f"arn:aws:lambda:ap-southeast-2:{ACCT}:function:flight-parser-wrapper:$LATEST",
                               "condition": "RetriesExhausted", "approximateInvokeCount": 1},
            "requestPayload": {"version": "0", "detail-type": "Scheduled Event", "source": "aws.events",
                               "time": "2026-12-21T00:00:00Z", "detail": {}},
            "responseContext": {"statusCode": 200, "executedVersion": "$LATEST", "functionError": "Unhandled"},
            "responsePayload": {"errorMessage": message, "errorType": "FanOutIncomplete", "stackTrace": []}}


# ================================================================================================
class WrapperRecoveryRecordTests(unittest.TestCase):
    def check_complete(self, n, **kw):
        keys, out, logs = mixed_run(n, **kw)
        self.assertFalse(out.complete)
        msg = fanout.recovery_message(out.recovery_record(as_of="2026-12-21T00:00:00Z",
                                                          window={"windows": 1, "window": 0}, intended=keys))
        self.assertLessEqual(len(msg.encode()), fanout.RECOVERY_MAX_BYTES)
        dest = json.loads(json.dumps(invocation_record(msg)))            # through the SQS destination
        self.assertLess(len(json.dumps(dest).encode()), 256 * 1024)        # also fits the smallest (SNS) limit
        rec = fanout.parse_recovery_message(dest["responsePayload"]["errorMessage"])
        r = fanout.reconstruct(rec)
        self.assertTrue(r["exact"], r["problems"])
        self.assertEqual(r["intended"], sorted(keys))                     # the exact intended set
        self.assertEqual(sum(len(v) for v in r["by_class"].values()), n)
        for c, counter in (("accepted", out.accepted), ("rejected", out.rejected), ("ambiguous", out.ambiguous),
                           ("not_attempted", out.not_attempted)):
            self.assertEqual(len(r["by_class"][c]), counter)
        self.assertNotIn("fan-out incomplete", msg)                         # metric filter counts the log line only
        self.assertNotIn("@", msg)
        return out, r, logs

    def test_100_items(self):
        out, r, _ = self.check_complete(100)
        self.assertEqual((out.rejected, out.ambiguous), (14, 8))   # i=38 is both: throttle wins

    def test_300_items_with_time_budget_exhausted(self):
        out, r, _ = self.check_complete(300, time_left_after=200)
        self.assertEqual(out.not_attempted, 100)
        self.assertEqual(r["by_class"]["not_attempted"], synthetic_keys(300)[200:])

    def test_500_items_the_template_cap(self):
        self.assertEqual(b3.fetch_prices_target(ACCT)["Resources"]["Wrapper"]["Properties"]["Environment"]["Variables"]
                         ["MAX_WORK_ITEMS"], "500")
        out, r, logs = self.check_complete(500)
        self.assertGreater(len(r["by_class"]["rejected"]), fanout.MAX_LOG_KEYS)   # more than the log shows
        self.assertTrue(out.item_summary().count("more") >= 1)               # the log summary is capped ...
        self.assertEqual(len(r["by_class"]["rejected"]), out.rejected)      # ... the record is not

    def test_ambiguous_items_are_never_a_replay_list(self):
        _, r, _ = self.check_complete(100)
        self.assertNotIn("replay", json.dumps(r))                           # reconstruct only reports
        self.assertFalse(hasattr(fanout, "replay"))
        self.assertTrue(r["by_class"]["ambiguous"])

    def test_oversize_record_says_it_is_not_complete(self):
        keys = [f"K{i:04d}-" + "Z" * 200 for i in range(500)]
        out = fanout.Outcome(total=500, accepted=400, rejected=100)
        out.items.update(accepted=keys[:400], rejected=keys[400:])
        rec = out.recovery_record(as_of="t", intended=keys)
        msg = fanout.recovery_message(rec, max_bytes=40 * 1024)
        self.assertLessEqual(len(msg.encode()), 40 * 1024)
        parsed = fanout.parse_recovery_message(msg)
        self.assertFalse(parsed["complete"])
        self.assertEqual(parsed["omitted"], ["accepted"])
        r = fanout.reconstruct(parsed)
        self.assertFalse(r["exact"])
        self.assertIsNone(r["intended"])
        self.assertEqual(parsed["intended_count"], 500)                     # what is missing is still visible

    def test_truncation_is_explicit(self):
        keys = [f"K{i:04d}-" + "Z" * 400 for i in range(300)]
        out = fanout.Outcome(total=300, rejected=300)
        out.items["rejected"] = keys
        parsed = fanout.parse_recovery_message(fanout.recovery_message(out.recovery_record(as_of="t"), max_bytes=20_000))
        self.assertTrue(parsed["truncated"])
        self.assertLess(parsed["listed_counts"]["rejected"], 300)
        self.assertFalse(fanout.reconstruct(parsed)["exact"])

    def test_tampered_or_foreign_messages(self):
        _, out, _ = mixed_run(20)
        rec = out.recovery_record(as_of="t")
        bad = copy.deepcopy(rec)
        bad["items"]["accepted"].pop()
        self.assertFalse(fanout.reconstruct(bad)["exact"])
        dup = copy.deepcopy(rec)
        dup["items"]["rejected"].append(dup["items"]["accepted"][0])
        self.assertFalse(fanout.reconstruct(dup)["exact"])
        for foreign in ("Task timed out after 300.00 seconds", "RequestId: x Error: Runtime exited", None,
                        fanout.RECOVERY_PREFIX + "{not json", fanout.RECOVERY_PREFIX + '{"kind":"other","v":1}'):
            self.assertIsNone(fanout.parse_recovery_message(foreign))

    def test_runner_logs_full_intended_set_before_fan_out(self):
        import importlib
        fc = importlib.import_module("test_m14_fare_check")
        from farecheck import effects, runner

        def invoke(p):
            raise Throttle()
        inv = type("Inv", (), {"invoke": staticmethod(invoke)})()
        logs = []
        with self.assertRaises(fanout.FanOutIncomplete) as e:
            runner.run_wrapper(settings=fc.settings(), catalog=fc.CATALOG, reader=effects.ListReader(fc.BOUNDARY_ROWS),
                               now=fc.BEFORE, invoker=inv, log=logs.append)
        start = [x for x in logs if x.startswith("fan-out start ")]
        self.assertEqual(len(start), 1)
        self.assertLess(logs.index(start[0]), min(i for i, x in enumerate(logs) if x.startswith("fan-out: item")))
        logged_keys = start[0].split(" keys=")[1].split(",")
        rec = fanout.parse_recovery_message(str(e.exception))
        self.assertEqual(sorted(logged_keys), fanout.reconstruct(rec)["intended"])
        self.assertIn(f"intended_sha256={rec['intended_sha256']}", start[0])
        self.assertTrue(all(any(k in x for x in logs if x.startswith("fan-out: item")) for k in logged_keys))


# ================================================================================================
def manifest():
    with tempfile.TemporaryDirectory() as d:
        return dv.build_manifest(SHA, Path(d))


MANIFEST = manifest()


NOW = datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)
LAST_MODIFIED = "2026-12-22T01:50:00.000+0000"
REVISION = "00000000-aaaa-bbbb-cccc-000000000001"


def fn_config(name, code_sha):
    spec = dv.function_spec(ACCT)[name]
    return {"FunctionName": name, "FunctionArn": f"arn:aws:lambda:ap-southeast-2:{ACCT}:function:{name}",
            "Runtime": "python3.12", "PackageType": "Zip", "State": "Active", "LastUpdateStatus": "Successful",
            "Version": "$LATEST", "CodeSha256": code_sha, "Architectures": ["x86_64"], "RevisionId": REVISION,
            "LastModified": LAST_MODIFIED, **spec}


def live_env(stage, fn):
    """The environment a correct deployment has (the template rendered with the stage's values)."""
    return {k: ("" if v is dv.EMPTY else v) for k, v in dv.runtime_contract(stage, ACCT)[fn].items()
            if not (v is dv.EMPTY and k in ("TP_MARKER", "TP_TRS"))}


class FakeLambda:
    def __init__(self, config, environment):
        self.config, self.environment, self.calls = config, environment, []

    def get_function_configuration(self, **kw):
        self.calls.append(kw)
        return dict(copy.deepcopy(self.config), Environment=copy.deepcopy(self.environment),
                    ResponseMetadata={"RequestId": "11111111-0000-0000-0000-000000000001", "HTTPStatusCode": 200})


class FakeSts:
    def __init__(self, account=ACCT):
        self.account = account

    def get_caller_identity(self):
        return {"Account": self.account, "Arn": f"arn:aws:iam::{self.account}:user/synthetic-reviewer"}


def attest(stage, fn, code_sha, env=None, environment=None, read_at=NOW - timedelta(seconds=60), account=ACCT,
           config=None, digest=None):
    environment = environment if environment is not None else {"Variables": env if env is not None else live_env(stage, fn)}
    lam = FakeLambda(config or fn_config(fn, code_sha), environment)
    att = cra.collect(lambda_client=lam, sts_client=FakeSts(account), function=fn, stage=stage, reviewed_git_sha=SHA,
                      expected_canary_digest=digest, clock=lambda: read_at)
    assert lam.calls == [{"FunctionName": fn}]
    return att


def stack(**params):
    return {"StackName": "s", "StackStatus": "UPDATE_COMPLETE",
            "Parameters": [{"ParameterKey": k, "ParameterValue": v} for k, v in params.items()]}


def mapping(state, uuid="11111111-2222-3333-4444-555555555555"):
    return {"UUID": uuid, "State": state, "EventSourceArn": f"arn:aws:sqs:ap-southeast-2:{ACCT}:flight-fare-queue",
            "FunctionArn": f"arn:aws:lambda:ap-southeast-2:{ACCT}:function:flight-fare-notification", "BatchSize": 5}


def rule(state="DISABLED"):
    return {"Name": "flight-price-check", "State": state,
            "Arn": f"arn:aws:events:ap-southeast-2:{ACCT}:rule/flight-price-check"}


def queue(visibility="360", max_receive=5):
    return {"Attributes": {"QueueArn": f"arn:aws:sqs:ap-southeast-2:{ACCT}:flight-fare-queue",
                           "VisibilityTimeout": visibility,
                           "RedrivePolicy": json.dumps({"deadLetterTargetArn":
                                                        f"arn:aws:sqs:ap-southeast-2:{ACCT}:flight-fare-queue-dlq",
                                                        "maxReceiveCount": max_receive})}}


UUID = "11111111-2222-3333-4444-555555555555"
FC = MANIFEST["artifacts"]["fare-check"]["code_sha256"]
NC = MANIFEST["artifacts"]["notification"]["code_sha256"]
N = "flight-fare-notification"
NSTACK = dict(ArtifactGitSha=SHA, ExpectedCodeSha256=NC, TriggerState="DISABLED", VerifiedCodeSha256="",
              AffiliateLinkMode="disabled", DeliveryScope="disabled")
FSTACK = dict(ArtifactGitSha=SHA, ExpectedCodeSha256=FC, FarecheckMode="dry_run", ScheduleState="DISABLED",
              AffiliateLinkMode="disabled", DeliveryScope="disabled", NotifyMessageVersion="1")


def pre_enable(**over):
    kw = dict(stage="notification-pre-enable", manifest=MANIFEST, reviewed_git_sha=SHA, account=ACCT,
              functions={N: fn_config(N, NC)}, stack=stack(**NSTACK),
              attestations={N: attest("notification-pre-enable", N, NC)},
              mapping=mapping("Disabled"), mapping_uuid=UUID, rule=rule(), queue=queue(), now=NOW)
    kw.update(over)
    return dv.verify_functions(**kw)


def fetch_prices(**over):
    kw = dict(stage="fetch-prices", manifest=MANIFEST, reviewed_git_sha=SHA, account=ACCT,
              functions={"flight-parser": fn_config("flight-parser", FC),
                         "flight-parser-wrapper": fn_config("flight-parser-wrapper", FC)},
              attestations={"flight-parser": attest("fetch-prices", "flight-parser", FC),
                            "flight-parser-wrapper": attest("fetch-prices", "flight-parser-wrapper", FC)},
              stack=stack(**FSTACK), mapping=mapping("Disabled"), mapping_uuid=UUID, rule=rule(), now=NOW)
    kw.update(over)
    return dv.verify_functions(**kw)


def stage6_active():
    return mock.patch.dict(dv.STAGES["notification-post-enable"], {"active": True})


class ArtifactProvenanceTests(unittest.TestCase):
    def test_manifest_is_bound_to_the_commit_and_reproducible(self):
        again = manifest()
        self.assertEqual(MANIFEST, again)
        self.assertEqual(MANIFEST["git_sha"], SHA)
        self.assertEqual(MANIFEST["artifacts"]["fare-check"]["s3_key"], f"artifacts/flight-fare-check/{SHA}.zip")
        for a in MANIFEST["artifacts"].values():
            self.assertTrue(re.match(b3.CODE_SHA_RE, a["code_sha256"]))
        self.assertNotIn("zip", json.dumps(MANIFEST).replace(".zip", ""))     # no local paths, no timestamps
        with self.assertRaises(ValueError):
            dv.build_manifest("HEAD", Path(tempfile.gettempdir()))

    def test_pre_enable_passes_and_yields_observed_hash_only(self):
        rep = pre_enable()
        self.assertTrue(rep["ok"], rep["failures"])
        self.assertNotIn("enable_parameters", rep)                      # Stage 6 is not active
        with stage6_active():
            rep = pre_enable()
        self.assertEqual(rep["enable_parameters"], {"TriggerState": "ENABLED", "VerifiedCodeSha256": NC,
                                                    "ArtifactGitSha": SHA, "ExpectedCodeSha256": NC})

    def test_every_mismatch_fails_closed(self):
        wrong = "B" * 43 + "="
        cases = {
            "wrong live code": dict(functions={N: fn_config(N, wrong)}, attestations={N: attest(
                "notification-pre-enable", N, wrong)}),
            "missing live code": dict(functions={N: {k: v for k, v in fn_config(N, NC).items() if k != "CodeSha256"}}),
            "no read-back": dict(functions={}),
            "manifest of another commit": dict(reviewed_git_sha=OTHER_SHA),
            "typed expected hash differs": dict(stack=stack(**dict(NSTACK, ExpectedCodeSha256=wrong))),
            "stack from another commit": dict(stack=stack(**dict(NSTACK, ArtifactGitSha=OTHER_SHA))),
            "trigger already enabled": dict(stack=stack(**dict(NSTACK, TriggerState="ENABLED"))),
            "stack delivery scope": dict(stack=stack(**dict(NSTACK, DeliveryScope="canary"))),
            "schedule enabled": dict(rule=rule("ENABLED")),
            "no schedule read-back": dict(rule=None),
            "mapping enabled": dict(mapping=mapping("Enabled")),
            "mapping replaced": dict(mapping=mapping("Disabled", uuid="99999999-2222-3333-4444-555555555555")),
            "mapping missing": dict(mapping=None),
            "no recorded uuid": dict(mapping_uuid=None),
            "rolled back stack": dict(stack=dict(stack(**NSTACK), StackStatus="UPDATE_ROLLBACK_COMPLETE")),
            "no manifest": dict(manifest=None),
        }
        for name, over in cases.items():
            with self.subTest(name):
                rep = pre_enable(**over)
                self.assertFalse(rep["ok"])
                self.assertNotIn("enable_parameters", rep)

    def test_function_shape_mismatches_fail(self):
        for field, value in (("Role", f"arn:aws:iam::{ACCT}:role/flight-lambda-role"), ("Handler", "index.handler"),
                             ("LastUpdateStatus", "InProgress"), ("State", "Pending"), ("Version", "3"),
                             ("Layers", [{"Arn": "x"}]), ("Environment", {"Variables": {}}), ("Timeout", 30)):
            with self.subTest(field):
                cfg = dict(fn_config(N, NC), **{field: value})
                self.assertFalse(pre_enable(functions={N: cfg})["ok"])

    def test_fetch_prices_stage(self):
        rep = fetch_prices()
        self.assertTrue(rep["ok"], rep["failures"])
        self.assertNotIn("enable_parameters", rep)
        self.assertFalse(fetch_prices(stack=stack(**dict(FSTACK, FarecheckMode="live")))["ok"])
        self.assertFalse(fetch_prices(stack=stack(**dict(FSTACK, ScheduleState="ENABLED")))["ok"])
        self.assertFalse(fetch_prices(rule=rule("ENABLED"))["ok"])
        self.assertFalse(fetch_prices(mapping=mapping("Enabled"))["ok"])        # trigger must stay disabled
        split = {"flight-parser": fn_config("flight-parser", FC), "flight-parser-wrapper": fn_config("flight-parser-wrapper", NC)}
        self.assertFalse(fetch_prices(functions=split)["ok"])

    def test_post_enable_is_defined_but_not_active(self):
        kw = dict(stage="notification-post-enable", manifest=MANIFEST, reviewed_git_sha=SHA, account=ACCT,
                  functions={N: fn_config(N, NC)}, stack=stack(**dict(NSTACK, TriggerState="ENABLED", VerifiedCodeSha256=NC)),
                  attestations={N: attest("notification-post-enable", N, NC)},
                  mapping=mapping("Enabled"), mapping_uuid=UUID, rule=rule(), queue=queue(), now=NOW)
        rep = dv.verify_functions(**kw)
        self.assertFalse(rep["ok"])
        self.assertIn("not active", rep["failures"][0])
        with stage6_active():                                           # the logic is ready for Stage 6
            self.assertTrue(dv.verify_functions(**kw)["ok"])
            self.assertFalse(dv.verify_functions(**dict(kw, mapping=mapping("Enabling")))["ok"])

    def test_module_makes_no_aws_calls(self):
        src = (AWS / "scripts" / "deploy_verify.py").read_text(encoding="utf-8")
        self.assertNotIn("boto3", src)
        self.assertNotIn("botocore", src)


def change_set(changes, status="CREATE_COMPLETE", params=None):
    return {"Status": status, "ExecutionStatus": "AVAILABLE", "Changes": [{"Type": "Resource", "ResourceChange": c}
                                                                           for c in changes],
            "Parameters": [{"ParameterKey": k, "ParameterValue": v} for k, v in (params or {}).items()]}


def rc(logical, rtype, props, replacement="False", action="Modify"):
    return {"Action": action, "LogicalResourceId": logical, "ResourceType": rtype, "Replacement": replacement,
            "Scope": ["Properties"], "Details": [{"Target": {"Attribute": "Properties", "Name": p}} for p in props]}


class ChangeSetGateTests(unittest.TestCase):
    def setUp(self):
        self.active = stage6_active()
        self.active.start()
        self.addCleanup(self.active.stop)
        self.report = pre_enable()
        self.params = self.report["enable_parameters"]
        self.trigger = rc("FareQueueTrigger", "AWS::Lambda::EventSourceMapping", ["Enabled"])

    def test_enable_only_passes_once_stage6_is_active(self):
        rep = dv.verify_change_set("enable-trigger", change_set([self.trigger], params=self.params), self.report)
        self.assertTrue(rep["ok"], rep["failures"])

    def test_enable_refused_while_stage6_inactive(self):
        self.active.stop()
        self.addCleanup(self.active.start)
        rep = dv.verify_change_set("enable-trigger", change_set([self.trigger], params=self.params), self.report)
        self.assertFalse(rep["ok"])
        self.assertIn("Stage 6", " ".join(rep["failures"]))

    def test_enable_refused(self):
        code = rc("Notification", "AWS::Lambda::Function", ["Code"])
        cases = {
            "also changes code": change_set([self.trigger, code], params=self.params),
            "replacement": change_set([rc("FareQueueTrigger", "AWS::Lambda::EventSourceMapping", ["Enabled"],
                                          replacement="True")], params=self.params),
            "other property": change_set([rc("FareQueueTrigger", "AWS::Lambda::EventSourceMapping",
                                             ["Enabled", "BatchSize"])], params=self.params),
            "typed hash": change_set([self.trigger], params=dict(self.params, VerifiedCodeSha256="C" * 43 + "=")),
            "new artifact": change_set([self.trigger], params=dict(self.params, ArtifactGitSha=OTHER_SHA)),
            "not ready": change_set([self.trigger], status="FAILED", params=self.params),
            "nothing": change_set([], params=self.params),
        }
        for name, cs in cases.items():
            with self.subTest(name):
                self.assertFalse(dv.verify_change_set("enable-trigger", cs, self.report)["ok"])
        self.assertFalse(dv.verify_change_set("enable-trigger", change_set([self.trigger], params=self.params), None)["ok"])
        failed = dict(self.report, ok=False)
        self.assertFalse(dv.verify_change_set("enable-trigger", change_set([self.trigger], params=self.params), failed)["ok"])

    def test_fare_queue_target(self):
        good = change_set([rc("FareQueue", "AWS::SQS::Queue", ["RedrivePolicy", "VisibilityTimeout"])])
        self.assertTrue(dv.verify_change_set("fare-queue-target", good)["ok"])
        for props in (["QueueName"], ["MessageRetentionPeriod"], ["RedrivePolicy", "SqsManagedSseEnabled"]):
            cs = change_set([rc("FareQueue", "AWS::SQS::Queue", props)])
            self.assertFalse(dv.verify_change_set("fare-queue-target", cs)["ok"])


class CfnRuleTests(unittest.TestCase):
    """Offline evaluation of the trigger Rule and parameter patterns (the fail-safe layer)."""
    RULE_FUNCS = {"Fn::And", "Fn::Contains", "Fn::EachMemberEquals", "Fn::EachMemberIn", "Fn::Equals", "Fn::Not",
                  "Fn::Or", "Fn::RefAll", "Fn::ValueOf", "Fn::ValueOfAll", "Ref"}

    def ev(self, node, params):
        if isinstance(node, dict):
            (k, v), = node.items()
            if k == "Ref":
                return params[v]
            if k == "Fn::Equals":
                return self.ev(v[0], params) == self.ev(v[1], params)
            if k == "Fn::Not":
                return not self.ev(v[0], params)
            raise AssertionError(k)
        return node

    def rule_passes(self, template, rule, overrides):
        P = template["Parameters"]
        params = {k: overrides.get(k, P[k].get("Default")) for k in P}
        for k, spec in P.items():
            if params[k] is None:
                return False                                               # no default, not supplied
            if "AllowedPattern" in spec and not re.match(spec["AllowedPattern"], params[k]):
                return False
            if "AllowedValues" in spec and params[k] not in spec["AllowedValues"]:
                return False
        r = template["Rules"][rule]
        if not self.ev(r["RuleCondition"], params):
            return True
        return all(self.ev(a["Assert"], params) for a in r["Assertions"])

    def test_trigger_rule(self):
        t = b3.email_on_target_target(ACCT)
        base = {"ArtifactGitSha": SHA, "ExpectedCodeSha256": NC}
        self.assertTrue(self.rule_passes(t, "TriggerNeedsVerifiedV2Code", base))                       # DISABLED
        self.assertFalse(self.rule_passes(t, "TriggerNeedsVerifiedV2Code", dict(base, TriggerState="ENABLED")))
        self.assertFalse(self.rule_passes(t, "TriggerNeedsVerifiedV2Code",
                                          dict(base, TriggerState="ENABLED", VerifiedCodeSha256="B" * 43 + "=")))
        self.assertFalse(self.rule_passes(t, "TriggerNeedsVerifiedV2Code",
                                          dict(base, TriggerState="ENABLED", VerifiedCodeSha256="not-a-hash")))
        self.assertTrue(self.rule_passes(t, "TriggerNeedsVerifiedV2Code",
                                         dict(base, TriggerState="ENABLED", VerifiedCodeSha256=NC)))
        self.assertFalse(self.rule_passes(t, "TriggerNeedsVerifiedV2Code", {"TriggerState": "DISABLED"}))  # no hash given

    def test_rules_use_only_rule_functions(self):
        def funcs(node, acc):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k.startswith("Fn::") or k == "Ref":
                        acc.add(k)
                    funcs(v, acc)
            elif isinstance(node, list):
                for v in node:
                    funcs(v, acc)
            return acc
        for t in (b3.fetch_prices_target(ACCT), b3.email_on_target_target(ACCT)):
            for name, rule in t["Rules"].items():
                with self.subTest(name):
                    self.assertLessEqual(funcs(rule, set()), self.RULE_FUNCS)
                    for ref in re.findall(r'"Ref": "([A-Za-z0-9]+)"', json.dumps(rule)):
                        self.assertIn(ref, t["Parameters"])


# ================================================================================================
LIVE = {"QueueArn": f"arn:aws:sqs:ap-southeast-2:{ACCT}:flight-fare-queue", "VisibilityTimeout": "180",
        "MessageRetentionPeriod": "345600", "MaximumMessageSize": "1048576", "DelaySeconds": "0",
        "ReceiveMessageWaitTimeSeconds": "0", "SqsManagedSseEnabled": "true", "ApproximateNumberOfMessages": "0",
        "ApproximateNumberOfMessagesNotVisible": "0", "ApproximateNumberOfMessagesDelayed": "0",
        "CreatedTimestamp": "1700000000", "LastModifiedTimestamp": "1700000000"}
SUMMARY = {"ResourceIdentifierSummaries": [{"ResourceType": "AWS::SQS::Queue", "LogicalResourceIds": ["FareQueue"],
                                            "ResourceIdentifiers": ["QueueUrl"]}]}


def precheck(**over):
    kw = dict(account=ACCT, attributes={"Attributes": dict(LIVE)}, tags={}, owners=[], template_summary=SUMMARY)
    kw.update(over)
    return dv.verify_queue_import_preconditions(**kw)


class QueueImportContractTests(unittest.TestCase):
    def test_import_template_is_import_only(self):
        t = b3.fare_queue_import(ACCT)
        self.assertEqual(set(t), {"AWSTemplateFormatVersion", "Description", "Resources"})   # no Outputs/Params/Rules
        self.assertEqual(list(t["Resources"]), ["FareQueue"])
        q = t["Resources"]["FareQueue"]
        self.assertEqual((q["Type"], q["DeletionPolicy"], q["UpdateReplacePolicy"]), ("AWS::SQS::Queue", "Retain", "Retain"))
        self.assertNotIn("RedrivePolicy", q["Properties"])
        self.assertEqual(q["Properties"]["VisibilityTimeout"], 180)
        self.assertTrue(1024 <= q["Properties"]["MaximumMessageSize"] <= 1_048_576)   # CFN schema range
        self.assertTrue(0 <= q["Properties"]["VisibilityTimeout"] <= 43_200)
        self.assertNotIn("Tags", q["Properties"])

    def test_import_resources_identifier(self):
        (r,) = b3.fare_queue_import_resources(ACCT)
        self.assertEqual((r["ResourceType"], r["LogicalResourceId"]), ("AWS::SQS::Queue", "FareQueue"))
        self.assertEqual(list(r["ResourceIdentifier"]), ["QueueUrl"])
        url = r["ResourceIdentifier"]["QueueUrl"]
        self.assertEqual(url, f"https://sqs.ap-southeast-2.amazonaws.com/{ACCT}/flight-fare-queue")
        arn = b3.queue_arn(ACCT, "flight-fare-queue")
        self.assertEqual(url.rsplit("/", 2)[1:], arn.split(":")[4:6])      # same account and name as the ARN

    def test_target_is_a_later_separate_stage(self):
        imp, tgt = b3.fare_queue_import(ACCT), b3.fare_queue_target(ACCT)
        self.assertEqual(b3.impact(imp, tgt)["FareQueue"]["changed"], ["RedrivePolicy", "VisibilityTimeout"])
        self.assertEqual(set(tgt), set(imp))                                   # nothing else added with the change
        dlq = b3.foundation(ACCT)["Resources"]["NotificationDlq"]["Properties"]
        self.assertEqual(tgt["Resources"]["FareQueue"]["Properties"]["RedrivePolicy"]["deadLetterTargetArn"],
                         b3.queue_arn(ACCT, dlq["QueueName"]))                  # DLQ from the Stage 2 stack
        self.assertIn(b3.queue_arn(ACCT, "flight-fare-queue"), dlq["RedriveAllowPolicy"]["sourceQueueArns"])

    def test_single_owner(self):
        owners = []
        for name, t in (("foundation", b3.foundation(ACCT)), ("fetch", b3.fetch_prices_target(ACCT)),
                        ("email", b3.email_on_target_target(ACCT)), ("monitoring", b3.monitoring(ACCT)),
                        ("subscribe", b3.subscribe_api_target(ACCT, *SUPA))):
            for lid, r in t["Resources"].items():
                if r["Type"] == "AWS::SQS::Queue" and r["Properties"].get("QueueName") == "flight-fare-queue":
                    owners.append(name)
        self.assertEqual(owners, [])                                           # only flight-b3-fare-queue defines it

    def test_preconditions_pass(self):
        rep = precheck()
        self.assertTrue(rep["ok"], rep["failures"])

    def test_preconditions_fail_closed(self):
        cases = {
            "visibility differs": dict(attributes={"Attributes": dict(LIVE, VisibilityTimeout="30")}),
            "redrive already set": dict(attributes={"Attributes": dict(LIVE, RedrivePolicy='{"x":1}')}),
            "kms key": dict(attributes={"Attributes": dict(LIVE, KmsMasterKeyId="alias/aws/sqs", SqsManagedSseEnabled="false")}),
            "messages present": dict(attributes={"Attributes": dict(LIVE, ApproximateNumberOfMessages="3")}),
            "in flight": dict(attributes={"Attributes": dict(LIVE, ApproximateNumberOfMessagesNotVisible="1")}),
            "other account": dict(attributes={"Attributes": dict(LIVE, QueueArn=LIVE["QueueArn"].replace(ACCT, "210987654321"))}),
            "no attributes": dict(attributes={}),
            "tagged": dict(tags={"Tags": {"team": "x"}}),
            "no tag read-back": dict(tags=None),
            "already owned": dict(owners=["flight-m1-email-on-target"]),
            "no owner read-back": dict(owners=None),
            "identifier mismatch": dict(template_summary={"ResourceIdentifierSummaries": [
                {"ResourceType": "AWS::SQS::Queue", "LogicalResourceIds": ["FareQueue"], "ResourceIdentifiers": ["Arn"]}]}),
            "no summary": dict(template_summary={}),
        }
        for name, over in cases.items():
            with self.subTest(name):
                self.assertFalse(precheck(**over)["ok"])

    def test_policy_noted_not_changed(self):
        rep = precheck(attributes={"Attributes": dict(LIVE, Policy='{"Statement":[]}')})
        self.assertTrue(rep["ok"])
        self.assertIn("leaves it unchanged", rep["note"])

    def test_import_result(self):
        ok = {"StackResourceDrifts": [{"LogicalResourceId": "FareQueue", "StackResourceDriftStatus": "IN_SYNC"}]}
        self.assertTrue(dv.verify_queue_import_result(stack={"StackStatus": "IMPORT_COMPLETE"}, drifts=ok)["ok"])
        modified = {"StackResourceDrifts": [{"LogicalResourceId": "FareQueue", "StackResourceDriftStatus": "MODIFIED"}]}
        self.assertFalse(dv.verify_queue_import_result(stack={"StackStatus": "IMPORT_COMPLETE"}, drifts=modified)["ok"])
        self.assertFalse(dv.verify_queue_import_result(stack={"StackStatus": "IMPORT_ROLLBACK_COMPLETE"}, drifts=ok)["ok"])
        self.assertFalse(dv.verify_queue_import_result(stack={"StackStatus": "IMPORT_COMPLETE"}, drifts={})["ok"])


# ================================================================================================
class CrossStackTests(unittest.TestCase):
    def setUp(self):
        self.f = b3.foundation(ACCT)["Resources"]
        self.roles = {r["Properties"]["RoleName"] for r in self.f.values() if r["Type"] == "AWS::IAM::Role"}
        self.queues = {r["Properties"]["QueueName"] for r in self.f.values() if r["Type"] == "AWS::SQS::Queue"}
        self.targets = (b3.fetch_prices_target(ACCT), b3.email_on_target_target(ACCT), b3.subscribe_api_target(ACCT, *SUPA))

    def test_every_referenced_role_and_queue_exists_in_an_earlier_stage(self):
        text = json.dumps(self.targets) + json.dumps(b3.fare_queue_target(ACCT))
        for role in re.findall(r"arn:aws:iam::\d{12}:role/([A-Za-z0-9-]+)", text):
            self.assertIn(role, self.roles)
        for q in re.findall(r"arn:aws:sqs:ap-southeast-2:\d{12}:([A-Za-z0-9-]+)", text):
            self.assertIn(q, self.queues | {"flight-fare-queue"})

    def test_destinations_are_writable_by_the_function_role(self):
        st = b3.role_statements(ACCT)
        r = self.targets[0]["Resources"]
        for cfg, fn in (("ParserInvokeConfig", b3.PARSER), ("WrapperInvokeConfig", b3.WRAPPER)):
            p = r[cfg]["Properties"]
            self.assertEqual(p["FunctionName"], {"Ref": "Parser" if fn == b3.PARSER else "Wrapper"})   # implicit DependsOn
            dest = p["DestinationConfig"]["OnFailure"]["Destination"]
            self.assertTrue(any(s["Action"] == "sqs:SendMessage" and s["Resource"] == dest for s in st[fn]), fn)

    def test_trigger_permissions_and_dependency(self):
        e = self.targets[1]["Resources"]["FareQueueTrigger"]["Properties"]
        self.assertEqual(e["FunctionName"], {"Ref": "Notification"})
        st = b3.role_statements(ACCT)[b3.NOTIFICATION]
        consume = [s for s in st if s["Sid"] == "ConsumeFareQueue"][0]
        self.assertEqual(sorted(consume["Action"]), ["sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ReceiveMessage"])
        self.assertEqual(consume["Resource"], e["EventSourceArn"])

    def test_notification_transaction_actions_are_granted(self):
        """TransactWriteItems is authorized per item action (Put/Update on notification_history)."""
        src = (AWS / "lambdas" / "flight-fare-notification-v2" / "notify2" / "history.py").read_text(encoding="utf-8")
        self.assertNotIn('"ConditionCheck"', src)
        self.assertNotIn('"Delete":', src)
        hist = [s for s in b3.role_statements(ACCT)[b3.NOTIFICATION] if s["Sid"] == "NotificationHistory"][0]
        self.assertLessEqual({"dynamodb:PutItem", "dynamodb:UpdateItem"}, set(hist["Action"]))

    def test_reserved_concurrency_total_is_known(self):
        r = self.targets[0]["Resources"]
        total = sum(r[f]["Properties"]["ReservedConcurrentExecutions"] for f in ("Parser", "Wrapper"))
        self.assertEqual(total, 6)    # needs account concurrency >= 106 (Lambda keeps 100 unreserved): PENDING

    def test_delivery_failure_alarms(self):
        res = b3.monitoring(ACCT)["Resources"]
        for label, fn in (("Parser", b3.PARSER), ("Wrapper", b3.WRAPPER)):
            a = res[f"{label}DestinationDeliveryFailuresAlarm"]["Properties"]
            self.assertEqual((a["MetricName"], a["Dimensions"]), ("DestinationDeliveryFailures",
                                                                  [{"Name": "FunctionName", "Value": fn}]))
            self.assertEqual(a["AlarmActions"], [{"Ref": "AlarmTopicArn"}])


if __name__ == "__main__":
    unittest.main()
