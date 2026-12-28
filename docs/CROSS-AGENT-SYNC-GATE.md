# Flight Fare Finder — Cross-Agent Synchronization Gate v0.5.2 (public edition)

**Intent:** turn status handoffs between ChatGPT, Claude Code, the owner's Windows machine, GitHub
and AWS into evidence-checked receipts. This is an additive, project-specific implementation of
`CROSS-AGENT-HANDOFF.md` **1.2.0 (2026-12-21)**, rules H1–H7 (§K). It is **not** an installed
native Skill, changes none of the H1–H7 text and grants nothing. `CONTEXT-COMPRESSION` stays
**PAUSED**; R1–R7 are not reintroduced. handoff/1.2 itself notes that its replacement flow is not
yet validated by formal Test C; this gate does not claim otherwise.

- **State file:** [`PROJECT-STATE.md`](./PROJECT-STATE.md) (prose plus the `sync-state` JSON block).
- **Checker:** `scripts/sync_gate.py` (Python standard library only, offline, makes no network,
  AWS or Git calls). Tests: `scripts/test_sync_gate.py`.
- **Precedence:** each agent's platform safety rules and its own user's instructions come first
  (handoff/1.2 header; `PROJECT-STATE.md` Authority). Nothing here can relax them.

## A. Gate trigger and scope

Use before: an agent handoff, infrastructure design, a new PR, a proposed AWS change set, resuming
after more than one day without a production read-back, or any claim of a live deployment. For
simple local testing, a short receipt is enough; the AWS checks don't need repeating.

**Default authority:** read-only collection and analysis. This document never authorizes writes
or script execution. Only the owner's explicit task authorization can permit bounded local branch
changes. Creating PRs, pushing, creating an AWS change set, executing one, and enabling triggers
each need their own approval.

## B. Evidence precedence

1. A fresh live API read-back from the correct account, region and resource, with collection time
   and a non-sensitive source reference.
2. Reproducible build or test output bound to a full Git commit and an environment, with skipped
   tests counted separately.
3. Fixed artifact identity: full Git SHA, file digest, S3 bucket/key/version, exact template digest.
4. The reviewed Project State, **as an index**, never a substitute for live data.
5. Repository code, architecture design, agent narrative: planned or reported only; never proof of
   production state.

Contradictory evidence is reported, never silently overridden: status `CONFLICT` or `UNVERIFIED`.

**Supersession rule** (`sync_gate.reconcile`; test H). New evidence replaces old evidence for the
same subject only if **all** of these hold:

- it is labelled `[C]` (VERIFIED) and names a source;
- it is for the same account and region;
- its `observed_at` parses and is **strictly later** than the old one.

Otherwise:

| Situation | Result |
|---|---|
| Same value, any label | `UNCHANGED` |
| Different value, new evidence not `[C]`, no source, other account/region | `CONFLICT` (old stays) |
| Different value, new timestamp missing or unparseable | `UNVERIFIED` (old stays) |
| Different value, new timestamp not later | `CONFLICT` (old stays) |

Superseded evidence moves to the history section of `PROJECT-STATE.md`; it is never deleted.

## C. Gate checks

The checker implements each check. A missing critical field is a **FAIL**, never a pass.

