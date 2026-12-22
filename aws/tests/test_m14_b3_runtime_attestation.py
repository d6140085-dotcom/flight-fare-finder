"""B3 Stage 0-C: redacted runtime-configuration attestation (deploy_verify.py runtime gate and
collect_runtime_attestation.py).

Offline only: synthetic account 123456789012, fake Lambda/STS clients shaped like boto3
responses, no AWS call. Reuses the helpers of test_m14_b3_stage0c_review.

Run: python3 -m unittest aws/tests/test_m14_b3_runtime_attestation.py
"""
import copy
import hashlib
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_m14_b3_stage0c_review as R  # noqa: E402

dv, cra, b3 = R.dv, R.cra, R.b3
N, P, W = "flight-fare-notification", "flight-parser", "flight-parser-wrapper"
PRE, FETCH = "notification-pre-enable", "fetch-prices"
MARKER = "synthetic-marker-7f3a"                     # stands in for an affiliate identifier
DIGEST = hashlib.sha256(b"canary-inbox@example.com").hexdigest()
UNKNOWN_VALUE = "synthetic-unknown-value-91c2"


def env_with(stage, fn, **changes):
    env = R.live_env(stage, fn)
    for k, v in changes.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    return env


def pre(env=None, **over):
    att = R.attest(PRE, N, R.NC, env=env) if env is not None else None
    if att is not None:
        over.setdefault("attestations", {N: att})
    return R.pre_enable(**over)


def fetch(parser_env=None, wrapper_env=None, **over):
    atts = {P: R.attest(FETCH, P, R.FC, env=parser_env), W: R.attest(FETCH, W, R.FC, env=wrapper_env)}
    over.setdefault("attestations", atts)
    return R.fetch_prices(**over)


def failed_settings(rep, fn):
    return {k: v for k, v in rep.get("runtime_settings", {}).get(fn, {}).items() if v != "VERIFIED"}


