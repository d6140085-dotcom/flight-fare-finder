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
  verify_functions         live GetFunctionConfiguration + DescribeStacks + the SQS mapping and the
                           schedule rule (+ the fare queue for notification stages) vs the
                           independent manifest, AND a redacted runtime attestation per function
                           (collect_runtime_attestation.py) vs the stage's runtime contract.
                           Active stages:
                             fetch-prices               Stage 4: parser + wrapper, dry run
                             notification-pre-enable    Stage 5: notification v2, trigger DISABLED
                           Defined but NOT active (refused until a reviewed change activates them):
                             notification-post-enable   Stage 6: after the enable-only update
                           Stage 7 and 8 requirements: FUTURE_RUNTIME_REQUIREMENTS (data only).
  verify_change_set        a change set may change only what the stage allows (enable-only:
                           FareQueueTrigger.Enabled; fare-queue target: RedrivePolicy and
                           VisibilityTimeout), never a replacement, never a code change.
  verify_queue_import_preconditions / verify_queue_import_result
                           the fare-queue IMPORT contract (live attributes, tags, ownership,
                           identifier summary) and the post-import drift check.

CLI (all inputs are local JSON files; outputs a JSON report; exit 1 on any failure):
  python3 aws/scripts/deploy_verify.py manifest --git-sha SHA --out DIR
  python3 aws/scripts/deploy_verify.py functions --stage STAGE --manifest M.json --reviewed-git-sha SHA
          --account ID --stack stack.json --function NAME=config.json ... --attestation NAME=att.json ...
          --mapping m.json --mapping-uuid U --rule rule.json [--queue q.json]
  python3 aws/scripts/deploy_verify.py change-set --kind enable-trigger|fare-queue-target --change-set cs.json
          [--report pre_enable_report.json]
  python3 aws/scripts/deploy_verify.py queue-import --account ID --attributes a.json --tags t.json
          --owners o.json --template-summary s.json
