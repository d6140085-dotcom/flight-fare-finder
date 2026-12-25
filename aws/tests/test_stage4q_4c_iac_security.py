"""Stage 4Q-4C regression tests: IAM LeadingKeys Null guards and S3 object-version pinning.

Offline only: builds templates in memory with a synthetic account id; no AWS calls.
"""
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
sys.path.insert(0, str(AWS / "stacks"))
import build_b3_stage0c as b3  # noqa: E402
import build_b6_partner_link_state as b6  # noqa: E402
import build_m1_fetch_prices as m1_fetch  # noqa: E402

ACCT = "123456789012"                                   # synthetic account id
TABLE_ARN = f"arn:aws:dynamodb:ap-southeast-2:{ACCT}:table/partner_link_state"
NULL_GUARD = {"dynamodb:LeadingKeys": "false"}
FETCH_SIX = {"Parser", "Wrapper", "Schedule", "SchedulePermission", "FlightParserLogs", "FlightParserWrapperLogs"}


def _parser_role_statements(foundation):
    roles = [r for r in foundation["Resources"].values()
             if r["Type"] == "AWS::IAM::Role" and r["Properties"].get("RoleName") == "flight-parser-role"]
    assert len(roles) == 1, roles
    return [s for pol in roles[0]["Properties"].get("Policies", []) for s in pol["PolicyDocument"]["Statement"]]