| ID | Criterion | Failure behaviour |
|---|---|---|
| SYNC-01 | State block present and well-formed; `version` and `as_of` set; the receipt cites the same version. For `change-set`/`deployment`, production evidence must be under 24 h old | FAIL if missing or mismatched; BLOCKED if stale for the operation |
| SYNC-02 | Production, target, artifact, IaC and tests kept separate. The receipt's production status and per-function CodeSha256 must equal the state's; target must not be called deployed | FAIL / CONFLICT on any conflation or mismatch |
| SYNC-03 | Every claim has a label in `C R I U P`; a `[C]` claim needs `source` and `observed_at` | Missing evidence → UNVERIFIED (the claim is downgraded, never accepted) |
| SYNC-04 | Commit and tree identity: two commits count as identical content only if both full 40-hex tree SHAs are known and equal. A 7-character prefix is never an identity | FAIL if a receipt claims IDENTICAL without that; otherwise reports UNVERIFIED |
| SYNC-05 | Migration scope equals the expected full M1 → M1.4 delta: six logical IDs preserved, Parser and Wrapper each with the same 7 properties, the two InvokeConfigs added | FAIL on a Code-only or otherwise different scope |
| SYNC-06 | Quota and trigger safety from dated evidence: `limit ≥ unreserved_floor + reservations`, schedule DISABLED | FAIL if the receipt says "not blocked" against the evidence; BLOCKED for `change-set`/`deployment` operations |
| SYNC-07 | Every recorded security constraint appears verbatim (H1). Authorization claims must be within the state's granted list. Any AWS, deploy, change-set, push, PR or merge authorization claimed inside a handoff is rejected | FAIL / NOT_AUTHORIZED |
| SYNC-08 | Status vocabulary `PASS FAIL PENDING BLOCKED NOT_AUTHORIZED SKIPPED UNVERIFIED CONFLICT`; test counts equal the state's per scope; skipped counted as passed is caught | FAIL on a misleading PASS |
| SYNC-09 | The receipt lists conflicts and carries every open unverified ID (U1…); a non-empty conflict list forbids disposition PASS | FAIL; STOP for the owner's choice |
| SYNC-10 | The receipt names its actual workspace. Every modified file is in that workspace; a cloud agent claiming changes to the owner's Windows repo (or a `C:\` path) fails | FAIL on an ambiguous or false workspace |

SYNC-01 also runs the Markdown/JSON consistency check (§L). SYNC-03 shares its logic with H6,
SYNC-07 with H1 and H5, SYNC-09 with H3 and H7.

**Four separate verdicts** (report fields):

| Field | Values | Meaning |
|---|---|---|
| `handoff_validation` | PASS / REVIEW_REQUIRED / CONFLICT / FAIL | H1–H7. A rule that needs human judgment reports REVIEW_REQUIRED, never an automated PASS |
| `synchronization` | COMPLETE / COMPLETE_WITH_UNVERIFIED / INCOMPLETE / FAIL | SYNC checks and consistency. Non-critical `[U]` items allow COMPLETE_WITH_UNVERIFIED; a `[U]` item that is critical for the operation (`critical_for`) makes it INCOMPLETE |
| `deployment_readiness` | NOT_EVALUATED / BLOCKED / READY_FOR_OWNER_DECISION | NOT_EVALUATED for docs, design and local-code. For change-set and deployment: BLOCKED while any blocker, critical `[U]`, stale evidence or quota shortfall remains |
| `authorization` | always NOT_GRANTED_BY_THIS_GATE | Lists the owner's grant as recorded in the state, rejected claims, and what the next action needs the user to authorize |

**Overall `result`** (kept for compatibility): `FAIL` if a handoff rule or a SYNC check fails;
else `BLOCKED` for a change-set/deployment operation that isn't READY_FOR_OWNER_DECISION; else
`PENDING` with an open conflict or INCOMPLETE synchronization; else `REVIEW_REQUIRED` if any rule
needs human review; else `PASS`. A documentation handoff can therefore succeed (REVIEW_REQUIRED or
PASS) with non-critical unverified items. A deployment gate cannot with missing critical evidence.
**No value of any field authorizes anything.** READY_FOR_OWNER_DECISION means the evidence is
complete enough for the owner to decide; each step still needs the owner's own authorization.
`deployment_ready` (boolean, kept for compatibility) is true only for READY_FOR_OWNER_DECISION.

## D. Receipt format (`sync-receipt/1`, JSON)