"""
import argparse
import copy
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
sys.path.insert(0, str(AWS / "stacks"))
import build_b3_stage0c as b3  # noqa: E402

MANIFEST_SCHEMA = 1
RUNTIME = "python3.12"
ARTIFACT_SCRIPTS = {"fare-check": "package_fare_check.py", "notification": "package_notification_v2.py"}
ARTIFACT_FUNCTIONS = {"fare-check": (b3.PARSER, b3.WRAPPER), "notification": (b3.NOTIFICATION,)}
_STAGE4_SAFE = {"AffiliateLinkMode": "disabled", "DeliveryScope": "disabled", "FarecheckMode": "dry_run",
                "NotifyMessageVersion": "1", "CanaryRoute": "", "CanaryMonth": "", "CanaryRecipientSha256": ""}
_NOTIFY_SAFE = {"AffiliateLinkMode": "disabled", "DeliveryScope": "disabled", "CanaryRoute": "", "CanaryMonth": "",
                "CanaryRecipientSha256": ""}
STAGES = {
    # name: stage number, active?, artifact, functions, stack parameters, which template renders the
    # functions' environment and with which parameter values (the runtime contract), the mapping and
    # schedule states that must be observed, and whether the fare queue is read back.
    "fetch-prices": {"number": 4, "active": True, "artifact": "fare-check", "functions": (b3.PARSER, b3.WRAPPER),
                     "params": {"FarecheckMode": "dry_run", "ScheduleState": "DISABLED", "AffiliateLinkMode": "disabled",
                                "DeliveryScope": "disabled", "NotifyMessageVersion": "1"},
                     "template": "fetch-prices", "template_params": _STAGE4_SAFE,
                     "mapping": "Disabled", "schedule": "DISABLED", "queue": False},
    "notification-pre-enable": {"number": 5, "active": True, "artifact": "notification", "functions": (b3.NOTIFICATION,),
                                "params": {"TriggerState": "DISABLED", "AffiliateLinkMode": "disabled",
                                           "DeliveryScope": "disabled"},
                                "template": "email-on-target", "template_params": _NOTIFY_SAFE,
                                "mapping": "Disabled", "schedule": "DISABLED", "queue": True},
    "notification-post-enable": {"number": 6, "active": False, "artifact": "notification",
                                 "functions": (b3.NOTIFICATION,),
                                 "params": {"TriggerState": "ENABLED", "AffiliateLinkMode": "disabled",
                                            "DeliveryScope": "disabled"},
                                 "template": "email-on-target", "template_params": _NOTIFY_SAFE,
                                 "mapping": "Enabled", "schedule": "DISABLED", "queue": True},
}
# Second, hard-coded layer per (stage, function): the delivery-safety settings, independent of the
# templates, so a template regression cannot silently relax the contract. EMPTY = absent or "".
EMPTY = object()
SAFETY = {
    ("fetch-prices", b3.PARSER): {"AFFILIATE_LINK_MODE": "disabled", "DELIVERY_SCOPE": "disabled",
                                  "FARECHECK_MODE": "dry_run", "NOTIFY_MESSAGE_VERSION": "1", "CANARY_ROUTE": EMPTY,
                                  "CANARY_MONTH": EMPTY, "CANARY_RECIPIENT_SHA256": EMPTY, "TP_MARKER": EMPTY,
                                  "TP_TRS": EMPTY},
    ("fetch-prices", b3.WRAPPER): {"FARECHECK_MODE": "dry_run"},
    ("notification-pre-enable", b3.NOTIFICATION): {
        "AFFILIATE_LINK_MODE": "disabled", "DELIVERY_SCOPE": "disabled", "EMAIL_TEMPLATE": "reference",
        "CLAIM_SECONDS": "180", "QUEUE_VISIBILITY_SECONDS": "360", "LAMBDA_TIMEOUT_SECONDS": "60",
        "LEGACY_HISTORY_READ": "1", "LEGACY_DUAL_WRITE": "1", "RECHECK_SUBSCRIPTION": "1",
        "MAX_MESSAGE_AGE_HOURS": "20", "CANARY_ROUTE": EMPTY, "CANARY_MONTH": EMPTY, "CANARY_RECIPIENT_SHA256": EMPTY},
}
SAFETY[("notification-post-enable", b3.NOTIFICATION)] = dict(SAFETY[("notification-pre-enable", b3.NOTIFICATION)])
# Not active. What a later, separately reviewed change must verify before it activates each stage.
FUTURE_RUNTIME_REQUIREMENTS = {
    6: {"name": "blocked pipeline", "requires": [
        "notification-post-enable read-back: trigger Enabled, same mapping UUID, same verified CodeSha256",
        "parser FARECHECK_MODE=live, NOTIFY_MESSAGE_VERSION=2; AFFILIATE_LINK_MODE=disabled and DELIVERY_SCOPE="
        "disabled on parser AND notification; schedule still DISABLED",
        "every message ends blocked:*, zero Resend calls"]},
    7: {"name": "schedule", "requires": [
        "the Stage 6 runtime contract still VERIFIED on all three functions; ScheduleState=ENABLED only"]},
    8: {"name": "partner API canary", "requires": [
        "a reviewed template change allowing partner_api (the templates allow only disabled today)",
        "DELIVERY_SCOPE=canary with CANARY_ROUTE/CANARY_MONTH equal to the approved values on parser AND "
        "notification, CANARY_RECIPIENT_SHA256 compared inside the collector to the approved digest "
        "(VERIFIED/MISMATCH only, never output)",
        "TP_MARKER / TP_TRS presence-only; the deployed-handler delivery locks unchanged"]},
}
MAX_EVIDENCE_AGE_S = 30 * 60        # a read-back older than this is stale
MAX_CLOCK_SKEW_S = 120
COLLECTOR = "collect_runtime_attestation/1"
SOURCE = "lambda:GetFunctionConfiguration"
REGION = "ap-southeast-2"
SCHEDULE_RULE = "flight-price-check"
# Never output as values, even though a function may define them. Values of all other keys are kept
# only if the key is on the allowlist (public_keys(): the non-sensitive keys the templates define);
# an unknown key is recorded by name only.
SENSITIVE_KEYS = frozenset({"TP_MARKER", "TP_TRS", "CANARY_RECIPIENT_SHA256"})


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


# ---- runtime contract and redacted attestation --------------------------------------------------
def _resolve_env(env, params):
    out = {}
    for k, v in env.items():
        if isinstance(v, dict):
            if set(v) != {"Ref"} or v["Ref"] not in params:
                raise ValueError(f"environment value for {k} is not a plain parameter reference")
            v = params[v["Ref"]]
        out[k] = v
    return out


def public_keys():
    """Allowlist of environment keys whose values may be attested: every key the B3 templates put in
    the three functions' environments, minus SENSITIVE_KEYS (fixed: rendered with a synthetic account)."""
    a = "000000000000"
    keys = set()
    for t, lid in ((b3.fetch_prices_target(a), "Parser"), (b3.fetch_prices_target(a), "Wrapper"),
                   (b3.email_on_target_target(a), "Notification")):
        keys |= set(t["Resources"][lid]["Properties"]["Environment"]["Variables"])
    return frozenset(keys - SENSITIVE_KEYS)


