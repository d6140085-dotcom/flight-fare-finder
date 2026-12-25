"""B3 Stage 0-C: offline infrastructure templates (aws/stacks/build_b3_stage0c.py).

Only renders and inspects JSON; no AWS API is called and nothing is deployed. The account id is
synthetic (123456789012); the Supabase inputs are synthetic placeholders.

Run: python3 -m unittest aws/tests/test_m14_b3_stage0c.py
"""
import copy
import importlib
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
sys.path.insert(0, str(AWS / "stacks"))
sys.path.insert(0, str(AWS / "lambdas" / "flight-fare-check"))
sys.path.insert(0, str(AWS / "lambdas" / "flight-fare-notification-v2"))
sys.path.insert(0, str(HERE))
import build_b3_stage0c as b3  # noqa: E402
import build_m1_email_on_target as m1_email  # noqa: E402
import build_m1_fetch_prices as m1_fetch  # noqa: E402
import build_m1_subscribe_api as m1_sub  # noqa: E402
from farecheck import canary as fcanary, config as fconfig, fanout, sdkconfig  # noqa: E402

ACCT = "123456789012"
SUPA = ("https://synthetic-ref.supabase.co", "sb_publishable_synthetic")
SHA = "a" * 40
CODE = "A" * 43 + "="


def statements_with(templates, needle):
    return [s for t in templates for s in t if needle in json.dumps(s)]


def resolve(value, params, overrides=None):
    """Substitute {"Ref": Param} with the override or the parameter default (offline evaluation)."""
    overrides = overrides or {}
    if isinstance(value, dict):
        if set(value) == {"Ref"} and value["Ref"] in params:
            return overrides.get(value["Ref"], params[value["Ref"]].get("Default"))
        return {k: resolve(v, params, overrides) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, params, overrides) for v in value]
    return value


