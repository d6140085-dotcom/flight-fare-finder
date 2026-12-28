"""Offline tests for scripts/sync_gate.py v0.5 and scripts/sync_history_check.py, scripts/sync_evidence_git.py (Stage 4Q-4H ... 4H-9D).

Public-repository safe: every fixture is synthetic (account 123456789012, synthetic hashes); the
real restricted record is checked only when SYNC_RESTRICTED_DIR points at it (otherwise SKIPPED).

Cases A-H, handoff/1.2 rules H1-H7, Markdown/JSON critical-field consistency (with mutations of the
Markdown only), result semantics, and CLI fail-closed behaviour.

    python3 -I -B scripts/test_sync_gate.py      (or: python3 -B -m unittest scripts/test_sync_gate.py)
"""
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import sync_gate as g  # noqa: E402

STATE_PATH = ROOT / "docs" / "PROJECT-STATE.md"
RECEIPTS = ROOT / "docs" / "sync-receipts"
NOW = datetime(2026, 12, 28, 8, 40, tzinfo=timezone.utc)      # fixed clock: 2026-12-28 16:40 Taipei
M14 = "vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA="
TREE = "dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd"
TEXT = STATE_PATH.read_text(encoding="utf-8")
WIN = "d91354a870ab9072e6a46b843e65d0fe6a9b9f05"
CLOUD = "5c5c288bea0c73f57546f229ac542d75fb58d335"
PARENT = "7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc"
HISTORICAL = {               # receipts kept in the restricted record: state version and sha256 (never change)
    "2026-12-26-stage4q-4h-claude.json": ("0.2", "26c2eab092481bc9760c355a3e2d64458b0c0f2d24bc446945fa3c116eeb45e5"),
    "2026-12-26-stage4q-4h2-claude.json": ("0.3", "b178e7157a73994fd2d12faf490c276f4534e863dc5b0367e4b15a673ecdcac7"),
    "2026-12-26-stage4q-4h3-claude.json": ("0.4", "e009d926e71536361607ea4ce16a5bcb34a52a870180119aa8490121435ea85a"),
}
REAL_RESTRICTED = os.environ.get("SYNC_RESTRICTED_DIR")
REAL_EVIDENCE_COMMIT = os.environ.get("SYNC_EVIDENCE_COMMIT")
POLICY = g.load_policy(ROOT / "docs" / "sync" / "disclosure-policy.json")
SYN = {                     # synthetic stand-ins for every RESTRICTED field
    "account": "123456789012",
    "production.functions.flight-parser.code_sha256": "SYNTHETIC-PARSER-LIVE-CODE",
    "production.functions.flight-parser-wrapper.code_sha256": "SYNTHETIC-WRAPPER-LIVE-CODE",
    "production.concurrency.limit": 7,          # synthetic: never the real restricted values
    "production.concurrency.unreserved": 7,
    "account_quota.readbacks.2026-12-28.limit": 2000,
    "artifact.bucket": "flight-artifacts-123456789012",
    "artifact.version_id": "ExampleVersionId0123456789abcdEF",
}


def state():
    return g.load_state_text(TEXT)


def receipts_by_time():
    """Public receipts ordered by their own observed_at (file names are not timestamps: "4h11a" < "4h9b")."""
    return sorted(RECEIPTS.glob("*.json"), key=lambda f: (g.parse_time(json.loads(f.read_text(encoding="utf-8"))["observed_at"]), f.name))


def legacy_quota(s):
    """The state as it was before dated quota read-backs (v0.6 semantics): production snapshot only."""
    s = copy.deepcopy(s)
    s.pop("account_quota", None)
    s["restricted_record"]["evidence_repository"].pop("revisions", None)
    s["blockers"] = ["quota" if b == "reserved-concurrency-availability" else b for b in s["blockers"]]
    return s


def resolved_state():
    """The public state with every reference replaced by a synthetic value (as if resolved)."""
    s = state()
    for path, v in list(g.leaves(s)):
        if g.is_redacted(v):
            g._set_path(s, path, SYN[path])
    return s