def runtime_contract(stage, account):
    """{function: {key: expected value}} for the stage: the template's environment rendered with the
    stage's parameter values ("" -> EMPTY: absent or empty), checked against SAFETY."""
    st = STAGES[stage]
    t = b3.fetch_prices_target(account) if st["template"] == "fetch-prices" else b3.email_on_target_target(account)
    params = {k: v.get("Default") for k, v in t["Parameters"].items()}
    params.update(st["template_params"])
    lids = {b3.PARSER: "Parser", b3.WRAPPER: "Wrapper", b3.NOTIFICATION: "Notification"}
    contract = {}
    for fn in st["functions"]:
        env = _resolve_env(t["Resources"][lids[fn]]["Properties"]["Environment"]["Variables"], params)
        c = {k: (EMPTY if v == "" else str(v)) for k, v in env.items()}
        for k, v in SAFETY.get((stage, fn), {}).items():
            if k in c and c[k] is not v and c[k] != v:
                raise ValueError(f"template contract for {fn}.{k} contradicts the safety contract")
            c.setdefault(k, v)
        contract[fn] = c
    return contract


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def evidence_digest(attestation):
    """SHA-256 over the attestation without its own digest: detects corruption and casual edits; it
    is NOT a signature (see docs §9.1 on what the evidence can and cannot prove)."""
    body = {k: v for k, v in attestation.items() if k != "evidence_sha256"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def redact_environment(response_environment, *, expected_canary_digest=None):
    """The ONLY place raw environment values are touched (by the collector, in memory). Returns the
    key names, the values of non-sensitive keys, presence-only facts for sensitive keys, and the
    canary recipient comparison (VERIFIED / MISMATCH / UNSET / UNVERIFIED), never its value."""
    env = response_environment if isinstance(response_environment, dict) else {}
    if env.get("Error") or not isinstance(env.get("Variables"), dict):
        code = (env.get("Error") or {}).get("ErrorCode") if isinstance(env.get("Error"), dict) else None
        return {"status": "UNREADABLE", "error_code": code if isinstance(code, str) else None}
    variables = env["Variables"]
    allowed = public_keys()
    public = {k: v for k, v in variables.items() if k in allowed and isinstance(v, str)}
    sensitive = {k: {"present": k in variables and variables[k] != ""} for k in sorted(SENSITIVE_KEYS)}
    digest = variables.get("CANARY_RECIPIENT_SHA256", "")
    if not digest:
        canary = "UNSET"
    elif expected_canary_digest is None:
        canary = "UNVERIFIED"
    else:
        canary = "VERIFIED" if digest == expected_canary_digest else "MISMATCH"
    sensitive["CANARY_RECIPIENT_SHA256"]["comparison"] = canary
    return {"status": "READ", "keys": sorted(variables), "values": public, "sensitive": sensitive}


def build_attestation(*, function_configuration, caller, request_id, read_at, stage, reviewed_git_sha,
                      expected_canary_digest=None):
    """Turn one GetFunctionConfiguration response (held in memory) into a redacted attestation."""
    cfg = function_configuration if isinstance(function_configuration, dict) else {}
    keep = ("FunctionName", "FunctionArn", "CodeSha256", "RevisionId", "LastModified", "Version", "Handler", "Role",
            "Runtime", "Timeout", "MemorySize", "PackageType", "State", "LastUpdateStatus")
    att = {"collector": COLLECTOR, "source": SOURCE, "request_id": request_id, "read_at": read_at,
           "caller": {"Account": (caller or {}).get("Account"), "Arn": (caller or {}).get("Arn")},
           "stage": stage, "reviewed_git_sha": reviewed_git_sha,
           "function": {k: copy.deepcopy(cfg.get(k)) for k in keep},
           "environment": redact_environment(cfg.get("Environment"), expected_canary_digest=expected_canary_digest)}
    att["evidence_sha256"] = evidence_digest(att)
    return att


def _parse_time(value):
    if not isinstance(value, str):
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            t = datetime.strptime(value, fmt)
            return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def verify_attestation(*, stage, function, attestation, config, account, reviewed_git_sha, expected_code, now):
    """Per-setting results {key: VERIFIED|MISMATCH|UNVERIFIED} plus binding failures. Fails closed."""
    failures = []
    fail = failures.append
    a = attestation if isinstance(attestation, dict) else None
    contract = runtime_contract(stage, account)[function]
    results = {k: "UNVERIFIED" for k in sorted(contract)}
    if a is None:
        fail(f"{function}: no runtime attestation (environment UNVERIFIED)")
        return results, failures
    if (a.get("collector"), a.get("source")) != (COLLECTOR, SOURCE) or not a.get("request_id"):
        fail(f"{function}: attestation is not collector output from {SOURCE} (manually asserted values are not evidence)")
        return results, failures
    if a.get("evidence_sha256") != evidence_digest(a):
        fail(f"{function}: attestation digest does not match its content (edited or corrupted)")
        return results, failures
    fn_arn = f"arn:aws:lambda:{REGION}:{b3._acct(account)}:function:{function}"
    f = a.get("function") or {}
    if f.get("FunctionName") != function or f.get("FunctionArn") != fn_arn:
        fail(f"{function}: attestation is for another function, account or Region")
    if (a.get("caller") or {}).get("Account") != b3._acct(account):
        fail(f"{function}: attestation was read by a caller in another account")
    if a.get("stage") != stage or a.get("reviewed_git_sha") != reviewed_git_sha:
        fail(f"{function}: attestation is bound to another stage or commit")
    if expected_code is None or f.get("CodeSha256") != expected_code:
        fail(f"{function}: attested CodeSha256 is not the package rebuilt from the reviewed commit")
    cfg = config if isinstance(config, dict) else {}
    for k in ("CodeSha256", "RevisionId", "LastModified"):
        if not f.get(k) or f.get(k) != cfg.get(k):
            fail(f"{function}: attestation {k} differs from the configuration read-back (different revision)")
    read_at, modified = _parse_time(a.get("read_at")), _parse_time(f.get("LastModified"))
    if read_at is None or modified is None:
        fail(f"{function}: attestation timestamps missing or unparseable")
    else:
        age = (now - read_at).total_seconds()
        if age > MAX_EVIDENCE_AGE_S:
            fail(f"{function}: attestation is stale ({int(age)} s old; at most {MAX_EVIDENCE_AGE_S} s)")
        if age < -MAX_CLOCK_SKEW_S:
            fail(f"{function}: attestation read_at is in the future")
        if read_at < modified:
            fail(f"{function}: attestation was read before the function's last modification")
    env = a.get("environment") or {}
    if env.get("status") != "READ":
        fail(f"{function}: environment could not be read with the available permissions "
             f"({env.get('error_code') or env.get('status') or 'missing'}); runtime settings UNVERIFIED")
        return results, failures
    keys, values, sens = set(env.get("keys") or []), env.get("values") or {}, env.get("sensitive") or {}
    for k, want in contract.items():
        if k in SENSITIVE_KEYS:
            s_ = sens.get(k) or {}
            if "present" not in s_:
                continue                                                # stays UNVERIFIED
            if want is EMPTY:
                results[k] = "MISMATCH" if s_["present"] else "VERIFIED"
            else:
                results[k] = "VERIFIED" if s_.get("comparison") == "VERIFIED" else "MISMATCH"
        elif want is EMPTY:
            results[k] = "VERIFIED" if values.get(k, "") == "" else "MISMATCH"
        elif k not in keys:
            results[k] = "MISMATCH"                                     # required setting missing
        elif k not in values:
            continue                                                    # present but not attested: UNVERIFIED
        else:
            results[k] = "VERIFIED" if values[k] == want else "MISMATCH"
    for k in sorted(keys - set(contract)):
        results[k] = "MISMATCH"                                         # a setting the stage does not define
    bad = sorted(k for k, v in results.items() if v != "VERIFIED")
    if bad:
        fail(f"{function}: runtime settings not VERIFIED: " + ", ".join(f"{k}={results[k]}" for k in bad))
    return results, failures


# ---- live read-back vs the independent manifest ------------------------------------------------
def _params(stack):
    out = {}
    for p in (stack or {}).get("Parameters") or []:
        if isinstance(p, dict) and "ParameterKey" in p:
            out[p["ParameterKey"]] = p.get("ParameterValue")
    return out


def verify_functions(*, stage, manifest, reviewed_git_sha, account, functions, stack, attestations=None,
                     mapping=None, mapping_uuid=None, rule=None, queue=None, now=None):
    """`functions`: {name: GetFunctionConfiguration JSON without Environment}; `attestations`: {name:
    collector output}; `stack`: DescribeStacks Stacks[0]; `mapping`: GetEventSourceMapping JSON;
    `rule`: events DescribeRule JSON for the schedule; `queue`: GetQueueAttributes JSON of the fare
    queue (notification stages). Returns a redacted report (no environment values)."""
    failures = []
    fail = failures.append
    if stage not in STAGES:
        return {"ok": False, "stage": stage, "failures": [f"unknown stage {stage!r}"]}
    st = STAGES[stage]
    if not st["active"]:
        return {"ok": False, "stage": stage, "stage_number": st["number"],
                "failures": [f"stage {st['number']} ({stage}) is defined but not active; activating it needs a "
                             "separately reviewed change (FUTURE_RUNTIME_REQUIREMENTS)"]}
    now = now or datetime.now(timezone.utc)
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

    runtime = {}
    for fn in st["functions"]:
        runtime[fn], extra = verify_attestation(stage=stage, function=fn, attestation=(attestations or {}).get(fn),
                                                config=(functions or {}).get(fn), account=account,
                                                reviewed_git_sha=reviewed_git_sha, expected_code=expected, now=now)
        failures.extend(extra)

    r = rule if isinstance(rule, dict) else {}
    if (r.get("Name"), r.get("State")) != (SCHEDULE_RULE, st["schedule"]):
        fail(f"schedule rule {SCHEDULE_RULE} is {r.get('State')!r}, expected {st['schedule']!r}")
    if r and r.get("Arn") != f"arn:aws:events:{REGION}:{b3._acct(account)}:rule/{SCHEDULE_RULE}":
        fail("schedule rule read-back is for another account or Region")

    if st["queue"]:
        qa = (queue or {}).get("Attributes") if isinstance(queue, dict) else None
        env_vis = ((((attestations or {}).get(b3.NOTIFICATION) or {}).get("environment") or {}).get("values")
                   or {}).get("QUEUE_VISIBILITY_SECONDS")
        if not isinstance(qa, dict) or qa.get("QueueArn") != b3.queue_arn(b3._acct(account), b3.FARE_QUEUE):
            fail("no fare-queue GetQueueAttributes read-back for this account and Region")
        else:
            try:
                redrive = json.loads(qa.get("RedrivePolicy") or "{}")
                cfg = (functions or {}).get(b3.NOTIFICATION) or {}
                b3.timing_check({"timeout": int(cfg.get("Timeout")), "visibility": int(qa.get("VisibilityTimeout")),
                                 "claim_seconds": int(((((attestations or {}).get(b3.NOTIFICATION) or {})
                                                       .get("environment") or {}).get("values") or {})
                                                      .get("CLAIM_SECONDS")),
                                 "max_receive_count": int(redrive.get("maxReceiveCount"))})
            except (TypeError, ValueError) as e:
                fail(f"live timing invariant fails or cannot be evaluated: {e}")
            if qa.get("VisibilityTimeout") != env_vis:
                fail("fare queue VisibilityTimeout differs from the attested QUEUE_VISIBILITY_SECONDS")
            if qa.get("VisibilityTimeout") != str(b3.NOTIFY["visibility"]):
                fail(f"fare queue VisibilityTimeout is {qa.get('VisibilityTimeout')!r}, expected {b3.NOTIFY['visibility']}")
            if json.loads(qa.get("RedrivePolicy") or "{}") != {
                    "deadLetterTargetArn": b3.queue_arn(b3._acct(account), b3.DLQ),
                    "maxReceiveCount": b3.NOTIFY["max_receive_count"]}:
                fail("fare queue RedrivePolicy is not DLQ / maxReceiveCount 5")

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
    report = {"ok": ok, "stage": stage, "stage_number": st["number"], "reviewed_git_sha": reviewed_git_sha,
              "expected_code_sha256": expected, "observed_code_sha256": observed, "runtime_settings": runtime,
              "evidence": {fn: {k: ((attestations or {}).get(fn) or {}).get(k)
                                for k in ("request_id", "read_at", "evidence_sha256")} for fn in st["functions"]},
              "failures": failures}
    if ok and stage == "notification-pre-enable" and STAGES["notification-post-enable"]["active"]:
        # The ONLY source of the enable parameters: the observed (not typed) hash, plus the
        # unchanged artifact parameters, so the enable update cannot also change the code.
        # Produced only once Stage 6 is activated by a reviewed change.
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
    if kind == "enable-trigger" and not STAGES["notification-post-enable"]["active"]:
        fail("enabling the trigger is Stage 6, which is defined but not active")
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
    f.add_argument("--attestation", action="append", default=[], metavar="NAME=FILE")
    f.add_argument("--mapping", required=True)
    f.add_argument("--mapping-uuid", required=True)
    f.add_argument("--rule", required=True)
    f.add_argument("--queue")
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
        atts = dict((pair.split("=", 1)[0], _read(pair.split("=", 1)[1])) for pair in args.attestation)
        out = verify_functions(stage=args.stage, manifest=_read(args.manifest), reviewed_git_sha=args.reviewed_git_sha,
                               account=args.account, functions=fns, stack=_read(args.stack), attestations=atts,
                               mapping=_read(args.mapping), mapping_uuid=args.mapping_uuid, rule=_read(args.rule),
                               queue=_read(args.queue) if args.queue else None)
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