class IamTests(unittest.TestCase):
    def setUp(self):
        self.st = b3.role_statements(ACCT)
        self.f = b3.foundation(ACCT)

    def test_five_dedicated_roles_and_no_shared_role_change(self):
        roles = {r["Properties"]["RoleName"] for r in self.f["Resources"].values() if r["Type"] == "AWS::IAM::Role"}
        self.assertEqual(roles, {f"{fn}-role" for fn in b3.FUNCTIONS})
        self.assertNotIn(b3.SHARED_ROLE, json.dumps(self.f))           # never touched, never extended
        for r in self.f["Resources"].values():
            if r["Type"] == "AWS::IAM::Role":
                self.assertEqual(r["Properties"]["AssumeRolePolicyDocument"], b3.TRUST)
                self.assertNotIn("ManagedPolicyArns", r["Properties"])

    def test_no_wildcards_except_scoped_kms(self):
        for fn, sts in self.st.items():
            for s in sts:
                actions = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
                self.assertFalse(any("*" in a for a in actions), (fn, s["Sid"]))
                res = s["Resource"] if isinstance(s["Resource"], list) else [s["Resource"]]
                if "*" in res:
                    self.assertEqual((s["Action"], s["Sid"]), ("kms:Decrypt", "DecryptOwnParametersViaSsm"))
                    cond = s["Condition"]["StringEquals"]
                    self.assertEqual(cond["kms:ViaService"], "ssm.ap-southeast-2.amazonaws.com")
                    self.assertTrue(cond["kms:EncryptionContext:PARAMETER_ARN"])
                for r in res:
                    self.assertTrue(r == "*" or ACCT in r, (fn, r))

    def test_exact_capabilities(self):
        def caps(fn):
            out = set()
            for s in self.st[fn]:
                for a in (s["Action"] if isinstance(s["Action"], list) else [s["Action"]]):
                    for r in (s["Resource"] if isinstance(s["Resource"], list) else [s["Resource"]]):
                        out.add((a, r.split(":")[-1] if not r.startswith("arn:aws:ssm") else r.split("parameter")[-1]))
            return out
        expect = {
            "flight-parser": {("ssm:GetParameter", "/flight/travelpayouts"), ("dynamodb:Scan", "table/subscriptions"),
                              ("sqs:SendMessage", "flight-fare-queue"), ("sqs:SendMessage", "flight-parser-failures"),
                              ("dynamodb:UpdateItem", "table/partner_link_state"), ("dynamodb:GetItem", "table/partner_link_state"),
                              ("dynamodb:PutItem", "table/partner_link_state")},
            "flight-parser-wrapper": {("ssm:GetParameter", "/flight/travelpayouts"), ("dynamodb:Scan", "table/subscriptions"),
                                      ("lambda:InvokeFunction", "flight-parser"), ("sqs:SendMessage", "flight-wrapper-failures")},
            "flight-fare-notification": {("ssm:GetParameter", "/flight/resend"), ("ssm:GetParameter", "/flight/dedup-pepper"),
                                         ("sqs:ReceiveMessage", "flight-fare-queue"), ("sqs:DeleteMessage", "flight-fare-queue"),
                                         ("sqs:GetQueueAttributes", "flight-fare-queue"),
                                         ("dynamodb:GetItem", "table/notification_history"), ("dynamodb:Query", "table/notification_history"),
                                         ("dynamodb:PutItem", "table/notification_history"),
                                         ("dynamodb:UpdateItem", "table/notification_history"),
                                         ("dynamodb:GetItem", "table/subscriptions")},
            "flight-save-subscription": {("dynamodb:UpdateItem", "table/subscriptions")},
            "flight-list-subscriptions": {("dynamodb:Query", "table/subscriptions")},
        }
        for fn, want in expect.items():
            with self.subTest(fn):
                got = {c for c in caps(fn) if not c[0].startswith(("logs:", "kms:"))}
                self.assertEqual(got, want)
                logs = [s for s in self.st[fn] if s["Sid"] == "OwnLogGroup"][0]
                self.assertEqual(logs["Resource"], f"arn:aws:logs:ap-southeast-2:{ACCT}:log-group:/aws/lambda/{fn}:*")
                self.assertEqual(sorted(logs["Action"]), ["logs:CreateLogStream", "logs:PutLogEvents"])

    def test_partner_link_state_is_parser_only_and_key_restricted(self):
        holders = [fn for fn, sts in self.st.items() if "partner_link_state" in json.dumps(sts)]
        self.assertEqual(holders, ["flight-parser"])
        for s in self.st["flight-parser"]:
            if "partner_link_state" in json.dumps(s):
                keys = s["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"]
                if s["Action"] == ["dynamodb:UpdateItem"]:
                    self.assertEqual(keys, ["rate#*"])
                else:
                    self.assertEqual((s["Action"], keys), (["dynamodb:GetItem", "dynamodb:PutItem"], ["link#*"]))

    def test_no_unrelated_secrets(self):
        text = json.dumps(self.st)
        self.assertNotIn("/github/pat", text)
        self.assertNotIn("flight-config-", text)                       # the M1.4 wrapper reads no S3


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.r = b3.foundation(ACCT)["Resources"]

    def test_three_separate_standard_sse_queues_retained(self):
        names = {}
        for lid in ("NotificationDlq", "ParserFailures", "WrapperFailures"):
            q = self.r[lid]
            p = q["Properties"]
            names[lid] = p["QueueName"]
            self.assertEqual((q["DeletionPolicy"], q["UpdateReplacePolicy"]), ("Retain", "Retain"))
            self.assertEqual((p["SqsManagedSseEnabled"], p["MessageRetentionPeriod"]), (True, 1_209_600))
            self.assertNotIn("FifoQueue", p)
            pol = self.r[f"{lid}Policy"]["Properties"]["PolicyDocument"]["Statement"][0]
            self.assertEqual((pol["Effect"], pol["Condition"]), ("Deny", {"Bool": {"aws:SecureTransport": "false"}}))
        self.assertEqual(names, {"NotificationDlq": "flight-fare-queue-dlq", "ParserFailures": "flight-parser-failures",
                                 "WrapperFailures": "flight-wrapper-failures"})
        self.assertEqual(self.r["NotificationDlq"]["Properties"]["RedriveAllowPolicy"],
                         {"redrivePermission": "byQueue", "sourceQueueArns": [f"arn:aws:sqs:ap-southeast-2:{ACCT}:flight-fare-queue"]})
        for lid in ("ParserFailures", "WrapperFailures"):
            self.assertEqual(self.r[lid]["Properties"]["RedriveAllowPolicy"], {"redrivePermission": "denyAll"})

    def test_fare_queue_import_matches_live_and_target_adds_redrive_only(self):
        imp, tgt = b3.fare_queue_import(ACCT), b3.fare_queue_target(ACCT)
        p = imp["Resources"]["FareQueue"]["Properties"]
        self.assertEqual(p, {"QueueName": "flight-fare-queue", "VisibilityTimeout": 180, "MessageRetentionPeriod": 345600,
                             "SqsManagedSseEnabled": True, "MaximumMessageSize": 1048576, "DelaySeconds": 0,
                             "ReceiveMessageWaitTimeSeconds": 0})          # B3-A live values
        self.assertEqual((imp["Resources"]["FareQueue"]["DeletionPolicy"], imp["Resources"]["FareQueue"]["UpdateReplacePolicy"]),
                         ("Retain", "Retain"))
        self.assertEqual(b3.fare_queue_import_resources(ACCT)[0]["ResourceIdentifier"],
                         {"QueueUrl": f"https://sqs.ap-southeast-2.amazonaws.com/{ACCT}/flight-fare-queue"})
        diff = b3.impact(imp, tgt)["FareQueue"]
        self.assertEqual((diff["changed"], diff["replacement_risk"]), (["RedrivePolicy", "VisibilityTimeout"], []))
        t = tgt["Resources"]["FareQueue"]["Properties"]
        self.assertEqual(t["RedrivePolicy"], {"deadLetterTargetArn": f"arn:aws:sqs:ap-southeast-2:{ACCT}:flight-fare-queue-dlq",
                                              "maxReceiveCount": 5})
        self.assertEqual(t["VisibilityTimeout"], 360)


