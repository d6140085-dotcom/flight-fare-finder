"""B3 deployment verification gates (offline; this module never calls AWS).

Why: a CloudFormation parameter is only what the deployer typed. `VerifiedCodeSha256 ==
ExpectedCodeSha256` in the notification template proves nothing about the code Lambda is running.
These gates turn the read-only facts an operator collects (AWS CLI JSON output saved to files)
into a pass/fail report, against an artifact manifest REBUILT INDEPENDENTLY from the reviewed
commit. Every check fails closed: a missing field, a missing file or an unexpected value is a
failure, never a pass.

Gates (docs/b3-stage0c-infrastructure.md §9 and §10):
  manifest                 deterministic packages of the reviewed commit -> hashes per artifact
                           (CLI refuses a dirty tree or HEAD != --git-sha).
  verify_functions         live GetFunctionConfiguration + DescribeStacks (+ the SQS mapping for
                           notification stages) vs the independent manifest. Stages:
                             fetch-prices               parser + wrapper, Stage 4 (dry run)
                             notification-pre-enable    notification, trigger still DISABLED
                             notification-post-enable   after the enable-only update
                           Only a passing notification-pre-enable report yields the parameters
                           for the enable update (VerifiedCodeSha256 = the OBSERVED hash).
  verify_change_set        a change set may change only what the stage allows (enable-only:
                           FareQueueTrigger.Enabled; fare-queue target: RedrivePolicy and
                           VisibilityTimeout), never a replacement, never a code change.
  verify_queue_import_preconditions / verify_queue_import_result
                           the fare-queue IMPORT contract (live attributes, tags, ownership,
                           identifier summary) and the post-import drift check.

CLI (all inputs are local JSON files; outputs a JSON report; exit 1 on any failure):
  python3 aws/scripts/deploy_verify.py manifest --git-sha SHA --out DIR
  python3 aws/scripts/deploy_verify.py functions --stage STAGE --manifest M.json --reviewed-git-sha SHA
          --account ID --stack stack.json --function NAME=config.json ... [--mapping m.json --mapping-uuid U]
  python3 aws/scripts/deploy_verify.py change-set --kind enable-trigger|fare-queue-target --change-set cs.json
          [--report pre_enable_report.json]
  python3 aws/scripts/deploy_verify.py queue-import --account ID --attributes a.json --tags t.json
          --owners o.json --template-summary s.json
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
sys.path.insert(0, str(AWS / "stacks"))
import build_b3_stage0c as b3  # noqa: E402

MANIFEST_SCHEMA = 1
RUNTIME = "python3.12"
ARTIFACT_SCRIPTS = {"fare-check": "package_fare_check.py", "notification": "package_notification_v2.py"}
ARTIFACT_FUNCTIONS = {"fare-check": (b3.PARSER, b3.WRAPPER), "notification": (b3.NOTIFICATION,)}
STAGES = {
    "fetch-prices": {"artifact": "fare-check", "functions": (b3.PARSER, b3.WRAPPER),
                     "params": {"FarecheckMode": "dry_run", "ScheduleState": "DISABLED"}, "mapping": None},
    "notification-pre-enable": {"artifact": "notification", "functions": (b3.NOTIFICATION,),
                                "params": {"TriggerState": "DISABLED"}, "mapping": "Disabled"},
    "notification-post-enable": {"artifact": "notification", "functions": (b3.NOTIFICATION,),
                                 "params": {"TriggerState": "ENABLED"}, "mapping": "Enabled"},
}
CHANGE_SET_KINDS = {
    # kind: (logical id, resource type, property names that may change)
    "enable-trigger": ("FareQueueTrigger", "AWS::Lambda::EventSourceMapping", {"Enabled"}),
    "fare-queue-target": ("FareQueue", "AWS::SQS::Queue", {"RedrivePolicy", "VisibilityTimeout"}),
}


def function_spec(account):
    """What each packaged function must look like live (single source: the templates)."""
    a = b3._acct(account)
    return {
        b3.PARSER: {"Handler": "parser.handler", "Role": b3.role_arn(a, b3.PARSER), "Timeout": b3.PARSER_CFG["timeout"],
                    "MemorySize": b3.PARSER_CFG["memory"]},
        b3.WRAPPER: {"Handler": "wrapper.handler", "Role": b3.role_arn(a, b3.WRAPPER),
                     "Timeout": b3.WRAPPER_CFG["timeout"], "MemorySize": b3.WRAPPER_CFG["memory"]},
        b3.NOTIFICATION: {"Handler": "handler.handler", "Role": b3.role_arn(a, b3.NOTIFICATION),
                          "Timeout": b3.NOTIFY["timeout"], "MemorySize": 256},
    }


# ---- manifest -------------------------------------------------------------------------------------
def _load_script(name):
    spec = importlib.util.spec_from_file_location(f"pkg_{name}", HERE / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_manifest(git_sha, out_dir):
    """Build both deterministic packages into out_dir; return the manifest (no paths, no times)."""
    if not re.match(b3.GIT_SHA_RE, git_sha or ""):
        raise ValueError("git_sha must be a full 40-character lowercase commit id")
    artifacts = {}
    for which, script in ARTIFACT_SCRIPTS.items():
        built = _load_script(script).build(Path(out_dir))
        artifacts[which] = {"s3_key": b3.ARTIFACT_KEYS[which].replace("${ArtifactGitSha}", git_sha),
                            "sha256": built["sha256"], "code_sha256": built["code_sha256"], "bytes": built["bytes"],
                            "files": len(built["files"]) if isinstance(built["files"], list) else built["files"],
                            "functions": list(ARTIFACT_FUNCTIONS[which])}
    return {"schema": MANIFEST_SCHEMA, "git_sha": git_sha, "artifacts": artifacts}


def _git(*args):
    return subprocess.run(["git", *args], cwd=AWS.parent, check=True, capture_output=True, text=True).stdout.strip()


def manifest_cli(git_sha, out_dir):
    """Refuses unless the working tree is clean and HEAD is exactly git_sha (binds hashes to it)."""
    if _git("status", "--porcelain"):
        raise SystemExit("refusing: the working tree has uncommitted changes")
    if _git("rev-parse", "HEAD") != git_sha:
        raise SystemExit("refusing: HEAD is not the reviewed commit")
    return build_manifest(git_sha, out_dir)


# ---- live read-back vs the independent manifest ------------------------------------------------
def _params(stack):
    out = {}
    for p in (stack or {}).get("Parameters") or []:
        if isinstance(p, dict) and "ParameterKey" in p:
            out[p["ParameterKey"]] = p.get("ParameterValue")
    return out


def verify_functions(*, stage, manifest, reviewed_git_sha, account, functions, stack, mapping=None,
                     mapping_uuid=None):
    """`functions`: {name: GetFunctionConfiguration JSON}; `stack`: DescribeStacks Stacks[0];
    `mapping`: GetEventSourceMapping JSON (notification stages). Returns a report dict."""
    failures = []
    fail = failures.append
    if stage not in STAGES:
        return {"ok": False, "stage": stage, "failures": [f"unknown stage {stage!r}"]}
    st = STAGES[stage]
    if not re.match(b3.GIT_SHA_RE, reviewed_git_sha or ""):
        fail("reviewed_git_sha is not a full commit id")
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        fail("manifest missing or wrong schema")
        manifest = {}
    if manifest.get("git_sha") != reviewed_git_sha:
        fail("manifest was not built from the reviewed commit")
    art = (manifest.get("artifacts") or {}).get(st["artifact"]) or {}
    expected = art.get("code_sha256")
    if not expected or not re.match(b3.CODE_SHA_RE, expected):
        fail(f"manifest has no valid code_sha256 for {st['artifact']}")
        expected = None

    params = _params(stack)
    if not stack or not (stack.get("StackStatus") or "").endswith("_COMPLETE") or "ROLLBACK" in (stack.get("StackStatus") or ""):
        fail(f"stack status {(stack or {}).get('StackStatus')!r} is not a successful *_COMPLETE")
    if params.get("ArtifactGitSha") != reviewed_git_sha:
        fail("stack parameter ArtifactGitSha is not the reviewed commit")
    if expected and params.get("ExpectedCodeSha256") != expected:
        fail("stack parameter ExpectedCodeSha256 differs from the independently rebuilt package")
    for k, v in st["params"].items():
        if params.get(k) != v:
            fail(f"stack parameter {k} is {params.get(k)!r}, expected {v!r}")

    spec = function_spec(account)
    observed = {}
    for fn in st["functions"]:
        cfg = (functions or {}).get(fn)
        if not isinstance(cfg, dict):
            fail(f"{fn}: no GetFunctionConfiguration read-back")
            continue
        if "Environment" in cfg:
            fail(f"{fn}: read-back must not include Environment (strip it before saving; values may be sensitive)")
        observed[fn] = cfg.get("CodeSha256")
        checks = {"FunctionName": fn, "Runtime": RUNTIME, "PackageType": "Zip", "State": "Active",
                  "LastUpdateStatus": "Successful", "Version": "$LATEST", **spec[fn]}
        for k, v in checks.items():
            if cfg.get(k) != v:
                fail(f"{fn}: {k} is {cfg.get(k)!r}, expected {v!r}")
        if cfg.get("Layers"):
            fail(f"{fn}: has layers (code outside the reviewed package)")
        if expected is None or cfg.get("CodeSha256") != expected:
            fail(f"{fn}: live CodeSha256 does not match the package rebuilt from the reviewed commit")
    if len({v for v in observed.values()}) > 1:
        fail("functions sharing one package report different CodeSha256 values")

    if st["mapping"]:
        m = mapping if isinstance(mapping, dict) else {}
        if not m:
            fail("no GetEventSourceMapping read-back")
        if not mapping_uuid or m.get("UUID") != mapping_uuid:
            fail("mapping UUID is not the one recorded before Stage 1 (a new or replaced mapping)")
        if m.get("State") != st["mapping"]:
            fail(f"mapping State is {m.get('State')!r}, expected {st['mapping']!r}")
        if m.get("EventSourceArn") != b3.queue_arn(b3._acct(account), b3.FARE_QUEUE):
            fail("mapping EventSourceArn is not flight-fare-queue")
        if not str(m.get("FunctionArn", "")).endswith(f":function:{b3.NOTIFICATION}"):
            fail("mapping FunctionArn is not the unqualified notification function")
        if stage == "notification-post-enable" and params.get("VerifiedCodeSha256") != expected:
            fail("stack parameter VerifiedCodeSha256 is not the verified package hash")

    ok = not failures
    report = {"ok": ok, "stage": stage, "reviewed_git_sha": reviewed_git_sha, "expected_code_sha256": expected,
              "observed_code_sha256": observed, "failures": failures}
    if ok and stage == "notification-pre-enable":
        # The ONLY source of the enable parameters: the observed (not typed) hash, plus the
        # unchanged artifact parameters, so the enable update cannot also change the code.
        report["enable_parameters"] = {"TriggerState": "ENABLED", "VerifiedCodeSha256": observed[b3.NOTIFICATION],
                                       "ArtifactGitSha": reviewed_git_sha, "ExpectedCodeSha256": expected}
    return report


# ---- change sets ----------------------------------------------------------------------------------
def verify_change_set(kind, change_set, pre_enable_report=None):
    """DescribeChangeSet JSON must contain exactly one Modify of the allowed resource, touching only
    the allowed properties, with no replacement. For enable-trigger, the change set's parameters
    must be exactly the passing pre-enable report's enable_parameters."""
    failures = []
    fail = failures.append
    if kind not in CHANGE_SET_KINDS:
        return {"ok": False, "kind": kind, "failures": [f"unknown change-set kind {kind!r}"]}
    logical, rtype, allowed = CHANGE_SET_KINDS[kind]
    cs = change_set if isinstance(change_set, dict) else {}
    if cs.get("Status") != "CREATE_COMPLETE" or cs.get("ExecutionStatus") != "AVAILABLE":
        fail(f"change set status {cs.get('Status')!r}/{cs.get('ExecutionStatus')!r} is not CREATE_COMPLETE/AVAILABLE")
    changes = [c.get("ResourceChange") or {} for c in cs.get("Changes") or [] if isinstance(c, dict)]
    if len(changes) != 1:
        fail(f"{len(changes)} resource changes; exactly 1 allowed ({logical})")
    for rc in changes:
        if (rc.get("LogicalResourceId"), rc.get("ResourceType"), rc.get("Action")) != (logical, rtype, "Modify"):
            fail(f"unexpected change {rc.get('Action')} {rc.get('LogicalResourceId')} ({rc.get('ResourceType')})")
        if rc.get("Replacement") != "False":
            fail(f"{rc.get('LogicalResourceId')}: Replacement is {rc.get('Replacement')!r}")
        if rc.get("Scope") != ["Properties"]:
            fail(f"{rc.get('LogicalResourceId')}: Scope {rc.get('Scope')!r} (only Properties allowed)")
        names = {((d.get("Target") or {}).get("Name")) for d in rc.get("Details") or []}
        if not names or not names <= allowed:
            fail(f"{rc.get('LogicalResourceId')}: changes {sorted(n for n in names if n)}; allowed {sorted(allowed)}")
    if kind == "enable-trigger":
        rep = pre_enable_report if isinstance(pre_enable_report, dict) else {}
        want = rep.get("enable_parameters") if rep.get("ok") and rep.get("stage") == "notification-pre-enable" else None
        if not want:
            fail("no passing notification-pre-enable report: the trigger cannot be enabled")
        else:
            got = _params(cs)
            for k, v in want.items():
                if got.get(k) != v:
                    fail(f"change-set parameter {k} is {got.get(k)!r}, expected {v!r}")
    return {"ok": not failures, "kind": kind, "failures": failures}