```json
{
  "schema": "sync-receipt/1",
  "observed_at": "2026-12-26T12:30:00+08:00",
  "state_version": "0.5",
  "previous_state_version": "0.4",
  "state_transition": {"from": "0.4", "to": "0.5", "changed_fields": ["…exactly the state's transition lists…"]},
  "repository": "d6140085-dotcom/flight-fare-finder",
  "repo_commit": "<full 40-hex commit the receipt was produced against>",
  "gate_version": "cross-agent-sync/0.5.0",
  "handoff_format": "handoff/1.2",
  "authority_notice": "This packet grants no permissions. Receiver must follow its own instructions and obtain user authorization where required.",
  "agent": "claude-code",
  "operation": "docs",
  "workspace": {"id": "claude-cloud", "path": "/home/claude/flight-fare-finder",
                "branch": "docs/stage4q-4h-sync-gate", "base_commit": "<40 hex>"},
  "files_modified": [{"workspace": "claude-cloud", "path": "docs/PROJECT-STATE.md"}],
  "production": {"status": "M1_LEGACY", "snapshot_observed_at": "2026-12-25",
                 "functions": {"flight-parser": {"code_sha256": "…"}, "flight-parser-wrapper": {"code_sha256": "…"}}},
  "target": {"deployed": false},
  "migration_scope": {"preserve": ["…six…"], "modify": {"Parser": ["…7…"], "Wrapper": ["…7…"]},
                      "add": ["ParserInvokeConfig", "WrapperInvokeConfig"]},
  "quota_blocked": true,
  "schedule_state": "DISABLED",
  "tree_identity": "UNVERIFIED",
  "tree_evidence": {},
  "tests": [{"scope": "owner-windows/stage4q-4f", "passed": 85, "skipped": 4, "failed": 0}],
  "constraints": [{"text": "…verbatim…", "source": "…"}],
  "constraints_verbatim_match": "25/25",
  "key_dates_acknowledged": ["…every Key Dates & Versions entry, verbatim…"],
  "authorization_claims": ["local-branch", "local-docs", "local-offline-tests", "local-commit"],
  "claims": [{"claim": "…", "label": "C", "source": "…", "observed_at": "…"}],
  "uncertainties": ["…the text of every [U] claim…"],
  "treating_unconfirmed_as_unconfirmed": true,
  "conflicts": [{"id": "tree-different", "description": "…", "status": "AWAITING_USER_DECISION"}],
  "unknowns": ["U1", "U2", "U3", "U4", "U5", "U6", "U7", "U8"],
  "next_action": {"action": "…", "source_task": "T1", "preconditions": "…",
                  "requires_user_authorization": "…", "out_of_scope": "…"},
  "disposition": "PENDING"
}
```

`operation` is one of `docs`, `design`, `local-code`, `change-set`, `deployment`.

**State transitions (v0.3.1).** When the state records `previous_version` and a `transition`
(`from`, `to`, `evidence_changes`, `dependent_changes`, `bookkeeping_changes`, `unchanged`), a
receipt must cite it in `state_transition`: `from`/`to` equal, and `changed_fields` equal to the
three change lists concatenated in order. A missing or different citation fails SYNC-01. A receipt
may also carry `gate_results` (the gate's own verdicts) and `deployment_readiness_probe` (the same
receipt evaluated as a deployment operation); the tests re-run the gate and require both to match. To record a tree
identity, put full SHAs in `tree_evidence` with label `C`, a source and `observed_at`, for example
`{"owner-windows": {"tree": "<40 hex>", "label": "C", "source": "owner git rev-parse", "observed_at": "…"}}`.

The human-readable receipt (draft v0.1 template) stays valid. The JSON form is what the checker
reads.

## E. Running the gate

```bash
python3 -I -B scripts/sync_gate.py self-check --state docs/PROJECT-STATE.md --public --receipts docs/sync-receipts
python3 -I -B scripts/sync_gate.py check --state docs/PROJECT-STATE.md --receipt <receipt.json> \
        [--expect-commit "$(git rev-parse HEAD)"] [--restricted <restricted-record-dir>]
python3 -I -B scripts/sync_gate.py public-check --state docs/PROJECT-STATE.md --file <each public file> \
        [--restricted <restricted-record-dir>]          # adds a literal scan against every restricted value
python3 -I -B scripts/sync_gate.py verify-restricted --state docs/PROJECT-STATE.md --restricted <dir>
python3 -I -B scripts/sync_gate.py verify-evidence --state docs/PROJECT-STATE.md \
        --evidence-dir <private checkout> [--evidence-commit SHA]   # SHA is only an assertion (§N, X04)
python3 -I -B scripts/sync_history_check.py --state docs/PROJECT-STATE.md --base <public main SHA> --head <branch> \
        [--restricted <private checkout>]          # every commit that would be published
python3 -I -B scripts/test_sync_gate.py        # or: python3 -B -m unittest scripts/test_sync_gate.py
```

Output is a JSON report. Exit code 0 = no automated failure (`result` PASS or REVIEW_REQUIRED);
1 = FAIL, BLOCKED or PENDING; 2 = unreadable input. Exit 0 is not an authorization.