class FetchPricesTests(unittest.TestCase):
    def setUp(self):
        self.base, self.t = m1_fetch.template(ACCT), b3.fetch_prices_target(ACCT)
        self.r = self.t["Resources"]

    def test_no_removal_no_replacement(self):
        imp = b3.impact(self.base, self.t)
        self.assertFalse([k for k, v in imp.items() if v["action"] == "REMOVE" or v["replacement_risk"]], imp)
        self.assertEqual({k for k, v in imp.items() if v["action"] == "add"}, {"ParserInvokeConfig", "WrapperInvokeConfig"})
        self.assertEqual(imp["Schedule"]["action"], "unchanged")
        self.assertEqual(self.t["Parameters"]["ScheduleState"]["Default"], "DISABLED")

    def test_packaged_functions(self):
        for lid, handler, role, cfg in (("Parser", "parser.handler", "flight-parser-role", b3.PARSER_CFG),
                                        ("Wrapper", "wrapper.handler", "flight-parser-wrapper-role", b3.WRAPPER_CFG)):
            p = self.r[lid]["Properties"]
            self.assertEqual((p["Handler"], p["Role"].split("/")[-1], p["Timeout"], p["ReservedConcurrentExecutions"]),
                             (handler, role, cfg["timeout"], cfg["reserved"]))
            self.assertEqual(p["Code"], {"S3Bucket": f"flight-artifacts-{ACCT}",
                                         "S3Key": {"Fn::Sub": "artifacts/flight-fare-check/${ArtifactGitSha}.zip"},
                                         "S3ObjectVersion": {"Ref": "ArtifactS3VersionId"}})   # Stage 4Q-4C
            self.assertNotIn("flight-lambda-role", json.dumps(p))
        self.assertEqual((self.r["Parser"]["Properties"]["Timeout"], self.r["Wrapper"]["Properties"]["Timeout"]), (120, 300))

    def test_async_invoke_configs_and_separate_destinations(self):
        p, w = self.r["ParserInvokeConfig"]["Properties"], self.r["WrapperInvokeConfig"]["Properties"]
        self.assertEqual((p["MaximumRetryAttempts"], p["MaximumEventAgeInSeconds"], p["Qualifier"]), (2, 1500, "$LATEST"))
        self.assertEqual((w["MaximumRetryAttempts"], w["MaximumEventAgeInSeconds"]), (0, 1500))
        pd, wd = p["DestinationConfig"]["OnFailure"]["Destination"], w["DestinationConfig"]["OnFailure"]["Destination"]
        self.assertTrue(pd.endswith(":flight-parser-failures") and wd.endswith(":flight-wrapper-failures"))
        self.assertNotIn("dlq", pd + wd)

    def test_safe_defaults_and_canary_rules(self):
        P = self.t["Parameters"]
        self.assertEqual((P["FarecheckMode"]["Default"], P["NotifyMessageVersion"]["Default"]), ("dry_run", "1"))
        self.assertEqual(P["AffiliateLinkMode"]["AllowedValues"], ["disabled"])
        self.assertEqual((P["DeliveryScope"]["Default"], P["DeliveryScope"]["AllowedValues"]), ("disabled", ["disabled", "canary"]))
        rule = self.t["Rules"]["CanaryNeedsCompleteConfig"]
        self.assertEqual(rule["RuleCondition"], {"Fn::Equals": [{"Ref": "DeliveryScope"}, "canary"]})
        self.assertEqual(len(rule["Assertions"]), 4)
        self.assertIn("NotifyMessageVersion", json.dumps(rule))

    def test_defaults_resolve_to_valid_disabled_settings(self):
        P = self.t["Parameters"]
        for lid in ("Parser", "Wrapper"):
            env = resolve(self.r[lid]["Properties"]["Environment"]["Variables"], P)
            s = fconfig.Settings.from_env(env)
            self.assertEqual((s.dry_run, s.affiliate_link_mode, s.delivery_scope.is_canary), (True, "disabled", False))
            fconfig.require_delivery_scope(s)
        live = resolve(self.r["Parser"]["Properties"]["Environment"]["Variables"], P,
                       {"FarecheckMode": "live", "NotifyMessageVersion": "2", "DeliveryScope": "canary",
                        "CanaryRoute": "TPE-TYO", "CanaryMonth": "2026-12",
                        "CanaryRecipientSha256": fcanary.recipient_digest("canary-inbox@example.com")})
        s = fconfig.Settings.from_env(live)
        self.assertTrue(s.delivery_scope.is_canary and not s.dry_run)