class StageContractTests(unittest.TestCase):
    def test_correct_stage4_configuration(self):
        rep = fetch()
        self.assertTrue(rep["ok"], rep["failures"])
        for fn in (P, W):
            self.assertTrue(rep["runtime_settings"][fn])
            self.assertEqual(set(rep["runtime_settings"][fn].values()), {"VERIFIED"})
        self.assertEqual(rep["stage_number"], 4)

    def test_correct_stage5_configuration(self):
        rep = pre()
        self.assertTrue(rep["ok"], rep["failures"])
        s = rep["runtime_settings"][N]
        for k in ("AFFILIATE_LINK_MODE", "DELIVERY_SCOPE", "EMAIL_TEMPLATE", "CLAIM_SECONDS", "QUEUE_VISIBILITY_SECONDS",
                  "LEGACY_HISTORY_READ", "LEGACY_DUAL_WRITE", "RECHECK_SUBSCRIPTION", "CANARY_RECIPIENT_SHA256"):
            self.assertEqual(s[k], "VERIFIED", k)
        self.assertEqual(rep["stage_number"], 5)

    def test_only_relevant_settings_are_required(self):
        c = dv.runtime_contract(FETCH, R.ACCT)
        self.assertNotIn("AFFILIATE_LINK_MODE", c[W])               # the wrapper never reads it
        self.assertNotIn("DELIVERY_SCOPE", c[W])
        self.assertNotIn("NOTIFY_MESSAGE_VERSION", dv.runtime_contract(PRE, R.ACCT)[N])
        self.assertNotIn("CLAIM_SECONDS", c[P])

    def test_template_and_safety_layers_agree(self):
        for (stage, fn), safety in dv.SAFETY.items():
            contract = dv.runtime_contract(stage, R.ACCT)[fn]
            for k, v in safety.items():
                self.assertTrue(contract[k] is v or contract[k] == v, (stage, fn, k))
        with self.assertRaises(ValueError):                         # a relaxed template would be caught
            orig = dv.STAGES[FETCH]["template_params"]
            try:
                dv.STAGES[FETCH]["template_params"] = dict(orig, AffiliateLinkMode="partner_api")
                dv.runtime_contract(FETCH, R.ACCT)
            finally:
                dv.STAGES[FETCH]["template_params"] = orig

    def test_wrong_affiliate_mode(self):
        for mode in ("partner_api", "direct", "DISABLED "):
            with self.subTest(mode):
                rep = fetch(parser_env=env_with(FETCH, P, AFFILIATE_LINK_MODE=mode))
                self.assertFalse(rep["ok"])
                self.assertEqual(failed_settings(rep, P), {"AFFILIATE_LINK_MODE": "MISMATCH"})
                self.assertEqual(failed_settings(pre(env_with(PRE, N, AFFILIATE_LINK_MODE=mode)), N),
                                 {"AFFILIATE_LINK_MODE": "MISMATCH"})

    def test_wrong_delivery_scope(self):
        for scope in ("canary", "general", ""):
            with self.subTest(scope):
                self.assertEqual(failed_settings(pre(env_with(PRE, N, DELIVERY_SCOPE=scope)), N),
                                 {"DELIVERY_SCOPE": "MISMATCH"})
                self.assertFalse(fetch(parser_env=env_with(FETCH, P, DELIVERY_SCOPE=scope))["ok"])

    def test_canary_values_must_be_empty_before_stage8(self):
        rep = pre(env_with(PRE, N, CANARY_ROUTE="TPE-TYO", CANARY_RECIPIENT_SHA256=DIGEST))
        self.assertEqual(failed_settings(rep, N), {"CANARY_ROUTE": "MISMATCH", "CANARY_RECIPIENT_SHA256": "MISMATCH"})

    def test_missing_required_setting(self):
        for k in ("CLAIM_SECONDS", "DELIVERY_SCOPE", "EMAIL_TEMPLATE", "LEGACY_DUAL_WRITE"):
            with self.subTest(k):
                rep = pre(env_with(PRE, N, **{k: None}))
                self.assertFalse(rep["ok"])
                self.assertEqual(failed_settings(rep, N), {k: "MISMATCH"})

    def test_invalid_message_version(self):
        for v in ("2", "3", ""):
            with self.subTest(v):
                rep = fetch(parser_env=env_with(FETCH, P, NOTIFY_MESSAGE_VERSION=v))
                self.assertEqual(failed_settings(rep, P), {"NOTIFY_MESSAGE_VERSION": "MISMATCH"})

    def test_farecheck_mode_live_refused(self):
        rep = fetch(parser_env=env_with(FETCH, P, FARECHECK_MODE="live"), wrapper_env=env_with(FETCH, W, FARECHECK_MODE="live"))
        self.assertEqual(failed_settings(rep, P), {"FARECHECK_MODE": "MISMATCH"})
        self.assertEqual(failed_settings(rep, W), {"FARECHECK_MODE": "MISMATCH"})

    def test_wrong_claim_duration(self):
        for v in ("120", "60", "0"):
            with self.subTest(v):
                rep = pre(env_with(PRE, N, CLAIM_SECONDS=v))
                self.assertFalse(rep["ok"])
                self.assertEqual(failed_settings(rep, N), {"CLAIM_SECONDS": "MISMATCH"})

    def test_inconsistent_queue_visibility(self):
        self.assertFalse(R.pre_enable(queue=R.queue(visibility="180"))["ok"])          # live queue not updated
        rep = pre(env_with(PRE, N, QUEUE_VISIBILITY_SECONDS="300"))                    # env differs from queue
        self.assertFalse(rep["ok"])
        self.assertTrue(any("VisibilityTimeout differs" in f for f in rep["failures"]))
        self.assertFalse(R.pre_enable(queue=R.queue(max_receive=3))["ok"])             # redrive weakened
        self.assertFalse(R.pre_enable(queue=None)["ok"])
        cfg = dict(R.fn_config(N, R.NC), Timeout=200)                                 # live timeout breaks timing
        self.assertFalse(R.pre_enable(functions={N: cfg}, attestations={N: R.attest(PRE, N, R.NC, config=cfg)})["ok"])

    def test_unexpected_setting_is_a_mismatch_and_never_output(self):
        rep = pre(env_with(PRE, N, DEBUG_SEND_ALL=UNKNOWN_VALUE, TP_MARKER=MARKER))
        self.assertFalse(rep["ok"])
        self.assertEqual(failed_settings(rep, N), {"DEBUG_SEND_ALL": "MISMATCH", "TP_MARKER": "MISMATCH"})