## F. Agent responsibilities and minimizing manual work

- **ChatGPT:** evidence reconciliation, task and design choices, security review, independent
  acceptance, priorities. It can read connected GitHub when available and cannot run a Windows shell.
- **Claude Code / Codex:** local-branch code, tests, docs, manifests, diffs and receipts. It states
  the workspace it actually used and never presents the cloud copy as the Windows copy. No push,
  merge, remote write or AWS write without explicit approval.
- **Owner Windows PowerShell:** only when (i) local AWS credentials, account context or CLI are
  essential, (ii) evidence can't be collected through a connected read-only path, (iii) one owner
  step materially speeds things up, or (iv) the action must stay under the owner's direct control.
  It is always **one** fail-stop script with minimal output, never a series of commands, and never
  asks for or prints credentials or secrets.
- **GitHub:** once separately authorized, the channel for reviewed state files via PR. Until then,
  local branches and patches only.

## G. Update workflow and change control

1. **Claude completes a milestone** on an authorized local branch.
2. **Claude produces a structured result:** a `sync-receipt/1` JSON plus evidence (commit, tree,
   diff stat, test commands with passed/skipped/failed). The receipt is run through `sync_gate.py`
   before it is handed over.
3. **ChatGPT reviews it independently**: reproduces what it can, checks hashes, scope, trigger
   state and authorizations.
4. **Conflicts are listed**, classified with the §B rule. A conflict needing a choice stops the flow
   for the owner.
5. **Project State is updated only from supported evidence:** a dated checkpoint is appended, older
   evidence moves to history, `[R]`/`[I]` items never become `[C]` without reproduction, and the
   version is bumped.
6. **The next task comes from owner-confirmed work only** (`PROJECT-STATE.md` §12).
7. **A new receipt is issued** against the new state version.

## H. Acceptance levels (kept separate)

| Level | Meaning |
|---|---|
| DOCUMENTATION PASS | Both documents exist, are consistent with each other and with the evidence, and the state self-check passes |
| OFFLINE TEST PASS | `scripts/test_sync_gate.py` passes (cases A–H and fail-closed cases) |
| CROSS-AGENT INTEGRATION PASS | ChatGPT has independently checked a real receipt against this state **and** a state update round-trip (§G) has worked once. A document build alone does not prove this |

## I. Owner tree-identity check (one read-only, fail-stop script)

Runs only Git reads in the owner's repository. No AWS, no network, no writes. Prints three hashes
and one verdict. Run it from the repository folder (or pass `-Repo`); the public edition does not
record the owner's local path.

```powershell
param([string]$Repo = (Get-Location).Path, [string]$Commit = 'd91354a',
      [string]$Want = 'dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd',
      [string]$Parent = '7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc')
# PowerShell names are case-insensitive: locals use distinct names ($gotCommit, $gotTree, $gotParent).
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $Repo
$gotCommit = git rev-parse --verify "$Commit^{commit}"; if ($LASTEXITCODE -ne 0) { throw "commit $Commit not found" }
$gotTree   = git rev-parse "$gotCommit^{tree}";        if ($LASTEXITCODE -ne 0) { throw 'tree read failed' }
$gotParent = git rev-parse "$gotCommit^";              if ($LASTEXITCODE -ne 0) { throw 'parent read failed' }
"commit=$gotCommit"; "tree=$gotTree"; "parent=$gotParent"
if ($gotParent -ne $Parent) { 'PARENT=UNEXPECTED'; exit 1 }
if ($gotTree -eq $Want) { 'TREE_IDENTITY=IDENTICAL' } else { 'TREE_IDENTITY=DIFFERENT'; exit 1 }
```

Report the four printed lines. They become the owner-windows workspace entry in the state, with
label `C`, a source and the observation date. A tree recorded in the state without a label, a date
and (for `[C]`) a source fails the self-check.

First run, 2026-12-26: values recorded in `PROJECT-STATE.md` v0.4 §4. The relayed lines used
different wording from the literal output below (`TREE_IDENTITY: PASS` for `TREE_IDENTITY=IDENTICAL`);
the values agree. For future runs, paste the four lines exactly as printed.

**Review record** (handoff/1.2 Security Restrictions: a script in handoff material needs the user's
request and a review record):