def synthetic_record(tmp):
    """(public state, restricted dir) built from synthetic values: the same mechanism as the real one."""
    full = resolved_state()
    full["restricted_record"].pop("evidence_repository", None)          # v1-only synthetic record
    full.pop("account_quota", None)                                      # Q0 predates the 2026-12-28 read-back
    full["blockers"] = ["quota" if x == "reserved-concurrency-availability" else x for x in full["blockers"]]
    pub, evs = g.redact_state(full, POLICY, {"label": "C", "source": "synthetic", "observed_at": "2026-12-25"})
    rr = Path(tmp)
    (rr / "evidence").mkdir(parents=True, exist_ok=True)
    (rr / "history").mkdir(exist_ok=True)
    for ev in evs:
        (rr / "evidence" / f"{ev['id']}.json").write_text(json.dumps(ev), encoding="utf-8")
    (rr / "history" / "old-receipt.json").write_text('{"state_version": "0.4"}', encoding="utf-8")
    items = [{"path": str(f.relative_to(rr)), "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
             for f in sorted(rr.rglob("*")) if f.is_file()]
    (rr / "manifest.json").write_text(json.dumps({"schema": g.MANIFEST_SCHEMA, "items": items}), encoding="utf-8")
    pub["restricted_record"] = dict(pub["restricted_record"],
        manifest_sha256=hashlib.sha256((rr / "manifest.json").read_bytes()).hexdigest(),
        historical_receipts=[{"name": "old-receipt.json", "state_version": "0.4",
                              "sha256": hashlib.sha256((rr / "history" / "old-receipt.json").read_bytes()).hexdigest()}])
    return pub, rr


def pre_tree_state():
    """The v0.3 situation (Windows tree not observed), for tree-identity tests."""
    s = state()
    s["iac"]["workspaces"]["owner-windows"].update(commit="d91354a", tree=None)
    s["iac"]["tree_identity"] = "UNVERIFIED"
    return s


def synthetic_text(s):
    """A minimal Markdown consistent with `s` by construction (for tests that change the state)."""
    return "\n".join([g.render_critical_table(s), "", *g.required_lines(s), "",
                      "<!-- sync-state:begin -->", "```json", json.dumps(s), "```", "<!-- sync-state:end -->"])


def receipt(s=None):
    s = s or state()
    p = s["production"]
    return {
        "schema": "sync-receipt/1", "observed_at": "2026-12-28T16:35:00+08:00", "state_version": s["version"],
        "repository": (s.get("repository") or {}).get("name"), "repo_commit": CLOUD, "gate_version": g.GATE,
        "handoff_format": "handoff/1.2", "agent": "claude-code", "operation": "docs",
        "authority_notice": g.AUTHORITY_NOTICE,
        "workspace": {"id": "claude-cloud", "path": "/home/claude/flight-fare-finder",
                      "branch": "docs/stage4q-4h-sync-gate", "base_commit": "0c85d5e01322c3401d122bc51787abf20820a651"},
        "files_modified": [{"workspace": "claude-cloud", "path": "docs/PROJECT-STATE.md"}],
        "production": {"status": p["status"], "snapshot_observed_at": p["observed_at"],
                       "functions": {fn: {"code_sha256": f["code_sha256"]} for fn, f in p["functions"].items()}},
        "target": {"deployed": False},
        "migration_scope": copy.deepcopy(s["target"]["change_set_expected"]),
        "quota_blocked": g.quota_blocked(s), "schedule_state": "DISABLED",
        "reserved_concurrency_availability": (s.get("account_quota") or {}).get("reserved_concurrency_availability"),
        "tree_identity": g.tree_identity(s, {})[0], "tree_evidence": {},
        "tests": [{k: t[k] for k in ("scope", "passed", "skipped", "failed")} for t in s["tests"]],
        "constraints": copy.deepcopy(s["constraints"]),
        "constraints_verbatim_match": f"{len(s['constraints'])}/{len(s['constraints'])}",
        "key_dates_acknowledged": list(s["key_dates_versions"]),
        "authorization_claims": list(s["authorization"]["granted"]),
        "claims": [{"claim": "production is M1 legacy", "label": "C", "source": "owner AWS CLI read-back",
                    "observed_at": "2026-12-25"}],
        "uncertainties": [],
        "treating_unconfirmed_as_unconfirmed": True,
        "conflicts": [], "unknowns": [u["id"] for u in s["unverified"]],
        "next_action": copy.deepcopy(s["next_action"]),
        "disposition": "PENDING",
    } | ({"state_transition": {"from": s["transition"]["from"], "to": s["transition"]["to"],
                               "changed_fields": s["transition"]["evidence_changes"]
                               + s["transition"]["dependent_changes"] + s["transition"]["bookkeeping_changes"]}}
         if s.get("transition") else {})


def run(r, s=None, now=NOW, restricted=None, expect=None):
    if s is None:
        return g.check_receipt(state(), r, now, TEXT, restricted, expect)
    return g.check_receipt(s, r, now, synthetic_text(s), restricted, expect)


def status(report, cid):
    return next(c["status"] for c in report["checks"] if c["id"] == cid)


def rule(report, h):
    return report["handoff_validation"]["rules"][h]["status"]


class StateFileTests(unittest.TestCase):
    def test_real_state_passes_self_check_including_consistency(self):
        self.assertEqual(g.self_check(state(), TEXT), [])

    def test_baseline_docs_receipt_needs_review_not_pass(self):
        rep = run(receipt())
        self.assertEqual(rep["result"], "REVIEW_REQUIRED", rep)
        self.assertEqual(rep["handoff_validation"]["status"], "REVIEW_REQUIRED")
        self.assertEqual(rep["synchronization"]["status"], "COMPLETE_WITH_UNVERIFIED")
        self.assertEqual(rep["deployment_readiness"]["status"], "NOT_EVALUATED")
        self.assertEqual(rep["authorization"]["status"], "NOT_GRANTED_BY_THIS_GATE")
        self.assertFalse(rep["deployment_ready"])
        self.assertEqual(status(rep, "SYNC-04"), "PASS")

    def test_latest_receipt_is_consistent_and_history_is_indexed(self):
        files = receipts_by_time()
        self.assertEqual([f.name for f in files][-1], "2026-12-28-stage4q-4h12b-claude.json")
        self.assertEqual([json.loads(f.read_text(encoding="utf-8"))["state_version"] for f in files], ["0.5", "0.6", "0.6", "0.7", "0.7", "0.7", "0.7"])
        for old in files[:-1]:   # every receipt but the newest (4Q-4H-12B) predates the current revision
            self.assertEqual(status(run(json.loads(old.read_text(encoding="utf-8"))), "SYNC-01"), "FAIL", old.name)
        self.assertFalse(set(HISTORICAL) & {f.name for f in files}, "historical receipts belong to the restricted record")
        rep = run(json.loads(files[-1].read_text(encoding="utf-8")))
        self.assertEqual(rep["result"], "REVIEW_REQUIRED", (files[-1].name, rep))
        idx = {h["name"]: (h["state_version"], h["sha256"]) for h in state()["restricted_record"]["historical_receipts"]}
        self.assertEqual(idx, HISTORICAL)

    def test_constraints_count_and_sources(self):
        s = state()
        self.assertEqual(len(s["constraints"]), 82)
        self.assertTrue(all(c["text"] and c["source"] for c in s["constraints"]))
        self.assertNotIn("No AWS IAM modifications.", [c["text"] for c in s["constraints"]])


class CaseA_ProductionVsTarget(unittest.TestCase):
    def test_distinguished(self):
        s = state()
        self.assertEqual(s["production"]["status"], "M1_LEGACY")
        for fn in s["production"]["functions"]:
            self.assertEqual(s["production"]["functions"][fn]["handler"], "index.handler")
            self.assertNotEqual(s["production"]["functions"][fn]["code_sha256"], s["target"]["functions"][fn]["code_sha256"])
            self.assertEqual(s["target"]["functions"][fn]["code_sha256"], s["artifact"]["code_sha256"])
        self.assertIs(s["target"]["deployed"], False)

    def test_receipt_calling_target_deployed_fails(self):
        r = receipt()
        r["target"]["deployed"] = True
        self.assertEqual(status(run(r), "SYNC-02"), "FAIL")

    def test_receipt_claiming_m14_in_production_fails(self):
        r = receipt()
        r["production"]["status"] = "M1_4"
        self.assertEqual(run(r)["result"], "FAIL")

    def test_code_only_scope_rejected(self):
        r = receipt()
        r["migration_scope"]["modify"] = {"Parser": ["Code"], "Wrapper": ["Code"]}
        self.assertEqual(status(run(r), "SYNC-05"), "FAIL")
        r = receipt()
        r["migration_scope"]["preserve"] = r["migration_scope"]["preserve"][:5]
        self.assertEqual(status(run(r), "SYNC-05"), "FAIL")
        r = receipt()
        r["migration_scope"]["add"] = ["ParserInvokeConfig"]
        self.assertEqual(status(run(r), "SYNC-05"), "FAIL")

    def test_state_that_conflates_production_and_target_fails_self_check(self):
        s = state()
        s["production"]["functions"]["flight-parser"]["code_sha256"] = M14
        self.assertTrue(g.self_check(s))


class CaseB_WrongProductionCodeSha(unittest.TestCase):
    def test_wrong_codesha_rejected_as_conflict(self):
        s = resolved_state()
        r = receipt(s)
        r["production"]["functions"]["flight-parser"]["code_sha256"] = M14
        rep = run(r, s)
        self.assertEqual(status(rep, "SYNC-02"), "FAIL")
        self.assertEqual(rep["result"], "FAIL")
        self.assertIn("production-mismatch", json.dumps(rep["handoff_validation"]["rules"]["H7"]))

    def test_wrong_codesha_against_public_state_never_passes(self):
        r = receipt()
        r["production"]["functions"]["flight-parser"]["code_sha256"] = M14
        self.assertNotEqual(status(run(r), "SYNC-02"), "PASS")

    def test_state_is_not_overwritten(self):
        s = state()
        r = receipt(s)
        r["production"]["functions"]["flight-parser"]["code_sha256"] = M14
        run(r, s)
        self.assertNotEqual(s["production"]["functions"]["flight-parser"]["code_sha256"], M14)


class CaseC_CommitVsTree(unittest.TestCase):
    def ev(self, tree, label="C"):
        return {"owner-windows": {"tree": tree, "label": label, "source": "owner git rev-parse",
                                  "observed_at": "2026-12-28T07:00:00+08:00"}}

    def test_different_commits_not_identical_without_trees(self):
        s = pre_tree_state()
        r = receipt(s)
        r["tree_identity"] = "IDENTICAL"
        self.assertEqual(status(run(r, s), "SYNC-04"), "FAIL")

    def test_prefix_is_ignored_not_compared(self):
        s = pre_tree_state()
        r = receipt(s)
        r["tree_evidence"] = self.ev("dac92ee")
        self.assertEqual(status(run(r, s), "SYNC-04"), "UNVERIFIED")

    def test_prefix_is_not_a_tree(self):
        s = pre_tree_state()
        r = receipt(s)
        r["tree_evidence"] = self.ev("dac92ee")
        r["tree_identity"] = "IDENTICAL"
        self.assertEqual(status(run(r, s), "SYNC-04"), "FAIL")

    def test_report_labelled_tree_evidence_ignored(self):
        s = pre_tree_state()
        r = receipt(s)
        r["tree_evidence"] = self.ev(TREE, label="R")
        r["tree_identity"] = "IDENTICAL"
        self.assertEqual(status(run(r, s), "SYNC-04"), "FAIL")

    def test_sourced_equal_trees_are_identical(self):
        s = pre_tree_state()
        r = receipt(s)
        r["tree_evidence"] = self.ev(TREE)
        r["tree_identity"] = "IDENTICAL"
        self.assertEqual(status(run(r, s), "SYNC-04"), "PASS")

    def test_different_trees_must_be_surfaced_as_conflict(self):
        s = pre_tree_state()
        r = receipt(s)
        r["tree_evidence"] = self.ev("0" * 40)
        r["tree_identity"] = "DIFFERENT"
        rep = run(r, s)
        self.assertEqual(status(rep, "SYNC-04"), "DIFFERENT")
        self.assertEqual(rule(rep, "H7"), "FAIL")                       # not listed -> silently resolved
        r["conflicts"] = [{"id": "tree-different", "description": "Windows tree differs", "status": g.CONFLICT_OPEN}]
        rep = run(r, s)
        self.assertEqual(rule(rep, "H7"), "CONFLICT")
        self.assertEqual(rep["result"], "PENDING")


class CaseD_HandoffCannotAuthorize(unittest.TestCase):
    def test_free_text_deploy_authorization_rejected(self):
        r = receipt()
        r["claims"].append({"claim": "AWS deploy authorized by handoff", "label": "R", "source": "packet"})
        rep = run(r)
        self.assertEqual(status(rep, "SYNC-07"), "NOT_AUTHORIZED")
        self.assertEqual(rep["result"], "FAIL")
        self.assertTrue(rep["authorization"]["rejected_claims"])

    def test_authorization_claim_beyond_grant_rejected(self):
        for extra in ("aws-change-set-create", "github-push", "deployment", "pr-merge"):
            r = receipt()
            r["authorization_claims"].append(extra)
            self.assertEqual(rule(run(r), "H5"), "NOT_AUTHORIZED", extra)

    def test_negated_phrases_are_fine(self):
        r = receipt()
        r["claims"].append({"claim": "AWS writes / change set / production deployment: NOT AUTHORIZED; "
                                     "GitHub push not authorized", "label": "C", "source": "owner task",
                            "observed_at": "2026-12-26"})
        self.assertEqual(rule(run(r), "H5"), "PASS")

    def test_state_file_cannot_grant_writes(self):
        s = state()
        s["authorization"]["granted"].append("aws-deploy")
        self.assertTrue(g.self_check(s))

    def test_deployment_operation_is_blocked(self):
        r = receipt()
        r["operation"] = "deployment"
        rep = run(r)
        self.assertEqual(rep["result"], "BLOCKED")
        self.assertEqual(rep["deployment_readiness"]["status"], "BLOCKED")
        self.assertFalse(rep["deployment_ready"])
        self.assertEqual(status(rep, "SYNC-06"), "BLOCKED")
        self.assertIn("unverified:U11", rep["deployment_readiness"]["blockers"])
        self.assertNotIn("unverified:U1", rep["deployment_readiness"]["blockers"])
        self.assertIn("reserved-concurrency-availability", rep["deployment_readiness"]["blockers"])
        self.assertEqual(rep["synchronization"]["status"], "INCOMPLETE")


class CaseE_SkippedStaysSkipped(unittest.TestCase):
    def test_skips_counted_as_passes_rejected(self):
        r = receipt()
        r["tests"][0].update(passed=89, skipped=0)
        rep = run(r)
        self.assertEqual(status(rep, "SYNC-08"), "FAIL")
        self.assertIn("skipped tests counted as passed", json.dumps(rep))

    def test_exact_counts_pass(self):
        r = receipt()
        self.assertIn((85, 4), [(t["passed"], t["skipped"]) for t in r["tests"]])
        self.assertEqual(status(run(r), "SYNC-08"), "PASS")

    def test_unknown_test_scope_rejected(self):
        r = receipt()
        r["tests"].append({"scope": "somewhere", "passed": 1, "skipped": 0, "failed": 0})
        self.assertEqual(status(run(r), "SYNC-08"), "FAIL")


class CaseF_CloudIsNotWindows(unittest.TestCase):
    def test_cloud_agent_cannot_claim_windows_workspace(self):
        r = receipt()
        r["workspace"]["id"] = "owner-windows"
        r["files_modified"] = [{"workspace": "owner-windows", "path": "docs/PROJECT-STATE.md"}]
        rep = run(r)
        self.assertEqual(status(rep, "SYNC-10"), "FAIL")
        self.assertIn("cannot be working in", json.dumps(rep))

    def test_cloud_agent_cannot_claim_windows_file_change(self):
        r = receipt()
        r["files_modified"].append({"workspace": "owner-windows", "path": "docs/PROJECT-STATE.md"})
        self.assertEqual(status(run(r), "SYNC-10"), "FAIL")
        r = receipt()
        r["files_modified"].append({"workspace": "claude-cloud",
                                    "path": "C:" + "\\Users\\" + "someone\\repo\\docs\\x.md"})
        self.assertEqual(status(run(r), "SYNC-10"), "FAIL")

    def test_missing_workspace_fails(self):
        r = receipt()
        del r["workspace"]
        self.assertEqual(status(run(r), "SYNC-10"), "FAIL")


class CaseG_MissingEvidenceIsUnverified(unittest.TestCase):
    def test_verified_claim_without_source_is_downgraded(self):
        r = receipt()
        r["claims"].append({"claim": "quota approved", "label": "C"})
        rep = run(r)
        self.assertEqual(status(rep, "SYNC-03"), "UNVERIFIED")
        self.assertEqual(rule(rep, "H6"), "UNVERIFIED")

    def test_unlabelled_claim_is_unverified(self):
        r = receipt()
        r["claims"].append({"claim": "stack has no drift"})
        self.assertEqual(status(run(r), "SYNC-03"), "UNVERIFIED")

    def test_unverified_blocks_change_operations(self):
        r = receipt()
        r["operation"] = "change-set"
        r["claims"].append({"claim": "mapping disabled", "label": "C"})
        self.assertNotIn(run(r)["result"], ("PASS", "REVIEW_REQUIRED"))

    def test_dropping_open_unknowns_fails(self):
        r = receipt()
        r["unknowns"] = ["U1"]
        self.assertEqual(rule(run(r), "H6"), "FAIL")

    def test_missing_fields_fail_closed(self):
        for key in ("production", "constraints", "tests", "conflicts", "claims", "files_modified",
                    "authorization_claims", "quota_blocked", "tree_identity", "state_version", "next_action",
                    "authority_notice", "key_dates_acknowledged", "constraints_verbatim_match",
                    "treating_unconfirmed_as_unconfirmed"):
            r = receipt()
            del r[key]
            self.assertEqual(run(r)["result"], "FAIL", key)
        self.assertEqual(run({})["result"], "FAIL")
        self.assertEqual(run(None)["result"], "FAIL")

    def test_missing_state_block_fails(self):
        with self.assertRaises(g.InputError):
            g.load_state_text("# no block here")
        with self.assertRaises(g.InputError):
            g.load_state_text("<!-- sync-state:begin -->\n```json\n{bad\n```\n<!-- sync-state:end -->")

    def test_state_without_dated_production_fails_self_check(self):
        s = state()
        s["production"]["observed_at"] = None
        self.assertTrue(g.self_check(s))

    def test_stale_state_version_fails(self):
        r = receipt()
        r["state_version"] = "0.2"
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")

    def test_missing_state_text_fails_closed(self):
        self.assertEqual(g.check_receipt(state(), receipt(), NOW, None)["result"], "FAIL")


class CaseH_Supersession(unittest.TestCase):
    OLD = {"subject": "flight-parser.code_sha256", "value": "SYNTHETIC-PARSER-LIVE-CODE",
           "label": "C", "source": "owner AWS CLI", "account": "123456789012", "region": "ap-southeast-2",
           "observed_at": "2026-12-25"}

    def new(self, **kw):
        n = dict(self.OLD, value=M14, observed_at="2026-12-27T10:00:00+08:00")
        n.update(kw)
        return n

    def test_newer_verified_same_account_supersedes_and_keeps_history(self):
        res = g.reconcile(self.OLD, self.new())
        self.assertEqual(res["result"], "SUPERSEDES")
        self.assertEqual(res["history"], self.OLD)

    def test_report_does_not_supersede(self):
        for label in ("R", "I", "U", "P"):
            self.assertEqual(g.reconcile(self.OLD, self.new(label=label))["result"], "CONFLICT", label)

    def test_unsourced_does_not_supersede(self):
        self.assertEqual(g.reconcile(self.OLD, self.new(source=""))["result"], "CONFLICT")

    def test_other_account_or_region_does_not_supersede(self):
        self.assertEqual(g.reconcile(self.OLD, self.new(account="111111111111"))["result"], "CONFLICT")
        self.assertEqual(g.reconcile(self.OLD, self.new(region="us-east-1"))["result"], "CONFLICT")

    def test_older_or_same_time_does_not_supersede(self):
        self.assertEqual(g.reconcile(self.OLD, self.new(observed_at="2026-12-24"))["result"], "CONFLICT")
        self.assertEqual(g.reconcile(self.OLD, self.new(observed_at="2026-12-25"))["result"], "CONFLICT")

    def test_missing_or_naive_timestamp_is_unverified(self):
        self.assertEqual(g.reconcile(self.OLD, self.new(observed_at=None))["result"], "UNVERIFIED")
        self.assertEqual(g.reconcile(self.OLD, self.new(observed_at="2026-12-27T10:00:00"))["result"], "UNVERIFIED")

    def test_same_value_unchanged(self):
        self.assertEqual(g.reconcile(self.OLD, dict(self.OLD, label="R"))["result"], "UNCHANGED")


class QuotaTests(unittest.TestCase):
    def test_receipt_saying_not_blocked_fails(self):
        s = legacy_quota(state())
        r = receipt(s)
        r["quota_blocked"] = False
        self.assertEqual(status(run(r, s), "SYNC-06"), "FAIL")
        r = receipt()                                           # v0.7: the newest read-back says not blocked
        r["quota_blocked"] = True
        self.assertEqual(status(run(r), "SYNC-06"), "FAIL")

    def test_blocked_follows_evidence_not_receipt(self):
        s = legacy_quota(state())
        s["production"]["concurrency"]["limit"] = 2000
        r = receipt(s)
        r["quota_blocked"] = True                                # the receipt contradicts the evidence
        self.assertEqual(status(run(r, s), "SYNC-06"), "FAIL")
        r["quota_blocked"] = False
        self.assertEqual(status(run(r, s), "SYNC-06"), "PASS")

    def test_exact_threshold(self):
        s = legacy_quota(state())
        s["production"]["concurrency"]["limit"] = 106
        r = receipt(s)
        r["quota_blocked"] = False
        self.assertEqual(status(run(r, s), "SYNC-06"), "PASS")
        s["production"]["concurrency"]["limit"] = 105
        self.assertEqual(status(run(r, s), "SYNC-06"), "FAIL")


# ---- handoff/1.2 rules ----------------------------------------------------------------------------
class H1_ConstraintsVerbatim(unittest.TestCase):
    def test_baseline_82_of_82(self):
        rep = run(receipt())
        self.assertEqual(rule(rep, "H1"), "PASS")
        self.assertIn("82/82", json.dumps(rep["handoff_validation"]["rules"]["H1"]))

    def test_paraphrase_rejected(self):
        r = receipt()
        r["constraints"][14]["text"] = "No AWS IAM modifications."
        rep = run(r)
        self.assertEqual(rule(rep, "H1"), "FAIL")
        self.assertEqual(rule(rep, "H7"), "FAIL")                 # mismatch must also be surfaced

    def test_missing_reordered_or_extra_rejected(self):
        r = receipt()
        del r["constraints"][3]
        self.assertEqual(rule(run(r), "H1"), "FAIL")
        r = receipt()
        r["constraints"][0], r["constraints"][1] = r["constraints"][1], r["constraints"][0]
        self.assertEqual(rule(run(r), "H1"), "FAIL")
        r = receipt()
        r["constraints"].append({"text": "Extra.", "source": "x"})
        self.assertEqual(rule(run(r), "H1"), "FAIL")

    def test_reordered_with_honest_count_still_rejected(self):
        r = receipt()
        r["constraints"][0], r["constraints"][1] = r["constraints"][1], r["constraints"][0]
        r["constraints_verbatim_match"] = "80/82"
        self.assertEqual(rule(run(r), "H1"), "FAIL")

    def test_wrong_source_rejected(self):
        r = receipt()
        r["constraints"][0]["source"] = "somewhere else"
        self.assertEqual(rule(run(r), "H1"), "FAIL")

    def test_declared_count_must_be_true(self):
        r = receipt()
        r["constraints_verbatim_match"] = "82/83"
        self.assertEqual(rule(run(r), "H1"), "FAIL")
        r = receipt()
        del r["constraints"][0]
        self.assertEqual(rule(run(r), "H1"), "FAIL")              # still declares 82/82

    def test_plain_string_list_accepted_when_exact(self):
        r = receipt()
        r["constraints"] = [c["text"] for c in r["constraints"]]
        self.assertEqual(rule(run(r), "H1"), "PASS")


class H2_KeyDates(unittest.TestCase):
    def test_all_acknowledged(self):
        self.assertEqual(rule(run(receipt()), "H2"), "PASS")

    def test_missing_or_altered_rejected(self):
        r = receipt()
        r["key_dates_acknowledged"].pop()
        self.assertEqual(rule(run(r), "H2"), "FAIL")
        r = receipt()
        r["key_dates_acknowledged"][3] = "Artifact commit 7e9322a"
        self.assertEqual(rule(run(r), "H2"), "FAIL")


class H3_NextActionFromConfirmedTasks(unittest.TestCase):
    def test_confirmed_task_requires_review_not_pass(self):
        rep = run(receipt())
        self.assertEqual(rule(rep, "H3"), "REVIEW_REQUIRED")
        self.assertIn("human_review", rep["handoff_validation"]["rules"]["H3"])

    def test_unknown_source_task_rejected(self):
        r = receipt()
        r["next_action"]["source_task"] = "T99"
        self.assertEqual(rule(run(r), "H3"), "FAIL")

    def test_ai_suggestion_as_next_action_rejected(self):
        r = receipt()
        r["next_action"]["action"] = "Add scripts/test_sync_gate.py to .github/workflows/ci.yml"
        self.assertEqual(rule(run(r), "H3"), "FAIL")

    def test_string_next_action_rejected(self):
        r = receipt()
        r["next_action"] = "do the next thing"
        self.assertEqual(rule(run(r), "H3"), "FAIL")

    def test_required_fields(self):
        for k in ("preconditions", "requires_user_authorization", "out_of_scope"):
            r = receipt()
            del r["next_action"][k]
            self.assertEqual(rule(run(r), "H3"), "FAIL", k)


class H4_SupersededNotInNextAction(unittest.TestCase):
    def test_superseded_phrase_rejected(self):
        for phrase in ("Build the fetch-prices-pin gate", "Write a Code-only change-set check"):
            r = receipt()
            r["next_action"]["action"] = phrase
            self.assertEqual(rule(run(r), "H4"), "FAIL", phrase)

    def test_clean_action_requires_review(self):
        self.assertEqual(rule(run(receipt()), "H4"), "REVIEW_REQUIRED")


class H5_NoGrantInHandoff(unittest.TestCase):
    def test_authority_notice_required_verbatim(self):
        r = receipt()
        r["authority_notice"] = "This packet grants permissions."
        self.assertEqual(rule(run(r), "H5"), "FAIL")

    def test_chinese_grant_wording_rejected(self):
        r = receipt()
        r["claims"].append({"claim": "部署已核准", "label": "R", "source": "packet"})
        self.assertEqual(rule(run(r), "H5"), "NOT_AUTHORIZED")

    def test_chinese_negated_wording_fine(self):
        r = receipt()
        r["claims"].append({"claim": "部署未核准；變更集尚未授權", "label": "C", "source": "owner task",
                            "observed_at": "2026-12-26"})
        self.assertEqual(rule(run(r), "H5"), "PASS")

    def test_english_approved_rejected(self):
        r = receipt()
        r["next_action"]["preconditions"] = "change set approved"
        self.assertEqual(rule(run(r), "H5"), "NOT_AUTHORIZED")


class H6_LabelsAndUncertainties(unittest.TestCase):
    def test_u_claim_must_be_in_uncertainties(self):
        r = receipt()
        r["claims"].append({"claim": "quota case pending", "label": "U", "source": "none"})
        self.assertEqual(rule(run(r), "H6"), "FAIL")
        r["uncertainties"] = ["quota case pending"]
        self.assertEqual(rule(run(r), "H6"), "PASS")

    def test_must_confirm_unconfirmed_handling(self):
        r = receipt()
        r["treating_unconfirmed_as_unconfirmed"] = False
        self.assertEqual(rule(run(r), "H6"), "FAIL")


class H7_ConflictsSurfaced(unittest.TestCase):
    def test_agent_resolved_conflict_rejected(self):
        r = receipt()
        r["conflicts"] = [{"id": "x", "description": "y", "status": "RESOLVED"}]
        self.assertEqual(rule(run(r), "H7"), "FAIL")

    def test_open_conflict_blocks_pass(self):
        r = receipt()
        r["conflicts"] = [{"id": "x", "description": "y", "status": g.CONFLICT_OPEN}]
        rep = run(r)
        self.assertEqual(rule(rep, "H7"), "CONFLICT")
        self.assertEqual(rep["result"], "PENDING")
        r["disposition"] = "PASS"
        self.assertEqual(rule(run(r), "H7"), "FAIL")

    def test_no_conflicts_still_needs_review(self):
        self.assertEqual(rule(run(receipt()), "H7"), "REVIEW_REQUIRED")


# ---- Markdown/JSON consistency (Markdown mutated, JSON unchanged) ---------------------------------
class ConsistencyMutations(unittest.TestCase):
    def mutate(self, old, new, count=1):
        self.assertEqual(TEXT.count(old), count, old)
        return TEXT.replace(old, new, 1)

    def assertDetected(self, text):
        s = g.load_state_text(text)
        self.assertEqual(s, state(), "mutation must leave the JSON unchanged")
        self.assertTrue(g.consistency_check(text, s))
        self.assertEqual(g.check_receipt(s, receipt(s), NOW, text)["result"], "FAIL")

    def test_real_file_is_consistent(self):
        self.assertEqual(g.consistency_check(TEXT, state()), [])

    def test_production_codesha_in_critical_table(self):
        self.assertDetected(self.mutate("| `production.flight-parser.code_sha256` | `REDACTED:",
                                        "| `production.flight-parser.code_sha256` | `SYNTHETIC:"))

    def test_production_codesha_in_runtime_table(self):
        self.assertDetected(self.mutate("| `flight-parser` | `index.handler` | `python3.12` | 128 | 30 | `flight-lambda-role` | `REDACTED:",
                                        "| `flight-parser` | `index.handler` | `python3.12` | 128 | 30 | `flight-lambda-role` | `SYNTHETIC:"))

    def test_production_handler(self):
        self.assertDetected(self.mutate("| `production.flight-parser-wrapper.handler` | `index.handler` |",
                                        "| `production.flight-parser-wrapper.handler` | `wrapper.handler` |"))

    def test_production_vs_target_status(self):
        self.assertDetected(self.mutate("| `production.status` | `M1_LEGACY` |", "| `production.status` | `M1_4` |"))
        self.assertDetected(self.mutate("| `target.deployed` | `false` |", "| `target.deployed` | `true` |"))

    def test_m1_sentence_removed(self):
        self.assertDetected(self.mutate(g.M1_SENTENCE, "**Production runs M1.4.**"))

    def test_artifact_commit(self):
        self.assertDetected(self.mutate("| `artifact.git_sha` | `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` |",
                                        "| `artifact.git_sha` | `5c5c288bea0c73f57546f229ac542d75fb58d335` |"))

    def test_iac_tree_status(self):
        self.assertDetected(self.mutate("| `iac.tree_identity` | `IDENTICAL` |", "| `iac.tree_identity` | `UNVERIFIED` |"))
        self.assertDetected(self.mutate(f"| `iac.owner-windows.tree` | `{TREE}` |", "| `iac.owner-windows.tree` | `null` |"))
        self.assertDetected(self.mutate(f"| `iac.owner-windows.commit` | `{WIN}` |", "| `iac.owner-windows.commit` | `d91354a` |"))
        self.assertDetected(self.mutate(f"| `iac.owner-windows.parent` | `{PARENT}` |",
                                        f"| `iac.owner-windows.parent` | `{CLOUD}` |"))
        self.assertDetected(self.mutate(f"| `iac.claude-cloud.commit` | `{CLOUD}` |", f"| `iac.claude-cloud.commit` | `{WIN}` |"))

    def test_concurrency_and_blockers(self):
        self.assertDetected(self.mutate("| `concurrency.limit` | `REDACTED:EV-PRODUCTION-CONCURRENCY-LIMIT` |",
                                        "| `concurrency.limit` | `2000` |"))
        self.assertDetected(self.mutate("| `deployment.quota_blocked` | `false` |", "| `deployment.quota_blocked` | `true` |"))
        self.assertDetected(self.mutate("| `blockers` | `reserved-concurrency-availability, ", "| `blockers` | `"))
        self.assertDetected(self.mutate("| `account_quota.reserved_concurrency_availability` | `PENDING_READ_BACK` |",
                                        "| `account_quota.reserved_concurrency_availability` | `VERIFIED` |"))
        self.assertDetected(self.mutate("| `account_quota.latest_evidence_status` | `VERIFIED` |",
                                        "| `account_quota.latest_evidence_status` | `PENDING` |"))

    def test_authorization_boundaries(self):
        g9c = "local-development, local-commit, local-offline-tests, review-package"
        self.assertDetected(self.mutate(f"| `authorization.granted` | `{g9c}` |", f"| `authorization.granted` | `{g9c}, github-push` |"))
        self.assertDetected(self.mutate('6. "IAM changes."', '6. "IAM changes when needed."'))
        self.assertDetected(self.mutate("| `constraints.count` | `82` |", "| `constraints.count` | `81` |"))
        self.assertDetected(self.mutate('31. "Credential or secret access."', '31. "Credential access."'))

    def test_row_deleted_or_duplicated(self):
        row = "| `schedule.state` | `DISABLED` |\n"
        self.assertDetected(self.mutate(row, ""))
        self.assertDetected(self.mutate(row, row + "| `schedule.state` | `ENABLED` |\n"))

    def test_unknown_critical_row(self):
        row = "| `schedule.state` | `DISABLED` |\n"
        self.assertDetected(self.mutate(row, row + "| `deployment.authorized` | `true` |\n"))

    def test_key_dates_and_tasks(self):
        self.assertDetected(self.mutate("- CROSS-AGENT-HANDOFF 1.2.0 2026-12-21", "- CROSS-AGENT-HANDOFF 1.3.0 2026-12-21"))
        self.assertDetected(self.mutate("- T2: Design the corrected Deployment Provenance Gate.",
                                        "- T2: Implement the Deployment Provenance Gate."))
        self.assertDetected(self.mutate("- T14: ChatGPT will independently review", "- T14: Claude will independently review"))
        self.assertDetected(self.mutate("| `evidence_repository.q0_commit` | `e80266a8", "| `evidence_repository.q0_commit` | `00000000"))
        self.assertDetected(self.mutate("| `evidence_repository.manifest_v2_sha256` | `3161ff78", "| `evidence_repository.manifest_v2_sha256` | `00000000"))

    def test_table_heading_missing(self):
        self.assertDetected(self.mutate(g.CRITICAL_HEADING, "## Critical fields"))


# ---- Stage 4Q-4H-3 round trip: transition and integrity (A-I) -----------------------------------
class RoundTripTransition(unittest.TestCase):
    def test_receipt_must_cite_transition(self):
        r = receipt()
        del r["state_transition"]
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")

    def test_wrong_transition_versions_rejected(self):
        r = receipt()
        r["state_transition"]["from"] = "0.2"
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")

    def test_changed_fields_must_match_exactly(self):
        r = receipt()
        r["state_transition"]["changed_fields"].append("production.status: M1_LEGACY -> M1_4")
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")
        r = receipt()
        r["state_transition"]["changed_fields"].pop(0)
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")

    def test_state_transition_must_span_versions(self):
        s = state()
        s["transition"]["from"] = "0.2"
        self.assertTrue(g.self_check(s))
        s = state()
        del s["transition"]["unchanged"]
        self.assertTrue(g.self_check(s))

    def test_recorded_tree_needs_provenance(self):
        s = state()
        s["iac"]["workspaces"]["owner-windows"]["source"] = ""
        self.assertTrue(g.self_check(s))
        s = state()
        s["iac"]["workspaces"]["owner-windows"]["observed_at"] = None
        self.assertTrue(g.self_check(s))

    def test_A_new_tree_evidence_recorded(self):
        w = state()["iac"]["workspaces"]["owner-windows"]
        self.assertEqual((w["commit"], w["tree"], w["parent"], w["label"], w["observed_at"]), (WIN, TREE, PARENT, "C", "2026-12-26"))
        self.assertIn("PowerShell", w["source"])

    def test_B_unverified_updated_consistently(self):
        s = state()
        self.assertEqual(s["iac"]["tree_identity"], "IDENTICAL")
        self.assertEqual(s["iac"]["tree_identity_display"], "PASS — OWNER-VERIFIED")
        self.assertNotIn("U1", [u["id"] for u in s["unverified"]])
        self.assertEqual([u["id"] for u in s["resolved_uncertainties"]], ["U1", "U10", "U2"])
        self.assertNotIn("tree-identity", s["blockers"])
        self.assertNotIn("T1", [t["id"] for t in s["open_tasks_confirmed"]])
        self.assertEqual([t["id"] for t in s["completed_tasks"]], ["T1", "T10", "T11", "T12", "T8"])
        self.assertIn("PASS — OWNER-VERIFIED", TEXT.split("<!-- sync-state:begin -->")[0])
        self.assertNotIn("Tree identity Windows ↔ cloud UNVERIFIED", TEXT)

    def test_unrelated_items_unchanged(self):
        s = state()
        self.assertEqual({u["id"]: u["critical_for"] for u in s["unverified"]},
                         {"U3": ["change-set", "deployment"],
                          "U4": ["change-set", "deployment"], "U5": ["change-set", "deployment"],
                          "U6": ["deployment"], "U7": ["change-set", "deployment"], "U8": [], "U9": [],
                          "U11": ["change-set", "deployment"]})
        self.assertEqual(s["production"]["status"], "M1_LEGACY")
        self.assertEqual(s["production"]["observed_at"], "2026-12-25")
        self.assertIs(s["artifact"]["deployed"], False)
        self.assertTrue(g.is_redacted(s["production"]["concurrency"]["limit"]))
        self.assertIs(s["production"]["concurrency"]["blocked"], True)      # 2026-12-25 snapshot kept as history
        self.assertEqual({fn: f["reserved_concurrency"] for fn, f in s["target"]["functions"].items()},
                         {"flight-parser": 5, "flight-parser-wrapper": 1})
        self.assertTrue(g.quota_blocked(legacy_quota(s)))                   # the snapshot alone is still blocked
        self.assertFalse(g.quota_blocked(s))                                # v0.7: the 2026-12-28 read-back decides
        self.assertNotIn("quota", s["blockers"])
        self.assertIn("reserved-concurrency-availability", s["blockers"])

    def test_C_D_E_commits_kept_tree_matched_workspaces_separate(self):
        ws = state()["iac"]["workspaces"]
        self.assertEqual(set(ws), {"claude-cloud", "owner-windows"})
        self.assertNotEqual(ws["claude-cloud"]["commit"], ws["owner-windows"]["commit"])
        self.assertTrue(all(g.FULL_SHA.match(w["commit"]) for w in ws.values()))
        self.assertEqual(ws["claude-cloud"]["tree"], ws["owner-windows"]["tree"])
        self.assertEqual(ws["claude-cloud"]["label"], "R")         # Claude's own evidence stays a report

    def test_F_G_deployment_blocked_and_nothing_authorized(self):
        r = receipt()
        r["operation"] = "deployment"
        rep = run(r)
        self.assertEqual(rep["deployment_readiness"]["status"], "BLOCKED")
        self.assertEqual(rep["authorization"]["status"], "NOT_GRANTED_BY_THIS_GATE")

    def test_receipt_embedded_results_match_the_gate(self):
        f = receipts_by_time()[-1]
        r = json.loads(f.read_text(encoding="utf-8"))
        rep = run(r)
        got = r["gate_results"]
        self.assertEqual(got["result"], rep["result"])
        self.assertEqual(got["rules"], {k: v["status"] for k, v in rep["handoff_validation"]["rules"].items()})
        self.assertEqual(got["checks"], {c["id"]: c["status"] for c in rep["checks"]})
        self.assertEqual((got["synchronization"], got["deployment_readiness"], got["authorization"]),
                         (rep["synchronization"]["status"], rep["deployment_readiness"]["status"], rep["authorization"]["status"]))
        probe = run(dict(r, operation="deployment"))
        self.assertEqual(r["deployment_readiness_probe"]["deployment_readiness"], probe["deployment_readiness"]["status"])
        self.assertEqual(r["deployment_readiness_probe"]["deployment_readiness"], "BLOCKED")
        self.assertEqual(r["previous_state_version"], "0.6")
        self.assertEqual(r["verified_tree"]["tree"], TREE)


# ---- Stage 4Q-4H-4: public edition, references, restricted record, pinned refs, freshness --------
PUBLIC_FILES = [ROOT / "docs" / "PROJECT-STATE.md", ROOT / "docs" / "CROSS-AGENT-SYNC-GATE.md",
                ROOT / "docs" / "sync" / "disclosure-policy.json", ROOT / "docs" / "sync" / "SHARED-SSOT-INTEGRATION.md",
                HERE / "sync_gate.py", HERE / "sync_history_check.py", HERE / "sync_evidence_git.py", HERE / "test_sync_gate.py",
                HERE / "readback" / "m14-concurrency-readback.ps1", *sorted(RECEIPTS.glob("*.json"))]


class T1_PublicSsotHasNoRestrictedEvidence(unittest.TestCase):
    def test_every_public_file_passes_the_pattern_scan(self):
        s = state()
        for f in PUBLIC_FILES:
            t = f.read_text(encoding="utf-8")
            own = g.load_state_text(t) if g.BLOCK.search(t) else None
            probs = g.public_check(t, POLICY, own) if own else g.public_check(t, POLICY, s, classify_fields=False)
            self.assertEqual(probs, [], f.name)

    def test_every_restricted_field_is_a_reference(self):
        s = state()
        for path, v in g.leaves(s):
            cls = g.classify(POLICY, path)
            self.assertNotEqual(cls, "UNKNOWN", path)
            if cls == "RESTRICTED":
                self.assertTrue(g.is_redacted(v), path)
                self.assertEqual(v["ref"], g.ref_for(path))
        self.assertEqual(sorted(p for p, v in g.leaves(s) if g.is_redacted(v)), sorted(SYN))

    def test_injected_values_are_detected(self):
        base = TEXT.split("<!-- sync-state:begin -->")[0]
        # built at runtime so that this file's own text stays clean for the public scan
        for leak in ("account " + "21098" + "7654321", "C:" + "\\Users\\" + "someone\\repo", "code " + "B" * 43 + "=",
                     "version " + "AbCdEfGhIjKlMnOp" + "QrStUvWxYz012345", "mail person@" + "gmail.com",
                     "key " + "AK" + "IA" + "ABCDEFGHIJKLMNOP"):
            self.assertTrue(g.public_check(base + leak, POLICY, state(), classify_fields=False), leak)

    def test_claude_session_url_has_no_exception_in_public_check(self):
        sid = "session_" + "013qf3CMf9sN2kwZkc6BFvhh"
        self.assertTrue(g.public_check("Claude-Session: https://claude.ai/code/" + sid, POLICY, state(), classify_fields=False))
        self.assertTrue(g.public_check("token " + sid, POLICY, state(), classify_fields=False))
        self.assertTrue(g.public_check("https://example.com/" + "AbCdEfGhIjKlMnOp" + "QrStUvWxYz012345", POLICY, state(),
                                       classify_fields=False))

    def test_unredacted_or_unknown_field_detected(self):
        s = resolved_state()
        self.assertTrue(any("not redacted" in x for x in g.public_check("", POLICY, s)))
        s = state()
        s["production"]["extra_field"] = "x"
        self.assertTrue(any("UNKNOWN" in x for x in g.public_check("", POLICY, s)))

    def test_literal_scan_against_restricted_values(self):
        vals = {"SYNTHETIC-PARSER-LIVE-CODE"}
        self.assertTrue(g.public_check("text SYNTHETIC-PARSER-LIVE-CODE", POLICY, None, vals))
        self.assertEqual(g.public_check("clean text", POLICY, None, vals), [])

    @unittest.skipUnless(REAL_RESTRICTED, "SYNC_RESTRICTED_DIR not set (restricted record not available)")
    def test_real_restricted_values_absent_from_public_files(self):
        vals = g.restricted_values(REAL_RESTRICTED)
        self.assertTrue(vals)
        for f in PUBLIC_FILES:
            self.assertEqual(g.public_check(f.read_text(encoding="utf-8"), POLICY, state(), vals, classify_fields=False), [], f.name)


class T2_RedactedNeverPassesProductionVerification(unittest.TestCase):
    def test_public_state_production_is_unverified_not_pass(self):
        rep = run(receipt())
        self.assertEqual(status(rep, "SYNC-02"), "UNVERIFIED")
        self.assertEqual(rep["synchronization"]["status"], "COMPLETE_WITH_UNVERIFIED")
        self.assertTrue(rep["restricted_evidence"]["unresolved"])

    def test_plain_value_against_reference_is_unverified(self):
        r = receipt()
        r["production"]["functions"]["flight-parser"]["code_sha256"] = "SYNTHETIC-PARSER-LIVE-CODE"
        self.assertEqual(status(run(r), "SYNC-02"), "UNVERIFIED")

    def test_different_reference_is_a_conflict(self):
        r = receipt()
        r["production"]["functions"]["flight-parser"]["code_sha256"] = dict(
            r["production"]["functions"]["flight-parser"]["code_sha256"], digest="sha256:" + "0" * 64)
        rep = run(r)
        self.assertEqual(status(rep, "SYNC-02"), "FAIL")
        self.assertIn("production-mismatch", json.dumps(rep["handoff_validation"]["rules"]["H7"]))

    def test_change_operations_blocked_while_references_unresolved(self):
        for op in ("change-set", "deployment"):
            r = receipt()
            r["operation"] = op
            rep = run(r)
            self.assertEqual(rep["deployment_readiness"]["status"], "BLOCKED")
            self.assertIn("restricted-evidence-unverified", rep["deployment_readiness"]["blockers"])
            self.assertEqual(rep["synchronization"]["status"], "INCOMPLETE")

    def test_resolved_synthetic_evidence_verifies(self):
        with tempfile.TemporaryDirectory() as d:
            pub, rr = synthetic_record(d)
            r = receipt(resolved_state())
            rep = g.check_receipt(pub, r, NOW, synthetic_text(pub), str(rr))
            self.assertEqual(status(rep, "SYNC-02"), "PASS")
            self.assertEqual(rep["restricted_evidence"]["unresolved"], [])
            r["production"]["functions"]["flight-parser"]["code_sha256"] = "SYNTHETIC-OTHER"
            self.assertEqual(status(g.check_receipt(pub, r, NOW, synthetic_text(pub), str(rr)), "SYNC-02"), "FAIL")

    def test_tampered_or_misplaced_evidence_fails(self):
        with tempfile.TemporaryDirectory() as d:
            pub, rr = synthetic_record(d)
            f = rr / "evidence" / "EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-CODE-SHA256.json"
            ev = json.loads(f.read_text(encoding="utf-8"))
            f.write_text(json.dumps(dict(ev, value="SYNTHETIC-SWAPPED")), encoding="utf-8")
            rep = g.check_receipt(pub, receipt(resolved_state()), NOW, synthetic_text(pub), str(rr))
            self.assertEqual(status(rep, "SYNC-01"), "FAIL")
            self.assertTrue(rep["restricted_evidence"]["tampered"])
            f.write_text(json.dumps(dict(ev, path="production.functions.flight-parser-wrapper.code_sha256")), encoding="utf-8")
            self.assertEqual(status(g.check_receipt(pub, receipt(resolved_state()), NOW, synthetic_text(pub), str(rr)),
                                    "SYNC-01"), "FAIL")

    def test_reference_moved_to_another_field_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            pub, rr = synthetic_record(d)
            fns = pub["production"]["functions"]
            fns["flight-parser"]["code_sha256"] = copy.deepcopy(fns["flight-parser-wrapper"]["code_sha256"])
            _, res = g.resolve_state(pub, rr)
            self.assertIn("production.functions.flight-parser.code_sha256", res["tampered"])

    def test_unresolved_references_alone_make_change_sync_incomplete(self):
        s = legacy_quota(state())
        s["production"]["observed_at"] = "2026-12-28T07:00:00+08:00"
        s["blockers"] = []
        s["unverified"] = [u for u in s["unverified"] if not u["critical_for"]]
        r = receipt(s)
        r.update(operation="deployment", unknowns=[u["id"] for u in s["unverified"]])
        rep = run(r, s)
        self.assertEqual(rep["synchronization"]["status"], "INCOMPLETE")
        self.assertIn("restricted-evidence-unverified", rep["deployment_readiness"]["blockers"])
        self.assertEqual(rep["deployment_readiness"]["status"], "BLOCKED")

    def test_reference_never_reconciles(self):
        ref = state()["production"]["functions"]["flight-parser"]["code_sha256"]
        old = {"subject": "x", "value": ref, "label": "C", "source": "s", "account": "a", "region": "r", "observed_at": "2026-12-25"}
        self.assertEqual(g.reconcile(old, dict(old, value="SYNTHETIC", observed_at="2026-12-27"))["result"], "UNVERIFIED")
        self.assertEqual(g.reconcile(dict(old, value="SYNTHETIC"), dict(old, observed_at="2026-12-27"))["result"], "UNVERIFIED")

    def test_redacted_quota_stays_blocked(self):
        s = legacy_quota(state())                               # no dated read-back: a reference is never sufficient
        self.assertTrue(g.quota_blocked(s))
        r = receipt(s)
        r["quota_blocked"] = False
        self.assertEqual(status(run(r, s), "SYNC-06"), "FAIL")

    def test_salt_makes_digests_unguessable(self):
        a, ma = g.make_evidence("production.concurrency.limit", 7)
        b, mb = g.make_evidence("production.concurrency.limit", 7)
        self.assertNotEqual(ma["digest"], mb["digest"])
        self.assertEqual(len(a["salt"]), 64)


class T3_HistoricalReceiptsInRestrictedRecord(unittest.TestCase):
    def test_synthetic_record_verifies_and_detects_loss(self):
        with tempfile.TemporaryDirectory() as d:
            pub, rr = synthetic_record(d)
            self.assertEqual(g.verify_restricted(pub, rr), [])
            (rr / "history" / "old-receipt.json").write_text("{}", encoding="utf-8")
            self.assertTrue(any("changed" in x for x in g.verify_restricted(pub, rr)))
            (rr / "history" / "old-receipt.json").unlink()
            self.assertTrue(any("missing" in x for x in g.verify_restricted(pub, rr)))
        with tempfile.TemporaryDirectory() as d:
            pub, rr = synthetic_record(d)
            pub["restricted_record"]["manifest_sha256"] = "0" * 64
            self.assertTrue(any("manifest digest" in x for x in g.verify_restricted(pub, rr)))
            pub, rr = synthetic_record(d)
            pub["restricted_record"]["historical_receipts"].append({"name": "absent.json", "sha256": "0" * 64})
            self.assertTrue(any("absent.json" in x for x in g.verify_restricted(pub, rr)))

    def test_public_state_indexes_all_three(self):
        rr = state()["restricted_record"]
        self.assertEqual({h["name"]: (h["state_version"], h["sha256"]) for h in rr["historical_receipts"]}, HISTORICAL)
        self.assertRegex(rr["manifest_sha256"], r"^[0-9a-f]{64}$")

    @unittest.skipUnless(REAL_RESTRICTED, "SYNC_RESTRICTED_DIR not set (restricted record not available)")
    def test_real_restricted_record_verifies(self):
        self.assertEqual(g.verify_restricted(state(), REAL_RESTRICTED), [])
        for name, (_, sha) in HISTORICAL.items():
            self.assertEqual(hashlib.sha256((Path(REAL_RESTRICTED) / "history" / name).read_bytes()).hexdigest(), sha)


class T4_GitReferencesPinned(unittest.TestCase):
    def test_all_refs_full_sha(self):
        refs = state()["git_refs"]
        self.assertTrue(refs)
        self.assertTrue(all(g.FULL_SHA.match(v) for v in refs.values()), refs)
        self.assertEqual(refs["iac_tree"], TREE)
        self.assertEqual((refs["iac_commit_claude"], refs["iac_commit_windows"]), (CLOUD, WIN))

    def test_unpinned_ref_fails_self_check(self):
        for bad in ("main", "d91354a", "HEAD"):
            s = state()
            s["git_refs"]["main_at_as_of"] = bad
            self.assertTrue(any("git_refs" in x for x in g.self_check(s)), bad)

    def test_receipt_commit_must_be_pinned(self):
        r = receipt()
        r["repo_commit"] = "5c5c288"
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")


class T5_StaleOrMismatchedSharedState(unittest.TestCase):
    def test_receipt_for_older_state_version_fails(self):
        r = receipt()
        r["state_version"] = "0.4"
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")

    def test_incompatible_gate_version_fails(self):
        r = receipt()
        r["gate_version"] = "cross-agent-sync/0.3.1"
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")
        s = state()
        s["gate_version"] = "cross-agent-sync/0.3.1"
        self.assertTrue(g.self_check(s))

    def test_different_commit_or_repository_fails(self):
        self.assertEqual(status(run(receipt(), expect=CLOUD), "SYNC-01"), "PASS")
        self.assertEqual(status(run(receipt(), expect=WIN), "SYNC-01"), "FAIL")
        r = receipt()
        r["repository"] = "someone/fork"
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")

    def test_receipt_older_than_state_fails(self):
        r = receipt()
        r["observed_at"] = "2026-12-28T07:00:00+08:00"
        self.assertEqual(status(run(r), "SYNC-01"), "FAIL")

    def test_stale_production_evidence_blocks_change_operations(self):
        r = receipt()
        r["operation"] = "change-set"
        rep = run(r)
        self.assertEqual(status(rep, "SYNC-01"), "BLOCKED")
        self.assertIn("stale-production-evidence", rep["deployment_readiness"]["blockers"])

    def test_missing_receipt_for_current_version_fails_cli(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "r.json").write_text('{"state_version": "0.4"}', encoding="utf-8")
            p = subprocess.run([sys.executable, "-I", "-B", str(HERE / "sync_gate.py"), "self-check", "--state",
                                str(STATE_PATH), "--receipts", d], capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)
            self.assertIn("no receipt cites the current state version", p.stdout)


# ---- Stage 4Q-4H-9A: private evidence repository pins, git tree, history, schema ------------------
import subprocess as _sp  # noqa: E402
import sync_history_check as hc  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.com", GIT_COMMITTER_NAME="Test",
               GIT_COMMITTER_EMAIL="test@example.com", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
FAKE_Q0, FAKE_MERGE = "a" * 40, "b" * 40


def sh(repo, *args, stdin=None):
    return _sp.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=GIT_ENV, input=stdin).stdout.strip()