class EmailOnTargetTests(unittest.TestCase):
    def setUp(self):
        self.base, self.t = m1_email.template(ACCT), b3.email_on_target_target(ACCT)

    def test_m1_template_can_only_disable_the_legacy_trigger(self):
        p = self.base["Parameters"]["TriggerState"]
        self.assertEqual((p["Default"], p["AllowedValues"]), ("DISABLED", ["DISABLED"]))
        self.assertEqual(self.base["Resources"]["FareQueueTrigger"]["Properties"]["Enabled"],
                         {"Fn::If": ["TriggerEnabled", True, False]})
        self.assertEqual(self.base["Conditions"]["TriggerEnabled"], {"Fn::Equals": [{"Ref": "TriggerState"}, "ENABLED"]})
        self.assertEqual(self.base["Resources"]["Notification"]["Properties"]["Handler"], "index.handler")

    def test_target_trigger_default_disabled_and_gated_on_verified_code(self):
        P = self.t["Parameters"]
        self.assertEqual((P["TriggerState"]["Default"], P["TriggerState"]["AllowedValues"]), ("DISABLED", ["ENABLED", "DISABLED"]))
        rule = self.t["Rules"]["TriggerNeedsVerifiedV2Code"]
        self.assertEqual(rule["RuleCondition"], {"Fn::Equals": [{"Ref": "TriggerState"}, "ENABLED"]})
        self.assertEqual(rule["Assertions"][0]["Assert"],
                         {"Fn::Equals": [{"Ref": "VerifiedCodeSha256"}, {"Ref": "ExpectedCodeSha256"}]})
        self.assertEqual(P["VerifiedCodeSha256"]["Default"], "")      # "" never equals a valid code hash

    def test_single_mapping_same_identity_no_replacement(self):
        esms = [k for k, v in self.t["Resources"].items() if v["Type"] == "AWS::Lambda::EventSourceMapping"]
        self.assertEqual(esms, ["FareQueueTrigger"])
        imp = b3.impact(self.base, self.t)
        self.assertFalse([k for k, v in imp.items() if v["action"] in ("REMOVE", "add") or v["replacement_risk"]], imp)
        e = self.t["Resources"]["FareQueueTrigger"]["Properties"]
        self.assertEqual(e["EventSourceArn"], self.base["Resources"]["FareQueueTrigger"]["Properties"]["EventSourceArn"])
        self.assertEqual((e["BatchSize"], e["FunctionResponseTypes"], e["ScalingConfig"], e["MaximumBatchingWindowInSeconds"]),
                         (5, ["ReportBatchItemFailures"], {"MaximumConcurrency": 2}, 0))
        self.assertEqual(imp["FareQueueTrigger"]["changed"], ["MaximumBatchingWindowInSeconds", "ScalingConfig"])

    def test_v2_function_and_timing_consistency(self):
        n = self.t["Resources"]["Notification"]["Properties"]
        env = n["Environment"]["Variables"]
        self.assertEqual((n["Handler"], n["Role"].split("/")[-1], n["Timeout"]),
                         ("handler.handler", "flight-fare-notification-role", 60))
        self.assertEqual(n["Code"], {"S3Bucket": f"flight-artifacts-{ACCT}",
                                     "S3Key": {"Fn::Sub": "artifacts/flight-fare-notification-v2/${ArtifactGitSha}.zip"}})
        vis = b3.fare_queue_target(ACCT)["Resources"]["FareQueue"]["Properties"]["VisibilityTimeout"]
        self.assertEqual((int(env["LAMBDA_TIMEOUT_SECONDS"]), int(env["CLAIM_SECONDS"]), int(env["QUEUE_VISIBILITY_SECONDS"])),
                         (n["Timeout"], 180, vis))
        self.assertEqual(env["EMAIL_TEMPLATE"], "reference")
        self.assertEqual(b3.timing_check()["slack_s"], 120)

    @unittest.skipUnless(importlib.util.find_spec("boto3") is not None, "boto3 not available")
    def test_defaults_resolve_to_valid_blocked_notification_settings(self):
        dedup = importlib.import_module(f"{__package__}.test_m14_notify_dedup" if __package__ else "test_m14_notify_dedup")
        if not dedup.AVAILABLE:
            self.skipTest("moto not available")
        from notify2 import config as nconfig
        env = resolve(self.t["Resources"]["Notification"]["Properties"]["Environment"]["Variables"], self.t["Parameters"])
        s = nconfig.Settings.from_env(env, link_mode_default="disabled")
        self.assertEqual((s.affiliate_link_mode, s.delivery_scope.is_canary, s.claim_seconds, s.queue_visibility_seconds),
                         ("disabled", False, 180, 360))
        nconfig.require_delivery_scope(s)                                # every email blocked: no delivery possible