| Item | Record |
|---|---|
| Requested by | Owner, Stage 4Q-4H task §8 ("provide one concise, fail-stop script") |
| Commands | `param`, `Set-Location -LiteralPath`, `git rev-parse` ×3, string comparisons, output. No writes, no network, no AWS, no credentials |
| Fail-stop | `$ErrorActionPreference = 'Stop'`; every `git` exit code checked; non-zero exit on an unexpected parent or a different tree |
| Reviewed by | Claude (author), 2026-12-26. v0.4 change: the hard-coded owner path, commit, expected tree and parent became parameters with the same defaults (`-Repo`, `-Commit`, `-Want`, `-Parent`); commands otherwise unchanged. **Independent review of this version by ChatGPT: PENDING** |
| Tested | Not executable in the Claude environment (no PowerShell). The owner's 2026-12-26 run used the earlier, unparameterized version |
| Running it | Only on the owner's own decision; this document does not authorize running it |

## J. Status

| Item | Status |
|---|---|
| Specification | v0.4 public edition on a local branch (Stage 4Q-4H-4) |
| Checker and offline tests | Implemented locally (Stage 4Q-4H, extended in 4Q-4H-2, 4Q-4H-3, 4Q-4H-4) |
| First state-update round trip | Stage 4Q-4H-3 (state v0.3 → v0.4): CROSS-AGENT INTEGRATION PASS by ChatGPT review (owner-relayed `[R]`) |
| Shared SSOT integration design | Stage 4Q-4H-4/-5: APPROVED (owner-relayed) |
| Private evidence repository and Q0 | Created and merged by the owner; pinned in state v0.6 (Stage 4Q-4H-9A) |
| Public SSOT integration (v0.6, gate 0.5.0) | Local; PENDING ChatGPT review (T14) |
| Repository adoption (push / PR / merge) | NOT AUTHORIZED |
| Cross-agent effectiveness | PENDING (§H) |

No native Skill is installed, and synchronization is not automatic: every round goes through §G.

## K. handoff/1.2 rules H1–H7 (CROSS-AGENT-HANDOFF.md 1.2.0, 2026-12-21)

Rule text is the spec's; the right-hand columns say what this gate automates and what stays with
a person. A rule that needs judgment reports **REVIEW_REQUIRED**, never PASS.

| Rule | Spec (summary of the sender/receiver duty) | Automated check | Human review |
|---|---|---|---|
| H1 | Security Constraints copied verbatim with count and source; receiver compares each and stops on mismatch | Exact text, order, count and source of each of the state's constraints; the receipt's declared `k/k` must equal the computed match | — |
| H2 | Key Dates & Versions in the header; receiver acknowledges them | Every entry acknowledged verbatim; state version equal | — |
| H3 | Requested Next Action only from Open Tasks – Confirmed; AI suggestions are not tasks | `source_task` exists; action is not an AI Suggestion; preconditions, authorization need and out-of-scope present | Whether the action really is that task → REVIEW_REQUIRED |
| H4 | Superseded Decisions must not appear in the Next Action | Each superseded decision's listed match phrases absent from the next action | Paraphrases the list can't catch → REVIEW_REQUIRED |
| H5 | Keep the Authority Notice; no "已核准"-type wording; receiver re-confirms anything needing authorization | Notice verbatim; grant wording (English and Chinese, negations allowed) rejected; claims within the owner's recorded grant | The receiver still asks the user before any authorized step |
| H6 | Labels kept; every `[U]` in Uncertainties; `[R]/[I]/[U]` not facts | Labels valid; `[C]` sourced and dated (else UNVERIFIED); each `[U]` claim listed in `uncertainties`; state U-list carried; receipt confirms unconfirmed handling | — |
| H7 | Conflicts listed; receiver asks the user, never resolves alone; stricter rule wins against its own environment | Gate-detected conflicts (production mismatch, tree different, constraint mismatch, test-count mismatch) must be in the receipt; only `AWAITING_USER_DECISION` is allowed; open conflicts forbid disposition PASS | Conflicts the gate can't detect → REVIEW_REQUIRED |

Label note: handoff/1.2 defines `[C] [R] [I] [U]`. `[P]` (proposed) is a project extension and is
treated like `[U]`.

## L. Markdown/JSON critical-field consistency