# ---- fare-queue import ----------------------------------------------------------------------------
_LIVE_ATTRS = {"VisibilityTimeout": "VisibilityTimeout", "MessageRetentionPeriod": "MessageRetentionPeriod",
               "MaximumMessageSize": "MaximumMessageSize", "DelaySeconds": "DelaySeconds",
               "ReceiveMessageWaitTimeSeconds": "ReceiveMessageWaitTimeSeconds",
               "SqsManagedSseEnabled": "SqsManagedSseEnabled"}
_MUST_BE_ABSENT = ("RedrivePolicy", "KmsMasterKeyId", "FifoQueue", "ContentBasedDeduplication")


def _s(v):
    return str(v).lower() if isinstance(v, bool) else str(v)


def verify_queue_import_preconditions(*, account, attributes, tags, owners, template_summary):
    """Before the IMPORT change set. `attributes`: GetQueueAttributes(All) JSON; `tags`: ListQueueTags
    JSON; `owners`: stack names that already hold the queue URL as a physical id (DescribeStackResources
    by physical id; [] when CloudFormation says no stack holds it); `template_summary`:
    GetTemplateSummary of the import template."""
    a = b3._acct(account)
    failures = []
    fail = failures.append
    attrs = (attributes or {}).get("Attributes")
    if not isinstance(attrs, dict):
        fail("no GetQueueAttributes(All) read-back")
        attrs = {}
    if attrs.get("QueueArn") != b3.queue_arn(a, b3.FARE_QUEUE):
        fail("QueueArn is not flight-fare-queue in this account and Region")
    for prop, attr in _LIVE_ATTRS.items():
        if attrs.get(attr) != _s(b3.FARE_QUEUE_LIVE[prop]):
            fail(f"{attr} is {attrs.get(attr)!r}; the import template says {_s(b3.FARE_QUEUE_LIVE[prop])!r}")
    for attr in _MUST_BE_ABSENT:
        if attr in attrs and _s(attrs[attr]) not in ("false", ""):
            fail(f"{attr} is set live but not in the import template")
    if "RedriveAllowPolicy" in attrs:
        fail("RedriveAllowPolicy is set live but not in the import template")
    for depth in ("ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible",
                  "ApproximateNumberOfMessagesDelayed"):
        if attrs.get(depth) != "0":
            fail(f"{depth} is {attrs.get(depth)!r}; import only with an empty, idle queue (trigger disabled)")
    if not isinstance(tags, dict):
        fail("no ListQueueTags read-back")
    elif tags.get("Tags"):
        fail("the queue has tags; add them to the import template first (none are declared)")
    if not isinstance(owners, list):
        fail("no stack-ownership read-back")
    elif owners:
        fail(f"the queue already belongs to stack(s) {owners}; it cannot be imported into another stack")
    want = {"ResourceType": "AWS::SQS::Queue", "LogicalResourceIds": ["FareQueue"],
            "ResourceIdentifiers": sorted(b3.fare_queue_import_resources(a)[0]["ResourceIdentifier"])}
    summaries = (template_summary or {}).get("ResourceIdentifierSummaries")
    if not isinstance(summaries, list):
        fail("no GetTemplateSummary ResourceIdentifierSummaries for the import template")
    else:
        got = [{"ResourceType": s.get("ResourceType"), "LogicalResourceIds": sorted(s.get("LogicalResourceIds") or []),
                "ResourceIdentifiers": sorted(s.get("ResourceIdentifiers") or [])} for s in summaries]
        if got != [want]:
            fail(f"identifier summary {got} does not match the import resources file {want}")
    note = "a queue Policy exists live; AWS::SQS::Queue does not manage it and this import leaves it unchanged" \
        if attrs.get("Policy") else None
    return {"ok": not failures, "gate": "queue-import-preconditions", "failures": failures,
            **({"note": note} if note else {})}