class TimingTests(unittest.TestCase):
    def test_target_passes(self):
        self.assertEqual(b3.timing_check(), {"timeout": 60, "claim": 180, "visibility": 360, "slack_s": 120,
                                             "max_redrive_window_s": 1800})

    def test_violations_are_refused(self):
        for bad in ({"timeout": 61}, {"claim_seconds": 50}, {"visibility": 200}, {"claim_seconds": 320},
                    {"max_message_age_hours": 24}, {"max_receive_count": 4}):
            with self.subTest(bad), self.assertRaises(ValueError):
                b3.timing_check(bad)

    def test_worst_case_notification_path_still_exceeds_60s(self):
        """Documented, NOT resolved: one message's planning worst case (5 history calls, Resend
        10 s, subscription re-check) exceeds the 60 s timeout; recovery relies on claim expiry,
        redelivery and Resend idempotency."""
        worst = 5 * sdkconfig.planning_budget_s("ddb_notification_history") + 10 + sdkconfig.planning_budget_s(
            "ddb_subscriptions_read")
        self.assertGreater(worst, b3.NOTIFY["timeout"])


class SubscribeApiTests(unittest.TestCase):
    def test_only_roles_change(self):
        base, t = m1_sub.template(ACCT, *SUPA), b3.subscribe_api_target(ACCT, *SUPA)
        imp = b3.impact(base, t)
        changed = {k: v["changed"] for k, v in imp.items() if v["action"] != "unchanged"}
        self.assertEqual(changed, {"ListFn": ["Role"], "SaveFn": ["Role"]})
        self.assertEqual(t["Resources"]["SaveFn"]["Properties"]["Role"].split("/")[-1], "flight-save-subscription-role")
        self.assertEqual(t["Resources"]["ListFn"]["Properties"]["Role"].split("/")[-1], "flight-list-subscriptions-role")


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.t = b3.monitoring(ACCT)

    def test_required_alarms_and_explicit_destination(self):
        names = {r["Properties"]["AlarmName"] for r in self.t["Resources"].values() if r["Type"] == "AWS::CloudWatch::Alarm"}
        want = {f"{fn}-{m}" for fn in ("flight-parser", "flight-parser-wrapper", "flight-fare-notification")
                for m in ("errors", "throttles")}
        want |= {"flight-parser-async-events-dropped", "flight-parser-wrapper-fan-out-incomplete",
                 "flight-fare-queue-dlq-not-empty", "flight-parser-failures-not-empty",
                 "flight-wrapper-failures-not-empty", "flight-fare-queue-oldest-message",
                 "flight-parser-destination-delivery-failures", "flight-parser-wrapper-destination-delivery-failures"}
        self.assertEqual(names, want)
        p = self.t["Parameters"]["AlarmTopicArn"]
        self.assertNotIn("Default", p)                                  # never silently assumed
        self.assertTrue(re.match(p["AllowedPattern"], f"arn:aws:sns:ap-southeast-2:{ACCT}:flight-ops-alarms"))
        self.assertFalse(re.match(p["AllowedPattern"], ""))
        for r in self.t["Resources"].values():
            if r["Type"] == "AWS::CloudWatch::Alarm":
                self.assertEqual(r["Properties"]["AlarmActions"], [{"Ref": "AlarmTopicArn"}])

    def test_fan_out_filter_matches_the_wrapper_log_line(self):
        f = self.t["Resources"]["WrapperFanOutIncompleteFilter"]["Properties"]
        self.assertEqual((f["LogGroupName"], f["FilterPattern"]), ("/aws/lambda/flight-parser-wrapper", '"fan-out incomplete"'))
        src = (AWS / "lambdas" / "flight-fare-check" / "farecheck" / "runner.py").read_text(encoding="utf-8")
        self.assertIn('log(f"fan-out incomplete:', src)


