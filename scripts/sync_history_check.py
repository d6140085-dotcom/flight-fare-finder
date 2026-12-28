"""Pre-publication history check for the public repository (read-only git; no network, no writes).

    python3 -I -B scripts/sync_history_check.py --state docs/PROJECT-STATE.md --base <public main SHA> --head <branch>
                                                [--restricted <private evidence checkout>]

A clean working tree is not enough: this checks every commit that would be published, i.e. every
commit in base..head (all ancestors of head not already in base):

  H-ANC  no commit SHA is in publication.forbidden_ancestors (restricted history, duplicate IaC commit)
  H-PID  no commit has the patch-id of a forbidden restricted commit (catches re-applied patches)
  H-MSG  commit messages pass the public pattern scan. Only here, lines of the message's final trailer
         block that fully match policy commit_trailer_exceptions (the Claude-Session link) are left out
         of the RESTRICTED pattern scan; SECRET patterns and H-LIT still see the whole message (policy 1.3)
  H-ADD  every added line in every diff passes the public pattern scan
  H-LIT  with --restricted: no restricted evidence value in any message or added line (strings anywhere;
         integer quota values as whole numbers on lines with quota wording, gate 0.5.2)

Exit 0 = PASS, 1 = FAIL, 2 = unreadable input or git error (fail closed).
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sync_gate as g  # noqa: E402

FULL = re.compile(r"^[0-9a-f]{40}$")


def git(repo, *args, stdin=None):
    p = subprocess.run(["git", "-C", str(repo), *args], input=stdin, capture_output=True)
    if p.returncode != 0:
        raise g.InputError(f"git {args[0]} failed")
    return p.stdout


def patch_id(repo, commit):
    out = git(repo, "patch-id", "--stable", stdin=git(repo, "show", "--format=", commit)).decode()
    return out.split()[0] if out.strip() else None


def check(repo, state, base, head, restricted_vals=(), policy=None):
    policy = policy or g.load_policy()
    pub = state.get("publication") or {}
    forbidden = {x["commit"]: x for x in pub.get("forbidden_ancestors") or []}
    bad_pids = {x["patch_id"]: x for x in pub.get("forbidden_ancestors") or [] if x.get("patch_id")}
    if not forbidden:
        raise g.InputError("state lists no publication.forbidden_ancestors (refusing to check without them)")
    base_sha = git(repo, "rev-parse", "--verify", f"{base}^{{commit}}").decode().strip()
    head_sha = git(repo, "rev-parse", "--verify", f"{head}^{{commit}}").decode().strip()
    commits = git(repo, "rev-list", "--reverse", f"{base_sha}..{head_sha}").decode().split()
    problems, per = [], []
    for c in commits:
        found = []
        if c in forbidden:
            found.append(f"H-ANC forbidden ancestor ({forbidden[c].get('reason')})")
        pid = patch_id(repo, c)
        if pid and pid in bad_pids and c not in forbidden:
            found.append(f"H-PID same patch as forbidden {bad_pids[pid]['commit'][:12]} ({bad_pids[pid].get('reason')})")
        msg = git(repo, "log", "-1", "--format=%B", c).decode("utf-8", "replace")
        diff = git(repo, "show", "--format=", "--unified=0", c).decode("utf-8", "replace")
        added = "\n".join(ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        msg_scan, exempt = g.strip_validated_trailers(msg, policy)
        secret_only = {"secret_patterns": policy.get("secret_patterns") or []}
        for label, text, scan in (("H-MSG", msg, msg_scan), ("H-ADD", added, added)):
            for p in g.public_check(scan, policy, state, (), classify_fields=False):
                found.append(f"{label} {p}")
            for p in g.public_check(text, secret_only, None, (), classify_fields=False):
                found.append(f"{label} {p}")
            for v in restricted_vals:
                if g.literal_hit(text, v):
                    found.append(f"H-LIT {label[2:]} contains a restricted evidence value "
                                 + (f"({v[:4]}…)" if isinstance(v, str) else "(a quota integer next to quota wording)"))
        found = list(dict.fromkeys(found))
        per.append({"commit": c, "patch_id": pid, "validated_trailers_exempted": exempt, "problems": found})
        problems += [f"{c[:12]}: {x}" for x in found]
    return {"check": "sync-history", "result": "FAIL" if problems else "PASS", "base": base_sha, "head": head_sha,
            "commits_checked": len(commits), "literal_scan": bool(restricted_vals), "problems": problems, "commits": per}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--state", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--restricted")
    a = ap.parse_args(argv)
    try:
        state = g.read_state(a.state)[0]
        vals = g.restricted_values(a.restricted) if a.restricted else set()
        out = check(a.repo, state, a.base, a.head, vals)
    except g.InputError as e:
        print(json.dumps({"check": "sync-history", "result": "FAIL", "error": str(e)}, indent=2))
        return 2
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