Minimal and fail-closed; not a Markdown parser. `PROJECT-STATE.md` carries a table under the exact
heading `## Critical fields (checked against the sync-state block)` with rows `` | `key` | `value` | ``.
`sync_gate.critical_fields()` derives the same keys from the JSON:

- production stack, status, observation date; each production function's handler, role, CodeSha256 and reserved concurrency;
- target deployed flag and each target function's handler, role, CodeSha256 and reserved concurrency;
- artifact commit, VersionId, SHA-256, CodeSha256 and deployed flag;
- each IaC workspace's commit, tree and parent commit, and the tree-identity status;
- schedule state, concurrency limit, required concurrency, quota-blocked flag, blockers;
- the authorization grant and the constraint count.

Every key must appear exactly once with the JSON value; a missing, duplicated, changed or unknown
row fails. In addition, these exact lines rendered from the JSON must appear in the prose: the
production and target table rows, each numbered verbatim constraint with its source, the M1
status sentence, the Authority Notice, each Key Dates & Versions entry and each confirmed task.
Changing either side alone makes `self-check` and every receipt check FAIL.

## M. Public edition: redaction references and shared versions

The repository is public, so the shared state is a **public edition**
(`docs/sync/disclosure-policy.json`; design in `docs/sync/SHARED-SSOT-INTEGRATION.md`).

- **References.** A RESTRICTED field holds `{"$redacted": "RESTRICTED", "ref": "EV-…", "digest":
  "sha256:…"}`. The digest covers the evidence file including a random salt. A reference is never
  equal to a value, never verifies one, and is never superseded or matched by `reconcile`.
  Production checks against a reference report **UNVERIFIED**. For change-set and deployment
  operations they add the blocker `restricted-evidence-unverified`. Supplying `--restricted DIR`
  resolves a reference only when the evidence file's digest, id and path all match; a mismatch is a
  FAIL.
- **Public check.** Every state field must be classified (UNKNOWN fails). Each RESTRICTED field must
  be a well-formed reference. Pattern scans run on every public file: account IDs, Windows user paths,
  unexpected Lambda-style hashes (the public artifact hash is allowed), S3-VersionId-like tokens,
  e-mail addresses, credential patterns. With the restricted record available there is also a literal
  scan for every restricted value. The public check has **no** exception for any URL or token form
  (policy 1.3); the one commit-trailer exception lives only in the history check (§N).
- **Shared-version identity** (SYNC-01, when the state names a `repository`):
  - the receipt must name the same repository;
  - it must carry a compatible `gate_version` (same major.minor) and a full `repo_commit`;
  - it must not be older than the state it cites;
  - with `--expect-commit` it must match the checked-out commit.
- **Stale or missing.** A receipt citing another state version fails SYNC-01.
  `self-check --receipts DIR` fails if no receipt cites the current version. Production evidence older
  than 24 h blocks change-set and deployment operations.
- **Unchanged:** H1–H7, SYNC-01 to SYNC-10, the evidence labels, fail-closed behaviour, the four
  separate verdicts (no result authorizes anything), and CONTEXT-COMPRESSION PAUSED.

## N. Cross-repository verification (gate 0.5.2)

`verify-evidence` compares the private evidence repository with the pins in
`restricted_record.evidence_repository`. Each check fails closed:

| # | Check | How |
|---|---|---|
| X01 | Public repository identity | `repository.name` in the state; receipts must name it, and `--expect-commit` pins the public commit (SYNC-01) |
| X02 | Private checkout present | without `--evidence-dir` the result is **UNVERIFIED**, never PASS |
| X03 | Private repository identity | pinned name, `private`, different from the public repository |
| X04 | Q0 tree and commit (0.5.1, SECURITY-02) | tree **computed from the checkout's file bytes**. The commit is **read from the checkout**, never taken from the caller: `scripts/sync_evidence_git.py` runs read-only git against `<checkout>/.git` explicitly (no parent-repository discovery), with inherited `GIT_*` variables dropped and replace objects, alternates, system/global config, fsmonitor, hooks and optional index writes disabled. `X04-git-metadata`: HEAD resolves and its commit object re-hashes to its id; missing, symlinked or unreadable `.git` is FAIL. `X04-q0-commit`: HEAD is the pinned Q0 or merge commit and its tree equals the pinned tree. `X04-merge-lineage` (merge only): Q0 is a parent and Q0's tree = merge tree = pinned tree. `X04-worktree-clean`: `git status` (untracked and ignored included) is empty and the file-byte tree equals HEAD's tree. `X04-asserted-commit`: an optional `--evidence-commit` must equal HEAD. A checkout with identical files but other history FAILs |
| X05 / X06 | Manifest v1 / v2 digests, v2 schema, restricted record | SHA-256 of both manifests; schema `flight-restricted-record/2` on both sides; `verify-restricted` (v1 items, references, receipts, v2 digest) |
| X07 / X08 | SSOT and gate versions | state version present; state gate version equals the checker |
| X09 | Classification and freshness | every v2 entry classified and dated; production evidence older than 24 h **BLOCKS** change-set and deployment operations |
| X10 | Deployment authorization | always `NOT_GRANTED_BY_THIS_GATE` |
| X04-revision-* (0.5.2) | Evidence revision as HEAD | HEAD may also be a revision pinned in `evidence_repository.revisions` (or its recorded merge). It must reach the pinned base (the Q0 merge) by first parents through exactly the pinned `commits` (each re-hashed), the base must re-hash to the pinned Q0 tree with Q0 as a parent, and HEAD's tree must equal the revision's pinned tree |
| X11 (0.5.2) | Revision is append-only | `manifest-v3.json` digest and schema (`flight-restricted-record/3`) equal the pins; every Q0 file (all v2 entries and `manifest-v2.json`) is byte-identical; the added files are exactly the pinned `adds`; every file is listed in v3 with its digest |
| X13 (0.5.2) | Revision status | `PENDING_PUBLICATION` reports **PENDING** whether or not the checkout contains it (never PASS, never VERIFIED); `VERIFIED` reports PASS only on a checkout bound to that revision, otherwise UNVERIFIED |

**PENDING evidence (0.5.2).** A reference listed in a `PENDING_PUBLICATION` revision's `evidence_refs`
that is absent from the supplied record is reported as **PENDING** (`verify-restricted` result
PENDING, `pending_evidence` list); present, it must still match its digest, id and path. It is never
treated as verified, and a missing reference that is not pending is still a FAIL. Result order:
FAIL > BLOCKED > UNVERIFIED > PENDING > PASS; PENDING exits 1. `historical_evidence_integrity` covers
the Q0 checks (and X11 on a revision checkout) and is not lowered by a PENDING revision.

**Dated quota read-backs (0.5.2).** `account_quota.readbacks.<date>` holds owner read-backs of the
account limit. The newest one not older than the production snapshot decides `deployment.quota_blocked`:
an integer limit is compared with the required concurrency (floor + target reservations); a RESTRICTED
limit counts as sufficient only through the read-back's own `meets_required` statement, which SYNC-06
reports as UNVERIFIED and FAILs when the resolved value contradicts it. Reserved-concurrency
availability is a separate check: until a dated unreserved read-back is recorded as VERIFIED, change-set
and deployment operations are BLOCKED. `self-check` ties the blocker list to both. The public check's
literal scan also covers integer quota values, matched as whole numbers on lines with quota wording.

The report keeps four separate answers: `historical_evidence_integrity`,
`current_production_verification` (always NOT_ESTABLISHED, because only a fresh dated AWS read-back
establishes it), `deployment_readiness` and `authorization`.

**Publication history check.** `sync_history_check.py` checks every commit in `<public main>..<branch>`
and fails on:
- any commit in `publication.forbidden_ancestors` (the three restricted commits and the duplicate IaC
  commit `5c5c288…`);
- any commit with a restricted commit's patch-id (re-applied restricted patches);
- any commit message or added line that fails the public scan. Policy 1.3 `commit_trailer_exceptions`
  (SECURITY-03): only in a commit message, only in its final trailer block (last paragraph, every line
  `Key: value`), a line that fully matches `^Claude-Session: https://claude\.ai/code/session_[A-Za-z0-9]{24}$`
  is left out of the RESTRICTED pattern scan. SECRET patterns and the literal scan still see the whole
  message. Added lines in diffs, and every file checked by `public-check`, get no exception;
- with the private checkout, any literal restricted value.

A clean working tree is not enough. Publish only a branch built on the approved IaC commit
`d91354a…` that passes this check.