class WrapperRecoveryTests(unittest.TestCase):
    def test_incomplete_record_lists_items_by_class(self):
        class Timeout(Exception):
            pass
        Timeout.__name__ = "ReadTimeoutError"

        class Throttle(Exception):
            response = {"Error": {"Code": "TooManyRequestsException"}}

        answers = iter([{"StatusCode": 202}, Timeout(), Throttle(), {"StatusCode": 202}])

        def invoke(p):
            a = next(answers)
            if isinstance(a, Exception):
                raise a
            return a
        keys = ["TPE-TYO#2026-12", "TPE-OSA#2026-12", "KHH-TYO#2027-01", "RMQ-TYO#2026-12", "TPE-SEL#2027-02"]
        clock = iter([60_000, 60_000, 60_000, 60_000, 1_000])
        out = fanout.run([{} for _ in keys], invoke, keys=keys, remaining_ms=lambda: next(clock), log=lambda m: None)
        self.assertEqual(out.items, {"accepted": ["TPE-TYO#2026-12", "RMQ-TYO#2026-12"],
                                     "rejected": ["KHH-TYO#2027-01"], "ambiguous": ["TPE-OSA#2026-12"],
                                     "not_attempted": ["TPE-SEL#2027-02"]})
        s = out.item_summary()
        self.assertEqual(s, "rejected_items=KHH-TYO#2027-01 ambiguous_items=TPE-OSA#2026-12 not_attempted_items=TPE-SEL#2027-02")
        self.assertNotIn("@", s)

    def test_listing_is_bounded(self):
        out = fanout.Outcome(total=60)
        out.items["not_attempted"] = [f"K{i}" for i in range(60)]
        self.assertTrue(out.item_summary().endswith(",+10 more"))         # the LOG summary only

    def test_config_error_lists_the_skipped_items(self):
        class Denied(Exception):
            response = {"Error": {"Code": "AccessDeniedException"}}
        def invoke(p):
            raise Denied()
        out = fanout.run([{}, {}, {}], invoke, keys=["A#1", "B#1", "C#1"], log=lambda m: None)
        self.assertEqual(out.items, {"accepted": [], "rejected": ["A#1"], "ambiguous": [],
                                     "not_attempted": ["B#1", "C#1"]})

    def test_wrapper_has_zero_retries_a_destination_and_an_alarm(self):
        w = b3.fetch_prices_target(ACCT)["Resources"]["WrapperInvokeConfig"]["Properties"]
        self.assertEqual(w["MaximumRetryAttempts"], 0)
        self.assertTrue(w["DestinationConfig"]["OnFailure"]["Destination"].endswith(":flight-wrapper-failures"))
        self.assertIn("WrapperFailuresDepthAlarm", b3.monitoring(ACCT)["Resources"])