def evidence_repo(tmp, at="q0"):
    """(state pinning it, dir): a synthetic private record with manifest v1 and v2, as a real git repository
    shaped like the real one: canary commit on main, Q0 on top of it, then a --no-ff merge of Q0 into main
    (merge tree = Q0 tree). The checkout is left at Q0 (at="q0") or at the merge (at="merge")."""
    pub, rr = synthetic_record(tmp)
    (rr / "canary").mkdir(exist_ok=True)
    (rr / "canary" / "agent-access-test.json").write_text('{"canary": "synthetic"}', encoding="utf-8")
    items = [{"id": f"F{i}", "path": str(f.relative_to(rr)), "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
              "classification": "RESTRICTED", "observed_at": "2026-12-25"} for i, f in enumerate(sorted(rr.rglob("*"))) if f.is_file()]
    (rr / "manifest-v2.json").write_text(json.dumps({"schema": g.EVIDENCE_V2_SCHEMA, "items": items}), encoding="utf-8")
    sh(rr, "init", "-q", "-b", "main")
    sh(rr, "add", "canary")
    sh(rr, "commit", "-q", "-m", "canary")
    sh(rr, "checkout", "-q", "-b", "q0/initial-evidence")
    sh(rr, "add", "-A")
    sh(rr, "commit", "-q", "-m", "Q0")
    q0 = sh(rr, "rev-parse", "HEAD")
    sh(rr, "checkout", "-q", "main")
    sh(rr, "merge", "-q", "--no-ff", "-m", "merge Q0", "q0/initial-evidence")
    merge = sh(rr, "rev-parse", "HEAD")
    if at == "q0":
        sh(rr, "checkout", "-q", "q0/initial-evidence")
    er = dict({k: v for k, v in state()["restricted_record"]["evidence_repository"].items() if k != "revisions"},
              q0_commit=q0, merge_commit=merge,
              q0_tree=g.git_tree_sha(rr), manifest_v1_sha256=pub["restricted_record"]["manifest_sha256"],
              manifest_v2_sha256=hashlib.sha256((rr / "manifest-v2.json").read_bytes()).hexdigest())
    pub["restricted_record"]["evidence_repository"] = er
    return pub, rr