class EvidenceIntegrityTests(unittest.TestCase):
    def test_manually_asserted_configuration_is_not_evidence(self):
        typed = {"function": {"FunctionName": N}, "environment": {"status": "READ", "values": R.live_env(PRE, N)}}
        rep = R.pre_enable(attestations={N: typed})
        self.assertFalse(rep["ok"])
        self.assertTrue(any("manually asserted" in f for f in rep["failures"]))
        self.assertEqual(set(rep["runtime_settings"][N].values()), {"UNVERIFIED"})

    def test_edited_attestation_is_detected(self):
        att = R.attest(PRE, N, R.NC, env=env_with(PRE, N, DELIVERY_SCOPE="canary"))
        att["environment"]["values"]["DELIVERY_SCOPE"] = "disabled"                  # hand-edited to pass
        rep = R.pre_enable(attestations={N: att})
        self.assertFalse(rep["ok"])
        self.assertTrue(any("digest" in f for f in rep["failures"]))
        no_request = R.attest(PRE, N, R.NC)
        no_request["request_id"] = None
        no_request["evidence_sha256"] = dv.evidence_digest(no_request)
        self.assertFalse(R.pre_enable(attestations={N: no_request})["ok"])

    def test_missing_attestation_fails_closed(self):
        rep = R.pre_enable(attestations={})
        self.assertFalse(rep["ok"])
        self.assertEqual(set(rep["runtime_settings"][N].values()), {"UNVERIFIED"})
        self.assertFalse(R.pre_enable(attestations=None)["ok"])

    def test_unreadable_environment_fails_closed(self):
        """What the B3-A audit identity gets: kms:Decrypt is denied, Environment carries an Error."""
        denied = {"Error": {"ErrorCode": "AccessDeniedException", "Message": "synthetic: not authorized to kms:Decrypt"}}
        att = R.attest(PRE, N, R.NC, environment=denied)
        self.assertEqual(att["environment"], {"status": "UNREADABLE", "error_code": "AccessDeniedException"})
        self.assertNotIn("synthetic: not authorized", json.dumps(att))              # message not stored
        rep = R.pre_enable(attestations={N: att})
        self.assertFalse(rep["ok"])
        self.assertEqual(set(rep["runtime_settings"][N].values()), {"UNVERIFIED"})
        self.assertTrue(any("could not be read" in f for f in rep["failures"]))
        empty = R.attest(PRE, N, R.NC, environment={})
        self.assertEqual(empty["environment"]["status"], "UNREADABLE")

    def test_wrong_function_identity(self):
        parser_att = R.attest(FETCH, P, R.NC)                                          # another function's evidence
        parser_att["stage"] = PRE
        parser_att["evidence_sha256"] = dv.evidence_digest(parser_att)
        self.assertFalse(R.pre_enable(attestations={N: parser_att})["ok"])
        other_account = R.attest(PRE, N, R.NC, account="210987654321",
                                 config=dict(R.fn_config(N, R.NC), FunctionArn=R.fn_config(N, R.NC)["FunctionArn"]
                                             .replace(R.ACCT, "210987654321")))
        self.assertFalse(R.pre_enable(attestations={N: other_account})["ok"])
        other_region = R.attest(PRE, N, R.NC, config=dict(R.fn_config(N, R.NC), FunctionArn=R.fn_config(N, R.NC)
                                                          ["FunctionArn"].replace("ap-southeast-2", "us-east-1")))
        self.assertFalse(R.pre_enable(attestations={N: other_region})["ok"])

    def test_wrong_code_hash(self):
        wrong = "B" * 43 + "="
        rep = R.pre_enable(attestations={N: R.attest(PRE, N, wrong)})
        self.assertFalse(rep["ok"])
        self.assertTrue(any("attested CodeSha256" in f for f in rep["failures"]))

    def test_stale_or_mismatched_evidence(self):
        cases = {
            "stale": R.attest(PRE, N, R.NC, read_at=R.NOW - timedelta(seconds=dv.MAX_EVIDENCE_AGE_S + 1)),
            "future": R.attest(PRE, N, R.NC, read_at=R.NOW + timedelta(seconds=dv.MAX_CLOCK_SKEW_S + 60)),
            "read before last change": R.attest(PRE, N, R.NC, read_at=R.NOW - timedelta(minutes=11)),
            "other revision": R.attest(PRE, N, R.NC, config=dict(R.fn_config(N, R.NC), RevisionId="other-revision")),
            "other stage": R.attest(FETCH, N, R.NC, env=R.live_env(PRE, N)),
        }
        for name, att in cases.items():
            with self.subTest(name):
                self.assertFalse(R.pre_enable(attestations={N: att})["ok"])
        other_commit = R.attest(PRE, N, R.NC)
        other_commit["reviewed_git_sha"] = R.OTHER_SHA
        other_commit["evidence_sha256"] = dv.evidence_digest(other_commit)
        self.assertFalse(R.pre_enable(attestations={N: other_commit})["ok"])

    def test_config_read_back_still_must_not_carry_environment(self):
        cfg = dict(R.fn_config(N, R.NC), Environment={"Variables": {}})
        self.assertFalse(R.pre_enable(functions={N: cfg})["ok"])