def verify_queue_import_result(*, stack, drifts):
    """After the import: DescribeStacks Stacks[0] must be IMPORT_COMPLETE and drift detection on
    FareQueue IN_SYNC (CloudFormation does not compare the template with the live queue on import)."""
    failures = []
    if (stack or {}).get("StackStatus") != "IMPORT_COMPLETE":
        failures.append(f"stack status {(stack or {}).get('StackStatus')!r}, expected IMPORT_COMPLETE")
    rows = [d for d in (drifts or {}).get("StackResourceDrifts") or [] if d.get("LogicalResourceId") == "FareQueue"]
    if len(rows) != 1 or rows[0].get("StackResourceDriftStatus") != "IN_SYNC":
        failures.append("FareQueue drift is not IN_SYNC (or was not detected)")
    return {"ok": not failures, "gate": "queue-import-result", "failures": failures}


# ---- CLI ------------------------------------------------------------------------------------------
def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("manifest")
    m.add_argument("--git-sha", required=True)
    m.add_argument("--out", required=True)
    f = sub.add_parser("functions")
    f.add_argument("--stage", required=True, choices=sorted(STAGES))
    f.add_argument("--manifest", required=True)
    f.add_argument("--reviewed-git-sha", required=True)
    f.add_argument("--account", required=True)
    f.add_argument("--stack", required=True)
    f.add_argument("--function", action="append", default=[], metavar="NAME=FILE")
    f.add_argument("--mapping")
    f.add_argument("--mapping-uuid")
    c = sub.add_parser("change-set")
    c.add_argument("--kind", required=True, choices=sorted(CHANGE_SET_KINDS))
    c.add_argument("--change-set", required=True)
    c.add_argument("--report")
    q = sub.add_parser("queue-import")
    q.add_argument("--account", required=True)
    for name in ("attributes", "tags", "owners", "template-summary"):
        q.add_argument(f"--{name}", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "manifest":
        out = manifest_cli(args.git_sha, args.out)
    elif args.cmd == "functions":
        fns = dict((pair.split("=", 1)[0], _read(pair.split("=", 1)[1])) for pair in args.function)
        out = verify_functions(stage=args.stage, manifest=_read(args.manifest), reviewed_git_sha=args.reviewed_git_sha,
                               account=args.account, functions=fns, stack=_read(args.stack),
                               mapping=_read(args.mapping) if args.mapping else None, mapping_uuid=args.mapping_uuid)
    elif args.cmd == "change-set":
        out = verify_change_set(args.kind, _read(args.change_set), _read(args.report) if args.report else None)
    else:
        out = verify_queue_import_preconditions(account=args.account, attributes=_read(args.attributes),
                                                tags=_read(args.tags), owners=_read(args.owners),
                                                template_summary=_read(args.template_summary))
    json.dump(out, sys.stdout, indent=2, sort_keys=True)
    print()
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