class ArtifactAndSafetyTests(unittest.TestCase):
    def test_packages_are_reproducible_and_hash_fits_the_parameter(self):
        for script in ("package_fare_check.py", "package_notification_v2.py"):
            spec = importlib.util.spec_from_file_location(f"pkg_{script}", AWS / "scripts" / script)
            pkg = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(pkg)
            with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
                a, b = pkg.build(Path(d1)), pkg.build(Path(d2))
            self.assertEqual(a["code_sha256"], b["code_sha256"])
            self.assertTrue(re.match(b3.CODE_SHA_RE, a["code_sha256"]))
        self.assertTrue(re.match(b3.GIT_SHA_RE, SHA))

    def test_no_data_store_created_or_replaced(self):
        for t in (b3.foundation(ACCT), b3.fare_queue_target(ACCT), b3.fetch_prices_target(ACCT),
                  b3.email_on_target_target(ACCT), b3.subscribe_api_target(ACCT, *SUPA), b3.monitoring(ACCT)):
            types = {r["Type"] for r in t["Resources"].values()}
            self.assertNotIn("AWS::DynamoDB::Table", types)
            for r in t["Resources"].values():
                self.assertNotEqual(r.get("DeletionPolicy"), "Delete")

    def test_no_template_uses_the_shared_role(self):
        for t in (b3.fetch_prices_target(ACCT), b3.email_on_target_target(ACCT), b3.subscribe_api_target(ACCT, *SUPA)):
            self.assertNotIn("flight-lambda-role", json.dumps(t))

    def test_no_partner_api_or_general_delivery_reachable(self):
        for t in (b3.fetch_prices_target(ACCT), b3.email_on_target_target(ACCT)):
            text = json.dumps(t)
            self.assertNotIn("partner_api", text)
            self.assertNotIn("general", json.dumps(t["Parameters"]))
            self.assertNotIn("TP_MARKER", text)
            self.assertNotIn("TP_TRS", text)

    def test_cli_renders_valid_json(self):
        import contextlib
        import io
        for args in (["foundation"], ["fare-queue-import"], ["fare-queue-import-resources"], ["fare-queue-target"],
                     ["fetch-prices"], ["email-on-target"], ["monitoring"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                b3._main(["x", args[0], ACCT])
            json.loads(buf.getvalue())
        with self.assertRaises(ValueError):
            b3.foundation("12345")


if __name__ == "__main__":
    unittest.main()
