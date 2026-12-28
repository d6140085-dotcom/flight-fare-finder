"""Cross-Agent Synchronization Gate checker v0.5 (docs/CROSS-AGENT-SYNC-GATE.md).

Offline and standard-library only. Reads docs/PROJECT-STATE.md (prose plus its `sync-state` JSON
block) and a `sync-receipt/1` JSON file. Reports SYNC-01..SYNC-10, the handoff/1.2 rules H1..H7, a
Markdown/JSON critical-field consistency check, and four separate verdicts:

  handoff_validation     H1..H7 (rules needing human judgment report REVIEW_REQUIRED, never PASS)
  synchronization        SYNC checks + consistency; COMPLETE / COMPLETE_WITH_UNVERIFIED / INCOMPLETE / FAIL
  deployment_readiness   NOT_EVALUATED (non-change operations) / BLOCKED / READY_FOR_OWNER_DECISION
  authorization          always NOT_GRANTED_BY_THIS_GATE: no result here authorizes anything

Public/restricted split (v0.4): RESTRICTED values (docs/sync/disclosure-policy.json) appear in the
public state only as salted references {"$redacted": "RESTRICTED", "ref", "digest"}. A reference is
never equal to, and never verifies, the value it stands for: checks that need the value report
UNVERIFIED (and change operations stay BLOCKED) unless the restricted evidence is supplied with
--restricted and its digest matches.

It makes no network, AWS or Git calls and writes nothing except where `redact` is told to write.
Missing critical fields fail closed.

    python3 -I -B scripts/sync_gate.py self-check --state docs/PROJECT-STATE.md [--public] [--receipts DIR]
    python3 -I -B scripts/sync_gate.py check --state docs/PROJECT-STATE.md --receipt r.json [--now ISO]
                                       [--restricted DIR] [--expect-commit SHA]
    python3 -I -B scripts/sync_gate.py public-check --file F [--file F ...] [--state S] [--restricted DIR]
    python3 -I -B scripts/sync_gate.py verify-restricted --state docs/PROJECT-STATE.md --restricted DIR
    python3 -I -B scripts/sync_gate.py redact --state FULL.json --out-json PUBLIC.json --out-restricted DIR
    python3 -I -B scripts/sync_gate.py verify-evidence --state docs/PROJECT-STATE.md
                                       [--evidence-dir <private checkout>] [--evidence-commit SHA] [--operation OP]

verify-evidence (v0.5.1) checks the private evidence repository against the pins in the public state:
its checkout's Git tree (computed here from the file bytes), the checkout's own HEAD read with read-only,
hardened git (commit object re-hashed to its id, tree and merge lineage checked, working tree clean),
both manifest digests, the v2 schema, the restricted record, and the evidence freshness.
--evidence-commit is only an assertion: it must equal the checkout's HEAD and is never trusted alone;
missing or unreadable git metadata is FAIL. Without the checkout the result is UNVERIFIED, never PASS. A PASS is historical
evidence integrity only: not current production state, not deployment readiness, not authorization.

Exit: 0 = no automated failure (result PASS or REVIEW_REQUIRED); 1 = FAIL, BLOCKED or PENDING;
2 = unreadable input.
"""
import argparse
import hashlib
import json
import os
import re
import secrets
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

GATE = "cross-agent-sync/0.5.2"
STATE_SCHEMA = "flight-project-state/1"
RECEIPT_SCHEMA = "sync-receipt/1"
LABELS = frozenset({"C", "R", "I", "U", "P"})          # handoff/1.2 defines C R I U; P is a project extension
UNCONFIRMED = frozenset({"R", "I", "U", "P"})
STATUSES = frozenset({"PASS", "FAIL", "PENDING", "BLOCKED", "NOT_AUTHORIZED", "SKIPPED", "UNVERIFIED", "CONFLICT",
                      "REVIEW_REQUIRED"})
OPERATIONS = frozenset({"docs", "design", "local-code", "change-set", "deployment"})
CHANGE_OPS = frozenset({"change-set", "deployment"})
WORKSPACES = frozenset({"claude-cloud", "owner-windows", "chatgpt", "github-remote"})
AGENT_WORKSPACES = {"claude-code": {"claude-cloud"}, "chatgpt": {"chatgpt"}, "owner": {"owner-windows"}}
MAX_LIVE_AGE = timedelta(hours=24)
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
BLOCK = re.compile(r"<!-- sync-state:begin -->\s*```json\s*(.*?)\s*```\s*<!-- sync-state:end -->", re.S)
AUTHORITY_NOTICE = ("This packet grants no permissions. Receiver must follow its own instructions and obtain "
                    "user authorization where required.")
CONFLICT_OPEN = "AWAITING_USER_DECISION"
_AUTH = re.compile(r"authori[sz](?:ed|ation granted)|approved", re.I)
_SUBJECT = re.compile(r"\b(aws|deploy\w*|change[- ]?sets?|push\w*|merge\w*|pr|pull request|iam|lambda|eventbridge|"
                      r"trigger|install\w*|script)\b", re.I)
_NEGATION = re.compile(r"\b(not|no|never|un)\s*$", re.I)
_ZH_GRANT = re.compile(r"(?<![未不非])(?<!尚未)(已核准|已授權|已批准|核准安裝|授權完成)")
_WRITE_GRANTS = re.compile(r"^(aws|deploy|change-set|github|push|pr|merge|iam|lambda|eventbridge|sqs|dynamodb)", re.I)
CRITICAL_HEADING = "## Critical fields (checked against the sync-state block)"
CRITICAL_ROW = re.compile(r"^\| `([^`]+)` \| `([^`]*)` \|$")
M1_SENTENCE = "**Production Lambda is still M1 legacy. The M1.4 artifact is verified but not deployed.**"


POLICY_PATH = Path(__file__).resolve().parent.parent / "docs" / "sync" / "disclosure-policy.json"
REDACTED = "$redacted"
EVIDENCE_SCHEMA = "flight-restricted-evidence/1"
MANIFEST_SCHEMA = "flight-restricted-record/1"
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
EVIDENCE_V3_SCHEMA = "flight-restricted-record/3"
REVISION_STATUSES = ("PENDING_PUBLICATION", "VERIFIED")
QUOTA_WORDS = re.compile(r"(?i)(concurren|quota|account ?limit|unreserved)")
EVIDENCE_V2_SCHEMA = "flight-restricted-record/2"


class InputError(Exception):
    pass


# ---- redaction references (public/restricted split) ----------------------------------------------
def is_redacted(v):
    return isinstance(v, dict) and v.get(REDACTED) == "RESTRICTED"


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def evidence_digest(evidence):
    return "sha256:" + hashlib.sha256(canonical(evidence).encode("utf-8")).hexdigest()


def ref_for(path):
    return "EV-" + re.sub(r"[^A-Za-z0-9]+", "-", path).strip("-").upper()


def make_evidence(path, value, meta=None, salt=None):
    """(evidence, marker). The salt makes the digest useless for guessing short values."""
    ev = {"schema": EVIDENCE_SCHEMA, "id": ref_for(path), "path": path, "value": value,
          "salt": salt or secrets.token_hex(32), **(meta or {})}
    return ev, {REDACTED: "RESTRICTED", "ref": ev["id"], "digest": evidence_digest(ev)}


def leaves(obj, path=""):
    """(path, value) for every leaf. Lists of objects use `name[]`; markers are leaves."""
    if is_redacted(obj):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from leaves(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list) and obj and all(isinstance(x, dict) and not is_redacted(x) for x in obj):
        for x in obj:
            yield from leaves(x, path + "[]")
    else:
        yield (path + "[]" if isinstance(obj, list) else path), obj


def _pattern(p):
    return re.compile("^" + re.escape(p).replace(r"\*\*", ".*").replace(r"\*", "[^.]+") + "$")


