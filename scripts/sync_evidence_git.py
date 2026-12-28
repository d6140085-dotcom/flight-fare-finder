"""Read-only, hardened git identity of a private evidence checkout (Stage 4Q-4H-9B, SECURITY-02).

Used by sync_gate.verify_evidence. The commit is established from the checkout itself, never taken
from the caller:

  * git is pointed at <checkout>/.git explicitly (no discovery of a parent repository); a missing,
    symlinked or unreadable .git fails closed;
  * inherited GIT_* variables are dropped; replace objects, system and global config, optional index
    writes, fsmonitor and hooks are disabled, so the checkout's own config cannot run a program;
  * the commit must be in the checkout's own object store (no alternates, inherited or configured);
  * the HEAD commit object (and Q0's, for a merge) is re-hashed here from its raw bytes and must hash to
    its id, so a hand-written HEAD or a replace ref cannot impersonate an approved commit.

No network, no writes.
"""
import hashlib
import os
import re
import subprocess
from pathlib import Path

_HEX40 = re.compile(r"^[0-9a-f]{40}$")


class GitIdentityError(Exception):
    """The checkout's commit cannot be established: callers must fail closed."""


_GIT_HARDEN = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false",
               "-c", "core.quotePath=true"]


def _git_env():
    """Environment for git on an untrusted checkout: no inherited GIT_* redirection, no replace objects,
    no system/global config, no optional index writes, no prompts."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    return env


def _git_ro(checkout, *args):
    """Read-only git against <checkout>/.git explicitly (never a parent repository found by discovery)."""
    d = Path(checkout)
    cmd = ["git", f"--git-dir={d / '.git'}", f"--work-tree={d}", *_GIT_HARDEN, *args]
    try:
        p = subprocess.run(cmd, capture_output=True, env=_git_env(), timeout=60)
    except (OSError, subprocess.SubprocessError):
        raise GitIdentityError("git is not available or did not finish") from None
    if p.returncode != 0:
        raise GitIdentityError(f"git {args[0]} failed on the evidence checkout")
    return p.stdout


def raw_commit(checkout, sha):
    """(tree, parents) of commit `sha`, after re-hashing its raw bytes: the object must BE `sha`."""
    if not _HEX40.match(sha or ""):
        raise GitIdentityError(f"not a full SHA-1 commit id: {sha!r}")
    if _git_ro(checkout, "cat-file", "-t", sha).strip() != b"commit":
        raise GitIdentityError(f"{sha[:12]} is not a commit object")
    body = _git_ro(checkout, "cat-file", "commit", sha)
    if hashlib.sha1(b"commit %d\0" % len(body) + body).hexdigest() != sha:
        raise GitIdentityError(f"commit object {sha[:12]} does not hash to its id")
    head, _, _ = body.partition(b"\n\n")
    tree, parents = None, []
    for ln in head.split(b"\n"):
        if ln.startswith(b"tree ") and tree is None:
            tree = ln[5:].decode()
        elif ln.startswith(b"parent "):
            parents.append(ln[7:].decode())
    if not _HEX40.match(tree or ""):
        raise GitIdentityError(f"commit {sha[:12]} names no tree")
    return tree, parents


def checkout_identity(checkout):
    """What the checkout actually is, established with read-only git (fails closed with GitIdentityError):
    HEAD commit (re-hashed), its tree and parents, git's own tree for HEAD, and the status lines."""
    d = Path(checkout)
    gd = d / ".git"
    if gd.is_symlink() or not gd.is_dir():
        raise GitIdentityError("evidence checkout has no .git directory (git metadata missing)")
    if (gd / "objects" / "info" / "alternates").exists():
        raise GitIdentityError("evidence checkout borrows objects from another repository (objects/info/alternates)")
    head = _git_ro(d, "rev-parse", "--verify", "--end-of-options", "HEAD^{commit}").decode().strip()
    tree, parents = raw_commit(d, head)
    git_tree = _git_ro(d, "rev-parse", "--verify", "--end-of-options", f"{head}^{{tree}}").decode().strip()
    status = _git_ro(d, "status", "--porcelain=v1", "--untracked-files=all", "--ignored=traditional",
                     "--no-renames").decode("utf-8", "replace").splitlines()
    return {"head": head, "tree": tree, "git_tree": git_tree, "parents": parents, "status": status}