class IamNullGuardTests(unittest.TestCase):
    def test_rate_statement(self):
        self.assertEqual(b6.parser_statement(ACCT), {
            "Sid": "B63dPartnerRateLimiter", "Effect": "Allow", "Action": ["dynamodb:UpdateItem"],
            "Resource": TABLE_ARN,
            "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["rate#*"]}, "Null": NULL_GUARD}})

    def test_cache_statement(self):
        self.assertEqual(b6.cache_statement(ACCT), {
            "Sid": "B63dPartnerLinkCache", "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem"],
            "Resource": TABLE_ARN,
            "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["link#*"]}, "Null": NULL_GUARD}})

    def test_null_value_is_string_false(self):
        # "false" (string) means "the key must be present"; "true" or a bool would change the meaning
        for st in b6.parser_statements(ACCT):
            self.assertIs(type(st["Condition"]["Null"]["dynamodb:LeadingKeys"]), str)
            self.assertEqual(st["Condition"]["Null"]["dynamodb:LeadingKeys"], "false")

    def test_foundation_parser_role_carries_both_guards(self):
        stmts = _parser_role_statements(b3.foundation(ACCT))
        by_sid = {s.get("Sid"): s for s in stmts}
        for sid in ("B63dPartnerRateLimiter", "B63dPartnerLinkCache"):
            self.assertIn(sid, by_sid)
            self.assertEqual(by_sid[sid]["Condition"]["Null"], NULL_GUARD)
        self.assertEqual(by_sid["B63dPartnerRateLimiter"], b6.parser_statement(ACCT))
        self.assertEqual(by_sid["B63dPartnerLinkCache"], b6.cache_statement(ACCT))

    def test_no_other_statement_gained_a_null_condition(self):
        f = b3.foundation(ACCT)
        guarded = [(r.get("Properties", {}).get("RoleName"), s.get("Sid"))
                   for r in f["Resources"].values() if r["Type"] == "AWS::IAM::Role"
                   for pol in r["Properties"].get("Policies", []) for s in pol["PolicyDocument"]["Statement"]
                   if "Null" in (s.get("Condition") or {})]
        self.assertEqual(sorted(guarded), [("flight-parser-role", "B63dPartnerLinkCache"),
                                           ("flight-parser-role", "B63dPartnerRateLimiter")])

    def test_trust_policy_unchanged(self):
        for r in b3.foundation(ACCT)["Resources"].values():
            if r["Type"] == "AWS::IAM::Role":
                self.assertEqual(r["Properties"]["AssumeRolePolicyDocument"], b3.TRUST)


class S3VersionPinTests(unittest.TestCase):
    def setUp(self):
        self.t = b3.fetch_prices_target(ACCT)
        self.p = self.t["Parameters"]["ArtifactS3VersionId"]

    def test_parser_and_wrapper_pin_same_parameter(self):
        for lid in ("Parser", "Wrapper"):
            code = self.t["Resources"][lid]["Properties"]["Code"]
            self.assertEqual(code, {"S3Bucket": f"flight-artifacts-{ACCT}",
                                    "S3Key": {"Fn::Sub": "artifacts/flight-fare-check/${ArtifactGitSha}.zip"},
                                    "S3ObjectVersion": {"Ref": "ArtifactS3VersionId"}})

    def test_parameter_is_required(self):
        self.assertNotIn("Default", self.p)                 # CloudFormation rejects a deploy that omits it
        self.assertEqual(self.p["Type"], "String")
        self.assertGreaterEqual(self.p["MinLength"], 1)

    def test_pattern_rejects_empty_and_accepts_real_version_ids(self):
        rx = re.compile(self.p["AllowedPattern"])
        self.assertIsNone(rx.fullmatch(""))
        for bad in (" ", "a b", "x/y", "x\n", "${ArtifactGitSha}"):
            self.assertIsNone(rx.fullmatch(bad), bad)
        for good in ("ExampleVersionId0123456789abcdEF", "Example.Version_Id-2", "a_b-c.d"):   # synthetic
            self.assertIsNotNone(rx.fullmatch(good), good)

    def test_literal_null_version_is_rejected_by_rule(self):
        rule = self.t["Rules"]["ArtifactVersionPinned"]
        self.assertNotIn("RuleCondition", rule)              # always evaluated
        self.assertEqual(rule["Assertions"][0]["Assert"],
                         {"Fn::Not": [{"Fn::Equals": [{"Ref": "ArtifactS3VersionId"}, "null"]}]})

    def test_canary_rule_unchanged(self):
        self.assertIn("CanaryNeedsCompleteConfig", self.t["Rules"])
        self.assertEqual(set(self.t["Rules"]), {"CanaryNeedsCompleteConfig", "ArtifactVersionPinned"})

    def test_git_sha_still_selects_key(self):
        self.assertIn("ArtifactGitSha", self.t["Parameters"])
        self.assertEqual(b3.ARTIFACT_KEYS["fare-check"], "artifacts/flight-fare-check/${ArtifactGitSha}.zip")

    def test_not_code_sha256(self):
        self.assertNotEqual(self.p.get("AllowedPattern"), b3.CODE_SHA_RE)
        self.assertNotIn("ExpectedCodeSha256", json.dumps(self.t["Resources"]["Parser"]["Properties"]["Code"]))

    def test_no_hardcoded_version_or_account_in_builder(self):
        src = (AWS / "stacks" / "build_b3_stage0c.py").read_text()
        uses = re.findall(r'"S3ObjectVersion":\s*([^}]*\})', src)
        self.assertEqual(uses, ['{"Ref": "ArtifactS3VersionId"}'])   # only ever the parameter, never a literal
        self.assertIsNone(re.search(r"(?<![0-9])[0-9]{12}(?![0-9])", src))

    def test_notification_and_other_templates_unaffected(self):
        n = b3.email_on_target_target(ACCT)
        self.assertNotIn("ArtifactS3VersionId", n["Parameters"])
        self.assertNotIn("S3ObjectVersion", n["Resources"]["Notification"]["Properties"]["Code"])
        self.assertNotIn("ArtifactVersionPinned", n.get("Rules", {}))
        for t in (n, b3.foundation(ACCT), b3.fare_queue_target(ACCT), b3.monitoring(ACCT)):
            self.assertNotIn("ArtifactS3VersionId", json.dumps(t))
            self.assertNotIn("S3ObjectVersion", json.dumps(t))

    def test_unpinned_code_helper_unchanged(self):
        self.assertEqual(set(b3._code(ACCT, "notification")), {"S3Bucket", "S3Key"})


class FetchPricesResourceImpactTests(unittest.TestCase):
    def setUp(self):
        self.base, self.t = m1_fetch.template(ACCT), b3.fetch_prices_target(ACCT)
        self.r = self.t["Resources"]

    def test_six_original_logical_ids_kept_and_types_unchanged(self):
        self.assertEqual(set(self.base["Resources"]), FETCH_SIX)
        for lid in FETCH_SIX:
            self.assertEqual(self.r[lid]["Type"], self.base["Resources"][lid]["Type"])
        self.assertEqual(set(self.r) - FETCH_SIX, {"ParserInvokeConfig", "WrapperInvokeConfig"})

    def test_no_iam_resources(self):
        self.assertFalse([k for k, v in self.r.items() if v["Type"].startswith("AWS::IAM::")])

    def test_safe_defaults(self):
        P = self.t["Parameters"]
        self.assertEqual(P["ScheduleState"]["Default"], "DISABLED")
        self.assertEqual(P["FarecheckMode"]["Default"], "dry_run")
        self.assertEqual(self.r["Schedule"], self.base["Resources"]["Schedule"])

    def test_runtime_settings_unchanged(self):
        for lid, handler, cfg in (("Parser", "parser.handler", b3.PARSER_CFG), ("Wrapper", "wrapper.handler", b3.WRAPPER_CFG)):
            p = self.r[lid]["Properties"]
            self.assertEqual((p["Runtime"], p["Handler"], p["Timeout"], p["MemorySize"], p["ReservedConcurrentExecutions"]),
                             (self.base["Resources"][lid]["Properties"]["Runtime"], handler,
                              cfg["timeout"], cfg["memory"], cfg["reserved"]))
        self.assertEqual((b3.PARSER_CFG["timeout"], b3.PARSER_CFG["memory"], b3.PARSER_CFG["reserved"]), (120, 256, 5))
        self.assertEqual((b3.WRAPPER_CFG["timeout"], b3.WRAPPER_CFG["memory"], b3.WRAPPER_CFG["reserved"]), (300, 256, 1))

    def test_no_removal_or_replacement(self):
        imp = b3.impact(self.base, self.t)
        self.assertFalse([k for k, v in imp.items() if v["action"] == "REMOVE" or v["replacement_risk"]], imp)


if __name__ == "__main__":
    unittest.main()