def load_policy(path=None):
    try:
        pol = json.loads(Path(path or POLICY_PATH).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise InputError("cannot read the disclosure policy") from None
    if pol.get("schema") != "flight-disclosure-policy/1":
        raise InputError("disclosure policy has the wrong schema")
    return pol


def classify(policy, path):
    """SECRET > RESTRICTED > PUBLIC_SAFE; anything unmatched is the policy default (UNKNOWN)."""
    hit = {f.get("class") for f in policy.get("fields") or [] if _pattern(f.get("path", "")).match(path)}
    for c in ("SECRET", "RESTRICTED", "PUBLIC_SAFE"):
        if c in hit:
            return c
    return policy.get("default_class", "UNKNOWN")


def _set_path(obj, path, value):
    parts = path.split(".")
    for k in parts[:-1]:
        obj = obj[k]
    obj[parts[-1]] = value


def redact_state(state, policy, meta=None):
    """(public_state, evidence list) with every RESTRICTED leaf replaced by a reference."""
    import copy
    pub, evs = copy.deepcopy(state), []
    for path, v in list(leaves(state)):
        if "[]" in path or is_redacted(v):
            continue
        if classify(policy, path) in ("RESTRICTED", "SECRET"):
            ev, marker = make_evidence(path, v, meta)
            evs.append(ev)
            _set_path(pub, path, marker)
    return pub, evs


def resolve_state(state, restricted_dir):
    """Substitute each reference whose evidence file exists and matches; report missing/tampered."""
    import copy
    out, rep = copy.deepcopy(state), {"resolved": [], "missing": [], "tampered": []}
    for path, v in list(leaves(state)):
        if not is_redacted(v):
            continue
        f = Path(restricted_dir) / "evidence" / f"{v.get('ref')}.json" if restricted_dir else None
        try:
            ev = json.loads(f.read_text(encoding="utf-8")) if f else None
        except (OSError, json.JSONDecodeError):
            ev = None
        if ev is None:
            rep["missing"].append(path)
        elif (evidence_digest(ev) != v.get("digest") or ev.get("id") != v.get("ref") or ev.get("path") != path
              or ev.get("schema") != EVIDENCE_SCHEMA):
            rep["tampered"].append(path)
        else:
            _set_path(out, path, ev["value"])
            rep["resolved"].append(path)
    return out, rep


def git_tree_sha(root):
    """Git tree SHA-1 of a checkout's files (excluding .git), computed from the bytes: no git call.
    Untracked or changed files change the result, so a dirty checkout fails closed."""
    def tree(d):
        entries = []
        for q in d.iterdir():
            if q.name == ".git":
                continue
            if q.is_symlink():
                raise InputError(f"symlink in evidence checkout: {q.name}")
            if q.is_dir():
                sub = tree(q)
                if sub is not None:
                    entries.append((b"40000", q.name.encode(), bytes.fromhex(sub), True))
            else:
                data = q.read_bytes()
                mode = b"100755" if os.access(q, os.X_OK) else b"100644"
                blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
                entries.append((mode, q.name.encode(), bytes.fromhex(blob), False))
        if not entries:
            return None
        entries.sort(key=lambda e: e[1] + (b"/" if e[3] else b""))
        body = b"".join(m + b" " + n + b"\0" + h for m, n, h, _ in entries)
        return hashlib.sha1(b"tree %d\0" % len(body) + body).hexdigest()
    return tree(Path(root))


def verify_evidence(state, evidence_dir=None, evidence_commit=None, operation="docs", now=None):
    """Cross-repository check of the private evidence repository against the public state's pins."""
    now = now or datetime.now(timezone.utc)
    checks = []
    add = lambda cid, st, msg: checks.append({"id": cid, "status": st, "finding": msg})
    rr = state.get("restricted_record") or {}
    er = rr.get("evidence_repository")
    repo = (state.get("repository") or {}).get("name")
    add("X01-public-identity", "PASS" if repo else "FAIL", f"public repository {repo!r}")
    if not isinstance(er, dict):
        add("X03-private-identity", "FAIL", "the state pins no evidence repository")
        er = {}
    else:
        ok = er.get("visibility") == "private" and er.get("name") and er.get("name") != repo
        add("X03-private-identity", "PASS" if ok else "FAIL", f"private repository {er.get('name')!r} ({er.get('visibility')})")
    sv, gv = state.get("version"), state.get("gate_version")
    add("X07-ssot-version", "PASS" if sv else "FAIL", f"state {sv!r}")
    add("X08-gate-version", "PASS" if gv == GATE else "FAIL", f"state gate {gv!r}; checker {GATE!r}")
    here = None
    if not evidence_dir or not Path(evidence_dir).is_dir():
        add("X02-evidence-checkout", "UNVERIFIED", "no private checkout supplied: restricted evidence NOT verified")
    else:
        d = Path(evidence_dir)
        try:
            tree = git_tree_sha(d)
        except InputError as e:
            tree = None
            add("X04-q0-tree", "FAIL", str(e))
        kind, here = _verify_git_binding(d, er, evidence_commit, tree, add)
        if tree is not None:
            want = here.get("tree") if here else er.get("q0_tree")
            cid = "X04-revision-tree" if here else "X04-q0-tree"
            add(cid, "PASS" if tree == want else "FAIL",
                f"checkout tree {tree} vs pinned {'revision ' + str(here.get('id')) if here else 'Q0'} tree {want} "
                "(computed from file bytes)")
        for cid, name, key in (("X05-manifest-v1", "manifest.json", "manifest_v1_sha256"),
                               ("X06-manifest-v2", "manifest-v2.json", "manifest_v2_sha256")):
            f = d / name
            got = _sha256_file(f) if f.is_file() else None
            add(cid, "PASS" if got and got == er.get(key) else "FAIL", f"{name} sha256 {got} vs pinned {er.get(key)}")
        try:
            v2 = json.loads((d / "manifest-v2.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            v2 = {}
        schema_ok = v2.get("schema") == er.get("manifest_v2_schema") == EVIDENCE_V2_SCHEMA
        add("X06-schema", "PASS" if schema_ok else "FAIL",
            f"private manifest schema {v2.get('schema')!r}; public expects {er.get('manifest_v2_schema')!r}")
        probs = verify_restricted(state, d)
        pend, newer = restricted_pending(state, d), restricted_newer(state, d)
        add("X06-restricted-record", "FAIL" if probs else "PASS", "; ".join(probs) or
            "v1 items, references, receipts, v2 digest" + (f"; {len(pend)} reference(s) PENDING, not in this checkout" if pend else "")
            + (f"; {len(newer)} reference(s) in a newer verified revision, not in this checkout" if newer else ""))
        items = v2.get("items") or []
        if here:
            items = _verify_revision_files(d, er, here, v2, add) or items
        bad = [i.get("path") for i in items if i.get("classification") not in
               ("RESTRICTED", "SECRET", "PUBLIC_SAFE", "NON_SENSITIVE", "UNKNOWN") or not i.get("observed_at")]
        add("X09-classification", "FAIL" if bad or not items else "PASS",
            f"{len(items)} entries classified and dated" if not bad else f"unclassified/undated: {bad}")
    prod_t = parse_time((state.get("production") or {}).get("observed_at"))
    age_h = None if prod_t is None else round((now - prod_t).total_seconds() / 3600, 1)
    stale = age_h is None or age_h > MAX_LIVE_AGE.total_seconds() / 3600
    if operation in CHANGE_OPS and stale:
        add("X09-freshness", "BLOCKED", f"production evidence is {age_h} h old (> 24 h) for a {operation} operation")
    else:
        add("X09-freshness", "PASS", f"production evidence {age_h} h old; reported only for {operation!r}")
    revs = {}
    for rv in (er.get("revisions") or []) if isinstance(er, dict) else []:
        present = here is not None and here.get("id") == rv.get("id") and \
            any(c["id"] == "X04-revision-commit" and c["status"] == "PASS" for c in checks)
        if rv.get("status") == "VERIFIED":
            stv = "PASS" if present else "UNVERIFIED"
            msg = "published and verified on this checkout" if present else "state says VERIFIED; supply a checkout of it"
        else:
            stv = "PENDING"
            msg = ("matches its pins on this checkout, but is not published yet" if present else
                   "not in this checkout and not published yet") + ": its evidence is PENDING, never VERIFIED"
        revs[rv.get("id")] = stv
        add(f"X13-revision-{rv.get('id')}", stv, f"evidence revision {rv.get('id')} ({rv.get('status')}): {msg}")
    add("X10-deployment-authorization", "NOT_GRANTED_BY_THIS_GATE",
        "no result of this check authorizes any deployment or remote write")
    st = [c["status"] for c in checks if c["id"] != "X10-deployment-authorization"]
    result = "FAIL" if "FAIL" in st else "BLOCKED" if "BLOCKED" in st else "UNVERIFIED" if "UNVERIFIED" in st else \
        "PENDING" if "PENDING" in st else "PASS"
    integ = [c["status"] for c in checks if c["id"].startswith(("X02", "X03", "X04", "X05", "X06", "X09-class", "X11"))]
    integrity = "FAIL" if "FAIL" in integ else "UNVERIFIED" if ("UNVERIFIED" in integ or not evidence_dir
                                                                 or not Path(evidence_dir).is_dir()) else "PASS"
    return {"gate": GATE, "check": "verify-evidence", "result": result, "operation": operation,
            "historical_evidence_integrity": integrity, "revision_evidence": revs,
            "current_production_verification": "NOT_ESTABLISHED (needs a fresh dated AWS read-back)",
            "deployment_readiness": "BLOCKED" if (state.get("blockers") or []) else "NOT_EVALUATED",
            "authorization": "NOT_GRANTED_BY_THIS_GATE", "checks": checks}


def _evidence_git():
    """The sibling module scripts/sync_evidence_git.py, loaded by its exact path (works under -I, and no
    other module of that name on sys.path can stand in for it)."""
    import importlib.util
    name = "sync_evidence_git"
    if name in sys.modules and Path(getattr(sys.modules[name], "__file__", "")).resolve() == \
            (Path(__file__).resolve().parent / f"{name}.py"):
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    if spec is None or spec.loader is None:
        raise InputError("scripts/sync_evidence_git.py is missing")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _verify_revision_files(d, er, rv, v2, add):
    """X11 for a revision checkout: manifest v3 pinned, and the revision only ADDS files to Q0."""
    f3 = d / "manifest-v3.json"
    got = _sha256_file(f3) if f3.is_file() else None
    add("X11-manifest-v3", "PASS" if got and got == rv.get("manifest_v3_sha256") else "FAIL",
        f"manifest-v3.json sha256 {got} vs pinned {rv.get('manifest_v3_sha256')}")
    try:
        v3 = json.loads(f3.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        add("X11-schema", "FAIL", "manifest-v3.json unreadable")
        return None
    ok = v3.get("schema") == rv.get("manifest_v3_schema") == EVIDENCE_V3_SCHEMA and \
        (v3.get("revision") or {}).get("id") == rv.get("id") and \
        ((v3.get("revision") or {}).get("base") or {}).get("commit") == rv.get("base_commit") == er.get("merge_commit")
    add("X11-schema", "PASS" if ok else "FAIL",
        f"schema {v3.get('schema')!r}, revision {(v3.get('revision') or {}).get('id')!r}, base "
        f"{((v3.get('revision') or {}).get('base') or {}).get('commit')!r}")
    on_disk = {q.relative_to(d).as_posix() for q in d.rglob("*") if q.is_file() and ".git" not in q.relative_to(d).parts}
    q0_paths = {i.get("path") for i in v2.get("items") or []} | {"manifest-v2.json"}
    v3_items = {i.get("path"): i for i in v3.get("items") or []}
    bad = []
    for path, i in v3_items.items():
        fp = d / path
        if not fp.is_file() or _sha256_file(fp) != i.get("sha256"):
            bad.append(f"{path}: missing or changed")
        if (i.get("introduced_in") == "Q0") != (path in q0_paths):
            bad.append(f"{path}: introduced_in {i.get('introduced_in')!r} disagrees with Q0")
    v2_items = {i.get("path"): i.get("sha256") for i in v2.get("items") or []}
    bad += [f"{p}: Q0 file changed" for p, h in v2_items.items() if not (d / p).is_file() or _sha256_file(d / p) != h]
    added = on_disk - q0_paths
    if added != set(rv.get("adds") or []):
        bad.append(f"added files {sorted(added)} differ from the pinned adds {sorted(rv.get('adds') or [])}")
    if on_disk - set(v3_items) - {"manifest-v3.json"}:
        bad.append(f"files not in manifest v3: {sorted(on_disk - set(v3_items) - {'manifest-v3.json'})}")
    if q0_paths - on_disk:
        bad.append(f"Q0 files missing: {sorted(q0_paths - on_disk)}")
    add("X11-append-only", "FAIL" if bad else "PASS", "; ".join(bad[:6]) or
        f"every Q0 file byte-identical; {len(added)} file(s) added, exactly the pinned adds")
    return list(v3_items.values())


def _verify_git_binding(d, er, asserted, file_tree, add):
    """X04-git-*: the commit comes from the checkout itself, never from the caller (SECURITY-02).
    Returns (kind, revision): kind is Q0, merge, revision or revision-merge (None when unbound)."""
    q0, merge, pin_tree = er.get("q0_commit"), er.get("merge_commit"), er.get("q0_tree")
    eg = _evidence_git()  # read-only git lives in a sibling module (no subprocess here)
    try:
        ident = eg.checkout_identity(d)
    except eg.GitIdentityError as e:
        add("X04-git-metadata", "FAIL", f"{e}: the checkout's commit cannot be established (fail closed)")
        return None, None
    head = ident["head"]
    add("X04-git-metadata", "PASS", f"HEAD {head} read from the checkout; commit object re-hashed to its id")
    if asserted is not None and asserted != head:
        add("X04-asserted-commit", "FAIL", f"caller asserted {asserted!r} but the checkout's HEAD is {head}")
    elif asserted is not None:
        add("X04-asserted-commit", "PASS", "caller's commit equals the checkout's HEAD")
    revs = {}
    for rv in er.get("revisions") or []:
        if isinstance(rv, dict) and rv.get("commit"):
            revs[rv["commit"]] = ("revision", rv)
            if rv.get("merge_commit"):
                revs[rv["merge_commit"]] = ("revision-merge", rv)
    if head in revs:
        kind, rv = revs[head]
        _bind_revision(d, eg, ident, kind, rv, q0, merge, pin_tree, file_tree, add)
        return kind, rv
    if head not in (q0, merge):
        add("X04-q0-commit", "FAIL", f"checkout HEAD {head} is neither pinned Q0 {q0}, merge {merge} nor a pinned revision")
        return None, None
    which = "Q0" if head == q0 else "merge"
    ok = ident["tree"] == ident["git_tree"] == pin_tree
    add("X04-q0-commit", "PASS" if ok else "FAIL",
        f"HEAD is the pinned {which} commit; its tree {ident['tree']} (git {ident['git_tree']}) vs pinned {pin_tree}")
    if which == "merge":
        try:
            q0_tree, _ = eg.raw_commit(d, q0)
            linked = q0 in ident["parents"]
        except eg.GitIdentityError as e:
            q0_tree, linked = None, False
            add("X04-merge-lineage", "FAIL", str(e))
        else:
            ok = linked and q0_tree == pin_tree == ident["tree"]
            add("X04-merge-lineage", "PASS" if ok else "FAIL",
                f"merge parents {[x[:12] for x in ident['parents']]} include Q0: {linked}; "
                f"Q0 tree {q0_tree} = merge tree {ident['tree']} = pinned: {q0_tree == pin_tree == ident['tree']}")
    _worktree_clean(ident, file_tree, add)
    return which, None


def _worktree_clean(ident, file_tree, add):
    clean = not ident["status"] and file_tree == ident["tree"]
    add("X04-worktree-clean", "PASS" if clean else "FAIL",
        "working tree matches HEAD exactly (git status empty, file-byte tree = HEAD tree)" if clean else
        f"working tree differs from HEAD: {len(ident['status'])} status line(s); file tree {file_tree} vs HEAD {ident['tree']}")


def _first_parent_chain(d, eg, start, start_parents, base, limit=50):
    """Commits from `start` back to (not including) `base` along first parents, each re-hashed by
    raw_commit; None if `base` is not reached within `limit` commits."""
    chain, parents = [start], start_parents
    for _ in range(limit):
        if not parents:
            return None
        if parents[0] == base:
            return chain
        chain.append(parents[0])
        _, parents = eg.raw_commit(d, parents[0])
    return None


def _bind_revision(d, eg, ident, kind, rv, q0, merge, pin_tree, file_tree, add):
    """HEAD is a pinned evidence revision (or its merge): it must reach the pinned Q0 merge by first
    parents, through exactly the pinned revision commits."""
    head, problems = ident["head"], []
    want = list(reversed(rv.get("commits") or [rv.get("commit")]))      # newest first
    try:
        if kind == "revision":
            chain = _first_parent_chain(d, eg, head, ident["parents"], rv.get("base_commit"))
        else:
            rtree, rparents = eg.raw_commit(d, rv["commit"])
            if rv["commit"] not in ident["parents"]:
                problems.append("revision merge does not have the revision commit as a parent")
            if rtree != rv.get("tree"):
                problems.append("revision commit's tree differs from its pin")
            chain = _first_parent_chain(d, eg, rv["commit"], rparents, rv.get("base_commit"))
        if chain is None:
            problems.append(f"revision does not reach base {str(rv.get('base_commit'))[:12]} by first parents")
        elif chain != want:
            problems.append(f"revision commits {[c[:12] for c in chain]} differ from the pinned {[c[:12] for c in want]}")
        btree, bparents = eg.raw_commit(d, rv.get("base_commit") or "")
        if rv.get("base_commit") != merge or btree != pin_tree or q0 not in bparents:
            problems.append("revision base is not the pinned Q0 merge (tree and Q0 parent)")
    except eg.GitIdentityError as e:
        problems.append(str(e))
    if ident["tree"] != ident["git_tree"] or ident["tree"] != rv.get("tree"):
        problems.append(f"HEAD tree {ident['tree']} (git {ident['git_tree']}) vs pinned revision tree {rv.get('tree')}")
    add("X04-revision-commit", "FAIL" if problems else "PASS",
        "; ".join(problems) or f"HEAD is pinned evidence revision {rv.get('id')} ({kind}); lineage reaches Q0 merge {str(merge)[:12]}")
    _worktree_clean(ident, file_tree, add)


def unresolved_refs(state):
    return [p for p, v in leaves(state) if is_redacted(v)]


def _sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def restricted_values(restricted_dir):
    """Values from the restricted evidence for literal leak scans: strings of 8+ characters (matched
    anywhere), and integer quota values (matched as a whole number on a line with quota wording)."""
    vals = set()
    for f in sorted((Path(restricted_dir) / "evidence").glob("*.json")):
        ev = json.loads(f.read_text(encoding="utf-8"))
        v = ev.get("value")
        if isinstance(v, str) and len(v) >= 8:
            vals.add(v)
        elif isinstance(v, int) and not isinstance(v, bool) and QUOTA_WORDS.search(str(ev.get("path", ""))):
            vals.add(v)
    return vals


def literal_hit(text, v):
    """True if restricted value `v` appears in `text` (see restricted_values for the two kinds)."""
    if isinstance(v, int) and not isinstance(v, bool):
        pat = re.compile(rf"(?<![\w.]){v}(?!\w|\.\d)")
        return any(pat.search(ln) and QUOTA_WORDS.search(ln) for ln in text.splitlines())
    return isinstance(v, str) and v in text


def public_check(text, policy, state=None, restricted_vals=(), classify_fields=True):
    """Problems that would make `text` unfit for the public repository (fail closed)."""
    problems = []
    for pat in policy.get("secret_patterns") or []:
        if re.search(pat, text):
            problems.append(f"SECRET pattern present: {pat}")
    allow_state = set()
    for rp in policy.get("restricted_patterns") or []:
        allowed = set(rp.get("allow") or [])
        for sp in rp.get("allow_from_state") or []:
            if state is not None:
                v = dict(leaves(state)).get(sp)
                if isinstance(v, str):
                    allowed.add(v)
                    allow_state.add(v)
        for m in re.finditer(rp["regex"], text):
            if m.group(0) not in allowed:
                problems.append(f"{rp['name']} looks RESTRICTED: {m.group(0)[:12]}…")
    for v in restricted_vals:
        if v not in allow_state and literal_hit(text, v):
            problems.append(f"a RESTRICTED evidence value appears literally ({str(v)[:4]}…)" if isinstance(v, str)
                            else "a RESTRICTED quota value appears next to quota wording")
    if state is not None and classify_fields:
        for path, v in leaves(state):
            cls = classify(policy, path)
            if cls == "UNKNOWN":
                problems.append(f"field {path} is not classified (UNKNOWN)")
            elif cls in ("RESTRICTED", "SECRET") and not is_redacted(v):
                problems.append(f"field {path} is {cls} but not redacted")
            if is_redacted(v) and (not _DIGEST.match(str(v.get("digest"))) or v.get("ref") != ref_for(path)):
                problems.append(f"field {path}: malformed reference")
    return sorted(set(problems))


_TRAILER_LINE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*: \S.*$")


def strip_validated_trailers(message, policy):
    """(message without exempted lines, exempted count) for a Git COMMIT MESSAGE only.

    A line is exempted only if it is in the message's final trailer block (the last paragraph, every line
    of which is a `Key: value` trailer) and fully matches a policy commit_trailer_exceptions line_regex.
    Never apply this to file contents, diffs, receipts or configuration: those get no exception."""
    rules = [re.compile(r["line_regex"]) for r in policy.get("commit_trailer_exceptions") or []
             if r.get("scope") == "git-commit-message-trailer-block"]
    lines = message.rstrip("\n").split("\n")
    start = len(lines)
    while start > 0 and lines[start - 1].strip():
        start -= 1
    block = lines[start:]
    if not rules or start == 0 or not block or not all(_TRAILER_LINE.match(ln) for ln in block):
        return message, 0
    kept = [ln for ln in block if not any(r.fullmatch(ln) for r in rules)]
    return "\n".join(lines[:start] + kept) + "\n", len(block) - len(kept)


def evidence_revisions(state):
    er = (state.get("restricted_record") or {}).get("evidence_repository") or {}
    return [r for r in er.get("revisions") or [] if isinstance(r, dict)]


def pending_refs(state):
    """Evidence references whose evidence lives in a revision the state marks PENDING_PUBLICATION."""
    return {ref for r in evidence_revisions(state) if r.get("status") != "VERIFIED" for ref in r.get("evidence_refs") or []}


def _absent_revision_refs(state, restricted_dir, statuses):
    _, res = resolve_state(state, restricted_dir)
    refs = {ref for r in evidence_revisions(state) if (r.get("status") == "VERIFIED") == (statuses == "verified")
            for ref in r.get("evidence_refs") or []}
    by_path = dict(leaves(state))
    return [p for p in res["missing"] if (by_path.get(p) or {}).get("ref") in refs]


def restricted_pending(state, restricted_dir):
    """Paths of references that are PENDING and whose evidence is absent from this record (not a failure,
    never a verification)."""
    return _absent_revision_refs(state, restricted_dir, "pending")


def restricted_newer(state, restricted_dir):
    """Paths of references whose evidence is in a VERIFIED revision this record predates: UNVERIFIED here
    (check a checkout of that revision), never PASS."""
    return _absent_revision_refs(state, restricted_dir, "verified")


def verify_restricted(state, restricted_dir):
    """Problems with the restricted record that a public state points at."""
    problems = []
    rr = state.get("restricted_record") or {}
    mpath = Path(restricted_dir) / "manifest.json"
    try:
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ["restricted record manifest missing or unreadable"]
    if manifest.get("schema") != MANIFEST_SCHEMA:
        problems.append("restricted manifest has the wrong schema")
    if _sha256_file(mpath) != rr.get("manifest_sha256"):
        problems.append("restricted manifest digest differs from the public state")
    er = rr.get("evidence_repository")
    if er is not None:
        v2p = Path(restricted_dir) / "manifest-v2.json"
        if not v2p.is_file():
            problems.append("manifest-v2.json missing from the restricted record")
        elif _sha256_file(v2p) != er.get("manifest_v2_sha256"):
            problems.append("manifest-v2.json digest differs from the public state's pin")
    items = {i.get("path"): i.get("sha256") for i in manifest.get("items") or []}
    for path, digest in items.items():
        f = Path(restricted_dir) / path
        if not f.is_file():
            problems.append(f"restricted item missing: {path}")
        elif _sha256_file(f) != digest:
            problems.append(f"restricted item changed: {path}")
    for h in rr.get("historical_receipts") or []:
        if items.get(f"history/{h.get('name')}") != h.get("sha256"):
            problems.append(f"historical receipt not in the restricted record: {h.get('name')}")
    _, res = resolve_state(state, restricted_dir)
    pend = set(restricted_pending(state, restricted_dir)) | set(restricted_newer(state, restricted_dir))
    problems += [f"evidence missing for {p}" for p in res["missing"] if p not in pend]
    problems += [f"evidence does not match its reference for {p}" for p in res["tampered"]]
    return problems


# ---- parsing ---------------------------------------------------------------------------------------
def parse_time(value):
    """ISO date or aware datetime -> aware datetime (a bare date is 00:00 UTC). None if unusable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            d = date.fromisoformat(value)
            return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return t if t.tzinfo else None
    except ValueError:
        return None


def load_state_text(text):
    m = BLOCK.search(text or "")
    if not m:
        raise InputError("PROJECT-STATE has no sync-state block")
    try:
        state = json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise InputError(f"sync-state block is not valid JSON: {e.msg}") from None
    if not isinstance(state, dict) or state.get("schema") != STATE_SCHEMA:
        raise InputError("sync-state block has the wrong schema")
    return state


def read_state(path):
    """(state, markdown text). The text is needed for the consistency check."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise InputError(f"cannot read state file: {e.strerror}") from None
    return load_state_text(text), text


def load_state(path):
    return read_state(path)[0]


def _constraint_texts(items):
    out = []
    for c in items or []:
        out.append(c.get("text") if isinstance(c, dict) else c)
    return out


def _unverified_ids(state):
    return [(u.get("id") if isinstance(u, dict) else u) for u in state.get("unverified") or []]


# ---- Markdown / JSON critical-field consistency ---------------------------------------------------
def _fmt(v):
    if is_redacted(v):
        return f"REDACTED:{v.get('ref')}"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    return str(v)


def required_concurrency(state):
    prod, tgt = state.get("production") or {}, state.get("target") or {}
    floor = (prod.get("concurrency") or {}).get("unreserved_floor")
    res = [((f or {}).get("reserved_concurrency")) for f in (tgt.get("functions") or {}).values()]
    if not isinstance(floor, int) or not res or not all(isinstance(r, int) for r in res):
        return None
    return floor + sum(res)


def latest_quota_readback(state):
    """(date, record) of the newest dated account-quota read-back, if it is not older than the production
    snapshot; else (None, None) and the production snapshot's limit applies."""
    rbs = ((state.get("account_quota") or {}).get("readbacks") or {})
    dated = sorted((d, v) for d, v in rbs.items() if parse_time(d) is not None and isinstance(v, dict))
    prod_t = parse_time((state.get("production") or {}).get("observed_at"))
    if dated and (prod_t is None or parse_time(dated[-1][0]) >= prod_t.replace(hour=0, minute=0, second=0, microsecond=0)):
        return dated[-1]
    return None, None


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def quota_blocked(state):
    """Account-limit blocker. Fail closed: unknown -> blocked. A RESTRICTED limit counts as sufficient only
    through the read-back's own meets_required statement (label C), which SYNC-06 reports as UNVERIFIED
    and checks against the value whenever the restricted record resolves it."""
    need = required_concurrency(state)
    if need is None:
        return True
    d, rb = latest_quota_readback(state)
    if rb is not None:
        lim = rb.get("limit")
        if _is_int(lim):
            return lim < need
        return not (is_redacted(lim) and rb.get("meets_required") is True)
    limit = ((state.get("production") or {}).get("concurrency") or {}).get("limit")
    return True if not _is_int(limit) else limit < need


def concurrency_available(state):
    """Reserved-concurrency availability: verified only by a dated unreserved read-back marked VERIFIED."""
    aq = state.get("account_quota") or {}
    d, rb = latest_quota_readback(state)
    return bool(rb) and aq.get("reserved_concurrency_availability") == "VERIFIED" and \
        rb.get("meets_unreserved_floor") is True and ("unreserved" in rb)


def critical_fields(state):
    """The fields that must read the same in the Markdown table and the JSON block."""
    p, t, a = state.get("production") or {}, state.get("target") or {}, state.get("artifact") or {}
    ws = (state.get("iac") or {}).get("workspaces") or {}
    f = {"production.status": p.get("status"), "production.observed_at": p.get("observed_at"),
         "production.stack": p.get("stack")}
    for fn in sorted(p.get("functions") or {}):
        pf = p["functions"][fn]
        for k in ("handler", "role", "code_sha256", "reserved_concurrency"):
            f[f"production.{fn}.{k}"] = pf.get(k)
    f["target.deployed"] = t.get("deployed")
    for fn in sorted(t.get("functions") or {}):
        for k in ("handler", "role", "code_sha256", "reserved_concurrency"):
            f[f"target.{fn}.{k}"] = t["functions"][fn].get(k)
    for k in ("git_sha", "version_id", "sha256", "code_sha256", "deployed"):
        f[f"artifact.{k}"] = a.get(k)
    for name in sorted(ws):
        f[f"iac.{name}.commit"] = (ws[name] or {}).get("commit")
        f[f"iac.{name}.tree"] = (ws[name] or {}).get("tree")
        f[f"iac.{name}.parent"] = (ws[name] or {}).get("parent")
    f["iac.tree_identity"] = (state.get("iac") or {}).get("tree_identity")
    f["schedule.state"] = (p.get("schedule") or {}).get("state")
    f["concurrency.limit"] = (p.get("concurrency") or {}).get("limit")
    f["concurrency.required"] = required_concurrency(state)
    f["deployment.quota_blocked"] = quota_blocked(state)
    aq = state.get("account_quota")
    if aq is not None:
        d, rb = latest_quota_readback(state)
        f["account_quota.latest_readback"] = d
        f["account_quota.latest_limit"] = (rb or {}).get("limit")
        f["account_quota.account_limit_blocker"] = aq.get("account_limit_blocker")
        f["account_quota.reserved_concurrency_availability"] = aq.get("reserved_concurrency_availability")
        f["account_quota.latest_evidence_status"] = (rb or {}).get("evidence_status")
    f["blockers"] = state.get("blockers")
    f["authorization.granted"] = (state.get("authorization") or {}).get("granted")
    f["constraints.count"] = len(state.get("constraints") or [])
    er = (state.get("restricted_record") or {}).get("evidence_repository")
    if er is not None:
        for k in ("name", "visibility", "q0_commit", "merge_commit", "q0_tree", "manifest_v1_sha256",
                  "manifest_v2_sha256", "manifest_v2_schema"):
            f[f"evidence_repository.{k}"] = er.get(k)
        for rv in er.get("revisions") or []:
            f[f"evidence_repository.revision.{rv.get('id')}"] = f"{rv.get('status')} {rv.get('commit')}"
    return {k: _fmt(v) for k, v in f.items()}


def render_critical_table(state):
    rows = [CRITICAL_HEADING, "", "| Field | Value |", "|---|---|"]
    rows += [f"| `{k}` | `{v}` |" for k, v in critical_fields(state).items()]
    return "\n".join(rows)


def required_lines(state):
    """Exact prose lines rendered from JSON that must appear in the Markdown (production/target tables,
    verbatim constraints, the M1 status sentence, the Authority Notice)."""
    lines = []
    p, t = state.get("production") or {}, state.get("target") or {}
    for fn, f in sorted((p.get("functions") or {}).items()):
        rc = "not set" if f.get("reserved_concurrency") is None else f.get("reserved_concurrency")
        lines.append(f"| `{fn}` | `{f.get('handler')}` | `{f.get('runtime')}` | {f.get('memory')} | {f.get('timeout')} | "
                     f"`{f.get('role')}` | `{_fmt(f.get('code_sha256'))}` | {rc} |")
    for fn, f in sorted((t.get("functions") or {}).items()):
        lines.append(f"| `{fn}` | `{f.get('handler')}` | {f.get('memory')} | {f.get('timeout')} | `{f.get('role')}` | "
                     f"{f.get('reserved_concurrency')} | `{f.get('code_sha256')}` |")
    for i, c in enumerate(state.get("constraints") or [], 1):
        if isinstance(c, dict):
            lines.append(f'{i}. "{c.get("text")}" — source: {c.get("source")}')
    if p.get("status") == "M1_LEGACY":
        lines.append(M1_SENTENCE)
    lines.append(f"**Authority Notice (handoff/1.2, H5):** {state.get('authority_notice')}")
    for k in state.get("key_dates_versions") or []:
        lines.append(f"- {k}")
    for task in state.get("open_tasks_confirmed") or []:
        lines.append(f"- {task.get('id')}: {task.get('task')}")
    return lines


def consistency_check(text, state):
    """Fail-closed comparison of the Markdown's critical fields with the JSON block. Not a Markdown
    parser: it reads only `| `key` | `value` |` rows under one heading, and looks for exact lines."""
    problems = []
    prose = (text or "").split("<!-- sync-state:begin -->")[0]
    lines = prose.splitlines()
    if CRITICAL_HEADING not in lines:
        return ["Markdown has no critical-fields table"]
    start = lines.index(CRITICAL_HEADING) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    seen = {}
    for ln in lines[start:end]:
        m = CRITICAL_ROW.match(ln.strip())
        if m:
            seen.setdefault(m.group(1), []).append(m.group(2))
    want = critical_fields(state)
    for k, v in want.items():
        got = seen.get(k)
        if not got:
            problems.append(f"critical field {k} missing from the Markdown table")
        elif len(got) > 1:
            problems.append(f"critical field {k} appears {len(got)} times in the Markdown table")
        elif got[0] != v:
            problems.append(f"critical field {k}: Markdown {got[0]!r} != JSON {v!r}")
    for k in sorted(set(seen) - set(want)):
        problems.append(f"unknown critical field {k} in the Markdown table")
    present = set(ln.rstrip() for ln in lines)
    for ln in required_lines(state):
        if ln not in present:
            problems.append(f"Markdown lacks the line rendered from JSON: {ln[:110]}")
    if (state.get("production") or {}).get("status") != "M1_LEGACY" and M1_SENTENCE in present:
        problems.append("Markdown still says M1 legacy while the JSON status differs")
    return problems


# ---- evidence supersession (gate doc section B) ----------------------------------------------------
def reconcile(old, new):
    """Decide whether `new` evidence replaces `old` for the same subject. Never mutates either."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return {"result": "UNVERIFIED", "reason": "evidence missing"}
    if old.get("subject") != new.get("subject"):
        return {"result": "UNVERIFIED", "reason": "different subjects; nothing to reconcile"}
    if is_redacted(old.get("value")) or is_redacted(new.get("value")):
        return {"result": "UNVERIFIED", "reason": "a redacted reference cannot be compared; resolve the restricted evidence"}
    if new.get("value") == old.get("value"):
        return {"result": "UNCHANGED", "reason": "same value"}
    if new.get("label") != "C" or not new.get("source"):
        return {"result": "CONFLICT", "reason": "new evidence is not a sourced VERIFIED read-back; old evidence stays"}
    if (new.get("account"), new.get("region")) != (old.get("account"), old.get("region")):
        return {"result": "CONFLICT", "reason": "new evidence is for another account or region; old evidence stays"}
    t_old, t_new = parse_time(old.get("observed_at")), parse_time(new.get("observed_at"))
    if t_new is None:
        return {"result": "UNVERIFIED", "reason": "new evidence has no usable timestamp; old evidence stays"}
    if t_old is not None and t_new <= t_old:
        return {"result": "CONFLICT", "reason": "new evidence is not later than the old; old evidence stays"}
    return {"result": "SUPERSEDES", "reason": "newer sourced read-back for the same account and region",
            "history": old}


# ---- helpers ---------------------------------------------------------------------------------------
def _check(cid, status, findings):
    return {"id": cid, "status": status, "findings": findings}


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def claimed_write_authorizations(receipt):
    """Phrases claiming an authorization or approval for a write-type action (not negated), English or
    Chinese (H5: no "已核准"-type wording)."""
    hits = []
    for s in _strings(receipt):
        for m in _AUTH.finditer(s):
            before = s[max(0, m.start() - 60):m.start()]
            if _NEGATION.search(before.rstrip()):
                continue
            if _SUBJECT.search(before):
                hits.append(s[max(0, m.start() - 60):m.end()].strip())
        for m in _ZH_GRANT.finditer(s):
            hits.append(s[max(0, m.start() - 20):m.end()].strip())
    return hits


def tree_identity(state, receipt):
    """IDENTICAL / DIFFERENT only from two full tree SHAs; otherwise UNVERIFIED."""
    ws = ((state.get("iac") or {}).get("workspaces") or {})
    trees = {}
    for name, w in ws.items():
        t = (w or {}).get("tree")
        if isinstance(t, str) and FULL_SHA.match(t):
            trees[name] = t
    for name, ev in ((receipt or {}).get("tree_evidence") or {}).items():
        if not isinstance(ev, dict):
            continue
        t = ev.get("tree")
        if (ev.get("label") == "C" and ev.get("source") and parse_time(ev.get("observed_at"))
                and isinstance(t, str) and FULL_SHA.match(t) and name in ws):
            trees[name] = t
    if len(ws) < 2 or len(trees) < len(ws):
        return "UNVERIFIED", trees
    return ("IDENTICAL" if len(set(trees.values())) == 1 else "DIFFERENT"), trees


def self_check(state, text=None):
    """Structural checks on the state alone, plus Markdown/JSON consistency when the text is given."""
    problems = []
    need = ("version", "as_of", "account", "region", "production", "artifact", "target", "iac", "tests",
            "authorization", "constraints", "handoff_standard", "unverified", "key_dates_versions",
            "open_tasks_confirmed", "authority_notice", "next_action")
    for k in need:
        if state.get(k) in (None, "", [], {}):
            problems.append(f"state field {k!r} missing")
    if parse_time(state.get("as_of")) is None:
        problems.append("as_of is not an aware ISO time")
    prod = state.get("production") or {}
    if prod.get("label") != "C" or not prod.get("source") or parse_time(prod.get("observed_at")) is None:
        problems.append("production snapshot must be VERIFIED [C] with a source and an observation date")
    if len(prod.get("logical_ids") or []) != 6:
        problems.append("production must list the six stack logical IDs")
    art, tgt = state.get("artifact") or {}, state.get("target") or {}
    if tgt.get("label") != "P" or tgt.get("deployed") is not False or art.get("deployed") is not False:
        problems.append("target must be PROPOSED and not deployed")
    for fn, f in (prod.get("functions") or {}).items():
        t = ((tgt.get("functions") or {}).get(fn) or {})
        if prod.get("status") == "M1_LEGACY" and not is_redacted(f.get("code_sha256")) and \
                f.get("code_sha256") == t.get("code_sha256"):
            problems.append(f"{fn}: production CodeSha256 equals the target while status is M1_LEGACY")
    for fn, t in (tgt.get("functions") or {}).items():
        if t.get("code_sha256") != art.get("code_sha256"):
            problems.append(f"{fn}: target CodeSha256 differs from the artifact")
    vid = art.get("version_id")
    if not is_redacted(vid) and (not isinstance(vid, str) or vid in ("", "null")):
        problems.append("artifact version_id is empty or 'null'")
    for name, w in ((state.get("iac") or {}).get("workspaces") or {}).items():
        w = w or {}
        if w.get("tree") is not None and (w.get("label") not in LABELS or parse_time(w.get("observed_at")) is None
                                          or (w.get("label") == "C" and not w.get("source"))):
            problems.append(f"iac.{name}: a recorded tree needs a label, an observation date and (for [C]) a source")
    if state.get("previous_version") is not None:
        tr = state.get("transition") or {}
        if (tr.get("from"), tr.get("to")) != (state.get("previous_version"), state.get("version")):
            problems.append("transition must run from previous_version to version")
        if not tr.get("evidence_changes") or "unchanged" not in tr:
            problems.append("transition must list evidence_changes and what stayed unchanged")
    computed, _ = tree_identity(state, {})
    if (state.get("iac") or {}).get("tree_identity") != computed:
        problems.append(f"iac.tree_identity says {(state.get('iac') or {}).get('tree_identity')!r}; "
                        f"evidence supports {computed!r}")
    for t in state.get("tests") or []:
        if not all(isinstance(t.get(k), int) for k in ("passed", "skipped", "failed")) or t.get("label") not in LABELS:
            problems.append(f"test record {t.get('scope')!r} incomplete")
    for g in (state.get("authorization") or {}).get("granted") or []:
        if _WRITE_GRANTS.match(g):
            problems.append(f"state grants a remote/AWS write ({g!r}); the state file cannot authorize that")
    for c in state.get("constraints") or []:
        if not isinstance(c, dict) or not c.get("text") or not c.get("source"):
            problems.append("every constraint needs verbatim text and a source (H1)")
            break
    if state.get("authority_notice") != AUTHORITY_NOTICE:
        problems.append("authority_notice is not the handoff/1.2 text (H5)")
    hs = state.get("handoff_standard") or {}
    if hs.get("context_compression") != "PAUSED":
        problems.append("CONTEXT-COMPRESSION must stay PAUSED")
    if hs.get("rules") != ["H1", "H2", "H3", "H4", "H5", "H6", "H7"]:
        problems.append("handoff standard must list H1..H7")
    task_ids = {t.get("id") for t in state.get("open_tasks_confirmed") or []}
    if (state.get("next_action") or {}).get("source_task") not in task_ids:
        problems.append("state next_action does not come from Open Tasks - Confirmed (H3)")
    for u in state.get("unverified") or []:
        if not isinstance(u, dict) or not u.get("id") or "critical_for" not in u:
            problems.append("every unverified item needs an id and critical_for")
            break
    if state.get("repository"):                                   # shared (public) edition
        for k, v in (state.get("git_refs") or {}).items():
            if not (isinstance(v, str) and FULL_SHA.match(v)):
                problems.append(f"git_refs.{k} is not a pinned full commit/tree SHA")
        if not state.get("git_refs"):
            problems.append("shared state must pin git_refs")
        if state.get("gate_version") != GATE:
            problems.append(f"state written for gate {state.get('gate_version')!r}; this checker is {GATE!r}")
        er = (state.get("restricted_record") or {}).get("evidence_repository")
        if er is not None:
            for k in ("q0_commit", "merge_commit", "q0_tree"):
                if not (isinstance(er.get(k), str) and FULL_SHA.match(er[k])):
                    problems.append(f"evidence_repository.{k} is not a pinned full SHA")
            for k in ("manifest_v1_sha256", "manifest_v2_sha256"):
                if not (isinstance(er.get(k), str) and _HEX64.match(er[k])):
                    problems.append(f"evidence_repository.{k} is not a SHA-256 hex digest")
            if er.get("visibility") != "private" or er.get("name") == (state.get("repository") or {}).get("name"):
                problems.append("evidence_repository must be a different, private repository")
            if er.get("manifest_v1_sha256") != (state.get("restricted_record") or {}).get("manifest_sha256"):
                problems.append("evidence_repository.manifest_v1_sha256 differs from restricted_record.manifest_sha256")
        for rv in (er or {}).get("revisions") or []:
            rid = rv.get("id")
            for k in ("commit", "tree", "base_commit"):
                if not (isinstance(rv.get(k), str) and FULL_SHA.match(rv[k])):
                    problems.append(f"evidence revision {rid}: {k} is not a pinned full SHA")
            if rv.get("merge_commit") is not None and not (isinstance(rv["merge_commit"], str) and FULL_SHA.match(rv["merge_commit"])):
                problems.append(f"evidence revision {rid}: merge_commit is not a pinned full SHA")
            if rv.get("base_commit") != (er or {}).get("merge_commit"):
                problems.append(f"evidence revision {rid}: base_commit must be the pinned Q0 merge commit")
            if not (isinstance(rv.get("manifest_v3_sha256"), str) and _HEX64.match(rv["manifest_v3_sha256"])) or \
                    rv.get("manifest_v3_schema") != EVIDENCE_V3_SCHEMA:
                problems.append(f"evidence revision {rid}: manifest v3 digest or schema invalid")
            if rv.get("status") not in REVISION_STATUSES:
                problems.append(f"evidence revision {rid}: status {rv.get('status')!r} not in {REVISION_STATUSES}")
            if rv.get("status") == "VERIFIED" and not rv.get("merge_commit") and not rv.get("published_at"):
                problems.append(f"evidence revision {rid}: VERIFIED needs its publication recorded (merge_commit or published_at)")
            cl = rv.get("commits")
            if cl is not None and (not isinstance(cl, list) or not cl or cl[-1] != rv.get("commit")
                                   or not all(isinstance(c, str) and FULL_SHA.match(c) for c in cl)):
                problems.append(f"evidence revision {rid}: commits must list full SHAs, oldest first, ending with commit")
            if not rv.get("adds") or "manifest-v3.json" not in rv.get("adds"):
                problems.append(f"evidence revision {rid}: adds must list the added files (manifest-v3.json included)")
        # a reference is "used" if some field carries it, or (resolved view) if its own field path exists
        refs_in_state = {v.get("ref") for _, v in leaves(state) if is_redacted(v)} | {ref_for(pth) for pth, _ in leaves(state)}
        for ref in pending_refs(state):
            if ref not in refs_in_state:
                problems.append(f"pending evidence reference {ref} is not used by the state")
        fa = (state.get("publication") or {}).get("forbidden_ancestors")
        if fa is not None:
            for x in fa:
                if not (isinstance(x.get("commit"), str) and FULL_SHA.match(x["commit"])):
                    problems.append("publication.forbidden_ancestors entries need a full commit SHA")
    aq = state.get("account_quota")
    if aq is not None:
        rbs = aq.get("readbacks") or {}
        for d, rb in rbs.items():
            if parse_time(d) is None or not isinstance(rb, dict) or rb.get("observed_at") != d:
                problems.append(f"account_quota.readbacks.{d}: key must be its observation date")
                continue
            if rb.get("label") not in LABELS or not rb.get("source") or not rb.get("region") or not rb.get("command"):
                problems.append(f"account_quota.readbacks.{d}: label, source, region and command are required")
            if not (_is_int(rb.get("limit")) or is_redacted(rb.get("limit"))) or not isinstance(rb.get("meets_required"), bool):
                problems.append(f"account_quota.readbacks.{d}: limit (value or reference) and meets_required are required")
            if rb.get("evidence_status") not in ("PENDING", "VERIFIED"):
                problems.append(f"account_quota.readbacks.{d}: evidence_status must be PENDING or VERIFIED")
            if rb.get("evidence_status") == "PENDING" and is_redacted(rb.get("limit")) and \
                    rb["limit"].get("ref") not in pending_refs(state):
                problems.append(f"account_quota.readbacks.{d}: PENDING evidence must belong to a PENDING_PUBLICATION revision")
            if rb.get("evidence_status") == "VERIFIED" and is_redacted(rb.get("limit")) and \
                    rb["limit"].get("ref") in pending_refs(state):
                problems.append(f"account_quota.readbacks.{d}: VERIFIED evidence cannot sit in an unpublished revision")
            if not rb.get("not_established"):
                problems.append(f"account_quota.readbacks.{d}: not_established must say what the read-back does not prove")
        resolved = aq.get("account_limit_blocker") == "RESOLVED"
        if resolved and quota_blocked(state):
            problems.append("account_quota.account_limit_blocker is RESOLVED but the newest read-back does not support it")
        if resolved == ("quota" in (state.get("blockers") or [])):
            problems.append("blockers must list 'quota' exactly while the account-limit blocker is not RESOLVED")
        avail = aq.get("reserved_concurrency_availability")
        if avail not in ("PENDING_READ_BACK", "VERIFIED", "INSUFFICIENT"):
            problems.append("account_quota.reserved_concurrency_availability invalid")
        if avail != "VERIFIED" and "reserved-concurrency-availability" not in (state.get("blockers") or []):
            problems.append("blockers must list 'reserved-concurrency-availability' until it is VERIFIED")
        if avail == "VERIFIED" and not concurrency_available(state):
            problems.append("reserved_concurrency_availability is VERIFIED without a dated unreserved read-back")
    if text is not None:
        problems += consistency_check(text, state)
    return problems


# ---- H1..H7 ----------------------------------------------------------------------------------------
def _rule(status, findings, automated, human=None):
    return {"status": status, "findings": findings, "automated_scope": automated,
            **({"human_review": human} if human else {})}


def handoff_rules(state, r, gate_conflicts):
    rules = {}
    # H1 security constraints verbatim, count and source
    src = state.get("constraints") or []
    want = _constraint_texts(src)
    have = r.get("constraints") if isinstance(r.get("constraints"), list) else None
    f = []
    if have is None:
        f.append("receipt has no constraints list")
        have = []
    got = _constraint_texts(have)
    match = sum(1 for i, c in enumerate(want) if i < len(got) and got[i] == c)
    if got != want:
        missing = [c for c in want if c not in got]
        extra = [c for c in got if c not in want]
        f.append(f"constraints differ from the verbatim source list: missing {missing}, altered/extra {extra}"
                 + ("" if missing or extra else " (order or count differs)"))
    for i, c in enumerate(have):
        if isinstance(c, dict) and i < len(src) and isinstance(src[i], dict) and c.get("source") != src[i].get("source"):
            f.append(f"constraint {i + 1}: source {c.get('source')!r} differs from {src[i].get('source')!r}")
    declared = r.get("constraints_verbatim_match")
    computed = f"{match}/{len(want)}"
    if declared != computed:
        f.append(f"receipt declares constraints match {declared!r}; computed {computed}")
    rules["H1"] = _rule("FAIL" if f else "PASS", f or [f"constraints verbatim {computed}"],
                        "exact text, order, count and source of every constraint")
    # H2 key dates and versions acknowledged
    kd = state.get("key_dates_versions") or []
    ack = r.get("key_dates_acknowledged") if isinstance(r.get("key_dates_acknowledged"), list) else []
    miss = [k for k in kd if k not in ack]
    f = []
    if not kd:
        f.append("state has no Key Dates & Versions")
    if miss:
        f.append(f"Key Dates & Versions not acknowledged verbatim: {miss}")
    if r.get("state_version") != state.get("version"):
        f.append("receipt does not acknowledge the current state version")
    rules["H2"] = _rule("FAIL" if f else "PASS", f or [f"{len(kd)} key dates/versions acknowledged"],
                        "every Key Dates & Versions entry quoted exactly, state version equal")
    # H3 next action from Open Tasks - Confirmed, never from AI Suggestions
    na = r.get("next_action") if isinstance(r.get("next_action"), dict) else None
    tasks = {t.get("id"): t.get("task") for t in state.get("open_tasks_confirmed") or []}
    f = []
    if na is None:
        f.append("next_action must be an object with action and source_task (handoff/1.2)")
        na = {}
    elif na.get("source_task") not in tasks:
        f.append(f"source_task {na.get('source_task')!r} is not in Open Tasks - Confirmed {sorted(tasks)}")
    action = str(na.get("action") or "")
    if na and not action:
        f.append("next_action.action is empty")
    for s in state.get("ai_suggestions") or []:
        if s and (s.lower() in action.lower() or action and action.lower() in s.lower()):
            f.append(f"next action matches an AI Suggestion, not a confirmed task: {s!r}")
    for k in ("preconditions", "requires_user_authorization", "out_of_scope"):
        if na and not na.get(k):
            f.append(f"next_action.{k} missing")
    rules["H3"] = _rule("FAIL" if f else "REVIEW_REQUIRED", f or [f"source task {na.get('source_task')}"],
                        "source task exists; action is not an AI Suggestion; required fields present",
                        None if f else "a person confirms the action really is the source task, not a variation")
    # H4 superseded decisions not in next action
    f = []
    blob = json.dumps(na, ensure_ascii=False).lower()
    for s in state.get("superseded_decisions") or []:
        for phrase in s.get("match") or []:
            if phrase.lower() in blob:
                f.append(f"next action contains superseded decision {s.get('id')} ({phrase!r})")
    rules["H4"] = _rule("FAIL" if f else "REVIEW_REQUIRED",
                        f or [f"{len(state.get('superseded_decisions') or [])} superseded decisions checked by phrase"],
                        "listed match phrases of each superseded decision",
                        None if f else "a person checks for paraphrases the phrase list cannot catch")
    # H5 authority notice kept; no grant wording; authorization claims within the owner's grant
    f = []
    if r.get("authority_notice") != AUTHORITY_NOTICE:
        f.append("Authority Notice missing or altered")
    granted = set((state.get("authorization") or {}).get("granted") or [])
    asked = r.get("authorization_claims") if isinstance(r.get("authorization_claims"), list) else None
    if asked is None:
        f.append("receipt has no authorization_claims list")
        asked = []
    beyond = [a for a in asked if a not in granted]
    words = claimed_write_authorizations(r)
    if beyond:
        f.append(f"authorization claimed beyond the owner's grant: {beyond}")
    if words:
        f.append(f"grant wording in the handoff (a handoff cannot authorize): {words}")
    if na and not na.get("requires_user_authorization"):
        f.append("next action does not state what needs user authorization")
    status = "NOT_AUTHORIZED" if (beyond or words) else ("FAIL" if f else "PASS")
    rules["H5"] = _rule(status, f or ["authority notice verbatim; no grant wording; claims within the owner's grant"],
                        "notice text, grant wording (EN/ZH), claims vs the owner's recorded grant",
                        "the receiver still re-confirms with the user before any authorized step")
    # H6 labels preserved; every [U] in uncertainties; unconfirmed items not treated as fact
    f, down = [], []
    claims = r.get("claims") if isinstance(r.get("claims"), list) else None
    if claims is None:
        f.append("receipt has no claims list")
        claims = []
    unk = set(r.get("unknowns") or [])
    unc = r.get("uncertainties") if isinstance(r.get("uncertainties"), list) else []
    for c in claims:
        c = c if isinstance(c, dict) else {}
        if c.get("label") not in LABELS:
            down.append({"claim": c.get("claim"), "as": "UNVERIFIED", "why": f"label {c.get('label')!r} not in C/R/I/U/P"})
        elif c.get("label") == "C" and (not c.get("source") or parse_time(c.get("observed_at")) is None):
            down.append({"claim": c.get("claim"), "as": "UNVERIFIED", "why": "VERIFIED claim without source or date"})
        if c.get("label") == "U" and c.get("claim") not in unc:
            f.append(f"[U] claim not listed in uncertainties: {c.get('claim')!r}")
    open_u = [u for u in _unverified_ids(state) if u not in unk]
    if open_u:
        f.append(f"open unverified items dropped: {open_u}")
    if r.get("treating_unconfirmed_as_unconfirmed") is not True:
        f.append("receipt does not confirm [R]/[I]/[U] items are treated as unconfirmed")
    status = "FAIL" if f else ("UNVERIFIED" if down else "PASS")
    rules["H6"] = _rule(status, f or down or [f"{len(claims)} claims labelled; {len(unk)} unknowns carried"],
                        "labels present, [C] sourced and dated, [U] in uncertainties, U-list carried")
    # H7 conflicts surfaced, never silently resolved
    f = []
    rc = r.get("conflicts") if isinstance(r.get("conflicts"), list) else None
    if rc is None:
        f.append("receipt has no conflicts list")
        rc = []
    ids = set()
    for c in rc:
        if isinstance(c, str):
            ids.add(c)
            continue
        c = c if isinstance(c, dict) else {}
        ids.add(c.get("id"))
        if c.get("status") != CONFLICT_OPEN:
            f.append(f"conflict {c.get('id')!r} marked {c.get('status')!r}; only the user resolves conflicts")
    silent = sorted(set(gate_conflicts) - ids)
    if silent:
        f.append(f"conflicts detected by the gate but not surfaced in the receipt: {silent}")
    if rc and r.get("disposition") == "PASS":
        f.append("disposition PASS with open conflicts")
    status = "FAIL" if f else ("CONFLICT" if rc else "REVIEW_REQUIRED")
    rules["H7"] = _rule(status, f or [f"{len(rc)} conflicts surfaced"],
                        "gate-detected conflicts are listed; none resolved by an agent",
                        None if f or rc else "a person checks for conflicts the gate cannot detect")
    return rules


# ---- the gate --------------------------------------------------------------------------------------
def _major_minor(v):
    m = re.match(r"^cross-agent-sync/(\d+)\.(\d+)", str(v or ""))
    return m.groups() if m else None


def check_receipt(state, receipt, now=None, state_text=None, restricted_dir=None, expect_commit=None):
    now = now or datetime.now(timezone.utc)
    r = receipt if isinstance(receipt, dict) else {}
    op = r.get("operation")
    checks, gate_conflicts = [], []
    written = state                                    # as written (public edition may hold references)
    if restricted_dir is not None:
        state, res = resolve_state(written, restricted_dir)
    else:
        res = {"resolved": [], "missing": unresolved_refs(written), "tampered": []}
    pending_refs = unresolved_refs(state)

    # SYNC-01 state version, timestamp, Markdown/JSON consistency, shared-version identity
    f = [f"state self-check: {p}" for p in self_check(written, state_text)]
    f += [f"restricted evidence does not match its reference: {p}" for p in res["tampered"]]
    if written.get("repository"):
        repo = (written.get("repository") or {}).get("name")
        if r.get("repository") != repo:
            f.append(f"receipt repository {r.get('repository')!r} is not {repo!r}")
        if _major_minor(r.get("gate_version")) != _major_minor(GATE):
            f.append(f"receipt gate_version {r.get('gate_version')!r} is incompatible with {GATE!r}")
        rc = r.get("repo_commit")
        if not (isinstance(rc, str) and FULL_SHA.match(rc)):
            f.append("receipt repo_commit is not a pinned full commit SHA")
        if expect_commit is not None and rc != expect_commit:
            f.append(f"receipt was made at commit {rc!r}; the checked-out commit is {expect_commit!r}")
        rt_, st_ = parse_time(r.get("observed_at")), parse_time(written.get("as_of"))
        if rt_ and st_ and rt_ < st_:
            f.append("receipt is older than the state it cites (stale receipt)")
    if state_text is None:
        f.append("Markdown/JSON consistency not evaluated (state text not supplied)")
    if r.get("schema") != RECEIPT_SCHEMA:
        f.append("receipt schema is not sync-receipt/1")
    if op not in OPERATIONS:
        f.append(f"operation {op!r} unknown")
    if r.get("state_version") != state.get("version"):
        f.append(f"receipt cites state {r.get('state_version')!r}; current state is {state.get('version')!r}")
    if parse_time(r.get("observed_at")) is None:
        f.append("receipt observed_at missing or not an aware ISO time")
    tr = state.get("transition")
    if tr is not None:
        rt = r.get("state_transition") if isinstance(r.get("state_transition"), dict) else None
        want_changes = (tr.get("evidence_changes") or []) + (tr.get("dependent_changes") or []) + \
            (tr.get("bookkeeping_changes") or [])
        if rt is None:
            f.append("receipt does not cite the state transition")
        elif (rt.get("from"), rt.get("to")) != (tr.get("from"), tr.get("to")):
            f.append(f"receipt cites transition {rt.get('from')!r}->{rt.get('to')!r}; state has "
                     f"{tr.get('from')!r}->{tr.get('to')!r}")
        elif rt.get("changed_fields") != want_changes:
            f.append("receipt changed_fields differ from the state's recorded transition")
    prod_t = parse_time((state.get("production") or {}).get("observed_at"))
    stale = prod_t is None or now - prod_t > MAX_LIVE_AGE
    if f:
        checks.append(_check("SYNC-01", "FAIL", f))
    elif op in CHANGE_OPS and stale:
        checks.append(_check("SYNC-01", "BLOCKED", [f"production evidence from {state['production']['observed_at']} "
                                                    f"is older than {MAX_LIVE_AGE} for a {op} operation"]))
    else:
        checks.append(_check("SYNC-01", "PASS", [f"state v{state.get('version')} as of {state.get('as_of')}; "
                                                 "Markdown and JSON consistent"]))

    # SYNC-02 production vs target
    f = []
    sp, rp = state.get("production") or {}, r.get("production")
    if not isinstance(rp, dict):
        f.append("receipt has no production section")
        rp = {}
    if rp.get("status") != sp.get("status"):
        f.append(f"production status {rp.get('status')!r} conflicts with evidence {sp.get('status')!r}")
    unv = []
    for fn, want in (sp.get("functions") or {}).items():
        got = ((rp.get("functions") or {}).get(fn) or {}).get("code_sha256")
        w = want.get("code_sha256")
        if is_redacted(w):                              # never equal to anything: a reference is not a value
            if is_redacted(got) and (got.get("ref"), got.get("digest")) != (w.get("ref"), w.get("digest")):
                f.append(f"{fn}: production CodeSha256 reference conflicts with the state's reference")
            else:
                unv.append(f"{fn}: production CodeSha256 is RESTRICTED ({w.get('ref')}); not verified without "
                           "the restricted evidence")
        elif is_redacted(got):
            unv.append(f"{fn}: receipt gives only a reference for production CodeSha256; not verified")
        elif got != w:
            f.append(f"{fn}: production CodeSha256 {got!r} conflicts with the {sp.get('observed_at')} read-back")
    if (r.get("target") or {}).get("deployed") is not False:
        f.append("receipt does not state that the target is NOT deployed")
    if any("conflicts" in x for x in f):
        gate_conflicts.append("production-mismatch")
    checks.append(_check("SYNC-02", "FAIL" if f else ("UNVERIFIED" if unv else "PASS"),
                         f or unv or ["production M1 legacy, target M1.4 not deployed"]))

    # SYNC-03 evidence labels and freshness (shared with H6)
    rules = None                      # computed after all gate conflicts are known

    # SYNC-04 commit and tree identity
    computed, trees = tree_identity(state, r)
    claimed = r.get("tree_identity")
    f = []
    if claimed not in ("IDENTICAL", "DIFFERENT", "UNVERIFIED"):
        f.append("receipt tree_identity missing")
    elif claimed != computed:
        f.append(f"receipt says tree identity {claimed}; evidence supports {computed} "
                 "(different commit SHAs prove nothing without both full tree SHAs)")
    if computed == "DIFFERENT":
        gate_conflicts.append("tree-different")
    sync04 = _check("SYNC-04", "FAIL" if f else ("PASS" if computed == "IDENTICAL" else computed),
                    f or [f"trees known: {sorted(trees)}; identity {computed}"])

    # SYNC-05 migration scope
    want = (state.get("target") or {}).get("change_set_expected") or {}
    got = r.get("migration_scope") if isinstance(r.get("migration_scope"), dict) else {}
    f = []
    if not want:
        f.append("state has no expected change set")
    if sorted(got.get("preserve") or []) != sorted(want.get("preserve") or []) or len(want.get("preserve") or []) != 6:
        f.append("the six existing logical IDs are not exactly preserved")
    for lid, props in (want.get("modify") or {}).items():
        if sorted((got.get("modify") or {}).get(lid) or []) != sorted(props):
            f.append(f"{lid}: modify scope {sorted((got.get('modify') or {}).get(lid) or [])} differs from the full "
                     f"M1 -> M1.4 delta {sorted(props)}")
    if set(got.get("modify") or {}) != set(want.get("modify") or {}):
        f.append("modified resources differ from Parser and Wrapper")
    if sorted(got.get("add") or []) != sorted(want.get("add") or []):
        f.append("added resources differ from the two InvokeConfigs")
    sync05 = _check("SYNC-05", "FAIL" if f else "PASS", f or ["full M1 -> M1.4 migration scope"])

    # SYNC-06 quota and trigger safety
    conc = (sp.get("concurrency") or {})
    need = required_concurrency(state)
    sched = (sp.get("schedule") or {}).get("state")
    f, q_unv = [], []
    rb_date, rb = latest_quota_readback(state)
    if rb is not None:
        lim = rb.get("limit")
        if need is None:
            f.append("quota evidence incomplete (floor or reservations missing)")
        elif is_redacted(lim):
            q_unv.append(f"account limit read back {rb_date} is RESTRICTED ({lim.get('ref')}); meets_required="
                         f"{rb.get('meets_required')!r} is the read-back's label-{rb.get('label')} statement, not verified here")
        elif _is_int(lim):
            if rb.get("meets_required") is not (lim >= need):
                f.append(f"read-back {rb_date}: meets_required={rb.get('meets_required')!r} but limit {lim} vs required {need}")
        else:
            f.append(f"read-back {rb_date} has no usable limit")
        if rb.get("evidence_status") != "VERIFIED":
            q_unv.append(f"read-back {rb_date} evidence is {rb.get('evidence_status')!r} (private revision not yet published)")
    elif is_redacted(conc.get("limit")) and need is not None and prod_t is not None:
        q_unv.append(f"concurrency limit is RESTRICTED ({conc['limit'].get('ref')}); treated as blocked until resolved")
    elif need is None or not isinstance(conc.get("limit"), int) or prod_t is None:
        f.append("quota evidence incomplete (limit, floor, reservations or date missing)")
    blocked = quota_blocked(state)
    available = concurrency_available(state) if state.get("account_quota") is not None else None
    if available is not None and r.get("reserved_concurrency_availability") != \
            (state.get("account_quota") or {}).get("reserved_concurrency_availability"):
        f.append(f"receipt reserved_concurrency_availability={r.get('reserved_concurrency_availability')!r}; state says "
                 f"{(state.get('account_quota') or {}).get('reserved_concurrency_availability')!r}")
    if r.get("quota_blocked") is not blocked:
        f.append(f"receipt quota_blocked={r.get('quota_blocked')!r}; evidence: limit {conc.get('limit')} vs "
                 f"required {need} -> blocked={blocked}")
    if sched != "DISABLED" or r.get("schedule_state") != "DISABLED":
        f.append(f"schedule must be DISABLED (evidence {sched!r}, receipt {r.get('schedule_state')!r})")
    shown = _fmt((rb or {}).get("limit") if rb is not None else conc.get("limit"))
    if f:
        sync06 = _check("SYNC-06", "FAIL", f)
    elif (blocked or available is False) and op in CHANGE_OPS:
        why = [f"limit {shown} < required {need}"] if blocked else []
        why += ["reserved-concurrency availability not verified (no fresh unreserved read-back)"] if available is False else []
        sync06 = _check("SYNC-06", "BLOCKED", why + q_unv)
    elif q_unv:
        sync06 = _check("SYNC-06", "UNVERIFIED", q_unv + [f"receipt correctly reports quota_blocked={str(blocked).lower()}; "
                                                          "schedule DISABLED"])
    else:
        sync06 = _check("SYNC-06", "PASS", [f"deployment blocked={blocked} (limit {shown}, "
                                            f"required {need}); schedule DISABLED"])

    # SYNC-08 status vocabulary and test counts
    f = []
    if r.get("disposition") not in STATUSES:
        f.append(f"disposition {r.get('disposition')!r} not in {sorted(STATUSES)}")
    by_scope = {t.get("scope"): t for t in state.get("tests") or []}
    for t in r.get("tests") if isinstance(r.get("tests"), list) else []:
        s = by_scope.get(t.get("scope"))
        if s is None:
            f.append(f"test scope {t.get('scope')!r} has no evidence in the state")
            continue
        if t.get("passed") == s["passed"] + s["skipped"] and s["skipped"]:
            f.append(f"{t['scope']}: skipped tests counted as passed")
            gate_conflicts.append("test-count-mismatch")
        elif (t.get("passed"), t.get("skipped"), t.get("failed")) != (s["passed"], s["skipped"], s["failed"]):
            f.append(f"{t['scope']}: counts {t.get('passed')}/{t.get('skipped')}/{t.get('failed')} differ from the "
                     f"evidence {s['passed']}/{s['skipped']}/{s['failed']} (passed/skipped/failed)")
            gate_conflicts.append("test-count-mismatch")
    if not isinstance(r.get("tests"), list):
        f.append("receipt has no tests list")
    sync08 = _check("SYNC-08", "FAIL" if f else "PASS", f or ["vocabulary and test counts consistent"])

    # SYNC-10 actual workspace
    f = []
    ws = (r.get("workspace") or {}) if isinstance(r.get("workspace"), dict) else {}
    wid, agent = ws.get("id"), r.get("agent")
    if wid not in WORKSPACES:
        f.append(f"workspace {wid!r} not identified")
    elif agent in AGENT_WORKSPACES and wid not in AGENT_WORKSPACES[agent]:
        f.append(f"agent {agent!r} cannot be working in {wid!r}")
    if not ws.get("path"):
        f.append("workspace path missing")
    for m in r.get("files_modified") if isinstance(r.get("files_modified"), list) else []:
        mw, path = (m or {}).get("workspace"), str((m or {}).get("path") or "")
        if mw != wid:
            f.append(f"file {path!r} claimed modified in {mw!r}, but the receipt's workspace is {wid!r}")
        if wid != "owner-windows" and re.match(r"^[A-Za-z]:\\", path):
            f.append(f"{wid!r} agent claims a change to a Windows path {path!r}")
    if not isinstance(r.get("files_modified"), list):
        f.append("receipt has no files_modified list")
    sync10 = _check("SYNC-10", "FAIL" if f else "PASS", f or [f"workspace {wid} ({ws.get('path')})"])

    # H1..H7, then the SYNC checks that share their logic (03 = H6, 07 = H1 + H5, 09 = H7)
    rcons = r.get("constraints") if isinstance(r.get("constraints"), list) else []
    if _constraint_texts(rcons) != _constraint_texts(state.get("constraints")):
        gate_conflicts.append("constraints-mismatch")
    rules = handoff_rules(state, r, gate_conflicts)
    h1, h5, h6, h7 = rules["H1"], rules["H5"], rules["H6"], rules["H7"]
    sync03 = _check("SYNC-03", h6["status"] if h6["status"] in ("PASS", "UNVERIFIED") else "FAIL", h6["findings"])
    s07 = "NOT_AUTHORIZED" if h5["status"] == "NOT_AUTHORIZED" else (
        "FAIL" if "FAIL" in (h1["status"], h5["status"]) else "PASS")
    sync07 = _check("SYNC-07", s07, h1["findings"] + h5["findings"])
    s09 = "FAIL" if (h7["status"] == "FAIL" or not r.get("next_action") or
                     rules["H3"]["status"] == "FAIL") else ("CONFLICT" if h7["status"] == "CONFLICT" else "PASS")
    sync09 = _check("SYNC-09", s09, h7["findings"] + ([] if r.get("next_action") else ["no next action"]))
    checks += [sync03, sync04, sync05, sync06, sync07, sync08, sync09, sync10]
    checks.sort(key=lambda c: c["id"])

    # ---- verdicts -----------------------------------------------------------------------------------
    rstat = [v["status"] for v in rules.values()]
    if any(s in ("FAIL", "NOT_AUTHORIZED") for s in rstat):
        handoff = "FAIL"
    elif "CONFLICT" in rstat:
        handoff = "CONFLICT"
    elif "REVIEW_REQUIRED" in rstat or "UNVERIFIED" in rstat:
        handoff = "REVIEW_REQUIRED"
    else:
        handoff = "PASS"

    cstat = [c["status"] for c in checks]
    critical_u = [u.get("id") for u in state.get("unverified") or [] if isinstance(u, dict) and op in (u.get("critical_for") or [])]
    noncrit_u = [u for u in _unverified_ids(state) if u not in critical_u]
    if any(s in ("FAIL", "NOT_AUTHORIZED") for s in cstat):
        sync = "FAIL"
    elif critical_u or (op in CHANGE_OPS and (sync03["status"] == "UNVERIFIED" or sync04["status"] != "PASS"
                                              or pending_refs)):
        sync = "INCOMPLETE"
    elif noncrit_u or "UNVERIFIED" in cstat:
        sync = "COMPLETE_WITH_UNVERIFIED"
    else:
        sync = "COMPLETE"

    blockers = list(state.get("blockers") or [])
    if op in CHANGE_OPS:
        dr_block = blockers + [f"unverified:{u}" for u in critical_u] + \
            (["restricted-evidence-unverified"] if pending_refs else [])
        if any(c["id"] == "SYNC-01" and c["status"] == "BLOCKED" for c in checks):
            dr_block.append("stale-production-evidence")
        # Non-critical unverified items (critical_for excludes this operation) are reported, not blocking;
        # anything critical already made sync INCOMPLETE and is listed in dr_block.
        ready = (not dr_block and sync in ("COMPLETE", "COMPLETE_WITH_UNVERIFIED")
                 and handoff in ("PASS", "REVIEW_REQUIRED"))
        dr = {"status": "READY_FOR_OWNER_DECISION" if ready else "BLOCKED", "blockers": dr_block}
    else:
        dr = {"status": "NOT_EVALUATED", "blockers": blockers,
              "reason": f"operation {op!r} is not a change-set or deployment operation"}

    auth = {"status": "NOT_GRANTED_BY_THIS_GATE",
            "owner_grant_recorded_in_state": sorted(set((state.get("authorization") or {}).get("granted") or [])),
            "rejected_claims": h5["findings"] if h5["status"] == "NOT_AUTHORIZED" else [],
            "requires_user_authorization": ((r.get("next_action") or {}) if isinstance(r.get("next_action"), dict)
                                            else {}).get("requires_user_authorization")}

    if handoff == "FAIL" or sync == "FAIL":
        overall = "FAIL"
    elif op in CHANGE_OPS and dr["status"] != "READY_FOR_OWNER_DECISION":
        overall = "BLOCKED"
    elif handoff == "CONFLICT" or sync == "INCOMPLETE":
        overall = "PENDING"
    elif handoff == "REVIEW_REQUIRED":
        overall = "REVIEW_REQUIRED"
    else:
        overall = "PASS"
    return {"gate": GATE, "result": overall, "operation": op,
            "restricted_evidence": {"resolved": res["resolved"], "unresolved": pending_refs,
                                    "tampered": res["tampered"]},
            "handoff_validation": {"status": handoff, "rules": rules},
            "synchronization": {"status": sync, "unverified_critical": critical_u, "unverified_noncritical": noncrit_u},
            "deployment_readiness": dr,
            "authorization": auth,
            "deployment_ready": dr["status"] == "READY_FOR_OWNER_DECISION",
            "state_version": written.get("version"), "checks": checks,
            "note": "No result of this gate authorizes anything. READY_FOR_OWNER_DECISION means the evidence "
                    "is complete enough for the owner to decide; the owner still authorizes each step."}


# ---- CLI -------------------------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("self-check")
    s.add_argument("--state", required=True)
    s.add_argument("--public", action="store_true", help="also run the public-disclosure check on the state file")
    s.add_argument("--policy")
    s.add_argument("--receipts", help="directory that must hold a receipt citing the current state version")
    c = sub.add_parser("check")
    c.add_argument("--state", required=True)
    c.add_argument("--receipt", required=True)
    c.add_argument("--now")
    c.add_argument("--restricted")
    c.add_argument("--expect-commit")
    pc = sub.add_parser("public-check")
    pc.add_argument("--file", action="append", required=True)
    pc.add_argument("--state")
    pc.add_argument("--policy")
    pc.add_argument("--restricted")
    vr = sub.add_parser("verify-restricted")
    vr.add_argument("--state", required=True)
    vr.add_argument("--restricted", required=True)
    ve = sub.add_parser("verify-evidence")
    ve.add_argument("--state", required=True)
    ve.add_argument("--evidence-dir")
    ve.add_argument("--evidence-commit")
    ve.add_argument("--operation", default="docs", choices=sorted(OPERATIONS))
    ve.add_argument("--now")
    rd = sub.add_parser("redact")
    rd.add_argument("--state", required=True, help="full state JSON")
    rd.add_argument("--policy")
    rd.add_argument("--out-json", required=True)
    rd.add_argument("--out-restricted", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "redact":
            policy = load_policy(args.policy)
            full = json.loads(Path(args.state).read_text(encoding="utf-8"))
            pub, evs = redact_state(full, policy)
            d = Path(args.out_restricted) / "evidence"
            d.mkdir(parents=True, exist_ok=True)
            for ev in evs:
                (d / f"{ev['id']}.json").write_text(json.dumps(ev, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            Path(args.out_json).write_text(json.dumps(pub, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            out = {"result": "PASS", "redacted": [ev["path"] for ev in evs]}
        elif args.cmd == "public-check":
            policy = load_policy(args.policy)
            st = read_state(args.state)[0] if args.state else None
            vals = restricted_values(args.restricted) if args.restricted else set()
            problems = {}
            for fp in args.file:
                try:
                    t = Path(fp).read_text(encoding="utf-8")
                except OSError:
                    raise InputError(f"cannot read {fp}") from None
                own = load_state_text(t) if BLOCK.search(t) else None
                # a state file: classify every field; anything else: pattern and literal scans only
                pr = public_check(t, policy, own, vals) if own else \
                    public_check(t, policy, st, vals, classify_fields=False)
                if pr:
                    problems[fp] = pr
            out = {"result": "FAIL" if problems else "PASS", "files": len(args.file), "problems": problems,
                   "literal_scan": "restricted values compared" if vals else "pattern scan only (no restricted record)"}
        elif args.cmd == "verify-evidence":
            state = read_state(args.state)[0]
            now = parse_time(args.now) if args.now else None
            if args.now and now is None:
                raise InputError("--now is not an aware ISO time")
            out = verify_evidence(state, args.evidence_dir, args.evidence_commit, args.operation, now)
        elif args.cmd == "verify-restricted":
            state = read_state(args.state)[0]
            problems = verify_restricted(state, args.restricted)
            pend = restricted_pending(state, args.restricted)
            newer = restricted_newer(state, args.restricted)
            out = {"result": "FAIL" if problems else "UNVERIFIED" if newer else "PENDING" if pend else "PASS",
                   "problems": problems, "pending_evidence": pend, "evidence_in_newer_revision": newer}
        elif args.cmd == "self-check":
            state, text = read_state(args.state)
            problems = self_check(state, text)
            if args.public:
                problems += public_check(text, load_policy(args.policy), state)
            if args.receipts is not None:
                cited = []
                for f in sorted(Path(args.receipts).glob("*.json")):
                    try:
                        cited.append(json.loads(f.read_text(encoding="utf-8")).get("state_version"))
                    except (OSError, json.JSONDecodeError):
                        problems.append(f"unreadable receipt {f.name}")
                if state.get("version") not in cited:
                    problems.append(f"no receipt cites the current state version {state.get('version')!r}")
            out = {"result": "FAIL" if problems else "PASS", "state_version": state.get("version"), "problems": problems}
        else:
            state, text = read_state(args.state)
            try:
                receipt = json.loads(Path(args.receipt).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raise InputError("cannot read receipt JSON") from None
            now = parse_time(args.now) if args.now else None
            if args.now and now is None:
                raise InputError("--now is not an aware ISO time")
            out = check_receipt(state, receipt, now, text, args.restricted, args.expect_commit)
    except InputError as e:
        json.dump({"result": "FAIL", "error": str(e)}, sys.stdout, indent=2)
        print()
        return 2
    json.dump(out, sys.stdout, indent=2, ensure_ascii=False)
    print()
    return 0 if out["result"] in ("PASS", "REVIEW_REQUIRED") else 1


if __name__ == "__main__":
    sys.exit(main())