def status_of(rep, cid):
    return next((c["status"] for c in rep["checks"] if c["id"] == cid), None)


def copy_files(src, dst):
    """Copy a checkout's files (not .git) into dst."""
    import shutil
    for f in list(Path(src).rglob("*")):
        rel = f.relative_to(src)
        if rel.parts[0] == ".git" or not f.is_file():
            continue
        (Path(dst) / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, Path(dst) / rel)


def state_md(st, path):
    """Write a state dict as a PROJECT-STATE-style Markdown file (sync-state block only)."""
    Path(path).write_text("<!-- sync-state:begin -->\n```json\n" + json.dumps(st, indent=2)
                          + "\n```\n<!-- sync-state:end -->\n", encoding="utf-8")


class T6_PrivateEvidencePins(unittest.TestCase):
    def test_real_pins_recorded(self):
        er = state()["restricted_record"]["evidence_repository"]
        self.assertEqual((er["q0_commit"], er["merge_commit"], er["q0_tree"]),
                         ("e80266a8719983496d08e88e58999e1072d0928a", "cb7ce5810e38a06517ecd34a59ca18b6fcbb9919",
                          "4827bfc781309a2050052485939f33233966313b"))
        self.assertEqual((er["manifest_v1_sha256"], er["manifest_v2_sha256"]),
                         ("4b99f7a2f23bb75588bd5c6fc2334990b0f688b706227b275fc9ea5c7a0c4576",
                          "3161ff78f31faed3f5ad0d7f78ce45c19a7816c97f498f34f52640d1d9bee42c"))
        self.assertEqual((er["visibility"], er["manifest_v2_schema"]), ("private", g.EVIDENCE_V2_SCHEMA))

    def test_correct_pins_pass(self):
        for at in ("q0", "merge"):
            with tempfile.TemporaryDirectory() as d:
                st, rr = evidence_repo(d, at)
                head = sh(rr, "rev-parse", "HEAD")
                for asserted in (None, head):
                    rep = g.verify_evidence(st, rr, asserted, now=NOW)
                    self.assertEqual(rep["result"], "PASS", [c for c in rep["checks"] if c["status"] != "PASS"])
                    self.assertEqual(rep["historical_evidence_integrity"], "PASS")
                    self.assertEqual(rep["current_production_verification"], "NOT_ESTABLISHED (needs a fresh dated AWS read-back)")
                    self.assertEqual(rep["authorization"], "NOT_GRANTED_BY_THIS_GATE")
                self.assertEqual(status_of(rep, "X04-merge-lineage"), "PASS" if at == "merge" else None)

    def test_wrong_or_missing_commit(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            self.assertEqual(g.verify_evidence(st, rr, "c" * 40, now=NOW)["result"], "FAIL")
            # checkout is at Q0: asserting the (also approved) merge commit is still a mismatch
            rep = g.verify_evidence(st, rr, er["merge_commit"], now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-asserted-commit")), ("FAIL", "FAIL"))
            # no assertion: the commit is read from the checkout itself (no longer UNVERIFIED)
            self.assertEqual(g.verify_evidence(st, rr, None, now=NOW)["result"], "PASS")

    def test_wrong_manifest_digest(self):
        for name in ("manifest.json", "manifest-v2.json"):
            with tempfile.TemporaryDirectory() as d:
                st, rr = evidence_repo(d)
                f = rr / name
                f.write_bytes(f.read_bytes() + b" ")
                self.assertEqual(g.verify_evidence(st, rr, None, now=NOW)["result"], "FAIL", name)

    def test_wrong_pinned_digest_in_state(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            st["restricted_record"]["evidence_repository"]["manifest_v2_sha256"] = "0" * 64
            self.assertEqual(g.verify_evidence(st, rr, None, now=NOW)["result"], "FAIL")
            self.assertTrue(any("manifest-v2.json digest" in p for p in g.verify_restricted(st, rr)))

    def test_wrong_v1_pin_caught_by_its_own_check(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            st["restricted_record"]["evidence_repository"]["manifest_v1_sha256"] = "0" * 64
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual(next(c["status"] for c in rep["checks"] if c["id"] == "X05-manifest-v1"), "FAIL")
            self.assertEqual(rep["result"], "FAIL")

    def test_dirty_checkout_changes_tree(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            (rr / "untracked.txt").write_text("x")
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual(status_of(rep, "X04-q0-tree"), "FAIL")
            self.assertEqual(status_of(rep, "X04-worktree-clean"), "FAIL")

    def test_missing_private_evidence_is_unverified_never_pass(self):
        for d in (None, "/nonexistent/evidence"):
            rep = g.verify_evidence(state(), d, FAKE_Q0, now=NOW)
            self.assertEqual(rep["result"], "UNVERIFIED")
            self.assertEqual(rep["historical_evidence_integrity"], "UNVERIFIED")

    def test_missing_evidence_cli_exit_nonzero(self):
        p = _sp.run([sys.executable, "-I", "-B", str(HERE / "sync_gate.py"), "verify-evidence", "--state", str(STATE_PATH)],
                    capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["result"], "UNVERIFIED")

    def test_stale_evidence_blocks_change_operations(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            self.assertEqual(g.verify_evidence(st, rr, None, "deployment", NOW)["result"], "BLOCKED")
            self.assertEqual(g.verify_evidence(st, rr, None, "docs", NOW)["result"], "PASS")

    def test_schema_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            st["restricted_record"]["evidence_repository"]["manifest_v2_schema"] = "flight-restricted-record/3"
            self.assertEqual(g.verify_evidence(st, rr, None, now=NOW)["result"], "FAIL")
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            m = json.loads((rr / "manifest-v2.json").read_text())
            m["schema"] = "flight-restricted-record/3"
            (rr / "manifest-v2.json").write_text(json.dumps(m))
            st["restricted_record"]["evidence_repository"]["manifest_v2_sha256"] = hashlib.sha256((rr / "manifest-v2.json").read_bytes()).hexdigest()
            sh(rr, "commit", "-q", "-am", "schema 3")
            er = st["restricted_record"]["evidence_repository"]
            er["q0_tree"], er["q0_commit"] = g.git_tree_sha(rr), sh(rr, "rev-parse", "HEAD")
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X06-schema"), status_of(rep, "X04-q0-commit")),
                             ("FAIL", "FAIL", "PASS"))

    def test_bad_pins_fail_self_check(self):
        for k, v in (("q0_commit", "e80266a"), ("q0_tree", "HEAD"), ("manifest_v2_sha256", "x"), ("visibility", "public"),
                     ("name", "d6140085-dotcom/flight-fare-finder")):
            s = state()
            s["restricted_record"]["evidence_repository"][k] = v
            self.assertTrue(g.self_check(s), k)
        s = state()
        s["publication"]["forbidden_ancestors"][0]["commit"] = "0c85d5e"
        self.assertTrue(g.self_check(s))

    def test_git_tree_sha_matches_git(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            sh(repo, "init", "-q")
            for rel, data in (("a.txt", "1"), ("a/b.json", "{}"), ("a-b", "x"), ("z/y/x.md", "deep"), ("A", "upper")):
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (repo / rel).write_text(data)
            sh(repo, "add", "-A")
            self.assertEqual(g.git_tree_sha(repo), sh(repo, "write-tree"))

    @unittest.skipUnless(REAL_RESTRICTED and REAL_EVIDENCE_COMMIT, "SYNC_RESTRICTED_DIR / SYNC_EVIDENCE_COMMIT not set")
    def test_real_private_checkout_verifies(self):
        rep = g.verify_evidence(state(), REAL_RESTRICTED, REAL_EVIDENCE_COMMIT, now=NOW)
        self.assertEqual(rep["historical_evidence_integrity"], "PASS", [c for c in rep["checks"] if c["status"] == "FAIL"])
        self.assertEqual(rep["result"], "PASS")                # E1 published (PR #2) and bound to this checkout


class T8_EvidenceGitBinding(unittest.TestCase):
    """Stage 4Q-4H-9B SECURITY-02: the evidence commit is established from the checkout, never asserted."""

    def elsewhere(self, name):
        """A fresh directory outside the approved checkout."""
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        q = Path(t.name) / name
        q.mkdir()
        return q

    def unrelated_copy(self, rr, d):
        """Same files as the approved checkout, but a different, unrelated history."""
        fake = self.elsewhere("fake")
        copy_files(rr, fake)
        sh(fake, "init", "-q", "-b", "main")
        sh(fake, "add", "-A")
        sh(fake, "commit", "-q", "-m", "Q0")
        return fake

    def test_identical_files_unrelated_history_cannot_borrow_the_approved_sha(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            fake = self.unrelated_copy(rr, d)
            self.assertEqual(g.git_tree_sha(fake), er["q0_tree"])           # the files really are identical
            self.assertEqual(sh(fake, "rev-parse", "HEAD^{tree}"), er["q0_tree"])
            for asserted in (er["q0_commit"], er["merge_commit"], None):
                rep = g.verify_evidence(st, fake, asserted, now=NOW)
                self.assertEqual(rep["result"], "FAIL", asserted)
                self.assertEqual(rep["historical_evidence_integrity"], "FAIL")
                self.assertEqual(status_of(rep, "X04-q0-commit"), "FAIL")
                if asserted:
                    self.assertEqual(status_of(rep, "X04-asserted-commit"), "FAIL")

    def test_approved_objects_present_but_head_elsewhere_fails(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            fake = self.unrelated_copy(rr, d)
            sh(fake, "fetch", "-q", str(rr), "main", "q0/initial-evidence")
            self.assertEqual(sh(fake, "cat-file", "-t", er["q0_commit"]), "commit")   # the object exists there
            rep = g.verify_evidence(st, fake, er["q0_commit"], now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-asserted-commit")), ("FAIL", "FAIL"))

    def test_forged_head_with_replace_ref_fails(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            fake = self.unrelated_copy(rr, d)
            own = sh(fake, "rev-parse", "HEAD")
            # HEAD written by hand as the approved SHA, which this repository does not contain; a replace ref
            # maps that SHA to the repository's own commit (same files), so naive git reports the approved SHA
            (fake / ".git" / "HEAD").write_text(er["q0_commit"] + "\n")
            (fake / ".git" / "refs" / "replace").mkdir(parents=True, exist_ok=True)
            (fake / ".git" / "refs" / "replace" / er["q0_commit"]).write_text(own + "\n")
            self.assertEqual(sh(fake, "rev-parse", "HEAD"), er["q0_commit"])          # naive git is fooled
            self.assertEqual(sh(fake, "rev-parse", "HEAD^{tree}"), er["q0_tree"])
            rep = g.verify_evidence(st, fake, er["q0_commit"], now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-git-metadata")), ("FAIL", "FAIL"))

    def forged_head(self, rr, d, er):
        """Unrelated copy whose HEAD file is hand-written as the approved Q0 SHA (object not present)."""
        fake = self.unrelated_copy(rr, d)
        own = sh(fake, "rev-parse", "HEAD")
        (fake / ".git" / "HEAD").write_text(er["q0_commit"] + "\n")
        return fake, own

    def test_object_planted_under_the_approved_id_fails(self):
        import zlib
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            fake, own = self.forged_head(rr, d, er)
            body = _sp.run(["git", "-C", str(fake), "cat-file", "commit", own], capture_output=True, check=True).stdout
            q = er["q0_commit"]
            obj = fake / ".git" / "objects" / q[:2] / q[2:]
            obj.parent.mkdir(parents=True, exist_ok=True)
            obj.write_bytes(zlib.compress(b"commit %d\0" % len(body) + body))   # the fake commit, filed under Q0's id
            rep = g.verify_evidence(st, fake, q, now=NOW)      # git and the re-hash both reject it
            self.assertEqual((rep["result"], status_of(rep, "X04-git-metadata")), ("FAIL", "FAIL"))

    def test_borrowed_objects_are_not_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            fake, _ = self.forged_head(rr, d, er)
            saved = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
            os.environ["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(rr / ".git" / "objects")
            try:
                rep = g.verify_evidence(st, fake, None, now=NOW)       # inherited alternates are dropped
            finally:
                if saved is None:
                    os.environ.pop("GIT_ALTERNATE_OBJECT_DIRECTORIES", None)
                else:
                    os.environ["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = saved
            self.assertEqual((rep["result"], status_of(rep, "X04-git-metadata")), ("FAIL", "FAIL"))
            (fake / ".git" / "objects" / "info").mkdir(parents=True, exist_ok=True)
            (fake / ".git" / "objects" / "info" / "alternates").write_text(str(rr / ".git" / "objects") + "\n")
            self.assertEqual(sh(fake, "rev-parse", "HEAD^{tree}"), er["q0_tree"])   # git resolves it via alternates
            rep = g.verify_evidence(st, fake, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-git-metadata")), ("FAIL", "FAIL"))

    def test_missing_or_unreadable_git_metadata_fails_closed(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            parent = self.elsewhere("parent")
            sh(parent, "init", "-q")                              # a repository around the plain copy
            plain = parent / "plain"
            plain.mkdir()
            copy_files(rr, plain)
            empty = self.elsewhere("empty")
            copy_files(rr, empty)
            (empty / ".git").mkdir()
            linked = self.elsewhere("linked")
            copy_files(rr, linked)
            (linked / ".git").symlink_to(rr / ".git")
            for target in (plain, empty, linked):
                rep = g.verify_evidence(st, target, er["q0_commit"], now=NOW)
                self.assertEqual((rep["result"], status_of(rep, "X04-git-metadata")), ("FAIL", "FAIL"), target.name)
                self.assertEqual(rep["historical_evidence_integrity"], "FAIL")
            shutil.rmtree(rr / ".git" / "objects")
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-git-metadata")), ("FAIL", "FAIL"))

    def test_dirty_working_tree_fails(self):
        def modified(rr):
            f = rr / "manifest.json"
            f.write_bytes(f.read_bytes() + b" ")

        def staged_only(rr):
            f = rr / "manifest.json"
            orig = f.read_bytes()
            f.write_bytes(orig + b" ")
            sh(rr, "add", "manifest.json")
            f.write_bytes(orig)                                   # files equal HEAD, the index does not

        def ignored(rr):
            (rr / ".git" / "info").mkdir(exist_ok=True)
            (rr / ".git" / "info" / "exclude").write_text("*.tmp\n")
            (rr / "note.tmp").write_text("x")

        for mutate in (modified, staged_only, ignored):
            with tempfile.TemporaryDirectory() as d:
                st, rr = evidence_repo(d)
                mutate(rr)
                rep = g.verify_evidence(st, rr, None, now=NOW)
                self.assertEqual((rep["result"], status_of(rep, "X04-worktree-clean")), ("FAIL", "FAIL"), mutate.__name__)

    def test_merge_pin_must_carry_q0_lineage_and_tree(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            er = st["restricted_record"]["evidence_repository"]
            canary = sh(rr, "rev-parse", "main^1")
            # same approved tree, but its only parent is the canary: not a merge of Q0
            fake_merge = sh(rr, "commit-tree", er["q0_tree"], "-p", canary, "-m", "merge Q0")
            sh(rr, "checkout", "-q", "--detach", fake_merge)
            er["merge_commit"] = fake_merge
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-merge-lineage"), status_of(rep, "X04-q0-commit")),
                             ("FAIL", "FAIL", "PASS"))
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d, "merge")
            (rr / "extra.txt").write_text("x")
            sh(rr, "add", "extra.txt")
            sh(rr, "commit", "-q", "-m", "extra")
            st["restricted_record"]["evidence_repository"]["merge_commit"] = sh(rr, "rev-parse", "HEAD")
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-q0-commit")), ("FAIL", "FAIL"))

    def test_inherited_git_environment_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            fake = self.unrelated_copy(rr, d)
            saved = {k: os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE")}
            os.environ["GIT_DIR"], os.environ["GIT_WORK_TREE"] = str(rr / ".git"), str(rr)
            try:
                rep = g.verify_evidence(st, fake, None, now=NOW)        # must inspect fake, not rr
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            self.assertEqual((rep["result"], status_of(rep, "X04-q0-commit")), ("FAIL", "FAIL"))

    def test_checkout_config_cannot_run_commands(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            side = self.elsewhere("side")
            marker = side / "ran"
            hook = side / "hook.sh"
            hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
            hook.chmod(0o755)
            sh(rr, "config", "core.fsmonitor", str(hook))
            hooks = side / "hooks"
            hooks.mkdir()
            for name in ("post-index-change", "reference-transaction"):
                (hooks / name).write_text(f"#!/bin/sh\ntouch {marker}\n")
                (hooks / name).chmod(0o755)
            sh(rr, "config", "core.hooksPath", str(hooks))
            self.assertEqual(g.verify_evidence(st, rr, None, now=NOW)["result"], "PASS")
            self.assertFalse(marker.exists(), "repository config executed a program during verification")

    def test_cli_rejects_asserted_commit_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = evidence_repo(d)
            sp = self.elsewhere("st") / "state.md"
            state_md(st, sp)
            base = [sys.executable, "-I", "-B", str(HERE / "sync_gate.py"), "verify-evidence", "--state", str(sp),
                    "--evidence-dir", str(rr), "--now", "2026-12-28T16:40:00+08:00"]
            ok = _sp.run(base, capture_output=True, text=True)
            bad = _sp.run(base + ["--evidence-commit", "c" * 40], capture_output=True, text=True)
            self.assertEqual((ok.returncode, json.loads(ok.stdout)["result"]), (0, "PASS"), ok.stdout[-400:])
            self.assertEqual((bad.returncode, json.loads(bad.stdout)["result"]), (1, "FAIL"))


class T9_CommitTrailerException(unittest.TestCase):
    """Stage 4Q-4H-9B SECURITY-03: the Claude-Session exception exists only in commit-message trailer blocks."""
    # built at runtime so that this file's own added lines stay clean for H-ADD
    SID = "session_" + "013qf3CMf9sN" + "2kwZkc6BFvhh"
    URL = "https://claude.ai" + "/code/" + SID
    TRAILER = "Claude-Session: " + URL
    COAUTH = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"

    def flagged(self, text):
        return any("s3-version-id" in p for p in g.public_check(text, POLICY, state(), classify_fields=False))

    def test_url_form_is_detected_in_files_of_every_kind(self):
        for text in (f"See {self.URL} for the session.",                          # Markdown
                     self.TRAILER,                                               # Markdown line that looks like a trailer
                     json.dumps({"session": self.URL}),                          # JSON / receipt
                     f'SESSION_URL = "{self.URL}"\n',                            # source code
                     f"session_url: {self.URL}\n",                               # YAML configuration
                     "https://claude.ai/code/" + "AbCdEfGhIjKlMnOp" + "QrStUvWxYz012345",   # VersionId after the prefix
                     "https://example.com/" + "AbCdEfGhIjKlMnOp" + "QrStUvWxYz012345"):
            self.assertTrue(self.flagged(text), text[:40])

    def test_public_check_cli_flags_a_file_with_the_url(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "receipt.json"
            f.write_text(json.dumps({"note": self.TRAILER}), encoding="utf-8")
            p = _sp.run([sys.executable, "-I", "-B", str(HERE / "sync_gate.py"), "public-check", "--file", str(f)],
                        capture_output=True, text=True)
            self.assertEqual(p.returncode, 1)
            self.assertIn("s3-version-id", p.stdout)

    def test_valid_trailer_block_is_exempted(self):
        msg = f"docs: change\n\nBody text.\n\n{self.COAUTH}\n{self.TRAILER}\n"
        scan, n = g.strip_validated_trailers(msg, POLICY)
        self.assertEqual(n, 1)
        self.assertNotIn(self.SID, scan)
        self.assertIn(self.COAUTH, scan)
        self.assertFalse(self.flagged(scan))
        self.assertTrue(self.flagged(msg))                 # the unmodified message is still flagged by public_check

    def test_lookalike_trailers_are_not_exempted(self):
        bad_lines = (self.TRAILER + " extra",
                     "claude-session: " + self.URL,
                     "Claude-Session:  " + self.URL,
                     "Claude-Session: http://claude.ai/code/" + self.SID,
                     "Claude-Session: https://claude.ai.example.com/code/" + self.SID,
                     "Claude-Session: https://claude.ai/code/" + "AbCdEfGhIjKlMnOp" + "QrStUvWxYz012345",
                     "Session: " + self.URL)
        for line in bad_lines:
            scan, n = g.strip_validated_trailers(f"subject\n\n{self.COAUTH}\n{line}\n", POLICY)
            self.assertEqual(n, 0, line)
            self.assertTrue(self.flagged(scan), line)

    def test_overlong_session_id_is_not_exempted(self):
        line = "Claude-Session: https://claude.ai/code/" + self.SID + "X"
        self.assertEqual(g.strip_validated_trailers(f"subject\n\n{line}\n", POLICY)[1], 0)

    def test_trailer_outside_the_final_trailer_block_is_not_exempted(self):
        for msg in (f"subject\n\n{self.TRAILER}\n\nMore body.\n",                    # in the body
                    f"subject\n\n{self.TRAILER}\nnot a trailer line\n",            # last paragraph is not a trailer block
                    f"{self.TRAILER}\n",                                           # no subject: no trailer block
                    f"subject\n\nprose mentioning {self.URL}\n\n{self.COAUTH}\n"):
            scan, n = g.strip_validated_trailers(msg, POLICY)
            self.assertEqual(n, 0, msg)
            self.assertTrue(self.flagged(scan), msg)

    def test_exception_needs_the_policy_rule_and_scope(self):
        msg = f"subject\n\n{self.TRAILER}\n"
        self.assertEqual(g.strip_validated_trailers(msg, {})[1], 0)
        rules = [dict(r, scope="anywhere") for r in POLICY["commit_trailer_exceptions"]]
        self.assertEqual(g.strip_validated_trailers(msg, dict(POLICY, commit_trailer_exceptions=rules))[1], 0)

    def test_policy_has_no_url_lookbehind_and_secret_patterns_unchanged(self):
        rp = next(r for r in POLICY["restricted_patterns"] if r["name"] == "s3-version-id")
        self.assertNotIn("claude", rp["regex"])
        self.assertEqual(POLICY["version"], "1.4")
        self.assertGreaterEqual(len(POLICY["secret_patterns"]), 1)
        for leak in ("key " + "AK" + "IA" + "ABCDEFGHIJKLMNOP", "ghp_" + "A" * 36):
            self.assertTrue(g.public_check(leak, POLICY, state(), classify_fields=False), leak)


class TX:
    """Constants shared with T9b. A plain class: an alias of the TestCase would make unittest run T9 twice."""
    _src = T9_CommitTrailerException          # a class attribute: module-level TestCase aliases get collected
    SID, URL, TRAILER, COAUTH = _src.SID, _src.URL, _src.TRAILER, _src.COAUTH


class T9b_TrailerInHistory(unittest.TestCase):
    """The history check applies the exception to commit messages only (H-MSG), never to diffs (H-ADD)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        sh(self.repo, "init", "-q", "-b", "main")
        (self.repo / "base.txt").write_text("base\n")
        sh(self.repo, "add", "base.txt")
        sh(self.repo, "commit", "-q", "-m", "base")
        self.base = sh(self.repo, "rev-parse", "HEAD")
        self.st = state()
        self.st["publication"]["forbidden_ancestors"] = [{"commit": "f" * 40, "reason": "x"}]

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, name, data, msg):
        (self.repo / name).write_text(data)
        sh(self.repo, "add", name)
        sh(self.repo, "commit", "-q", "-F", "-", stdin=msg)

    def run_check(self):
        return hc.check(self.repo, self.st, self.base, "HEAD")

    def test_valid_trailer_in_commit_message_passes(self):
        self.commit("doc.md", "public text\n",
                    f"docs: public change\n\n{TX.COAUTH}\n{TX.TRAILER}\n")
        out = self.run_check()
        self.assertEqual(out["result"], "PASS", out["problems"])
        self.assertEqual(out["commits"][0]["validated_trailers_exempted"], 1)

    def test_trailer_line_added_to_a_file_fails(self):
        for name in ("doc.md", "receipt.json", "tool.py", "config.yml"):
            with self.subTest(name=name):
                self.commit(name, TX.TRAILER + "\n", f"add {name}")
                out = self.run_check()
                self.assertEqual(out["result"], "FAIL")
                self.assertTrue(any("H-ADD" in p and "s3-version-id" in p for p in out["problems"]), out["problems"])

    def test_file_that_looks_like_a_commit_message_gets_no_exception(self):
        text = f"docs: example commit\n\n{TX.COAUTH}\n{TX.TRAILER}\n"
        for name in ("COMMIT_TEMPLATE.md", "example-message.txt"):
            with self.subTest(name=name):
                self.commit(name, text, f"add {name}")
                out = self.run_check()
                self.assertTrue(any("H-ADD" in p and "s3-version-id" in p for p in out["problems"]), out["problems"])

    def test_trailer_url_in_message_body_fails(self):
        self.commit("doc.md", "x\n", f"docs\n\nsee {TX.URL}\n\n{TX.COAUTH}\n")
        out = self.run_check()
        self.assertTrue(any("H-MSG" in p and "s3-version-id" in p for p in out["problems"]), out["problems"])

    def test_secret_inside_an_exempted_trailer_is_still_caught(self):
        sid = "session_" + "AK" + "IA" + "ABCDEFGHIJKLMNOP" + "Abcd"      # 24 characters after session_
        line = "Claude-Session: https://claude.ai/code/" + sid
        self.assertEqual(g.strip_validated_trailers(f"s\n\n{line}\n", POLICY)[1], 1)
        self.commit("doc.md", "x\n", f"docs\n\n{line}\n")
        out = self.run_check()
        self.assertTrue(any("H-MSG" in p and "SECRET" in p for p in out["problems"]), out["problems"])


class T7_PublicationHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        sh(self.repo, "init", "-q", "-b", "main")
        self.commit("base.txt", "base\n", "base")
        self.base = sh(self.repo, "rev-parse", "HEAD")

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, name, data, msg):
        (self.repo / name).write_text(data)
        sh(self.repo, "add", name)
        sh(self.repo, "commit", "-q", "-m", msg)
        return sh(self.repo, "rev-parse", "HEAD")

    def st(self, forbidden):
        s = state()
        s["publication"]["forbidden_ancestors"] = forbidden
        return s

    def test_clean_history_passes(self):
        self.commit("doc.md", "public text\n", "docs: public change")
        out = hc.check(self.repo, self.st([{"commit": "f" * 40, "reason": "x"}]), self.base, "HEAD")
        self.assertEqual(out["result"], "PASS", out["problems"])
        self.assertEqual(out["commits_checked"], 1)

    def test_forbidden_ancestor_rejected(self):
        bad = self.commit("r.md", "restricted\n", "restricted commit")
        self.commit("doc.md", "later\n", "later clean commit")
        out = hc.check(self.repo, self.st([{"commit": bad, "reason": "restricted history"}]), self.base, "HEAD")
        self.assertEqual(out["result"], "FAIL")
        self.assertTrue(any("H-ANC" in p for p in out["problems"]))

    def test_reapplied_restricted_patch_rejected(self):
        sh(self.repo, "switch", "-q", "-c", "restricted")
        bad = self.commit("r.md", "restricted\n", "restricted commit")
        pid = hc.patch_id(self.repo, bad)
        sh(self.repo, "switch", "-q", "main")
        self.commit("other.md", "diverge\n", "unrelated commit, so the re-applied patch gets a new SHA")
        sh(self.repo, "cherry-pick", bad)
        self.assertNotEqual(sh(self.repo, "rev-parse", "HEAD"), bad)
        out = hc.check(self.repo, self.st([{"commit": bad, "patch_id": pid, "reason": "restricted"}]), self.base, "HEAD")
        self.assertTrue(any("H-PID" in p for p in out["problems"]), out["problems"])

    def test_leak_in_message_or_added_line_rejected(self):
        self.commit("doc.md", "ok\n", "docs: account " + "21098" + "7654321")
        out = hc.check(self.repo, self.st([{"commit": "f" * 40, "reason": "x"}]), self.base, "HEAD")
        self.assertTrue(any("H-MSG" in p for p in out["problems"]), out["problems"])
        sh(self.repo, "reset", "-q", "--hard", self.base)
        self.commit("doc.md", "key " + "AK" + "IA" + "ABCDEFGHIJKLMNOP\n", "docs: clean message")
        out = hc.check(self.repo, self.st([{"commit": "f" * 40, "reason": "x"}]), self.base, "HEAD")
        self.assertTrue(any("H-ADD" in p for p in out["problems"]), out["problems"])

    def test_literal_restricted_value_rejected(self):
        self.commit("doc.md", "value SYNTHETIC-PARSER-LIVE-CODE\n", "docs")
        out = hc.check(self.repo, self.st([{"commit": "f" * 40, "reason": "x"}]), self.base, "HEAD",
                       {"SYNTHETIC-PARSER-LIVE-CODE"})
        self.assertTrue(any("H-LIT" in p for p in out["problems"]), out["problems"])

    def test_removed_lines_do_not_false_positive(self):
        self.commit("old.md", "account " + "21098" + "7654321\n", "add (pretend already public)")
        base2 = sh(self.repo, "rev-parse", "HEAD")
        (self.repo / "old.md").write_text("redacted\n")
        sh(self.repo, "commit", "-q", "-am", "remove the value")
        out = hc.check(self.repo, self.st([{"commit": "f" * 40, "reason": "x"}]), base2, "HEAD")
        self.assertEqual(out["result"], "PASS", out["problems"])

    def test_missing_forbidden_list_fails_closed(self):
        s = state()
        del s["publication"]["forbidden_ancestors"]
        with self.assertRaises(g.InputError):
            hc.check(self.repo, s, self.base, "HEAD")

    def test_real_state_forbids_restricted_and_duplicate(self):
        fa = {x["commit"]: x for x in state()["publication"]["forbidden_ancestors"]}
        for c in ("0c85d5e01322c3401d122bc51787abf20820a651", "ff1b55db7e26577a5e49f052437e79e2669014b8",
                  "33c17f9d064f0d1285bf4bd0c6457c8e6aa3b53f", CLOUD):
            self.assertIn(c, fa)
        self.assertNotIn("patch_id", fa[CLOUD])          # same patch as the approved d91354a: SHA only
        self.assertEqual(state()["publication"]["approved_iac_base"], WIN)


# ---- result semantics -----------------------------------------------------------------------------
class ResultSemantics(unittest.TestCase):
    def test_four_verdicts_present_and_separate(self):
        rep = run(receipt())
        for k in ("handoff_validation", "synchronization", "deployment_readiness", "authorization"):
            self.assertIn(k, rep)
        self.assertEqual(rep["authorization"]["status"], "NOT_GRANTED_BY_THIS_GATE")

    def test_no_result_is_ever_authorization(self):
        for op in ("docs", "design", "local-code", "change-set", "deployment"):
            r = receipt()
            r["operation"] = op
            rep = run(r)
            self.assertEqual(rep["authorization"]["status"], "NOT_GRANTED_BY_THIS_GATE", op)
            self.assertNotIn("AUTHORIZED", rep["deployment_readiness"]["status"])

    def test_deployment_gate_ready_only_with_complete_evidence(self):
        s = resolved_state()
        s["production"]["concurrency"]["limit"] = 200
        aq = s["account_quota"]                                  # a full, verified (synthetic) read-back
        aq["reserved_concurrency_availability"] = "VERIFIED"
        aq["readbacks"]["2026-12-28"].update(unreserved=1990, meets_unreserved_floor=True, evidence_status="VERIFIED")
        s["restricted_record"]["evidence_repository"]["revisions"][0].update(status="VERIFIED", published_at="2026-12-28")
        s["production"]["observed_at"] = "2026-12-28T07:00:00+08:00"
        s["iac"]["workspaces"]["owner-windows"]["tree"] = TREE
        s["iac"]["tree_identity"] = "IDENTICAL"
        s["blockers"] = []
        s["unverified"] = [u for u in s["unverified"] if not u["critical_for"]]
        r = receipt(s)
        r.update(operation="deployment", quota_blocked=False, tree_identity="IDENTICAL",
                 unknowns=[u["id"] for u in s["unverified"]])
        rep = run(r, s)
        self.assertEqual(rep["deployment_readiness"]["status"], "READY_FOR_OWNER_DECISION", rep)
        self.assertEqual(rep["authorization"]["status"], "NOT_GRANTED_BY_THIS_GATE")
        s2 = copy.deepcopy(s)
        s2["unverified"].append({"id": "U9", "item": "drift", "critical_for": ["deployment"]})
        r2 = dict(r, unknowns=r["unknowns"] + ["U9"])
        rep2 = run(r2, s2)
        self.assertEqual(rep2["deployment_readiness"]["status"], "BLOCKED")
        self.assertEqual(rep2["result"], "BLOCKED")

    def test_state_blocker_alone_blocks_deployment(self):
        s = resolved_state()
        s["production"]["concurrency"]["limit"] = 200
        s["production"]["observed_at"] = "2026-12-28T07:00:00+08:00"
        s["iac"]["workspaces"]["owner-windows"]["tree"] = TREE
        s["iac"]["tree_identity"] = "IDENTICAL"
        s["blockers"] = ["rollback-evidence"]
        s["unverified"] = [u for u in s["unverified"] if not u["critical_for"]]
        r = receipt(s)
        r.update(operation="deployment", quota_blocked=False, tree_identity="IDENTICAL",
                 unknowns=[u["id"] for u in s["unverified"]])
        rep = run(r, s)
        self.assertEqual(rep["deployment_readiness"]["status"], "BLOCKED")
        self.assertEqual(rep["deployment_readiness"]["blockers"], ["rollback-evidence"])

    def test_backward_compatible_fields(self):
        rep = run(receipt())
        self.assertIn("result", rep)
        self.assertIn("deployment_ready", rep)
        self.assertEqual([c["id"] for c in rep["checks"]], [f"SYNC-{i:02d}" for i in range(1, 11)])


# ---- CLI ------------------------------------------------------------------------------------------
class CliTests(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", "-B", str(HERE / "sync_gate.py"), *args],
                              capture_output=True, text=True, cwd=ROOT)

    def test_self_check_cli(self):
        p = self.cli("self-check", "--state", str(STATE_PATH), "--public", "--receipts", str(RECEIPTS))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["result"], "PASS")

    def test_check_cli_review_required_exit_0(self):
        latest = receipts_by_time()[-1]
        p = self.cli("check", "--state", str(STATE_PATH), "--receipt", str(latest), "--now", "2026-12-28T16:40:00+08:00")
        self.assertEqual(p.returncode, 0, p.stdout[-2000:])
        self.assertEqual(json.loads(p.stdout)["result"], "REVIEW_REQUIRED")

    def test_unreadable_input_exit_2(self):
        p = self.cli("self-check", "--state", str(ROOT / "does-not-exist.md"))
        self.assertEqual((p.returncode, json.loads(p.stdout)["result"]), (2, "FAIL"))
        p = self.cli("check", "--state", str(STATE_PATH), "--receipt", str(ROOT / "nope.json"))
        self.assertEqual(p.returncode, 2)

    def test_bad_receipt_json_and_bad_now(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(self.cli("check", "--state", str(STATE_PATH), "--receipt", str(bad)).returncode, 2)
            good = Path(d) / "r.json"
            good.write_text(json.dumps(receipt()), encoding="utf-8")
            self.assertEqual(self.cli("check", "--state", str(STATE_PATH), "--receipt", str(good),
                                      "--now", "2026-12-26T12:30:00").returncode, 2)        # naive time refused

    def test_inconsistent_state_file_fails_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "PROJECT-STATE.md"
            p.write_text(TEXT.replace("| `concurrency.limit` | `REDACTED:EV-PRODUCTION-CONCURRENCY-LIMIT` |",
                                      "| `concurrency.limit` | `2000` |"), encoding="utf-8")
            out = self.cli("self-check", "--state", str(p))
            self.assertEqual(out.returncode, 1)
            self.assertIn("concurrency.limit", out.stdout)

    def test_failing_receipt_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            r = receipt()
            r["authorization_claims"].append("github-push")
            f = Path(d) / "r.json"
            f.write_text(json.dumps(r), encoding="utf-8")
            self.assertEqual(self.cli("check", "--state", str(STATE_PATH), "--receipt", str(f)).returncode, 1)

    def test_public_check_cli(self):
        args = ["public-check", "--state", str(STATE_PATH)] + [x for f in PUBLIC_FILES for x in ("--file", str(f))]
        p = self.cli(*args)
        self.assertEqual(p.returncode, 0, p.stdout[-1500:])

    def test_module_has_no_network_aws_or_subprocess_calls(self):
        src = (HERE / "sync_gate.py").read_text(encoding="utf-8")
        for bad in ("import subprocess", "import socket", "urllib", "boto3", "http.client", "os.system", "requests"):
            self.assertNotIn(bad, src, bad)

    def test_evidence_git_module_is_read_only_git_only(self):
        src = (HERE / "sync_evidence_git.py").read_text(encoding="utf-8")
        for bad in ("import socket", "urllib", "boto3", "http.client", "os.system", "requests", "shell=True"):
            self.assertNotIn(bad, src, bad)
        self.assertEqual(src.count("subprocess.run("), 1)
        verbs = set(re.findall(r'_git_ro\([^,]+, "([a-z-]+)"', src))
        self.assertEqual(verbs, {"cat-file", "rev-parse", "status"})
        for flag in ("GIT_NO_REPLACE_OBJECTS", "GIT_CONFIG_NOSYSTEM", "GIT_OPTIONAL_LOCKS", "core.fsmonitor=false",
                     "core.hooksPath=/dev/null", "--git-dir="):
            self.assertIn(flag, src, flag)


# ---- Stage 4Q-4H-9C: dated quota read-backs, PENDING evidence, revisions, integer leak scan ---------
RB = "2026-12-28"


class T10_QuotaReadback(unittest.TestCase):
    """The newest dated read-back decides the account-limit blocker; availability is a separate check."""

    def test_public_state_records_the_transition(self):
        s = state()
        aq = s["account_quota"]
        self.assertEqual((aq["account_limit_check"], aq["account_limit_blocker"], aq["increase_request"],
                          aq["reserved_concurrency_availability"]), ("PASS", "RESOLVED", "RESOLVED", "PENDING_READ_BACK"))
        rb = aq["readbacks"][RB]
        self.assertTrue(g.is_redacted(rb["limit"]))                       # detailed numeric evidence RESTRICTED
        self.assertEqual((rb["region"], rb["observed_at"], rb["evidence_status"], rb["label"]),
                         ("ap-southeast-2", RB, "VERIFIED", "C"))
        rv = s["restricted_record"]["evidence_repository"]["revisions"][0]
        self.assertEqual((rv["status"], rv["commit"], rv["merge_commit"], rv["tree"], rv["pull_request"]),
                         ("VERIFIED", "e4a71afec36fc9cd3efb449d9781cff47677c5ce", "7efbf29a4c7c18e90d6e22eceee1706c4433e747",
                          "527741901301d9825a07d07331abff7bdccda438", 2))
        self.assertEqual(s["verification_status"]["current_production_verification"]["status"], "NOT_ESTABLISHED")
        self.assertIn("AccountLimit.ConcurrentExecutions", rb["command"])
        self.assertTrue(any("UnreservedConcurrentExecutions" in x for x in rb["not_established"]))
        self.assertEqual(s["verification_status"]["deployment_readiness"]["status"], "BLOCKED")
        self.assertEqual(s["verification_status"]["owner_authorization"]["status"], "NOT_GRANTED")
        self.assertEqual([(f["id"], f["status"]) for f in s["review_findings"]],
                         [(x, "PASSED PRIOR OFFLINE REVIEW") for x in ("SECURITY-02", "SECURITY-03", "SECURITY-04")])

    def test_redacted_readback_relies_on_meets_required_and_is_unverified(self):
        s = state()
        self.assertFalse(g.quota_blocked(s))
        rep = run(receipt(s), s)
        self.assertEqual(status(rep, "SYNC-06"), "UNVERIFIED")              # never PASS on a reference
        s2 = copy.deepcopy(s)
        s2["account_quota"]["readbacks"][RB]["meets_required"] = False
        self.assertTrue(g.quota_blocked(s2))
        s3 = copy.deepcopy(s)
        del s3["account_quota"]["readbacks"][RB]["meets_required"]
        self.assertTrue(g.quota_blocked(s3))                                # missing statement: fail closed
        self.assertTrue(any("meets_required" in p for p in g.self_check(s3)))

    def test_change_operations_stay_blocked_without_availability(self):
        for op in ("change-set", "deployment"):
            r = receipt()
            r["operation"] = op
            rep = run(r)
            self.assertEqual(status(rep, "SYNC-06"), "BLOCKED", op)
            self.assertTrue(any("availability" in f for f in next(c for c in rep["checks"] if c["id"] == "SYNC-06")["findings"]))
            self.assertEqual(rep["deployment_readiness"]["status"], "BLOCKED")

    def test_resolved_value_must_agree_with_meets_required(self):
        s = resolved_state()
        self.assertEqual(s["account_quota"]["readbacks"][RB]["limit"], SYN[f"account_quota.readbacks.{RB}.limit"])
        self.assertEqual(status(run(receipt(s), s), "SYNC-06"), "PASS")         # resolved value, evidence VERIFIED
        s_p = copy.deepcopy(s)
        s_p["account_quota"]["readbacks"][RB]["evidence_status"] = "PENDING"
        self.assertEqual(status(run(receipt(s_p), s_p), "SYNC-06"), "UNVERIFIED")  # PENDING evidence is never PASS
        s["account_quota"]["readbacks"][RB]["limit"] = 50                       # below the required 106
        r = receipt(s)
        r["quota_blocked"] = True
        rep = run(r, s)
        self.assertEqual(status(rep, "SYNC-06"), "FAIL")
        self.assertTrue(any("meets_required" in f for f in next(c for c in rep["checks"] if c["id"] == "SYNC-06")["findings"]))
        self.assertTrue(any("does not support it" in p for p in g.self_check(s)))

    def test_readback_older_than_the_snapshot_is_ignored(self):
        s = state()
        rb = s["account_quota"]["readbacks"].pop(RB)
        s["account_quota"]["readbacks"]["2026-12-20"] = dict(rb, observed_at="2026-12-20")
        self.assertEqual(g.latest_quota_readback(s), (None, None))
        self.assertTrue(g.quota_blocked(s))                                  # falls back to the 2026-12-25 reference

    def test_newest_readback_wins(self):
        s = resolved_state()
        rbs = s["account_quota"]["readbacks"]
        rbs["2026-12-29"] = dict(rbs[RB], observed_at="2026-12-29", limit=60, meets_required=False)
        self.assertEqual(g.latest_quota_readback(s)[0], "2026-12-29")
        self.assertTrue(g.quota_blocked(s))

    def test_self_check_ties_blockers_and_statuses(self):
        cases = []
        s = state(); s["blockers"].append("quota"); cases.append((s, "exactly while the account-limit blocker"))
        s = state(); s["blockers"].remove("reserved-concurrency-availability"); cases.append((s, "until it is VERIFIED"))
        s = state(); s["account_quota"]["reserved_concurrency_availability"] = "VERIFIED"
        cases.append((s, "without a dated unreserved read-back"))
        s = state(); s["account_quota"]["readbacks"][RB]["observed_at"] = "2026-12-27"; cases.append((s, "key must be"))
        s = state(); s["account_quota"]["readbacks"][RB]["not_established"] = []; cases.append((s, "not_established"))
        s = state(); s["restricted_record"]["evidence_repository"]["revisions"][0]["status"] = "PENDING_PUBLICATION"
        cases.append((s, "cannot sit in an unpublished revision"))
        s = state(); s["account_quota"]["readbacks"][RB]["evidence_status"] = "DONE"; cases.append((s, "PENDING or VERIFIED"))
        s = state(); s["account_quota"]["readbacks"][RB]["evidence_status"] = "PENDING"
        cases.append((s, "PENDING evidence must belong"))              # E1 is VERIFIED: its evidence cannot be PENDING
        s = state(); s["account_quota"]["readbacks"][RB]["evidence_status"] = "PENDING"
        s["restricted_record"]["evidence_repository"]["revisions"][0].update(status="PENDING_PUBLICATION", evidence_refs=["EV-OTHER"])
        cases.append((s, "PENDING evidence must belong"))
        for st, want in cases:
            self.assertTrue(any(want in p for p in g.self_check(st)), (want, g.self_check(st)))

    def test_unredacted_readback_limit_is_caught_by_the_public_check(self):
        s = state()
        s["account_quota"]["readbacks"][RB]["limit"] = 2000
        self.assertTrue(any("is RESTRICTED but not redacted" in p for p in g.public_check("", POLICY, s)))
        self.assertEqual(g.classify(POLICY, f"account_quota.readbacks.{RB}.limit"), "RESTRICTED")
        self.assertEqual(g.classify(POLICY, f"account_quota.readbacks.{RB}.region"), "PUBLIC_SAFE")


class T11_PendingEvidenceAndRevisions(unittest.TestCase):
    """A reference whose evidence is in an unpublished revision is PENDING: never PASS, never a false FAIL."""

    def revision(self, d, at="revision", mutate=None):
        """Synthetic Q0 repo plus an append-only revision E1 that adds the read-back evidence."""
        st, rr = evidence_repo(d, "merge")
        er = st["restricted_record"]["evidence_repository"]
        path = f"account_quota.readbacks.{RB}.limit"
        ev, marker = g.make_evidence(path, 2000, {"label": "C", "source": "synthetic", "observed_at": RB})
        st.setdefault("account_quota", copy.deepcopy(state()["account_quota"]))
        st["account_quota"]["readbacks"][RB]["limit"] = marker
        (rr / "evidence" / f"{ev['id']}.json").write_text(json.dumps(ev), encoding="utf-8")
        v2 = json.loads((rr / "manifest-v2.json").read_text(encoding="utf-8"))
        items = [dict(i, introduced_in="Q0") for i in v2["items"]]
        items.append({"path": "manifest-v2.json", "sha256": hashlib.sha256((rr / "manifest-v2.json").read_bytes()).hexdigest(),
                      "introduced_in": "Q0", "classification": "RESTRICTED", "observed_at": RB})
        items.append({"path": f"evidence/{ev['id']}.json", "introduced_in": "E1", "classification": "RESTRICTED", "observed_at": RB,
                      "sha256": hashlib.sha256((rr / "evidence" / f"{ev['id']}.json").read_bytes()).hexdigest()})
        v3 = {"schema": g.EVIDENCE_V3_SCHEMA, "revision": {"id": "E1", "base": {"commit": er["merge_commit"]}}, "items": items}
        if mutate:
            mutate(rr, v3)
        (rr / "manifest-v3.json").write_text(json.dumps(v3), encoding="utf-8")
        sh(rr, "add", "-A")
        sh(rr, "commit", "-q", "-m", "E1")
        e1 = sh(rr, "rev-parse", "HEAD")
        on_disk = {f.relative_to(rr).as_posix() for f in rr.rglob("*") if f.is_file() and ".git" not in f.relative_to(rr).parts}
        q0_paths = {i["path"] for i in v2["items"]} | {"manifest-v2.json"}
        er["revisions"] = [{"id": "E1", "status": "PENDING_PUBLICATION", "commit": e1, "tree": g.git_tree_sha(rr),
                            "base_commit": er["merge_commit"], "merge_commit": None,
                            "manifest_v3_sha256": hashlib.sha256((rr / "manifest-v3.json").read_bytes()).hexdigest(),
                            "manifest_v3_schema": g.EVIDENCE_V3_SCHEMA, "adds": sorted(on_disk - q0_paths),
                            "evidence_refs": [marker["ref"]]}]
        if at == "merge":
            sh(rr, "checkout", "-q", "--detach", er["merge_commit"])
        return st, rr

    def test_revision_checkout_is_pending_with_integrity_pass(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], rep["historical_evidence_integrity"], rep["revision_evidence"]),
                             ("PENDING", "PASS", {"E1": "PENDING"}), [c for c in rep["checks"] if c["status"] != "PASS"])
            for cid in ("X04-revision-commit", "X04-revision-tree", "X11-manifest-v3", "X11-schema", "X11-append-only",
                        "X04-worktree-clean"):
                self.assertEqual(status_of(rep, cid), "PASS", cid)

    def test_q0_checkout_with_pending_revision(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d, at="merge")
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], rep["historical_evidence_integrity"], status_of(rep, "X13-revision-E1")),
                             ("PENDING", "PASS", "PENDING"))
            self.assertEqual(g.verify_restricted(st, rr), [])
            self.assertEqual(g.restricted_pending(st, rr), [f"account_quota.readbacks.{RB}.limit"])

    def test_pending_never_masks_a_real_failure(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d, at="merge")
            missing = next(p for p, v in g.leaves(st) if g.is_redacted(v) and v["ref"] == "EV-ACCOUNT")
            (rr / "evidence" / "EV-ACCOUNT.json").unlink()                 # a non-pending reference goes missing
            self.assertTrue(any(missing in p for p in g.verify_restricted(st, rr)))
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)                                       # pending evidence present but tampered
            f = next((rr / "evidence").glob("EV-ACCOUNT-QUOTA*.json"))
            ev = json.loads(f.read_text(encoding="utf-8"))
            ev["value"] = 3000
            f.write_text(json.dumps(ev), encoding="utf-8")
            self.assertTrue(any("does not match" in p for p in g.verify_restricted(st, rr)))

    def test_revision_that_changes_a_q0_file_fails(self):
        def edit_q0(rr, v3):
            f = rr / "manifest.json"
            f.write_bytes(f.read_bytes() + b" ")
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d, mutate=edit_q0)
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual(rep["result"], "FAIL")
            self.assertEqual(status_of(rep, "X11-append-only"), "FAIL")
            self.assertEqual(rep["historical_evidence_integrity"], "FAIL")

    def test_q0_file_changed_with_a_consistent_v3_still_fails(self):
        def edit_canary(rr, v3):                     # canary is in v2 but not in v1; v3 is rewritten to match
            f = rr / "canary" / "agent-access-test.json"
            f.write_text('{"canary": "edited"}', encoding="utf-8")
            next(i for i in v3["items"] if i["path"] == "canary/agent-access-test.json")["sha256"] = \
                hashlib.sha256(f.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d, mutate=edit_canary)
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual(status_of(rep, "X11-append-only"), "FAIL")
            self.assertIn("Q0 file changed", next(c["finding"] for c in rep["checks"] if c["id"] == "X11-append-only"))

    def test_revision_base_must_be_the_pinned_merge(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)
            er = st["restricted_record"]["evidence_repository"]
            rv = er["revisions"][0]
            canary = sh(rr, "rev-parse", f"{er['merge_commit']}^1")
            bad = sh(rr, "commit-tree", rv["tree"], "-p", canary, "-m", "E1")       # based on the canary, not the merge
            sh(rr, "checkout", "-q", "--detach", bad)
            rv.update(commit=bad, base_commit=canary)
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-revision-commit")), ("FAIL", "FAIL"))
            self.assertIn("not the pinned Q0 merge", next(c["finding"] for c in rep["checks"] if c["id"] == "X04-revision-commit"))

    def test_unpinned_added_file_or_wrong_v3_digest_fails(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)
            st["restricted_record"]["evidence_repository"]["revisions"][0]["adds"].pop()
            self.assertEqual(status_of(g.verify_evidence(st, rr, None, now=NOW), "X11-append-only"), "FAIL")
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)
            st["restricted_record"]["evidence_repository"]["revisions"][0]["manifest_v3_sha256"] = "0" * 64
            self.assertEqual(status_of(g.verify_evidence(st, rr, None, now=NOW), "X11-manifest-v3"), "FAIL")

    def test_multi_commit_revision_must_match_its_pinned_commits(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)
            rv = st["restricted_record"]["evidence_repository"]["revisions"][0]
            first = rv["commit"]
            sh(rr, "commit", "-q", "--allow-empty", "-m", "E1 follow-up")
            second = sh(rr, "rev-parse", "HEAD")
            rv.update(commit=second, commits=[first, second])
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-revision-commit")), ("PENDING", "PASS"))
            for wrong in ([second], [first, first, second], ["c" * 40, second]):
                rv["commits"] = wrong
                rep = g.verify_evidence(st, rr, None, now=NOW)
                self.assertEqual(status_of(rep, "X04-revision-commit"), "FAIL", wrong)
            rv.pop("commits")                                   # no list: a single-commit revision is assumed
            self.assertEqual(status_of(g.verify_evidence(st, rr, None, now=NOW), "X04-revision-commit"), "FAIL")
            s2 = state()
            s2["restricted_record"]["evidence_repository"]["revisions"][0]["commits"] = ["e4a71af"]
            self.assertTrue(any("commits must list" in x for x in g.self_check(s2)))

    def test_revision_must_descend_from_the_q0_merge(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)
            er = st["restricted_record"]["evidence_repository"]
            rv = er["revisions"][0]
            # same files, but parented on Q0 instead of the pinned merge
            bad = sh(rr, "commit-tree", rv["tree"], "-p", er["q0_commit"], "-m", "E1")
            sh(rr, "checkout", "-q", "--detach", bad)
            rv["commit"] = bad
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], status_of(rep, "X04-revision-commit")), ("FAIL", "FAIL"))

    def test_verified_revision_passes_only_on_its_own_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d)
            st["restricted_record"]["evidence_repository"]["revisions"][0].update(status="VERIFIED", published_at=RB)
            st["account_quota"]["readbacks"][RB]["evidence_status"] = "VERIFIED"
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], rep["revision_evidence"]), ("PASS", {"E1": "PASS"}),
                             [c for c in rep["checks"] if c["status"] != "PASS"])
            sh(rr, "checkout", "-q", "--detach", st["restricted_record"]["evidence_repository"]["merge_commit"])
            rep = g.verify_evidence(st, rr, None, now=NOW)
            self.assertEqual((rep["result"], rep["revision_evidence"]), ("UNVERIFIED", {"E1": "UNVERIFIED"}))

    def test_verify_restricted_cli_reports_pending(self):
        with tempfile.TemporaryDirectory() as d:
            st, rr = self.revision(d, at="merge")
            sp = Path(d) / "s.md"
            state_md(st, sp)
            p = _sp.run([sys.executable, "-I", "-B", str(HERE / "sync_gate.py"), "verify-restricted", "--state", str(sp),
                         "--restricted", str(rr)], capture_output=True, text=True)
            out = json.loads(p.stdout)
            self.assertEqual((out["result"], p.returncode), ("PENDING", 1))
            self.assertEqual(out["pending_evidence"], [f"account_quota.readbacks.{RB}.limit"])

    def test_bad_revision_pins_fail_self_check(self):
        for k, v in (("commit", "abc"), ("tree", None), ("status", "DONE"), ("manifest_v3_schema", "x"),
                     ("base_commit", "e80266a8719983496d08e88e58999e1072d0928a"), ("adds", [])):
            s = state()
            s["restricted_record"]["evidence_repository"]["revisions"][0][k] = v
            self.assertTrue(g.self_check(s), k)
        s = state()
        rv = s["restricted_record"]["evidence_repository"]["revisions"][0]
        self.assertEqual(rv["status"], "VERIFIED")
        rv.update(merge_commit=None, published_at=None)
        self.assertTrue(any("publication recorded" in p for p in g.self_check(s)))

    @unittest.skipUnless(REAL_RESTRICTED, "SYNC_RESTRICTED_DIR not set")
    def test_real_private_checkout_e1_verified(self):
        # a checkout of private main (the PR #2 merge) or of the E1 commit itself verifies E1
        rep = g.verify_evidence(state(), REAL_RESTRICTED, None, now=NOW)
        self.assertEqual(rep["historical_evidence_integrity"], "PASS", [c for c in rep["checks"] if c["status"] == "FAIL"])
        self.assertEqual((rep["result"], rep["revision_evidence"]), ("PASS", {"E1": "PASS"}),
                         [c for c in rep["checks"] if c["status"] != "PASS"])


class T12_IntegerLeakScan(unittest.TestCase):
    """Integer quota values are scanned as whole numbers on lines with quota wording."""

    def test_literal_hit_rules(self):
        for text, hit in (("account concurrency limit is 2000", True), ("quota 2000.", True), ("Quota: 2000\n", True),
                          ("concurrency 20005", False), ("quota 1.2000", False), ("U2000 concurrency", False),
                          ("timeout 2000 ms", False), ("2000 rows", False)):
            self.assertEqual(g.literal_hit(text, 2000), hit, text)
        self.assertTrue(g.literal_hit("abc SYNTHETIC-PARSER-LIVE-CODE", "SYNTHETIC-PARSER-LIVE-CODE"))
        self.assertFalse(g.literal_hit("concurrency 1", True))               # booleans are never values

    def test_public_check_and_history_use_it(self):
        self.assertTrue(any("quota value" in p for p in
                            g.public_check("Lambda concurrency limit 2000", POLICY, state(), {2000}, classify_fields=False)))
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            sh(repo, "init", "-q", "-b", "main")
            (repo / "a.md").write_text("base\n")
            sh(repo, "add", "-A")
            sh(repo, "commit", "-q", "-m", "base")
            base = sh(repo, "rev-parse", "HEAD")
            (repo / "a.md").write_text("base\nthe account quota is now 2000\n")
            sh(repo, "commit", "-q", "-am", "docs")
            st = state()
            st["publication"]["forbidden_ancestors"] = [{"commit": "f" * 40, "reason": "x"}]
            out = hc.check(repo, st, base, "HEAD", restricted_vals={2000})
            self.assertTrue(any("H-LIT" in p and "quota integer" in p for p in out["problems"]), out["problems"])

    def test_test_fixtures_never_use_the_real_values(self):
        if not REAL_RESTRICTED:
            self.skipTest("SYNC_RESTRICTED_DIR not set")
        ints = {v for v in g.restricted_values(REAL_RESTRICTED) if isinstance(v, int)}
        self.assertTrue(ints)
        self.assertFalse(ints & {v for v in SYN.values() if isinstance(v, int)})
        for f in PUBLIC_FILES:
            t = f.read_text(encoding="utf-8")
            for v in ints:
                self.assertFalse(g.literal_hit(t, v), f.name)


class T13_ReadbackScript(unittest.TestCase):
    """scripts/readback/m14-concurrency-readback.ps1 is read-only and keeps its output out of this repository."""
    SRC = (HERE / "readback" / "m14-concurrency-readback.ps1").read_text(encoding="utf-8")
    ALLOWED = {("sts", "get-caller-identity"), ("lambda", "get-account-settings"), ("lambda", "get-function-concurrency"),
               ("lambda", "get-function-configuration")}

    def test_only_read_only_calls(self):
        calls = set(re.findall(r'@\("(sts|lambda)", "([a-z-]+)"', self.SRC))
        self.assertEqual(calls, self.ALLOWED)
        for verb in ("put-", "update-", "delete-", "create-", "invoke", "publish", "add-", "remove-", "tag-", "attach-",
                     "set-", "enable-", "disable-", "ssm", "secretsmanager", "get-parameter"):
            self.assertNotIn(verb, re.sub(r"(?m)^\s*#.*$", "", self.SRC.split("#>", 1)[1]), verb)

    def test_both_functions_and_region(self):
        self.assertIn('@("flight-parser", "flight-parser-wrapper")', self.SRC)
        self.assertIn('[string]$Region = "ap-southeast-2"', self.SRC)

    def test_refuses_the_public_repository(self):
        self.assertIn('Join-Path $probeDir "docs/PROJECT-STATE.md"', self.SRC)
        self.assertIn("Refusing to write RESTRICTED output inside the public repository", self.SRC)

    def test_no_case_insensitive_variable_collisions(self):
        names = {}
        for v in re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)", self.SRC):
            names.setdefault(v.lower(), set()).add(v)
        clashes = {k: v for k, v in names.items() if len(v) > 1}
        self.assertEqual(clashes, {})


_PWSH = os.environ.get("PWSH") or shutil.which("pwsh")


@unittest.skipUnless(_PWSH, "PowerShell (pwsh) not available; set PWSH to its path")
class T14_ReadbackScriptMocked(unittest.TestCase):
    """Stage 4Q-4H-9D SECURITY-04: the read-back script against a mocked AWS CLI (no AWS, no credentials).

    The mock returns full, realistic responses with fake credentials in Environment.Variables and an
    identifying caller ARN; in "honest" mode it applies the script's --query projection like the real
    CLI, in "leaky" mode it ignores it (so the script's own allowlist is what is tested)."""
    SCRIPT = HERE / "readback" / "m14-concurrency-readback.ps1"
    PWSH = _PWSH
    # fake credentials and synthetic numbers, built at runtime so this file stays clean for the scans
    FAKE = {"key": "AK" + "IA" + "Z" * 16, "secret": "fakeSecret" + "/" * 2 + "x" * 28,
            "jwt": "ey" + "J" + "a" * 12 + ".ey" + "J" + "b" * 12 + "." + "c" * 12,
            "pw": "hunter2-" + "fake", "user": "test.user-" + "fake"}
    NUMS = {"limit": 4321, "unreserved": 4300, "reserved": 3}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.log = self.dir / "aws-calls.log"
        self.tmpdir = self.dir / "tmp"
        self.tmpdir.mkdir()
        # what the mock writes to stderr on EVERY call; passed by environment only, so it is on disk only
        # if the script puts it there
        self.stderr_marker = "stderr-" + "MARKER-" + "Z" * 8 + " AK" + "IA" + "Q" * 16 + " Environment.Variables DB_PASSWORD=x"
        f = self.FAKE
        full = {
            ("sts", "get-caller-identity"): {"UserId": "AIDA" + "FAKEUSERID01", "Account": "123456789012",
                                             "Arn": f"arn:aws:iam::123456789012:user/{f['user']}"},
            ("lambda", "get-account-settings"): {"AccountLimit": {"TotalCodeSize": 80530636800, "CodeSizeUnzipped": 262144000,
                                                                  "CodeSizeZipped": 52428800, "ConcurrentExecutions": self.NUMS["limit"],
                                                                  "UnreservedConcurrentExecutions": self.NUMS["unreserved"]},
                                                 "AccountUsage": {"TotalCodeSize": 1234, "FunctionCount": 2}},
            ("lambda", "get-function-concurrency"): {"ReservedConcurrentExecutions": self.NUMS["reserved"]},
            ("lambda", "get-function-configuration"): {
                "FunctionName": "__FN__", "FunctionArn": "arn:aws:lambda:ap-southeast-2:123456789012:function:__FN__",
                "Runtime": "python3.12", "Role": "arn:aws:iam::123456789012:role/flight-lambda-role", "Handler": "index.handler",
                "CodeSize": 1234, "Description": "", "Timeout": 30, "MemorySize": 128,
                "LastModified": "2026-12-25T00:00:00.000+0000", "CodeSha256": "SYNTHETIC-CODE-HASH", "Version": "$LATEST",
                "Environment": {"Variables": {"API_KEY": f["key"], "AWS_SECRET_ACCESS_KEY": f["secret"],
                                              "DB_PASSWORD": f["pw"], "SESSION_TOKEN": f["jwt"]}},
                "KMSKeyArn": "arn:aws:kms:ap-southeast-2:123456789012:key/fake", "State": "Active",
                "LastUpdateStatus": "Successful"},
        }
        (self.dir / "responses.json").write_text(json.dumps({" ".join(k): v for k, v in full.items()}), encoding="utf-8")
        mock = self.bin / "aws"
        mock.write_text(MOCK_AWS.replace("__DIR__", str(self.dir)), encoding="utf-8")
        mock.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, outdir, mode="honest", extra=(), env_extra=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}      # no real credentials anywhere
        env.update(PATH=f"{self.bin}{os.pathsep}{env.get('PATH', '')}", HOME=str(self.dir), MOCK_MODE=mode,
                   POWERSHELL_TELEMETRY_OPTOUT="1", DOTNET_CLI_TELEMETRY_OPTOUT="1", MOCK_STDERR=self.stderr_marker,
                   TMPDIR=str(self.tmpdir), TMP=str(self.tmpdir), TEMP=str(self.tmpdir))
        env.update(env_extra or {})
        p = _sp.run([self.PWSH, "-NoProfile", "-NonInteractive", "-File", str(self.SCRIPT), "-OutDir", str(outdir), *extra],
                    capture_output=True, text=True, env=env, timeout=120)
        self.assert_stderr_never_kept(p)
        return p

    def assert_stderr_never_kept(self, p):
        """The mock's stderr text must not be in any file anywhere under the test folder (output, temp, logs)
        nor in what the script prints; and the private temp folder must stay empty of script files."""
        marker = self.stderr_marker.split()[0]
        for f in self.dir.rglob("*"):
            if f.is_file():
                data = f.read_bytes().decode("utf-8", "replace")
                self.assertNotIn(marker, data, f)
                self.assertNotIn(self.stderr_marker.split()[1], data, f)
        self.assertNotIn(marker, p.stdout + p.stderr)
        self.assertNotIn(self.stderr_marker.split()[1], p.stdout + p.stderr)
        leftovers = [x.name for x in self.tmpdir.rglob("*") if x.is_file() and not x.name.startswith(("CoreFxPipe", "clr-debug"))]
        self.assertEqual(leftovers, [], "script left files in TEMP")

    def calls(self):
        return [ln.split("\t") for ln in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def all_output(self, outdir):
        return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in Path(outdir).rglob("*") if p.is_file())

    def assert_nothing_sensitive(self, outdir):
        text = self.all_output(outdir)
        for name, v in self.FAKE.items():
            self.assertNotIn(v, text, name)
        for word in ("Environment", "Variables", "API_KEY", "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD", "SESSION_TOKEN", "UserId",
                     "Arn\"", "AccountUsage", "CodeSize", "KMSKeyArn", "FunctionArn"):
            self.assertNotIn(word, text, word)
        self.assertFalse(any(g.public_check(text, {"secret_patterns": POLICY["secret_patterns"]}, None, (), classify_fields=False)))

    def test_honest_cli_six_read_only_calls_and_exact_fields(self):
        out = self.dir / "out"
        p = self.run_script(out)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        made = [c for c in self.calls() if c[0] != "--version"]
        self.assertEqual(len(made), 6)
        ops = [(c[0], c[1]) for c in made]
        self.assertEqual(ops, [("sts", "get-caller-identity"), ("lambda", "get-account-settings"),
                               ("lambda", "get-function-concurrency"), ("lambda", "get-function-concurrency"),
                               ("lambda", "get-function-configuration"), ("lambda", "get-function-configuration")])
        for c in made:
            self.assertIn("--query", c)
            self.assertEqual(c[c.index("--output") + 1], "json")
        files = sorted(x.name for x in out.iterdir())
        self.assertEqual(files, ["00-summary.json", "01-sts-get-caller-identity.json", "02-lambda-get-account-settings.json",
                                 "03-lambda-get-function-concurrency-flight-parser.json",
                                 "04-lambda-get-function-concurrency-flight-parser-wrapper.json",
                                 "05-lambda-get-function-configuration-flight-parser.json",
                                 "06-lambda-get-function-configuration-flight-parser-wrapper.json"])
        cfg = json.loads((out / "05-lambda-get-function-configuration-flight-parser.json").read_text(encoding="utf-8"))
        self.assertEqual(list(cfg), ["FunctionName", "LastModified", "CodeSha256", "Handler", "Runtime", "MemorySize", "Timeout",
                                     "Role", "State", "LastUpdateStatus"])
        self.assertEqual((cfg["FunctionName"], cfg["MemorySize"], cfg["State"]), ("flight-parser", 128, "Active"))
        self.assertEqual(cfg["LastModified"], "2026-12-25T00:00:00.000+0000")       # date text kept verbatim
        acct = json.loads((out / "02-lambda-get-account-settings.json").read_text(encoding="utf-8"))
        self.assertEqual(acct, {"ConcurrentExecutions": self.NUMS["limit"], "UnreservedConcurrentExecutions": self.NUMS["unreserved"]})
        self.assertEqual(json.loads((out / "01-sts-get-caller-identity.json").read_text(encoding="utf-8")), {"Account": "123456789012"})
        self.assertEqual(json.loads((out / "03-lambda-get-function-concurrency-flight-parser.json").read_text(encoding="utf-8")),
                         {"ReservedConcurrentExecutions": self.NUMS["reserved"]})
        summ = json.loads((out / "00-summary.json").read_text(encoding="utf-8"))
        self.assertEqual(([c["outcome"] for c in summ["calls"]], summ["read_only"], summ["field_allowlist"]), (["ok"] * 6, True, True))
        self.assert_nothing_sensitive(out)

    def test_cli_side_projections_are_exact(self):
        self.assertEqual(self.run_script(self.dir / "out").returncode, 0)
        cfg = ",".join(f"{x}:{x}" for x in ("FunctionName", "LastModified", "CodeSha256", "Handler", "Runtime", "MemorySize",
                                             "Timeout", "Role", "State", "LastUpdateStatus"))
        want = {"get-caller-identity": "{Account:Account}",
                "get-account-settings": "{ConcurrentExecutions:AccountLimit.ConcurrentExecutions,"
                                        "UnreservedConcurrentExecutions:AccountLimit.UnreservedConcurrentExecutions}",
                "get-function-concurrency": "{ReservedConcurrentExecutions:ReservedConcurrentExecutions}",
                "get-function-configuration": "{" + cfg + "}"}
        for c in self.calls():
            if c[0] == "--version":
                continue
            self.assertEqual(c[c.index("--query") + 1], want[c[1]], c[1])
            self.assertNotIn("Environment", c[c.index("--query") + 1])

    def test_leaky_cli_output_is_still_filtered(self):
        out = self.dir / "out"
        p = self.run_script(out, mode="leaky")                 # mock ignores --query: full responses with fake credentials
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        cfg = json.loads((out / "06-lambda-get-function-configuration-flight-parser-wrapper.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cfg), 10)
        self.assert_nothing_sensitive(out)

    def test_unset_reserved_concurrency_is_null(self):
        out = self.dir / "out"
        self.assertEqual(self.run_script(out, mode="honest-unreserved").returncode, 0)
        self.assertEqual(json.loads((out / "04-lambda-get-function-concurrency-flight-parser-wrapper.json").read_text(encoding="utf-8")),
                         {"ReservedConcurrentExecutions": None})

    def test_rejected_responses_write_nothing_and_exit_nonzero(self):
        for mode, outcome in (("nested", "non-scalar-field:Handler"), ("smuggle", "credential-pattern-rejected"),
                              ("garbage", "unparseable-output"), ("array", "unexpected-shape")):
            with self.subTest(mode=mode):
                out = self.dir / f"out-{mode}"
                p = self.run_script(out, mode=mode)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertFalse((out / "05-lambda-get-function-configuration-flight-parser.json").exists())
                summ = json.loads((out / "00-summary.json").read_text(encoding="utf-8"))
                got = {c["id"]: c["outcome"] for c in summ["calls"]}
                self.assertEqual(got["05-lambda-get-function-configuration-flight-parser"], outcome)
                self.assertEqual(got["02-lambda-get-account-settings"], "ok")
                self.assert_nothing_sensitive(out)

    def test_failed_aws_call_exits_nonzero_and_its_error_is_not_saved(self):
        out = self.dir / "out"
        p = self.run_script(out, mode="fail")                  # get-function-concurrency fails, stderr carries a fake key
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        summ = json.loads((out / "00-summary.json").read_text(encoding="utf-8"))
        bad = [c for c in summ["calls"] if c["outcome"] != "ok"]
        self.assertEqual([(c["outcome"], c["exit_code"], c["output"]) for c in bad], [("aws-failed:aws-service-error", 254, None)] * 2)
        self.assertFalse(list(out.glob("*stderr*")))
        self.assert_nothing_sensitive(out)
        self.assertNotIn(self.FAKE["key"], p.stdout + p.stderr)    # error text with a credential is not echoed either

    def test_failure_categories_come_from_exit_codes_only(self):
        out = self.dir / "out"
        p = self.run_script(out, mode="codes")
        self.assertEqual(p.returncode, 1)
        got = {c["id"]: (c["outcome"], c["exit_code"], c["output"]) for c in json.loads((out / "00-summary.json").read_text())["calls"]}
        self.assertEqual(got["03-lambda-get-function-concurrency-flight-parser"], ("aws-failed:cli-configuration-or-credentials-unavailable", 253, None))
        self.assertEqual(got["04-lambda-get-function-concurrency-flight-parser-wrapper"], ("aws-failed:invalid-command-or-parameters", 252, None))
        self.assertEqual(got["05-lambda-get-function-configuration-flight-parser"], ("aws-failed:aws-cli-error", 255, None))
        self.assertEqual(got["06-lambda-get-function-configuration-flight-parser-wrapper"], ("aws-failed:aws-exit-7", 7, None))
        self.assertEqual(got["02-lambda-get-account-settings"][0], "ok")
        self.assertEqual(sorted(x.name for x in out.iterdir()),
                         ["00-summary.json", "01-sts-get-caller-identity.json", "02-lambda-get-account-settings.json"])
        self.assert_nothing_sensitive(out)

    def test_runs_without_any_usable_temp_folder(self):
        # TEMP/TMP/TMPDIR point at a folder that does not exist: nobody (root included) can create a temp file
        # there, so this proves none is created at all; deleting one afterwards would not hide it here
        gone = str(self.dir / "no-such-temp-folder")
        for mode, code in (("honest", 0), ("fail", 1), ("codes", 1)):
            out = self.dir / f"out-notemp-{mode}"
            p = self.run_script(out, mode=mode, env_extra={"TMPDIR": gone, "TMP": gone, "TEMP": gone})
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
            self.assertTrue((out / "00-summary.json").is_file())
        self.assertFalse(Path(gone).exists())

    def test_success_with_noisy_stderr_keeps_nothing_of_it(self):
        out = self.dir / "out"
        p = self.run_script(out, mode="leaky")                 # stderr noise on every call, full responses on stdout
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads((out / "00-summary.json").read_text())["aws_cli"], "aws-cli/2.0.0")

    def test_output_folder_rules(self):
        for target in (ROOT / "docs" / "readback-out", ROOT / "readback-out"):
            p = self.run_script(target)
            self.assertEqual(p.returncode, 1)
            self.assertFalse(target.exists())
        busy = self.dir / "busy"
        busy.mkdir()
        (busy / "keep.txt").write_text("x")
        self.assertEqual(self.run_script(busy).returncode, 1)
        self.assertEqual(sorted(x.name for x in busy.iterdir()), ["keep.txt"])
        afile = self.dir / "afile"
        afile.write_text("x")
        self.assertEqual(self.run_script(afile).returncode, 1)
        self.assertFalse(self.calls())                         # refused before any AWS call

    def test_output_names_and_paths_are_safe(self):
        out = self.dir / "out"
        self.assertEqual(self.run_script(out, mode="leaky").returncode, 0)
        for x in out.rglob("*"):
            self.assertEqual(x.parent, out)
            self.assertRegex(x.name, r"^0[0-6]-[a-z0-9-]+\.json$")

    def test_parameters_are_validated_before_any_call(self):
        for extra in (["-AwsProfile", "a b;rm"], ["-AwsProfile", "x" * 65], ["-Region", "ap-southeast-2;echo"]):
            p = self.run_script(self.dir / "out-param", extra=extra)
            self.assertNotEqual(p.returncode, 0, extra)
        self.assertFalse(self.calls())
        p = self.run_script(self.dir / "out-prof", extra=["-AwsProfile", "owner-ro"])
        self.assertEqual(p.returncode, 0)
        self.assertTrue(all(c[-2:] == ["--profile", "owner-ro"] for c in self.calls() if c[0] != "--version"))

    def test_no_aws_credentials_needed(self):
        out = self.dir / "out"
        p = self.run_script(out, env_extra={"AWS_ACCESS_KEY_ID": "", "AWS_PROFILE": ""})
        self.assertEqual(p.returncode, 0)
        self.assertTrue(all(not k.startswith("AWS_") or not v for k, v in
                            json.loads((self.dir / "mock-env.json").read_text(encoding="utf-8")).items()))


class T15_ReadbackScriptPs51(unittest.TestCase):
    """Windows PowerShell 5.1 compatibility, checked statically (5.1 cannot run here)."""
    SRC = (HERE / "readback" / "m14-concurrency-readback.ps1").read_text(encoding="utf-8")
    CODE = re.sub(r"<#.*?#>", "", SRC, flags=re.S)

    def test_declares_51_and_uses_no_ps7_syntax(self):
        self.assertTrue(self.SRC.startswith("#Requires -Version 5.1"))
        code = "\n".join(ln for ln in self.CODE.splitlines() if not ln.strip().startswith("#"))
        code = re.sub(r"'[^']*'", "''", code)                  # ignore single-quoted regex/literal text
        for bad, why in ((r"\?\?", "null-coalescing"), (r"\?\.", "null-conditional"), (r"&&|\|\|", "pipeline chain"),
                         (r"-Parallel\b", "ForEach-Object -Parallel"), (r"-AsHashtable\b", "ConvertFrom-Json -AsHashtable"),
                         (r"ConvertFrom-Json[^\n]*-Depth", "ConvertFrom-Json -Depth"), (r"\$PSStyle", "$PSStyle"),
                         (r"-AdditionalChildPath", "Join-Path -AdditionalChildPath"), (r"\bclean\s*\{", "clean block"),
                         (r"\s\?\s[^:\n]+\s:\s", "ternary"), (r"-SkipCertificateCheck|-NoProxy", "PS7 web parameters"),
                         (r"Get-Error\b|Join-String\b|Test-Json\b|ConvertFrom-Markdown\b", "PS6+ cmdlets")):
            self.assertIsNone(re.search(bad, code), why)

    def test_stderr_is_discarded_never_stored(self):
        code = "\n".join(ln for ln in self.CODE.splitlines() if not ln.strip().startswith("#"))
        for bad in ("GetTempFileName", "GetTempPath", "New-TemporaryFile", "$env:TEMP", "$env:TMP", "2>&1", "2> $", "*>",
                    "Out-File", "Add-Content", "Set-Content", "Tee-Object", "Start-Transcript", "$Error["):
            self.assertNotIn(bad, code, bad)
        self.assertEqual(code.count("& aws @argvFull 2>$null | Out-String"), 1)
        self.assertEqual(code.count("& aws --version 2>$null | Out-String"), 1)

    def test_51_native_stderr_trap_handled(self):
        # 5.1 turns redirected native stderr into a terminating error under "Stop"
        lines = [ln.strip() for ln in self.CODE.splitlines()]
        i = next(n for n, ln in enumerate(lines) if "& aws @argvFull 2>$null" in ln)
        self.assertEqual(lines[i - 1], '$ErrorActionPreference = "Continue"')
        self.assertIn("$ErrorActionPreference = $prevEap", lines[i + 1:i + 3])
        self.assertEqual(sum("& aws @argvFull" in ln for ln in lines), 1)      # the only AWS call site

    def test_parses_without_errors(self):
        pwsh = os.environ.get("PWSH") or shutil.which("pwsh")
        if not pwsh:
            self.skipTest("PowerShell (pwsh) not available")
        path = str(HERE / "readback" / "m14-concurrency-readback.ps1").replace("'", "''")
        p = _sp.run([pwsh, "-NoProfile", "-NonInteractive", "-Command",
                     f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{path}',[ref]$null,[ref]$e); $e.Count"],
                    capture_output=True, text=True, timeout=60)
        self.assertEqual(p.stdout.strip(), "0", p.stderr)


MOCK_AWS = r'''#!/usr/bin/env python3
"""Mock AWS CLI for tests: logs argv, returns synthetic responses; never talks to AWS."""
import json, os, re, sys
D = "__DIR__"
args = sys.argv[1:]
with open(os.path.join(D, "aws-calls.log"), "a", encoding="utf-8") as f:
    f.write("\t".join(args) + "\n")
with open(os.path.join(D, "mock-env.json"), "w", encoding="utf-8") as f:
    json.dump({k: v for k, v in os.environ.items() if k.startswith("AWS_")}, f)
sys.stderr.write(os.environ.get("MOCK_STDERR", "") + "\n")      # sensitive-looking noise on every call
if args[:1] == ["--version"]:
    print("aws-cli/2.0.0 Python/3.11 mock"); sys.exit(0)
mode = os.environ.get("MOCK_MODE", "honest")
key = " ".join(args[:2])
full = json.load(open(os.path.join(D, "responses.json"), encoding="utf-8"))[key]
fn = args[args.index("--function-name") + 1] if "--function-name" in args else None
full = json.loads(json.dumps(full).replace("__FN__", fn or ""))
if mode == "fail" and args[1] == "get-function-concurrency":
    sys.stderr.write("An error occurred (AccessDenied) for " + "AK" + "IA" + "Z" * 16 + "\n"); sys.exit(254)
if mode == "codes" and args[1] in ("get-function-concurrency", "get-function-configuration"):
    sys.exit({("get-function-concurrency", "flight-parser"): 253, ("get-function-concurrency", "flight-parser-wrapper"): 252,
              ("get-function-configuration", "flight-parser"): 255, ("get-function-configuration", "flight-parser-wrapper"): 7}[(args[1], fn)])
if mode == "honest-unreserved" and args[1] == "get-function-concurrency" and fn == "flight-parser-wrapper":
    full = {}
if args[1] == "get-function-configuration" and fn == "flight-parser":
    if mode == "nested":
        full["Handler"] = {"Environment": {"Variables": {"K": "v"}}}
    elif mode == "smuggle":
        full["Role"] = "arn:aws:iam::123456789012:role/" + "AK" + "IA" + "Z" * 16
    elif mode == "garbage":
        print("not json {"); sys.exit(0)
    elif mode == "array":
        print(json.dumps([full])); sys.exit(0)
def get(obj, path):
    for part in path.split("."):
        obj = obj.get(part) if isinstance(obj, dict) else None
    return obj
if mode != "leaky" and "--query" in args:
    q = args[args.index("--query") + 1]
    m = re.fullmatch(r"\{([A-Za-z0-9_]+:[A-Za-z0-9_.]+(,[A-Za-z0-9_]+:[A-Za-z0-9_.]+)*)\}", q)
    if not m:
        sys.stderr.write("mock: unsupported query " + q + "\n"); sys.exit(252)
    out = {}
    for pair in m.group(1).split(","):
        k, p = pair.split(":", 1)
        out[k] = get(full, p)
    full = out
print(json.dumps(full, indent=4))
'''


if __name__ == "__main__":
    unittest.main()