class PrivacyTests(unittest.TestCase):
    def test_no_secret_or_identifier_in_attestation_or_report(self):
        env = env_with(PRE, N, TP_MARKER=MARKER, TP_TRS=MARKER + "-trs", CANARY_RECIPIENT_SHA256=DIGEST,
                       SOME_TOKEN=UNKNOWN_VALUE)
        att = R.attest(PRE, N, R.NC, env=env, digest=DIGEST)
        rep = R.pre_enable(attestations={N: att})
        for blob in (json.dumps(att), json.dumps(rep)):
            for secret in (MARKER, DIGEST, UNKNOWN_VALUE):
                self.assertNotIn(secret, blob)
        self.assertEqual(att["environment"]["sensitive"]["TP_MARKER"], {"present": True})
        self.assertEqual(att["environment"]["sensitive"]["CANARY_RECIPIENT_SHA256"]["comparison"], "VERIFIED")
        self.assertIn("SOME_TOKEN", att["environment"]["keys"])                      # the name only
        self.assertNotIn("SOME_TOKEN", att["environment"]["values"])
        self.assertLessEqual(set(att["environment"]["values"]), dv.public_keys())    # allowlist, not denylist

    def test_report_carries_statuses_not_values(self):
        rep = pre()
        text = json.dumps(rep)
        for value in ("reference", "/flight/dedup-pepper", "長榮航空", "https://sqs."):
            self.assertNotIn(value, text)
        self.assertEqual(set(rep["evidence"][N]), {"request_id", "read_at", "evidence_sha256"})

    def test_canary_digest_comparison_never_outputs_the_digest(self):
        for expected, result in ((DIGEST, "VERIFIED"), ("0" * 64, "MISMATCH"), (None, "UNVERIFIED")):
            red = dv.redact_environment({"Variables": {"CANARY_RECIPIENT_SHA256": DIGEST}}, expected_canary_digest=expected)
            self.assertEqual(red["sensitive"]["CANARY_RECIPIENT_SHA256"]["comparison"], result)
            self.assertNotIn(DIGEST, json.dumps(red))
        unset = dv.redact_environment({"Variables": {}})
        self.assertEqual(unset["sensitive"]["CANARY_RECIPIENT_SHA256"]["comparison"], "UNSET")

    def test_collector_is_read_only_and_imports_no_sdk_at_module_level(self):
        src = (R.AWS / "scripts" / "collect_runtime_attestation.py").read_text(encoding="utf-8")
        head = src.split("def main(")[0]
        self.assertNotIn("import boto3", head)
        import re
        self.assertEqual(set(re.findall(r"(?:lambda_client|sts_client)\.(\w+)\(", src)),
                         {"get_function_configuration", "get_caller_identity"})
        self.assertEqual(re.findall(r'\.client\("(\w+)"\)', src), ["lambda", "sts"])   # no KMS, no writes
        self.assertNotIn("boto3", (R.AWS / "scripts" / "deploy_verify.py").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            cra.collect(lambda_client=None, sts_client=None, function="github-api-bridge", stage=PRE,
                        reviewed_git_sha=R.SHA)


class FutureStageTests(unittest.TestCase):
    def test_stage6_and_later_are_defined_not_active(self):
        self.assertEqual([s["number"] for s in dv.STAGES.values() if s["active"]], [4, 5])
        self.assertFalse(dv.STAGES["notification-post-enable"]["active"])
        self.assertEqual(sorted(dv.FUTURE_RUNTIME_REQUIREMENTS), [6, 7, 8])
        self.assertIn("partner_api", json.dumps(dv.FUTURE_RUNTIME_REQUIREMENTS[8]))
        att = R.attest("notification-post-enable", N, R.NC)
        rep = dv.verify_functions(stage="notification-post-enable", manifest=R.MANIFEST, reviewed_git_sha=R.SHA,
                                  account=R.ACCT, functions={N: R.fn_config(N, R.NC)}, attestations={N: att},
                                  stack=R.stack(**dict(R.NSTACK, TriggerState="ENABLED")), mapping=R.mapping("Enabled"),
                                  mapping_uuid=R.UUID, rule=R.rule(), queue=R.queue(), now=R.NOW)
        self.assertFalse(rep["ok"])
        self.assertNotIn("enable_parameters", R.pre_enable())

    def test_existing_controls_unchanged(self):
        t = b3.email_on_target_target(R.ACCT)
        self.assertEqual(t["Parameters"]["AffiliateLinkMode"]["AllowedValues"], ["disabled"])
        self.assertNotIn("general", t["Parameters"]["DeliveryScope"]["AllowedValues"])
        self.assertEqual(t["Parameters"]["TriggerState"]["Default"], "DISABLED")
        self.assertEqual(b3.fetch_prices_target(R.ACCT)["Parameters"]["ScheduleState"]["Default"], "DISABLED")
        w = b3.fetch_prices_target(R.ACCT)["Resources"]["WrapperInvokeConfig"]["Properties"]
        self.assertEqual(w["MaximumRetryAttempts"], 0)


if __name__ == "__main__":
    unittest.main()
