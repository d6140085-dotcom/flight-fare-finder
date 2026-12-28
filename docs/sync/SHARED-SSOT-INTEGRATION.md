# Shared SSOT repository integration (Stage 4Q-4H-4) — design for review

Status: architecture **APPROVED** (Stage 4Q-4H-5, owner-relayed). Private evidence repository created and
Q0 merged by the owner; public SSOT v0.6 pins it (Stage 4Q-4H-9A, local, PENDING review). Earlier text below
is the Stage 4Q-4H-4 design as reviewed.

Current status (Stage 4Q-4H-12B, 2026-12-28): **PR A MERGED** — public PR #46 (IaC commit `d91354a…`)
merged as `325ac750804779c1cf5174a3427fdf4e64e5ba84` (tree `dac92eee…`), GitHub Actions CI PASS. **PR B
LOCAL_PREPARED** — one Public SSOT v0.7 commit on `325ac75…`, base `main`; push, PR and merge NOT
AUTHORIZED. §4 below is the original plan; its step 1 is done.

Original status (Stage 4Q-4H-4): **PROPOSED**, prepared on a local branch. Nothing here has been pushed, and nothing here
authorizes a push, a PR, a merge, a store or any AWS action. ChatGPT reviews this design before any
GitHub remote write is authorized (T12).

## 1. Public disclosure risk report

The repository `d6140085-dotcom/flight-fare-finder` is **public**. The field-by-field
classification is machine-readable in [`disclosure-policy.json`](./disclosure-policy.json); the
checker fails on any state field it does not classify (UNKNOWN).

| Item | Class | Where it was | Public edition |
|---|---|---|---|
| AWS account ID | RESTRICTED | state JSON, prose, receipts, test fixtures | reference `EV-ACCOUNT`; not a credential, and older public files on `main` already contain it, but no new occurrences are added |
| IAM role names, policy SIDs, the two `Null` conditions | PUBLIC_SAFE | prose | kept: they are in the public builders already |
| IAM simulator results, live policy read-back | RESTRICTED | (summary only) | summary kept ("6/6 PASS"), detail stays in the restricted record |
| S3 bucket name | RESTRICTED (contains the account ID) | state, prose | reference `EV-ARTIFACT-BUCKET` |
| S3 object key, artifact SHA-256, artifact CodeSha256, ZIP size | PUBLIC_SAFE | state, prose | kept: reproducible from the public commit |
| S3 VersionId | RESTRICTED | state, prose, key dates, receipts | reference `EV-ARTIFACT-VERSION-ID` |
| Production Lambda CodeSha256 (live) | RESTRICTED (runtime attestation) | state, prose, receipts, tests | references `EV-PRODUCTION-FUNCTIONS-…-CODE-SHA256` |
| Production handler, runtime, memory, timeout, role, logical IDs | PUBLIC_SAFE | state, prose | kept: defined by the public M1 template |
| Account concurrency values | RESTRICTED (live quota) | state, prose, receipts | references; the public state keeps only `blocked = true` |
| Stack last-update timestamp | RESTRICTED | prose | removed from the public prose; in the restricted record |
| Owner Windows user path | RESTRICTED (personal environment detail) | prose, gate doc script | removed; the script takes `-Repo` |
| Git commit and tree SHAs (incl. Windows `d91354a…`) | PUBLIC_SAFE | state, prose | kept |
| Deployment manifests, rollback information | RESTRICTED | none yet | future items go to the restricted record only |
| Security findings | fixed findings PUBLIC_SAFE; open operational gaps summarized only | prose | summaries kept (U-list), details restricted |
| Personal data | none found besides the Windows user path | — | removed |
| API keys, tokens, credentials | SECRET | **none found** in state, receipts, docs or tests (pattern scan) | never stored anywhere in the sync files |

The previous local branch `docs/stage4q-4h-sync-gate` (`0c85d5e`, `ff1b55d`, `33c17f9`) contains
the RESTRICTED values in its **history**, not only in its latest commit. Redacting a later commit
would not help, so that branch must never be pushed to this repository. It stays as part of the
restricted record. Its history is not rewritten.

## 2. Recommended SSOT architecture (two layers)

| Layer | Location | Content | Who reads it |
|---|---|---|---|
| Shared repository state (public edition) | `docs/PROJECT-STATE.md` on a reviewed branch of this repository | goals, milestones, non-sensitive architecture, production vs target, blockers, next confirmed action, evidence **references** with salted digests, pinned Git refs, gate version | anyone; ChatGPT and Claude via the repository |
| Restricted evidence | outside this repository (see §3) | evidence files behind each reference, full previous states, historical receipts, runtime attestations, IAM snapshots, S3 integrity evidence, rollback manifests | owner; agents only with the owner's grant |

The two layers are bound by `restricted_record.manifest_sha256`, which the public state pins.
`sync_gate.py verify-restricted` checks:
- the manifest digest;
- every file listed in the manifest;
- that every historical receipt is present;
- that every reference's evidence file exists and matches its digest, id and path.

A reference is **never** treated as equal to, or as verification of, the value it stands for.

## 3. Restricted evidence handling plan (nothing created)

- **Now:** the restricted record exists as a local folder in the Claude cloud workspace and as a
  copy for the owner. It holds the manifest, the evidence files, the full v0.4 state, the full v0.5
  JSON and the three historical receipts. Its manifest digest is pinned in the public state.
- **Proposed store (U10, owner decision):** a **private** GitHub repository, for example
  `flight-fare-finder-evidence`, readable by the owner and, when the owner grants it, by the ChatGPT
  GitHub connector and by Claude through an added repository. The shape is the same as now:
  `manifest.json`, `evidence/EV-*.json`, `history/`. Use branch protection and no CI with secrets.
- **Alternatives:**
  - An S3 bucket with SSE-KMS, versioning and Object Lock. Strong integrity, but ChatGPT cannot
    read it without a new integration.
  - Owner-held local storage only. The least sharing, and the most manual work.
- **Rules:** never put SECRET material in either layer; add new runtime evidence only to the
  restricted layer; and update the public reference (a new salt gives a new digest) in the same
  reviewed change.

## 4. Git integration plan (non-destructive)

Current relationships (all full SHAs are in `git_refs` of the state):

```
main / origin/main ........... 7e9322a  (artifact source commit; unchanged)
 ├─ 5c5c288  Claude 4Q-4C IaC  (tree dac92eee…)  ┐ same tree, different commits
 └─ d91354a  Windows 4Q-4C IaC (tree dac92eee…)  ┘ (git am), owner-verified
       ├─ docs/stage4q-4h-sync-gate (Claude only): 0c85d5e → ff1b55d → 33c17f9   RESTRICTED history, never push
       └─ docs/shared-ssot-public  (Claude): one commit on 5c5c288 with the public edition only
```

Plan:

1. **PR A (IaC, separate decision):** the owner pushes `fix/stage4q-4c-iac-security` at
   **`d91354a`** (tree `dac92eee…`) and opens a PR to `main`. Use the Windows commit, not
   `5c5c288`, so that only one 4Q-4C commit exists remotely.
2. **Public edition on top of the owner's commit:** on Windows, create a new branch from `d91354a`
   and apply the single public-edition patch (`git am`). The result must have **exactly the tree of
   Claude's `docs/shared-ssot-public` commit**. Its SHA is given in the handoff report, because a
   file cannot contain the hash of the tree it is part of. The gate doc §I script checks it with
   `-Commit <new commit> -Want <that tree> -Parent d91354a870ab9072e6a46b843e65d0fe6a9b9f05`.
3. **PR B (shared SSOT):** stacked on PR A (base `fix/stage4q-4c-iac-security`, or `main` after
   PR A is merged). It contains only `docs/PROJECT-STATE.md`, `docs/CROSS-AGENT-SYNC-GATE.md`,
   `docs/sync/*`, `docs/sync-receipts/<public receipt>`, `scripts/sync_gate.py` and
   `scripts/test_sync_gate.py`.
4. **Never:** push `docs/stage4q-4h-sync-gate` or any of `0c85d5e`, `ff1b55d`, `33c17f9`; rewrite
   history; force-push; or modify `main` directly.
5. **No assumption about Windows:** the owner's Windows repository is not assumed to contain any
   4Q-4H commit (U9). Step 2 starts from `d91354a` alone.

## 5. CI integration plan (Stage 4Q-4H-9A: implemented as one step in the `python` job; see `.github/workflows/ci.yml`)

Minimal addition to the existing `python` job in `.github/workflows/ci.yml`, after "Full Python
suite". It needs no new actions (it reuses the pinned `actions/checkout` and `actions/setup-python`),
no secrets, no OIDC and no new permissions (`contents: read` stays):

```yaml
      - name: Sync gate (offline, public edition)
        run: |
          python -I -B scripts/test_sync_gate.py
          python -I -B scripts/sync_gate.py self-check --state docs/PROJECT-STATE.md --public --receipts docs/sync-receipts
          python -I -B scripts/sync_gate.py public-check --state docs/PROJECT-STATE.md \
            --file docs/PROJECT-STATE.md --file docs/CROSS-AGENT-SYNC-GATE.md \
            --file docs/sync/disclosure-policy.json --file docs/sync/SHARED-SSOT-INTEGRATION.md \
            --file scripts/sync_gate.py --file scripts/test_sync_gate.py \
            $(ls docs/sync-receipts/*.json | sed 's/^/--file /')
```

In CI the tests that need the restricted record are **SKIPPED** (it is not there). They are reported
as skipped, never as passed. The literal restricted-value scan runs only where the restricted
record is available (owner or agent with access); CI runs the pattern scan.

## 6. Shared version verification procedure (both agents, independently)

1. **Repository identity:** `git remote get-url origin` names `d6140085-dotcom/flight-fare-finder`,
   and the state's `repository.name` says the same.
2. **Branch and commit:** `git rev-parse HEAD` gives a full SHA, which is passed as
   `--expect-commit`. The receipt's `repo_commit` must equal it, otherwise **FAIL (different commits)**.
3. **Versions:** the state `version`, `gate_version` (= the checker's `GATE`) and receipt
   `schema`/`gate_version` must be compatible, otherwise **FAIL (incompatible schema or gate)**.
4. **Receipts:** `self-check --receipts docs/sync-receipts` requires a receipt citing the current state
   version, otherwise **FAIL (missing receipt)**. A receipt citing another version fails SYNC-01
   (**stale SSOT or stale receipt**), and so does one older than the state's `as_of`.
5. **Freshness:** production evidence older than 24 h makes change-set and deployment operations
   **BLOCKED**. Documentation handoffs report it but are not blocked.
6. **Production evidence:** a different value, or a different reference, from the state is a
   **CONFLICT** (H7 must list it). A reference alone stays **UNVERIFIED**.
7. **Authorization:** any authorization claim in a handoff is **NOT_AUTHORIZED** (H5). The gate's
   `authorization` verdict is always `NOT_GRANTED_BY_THIS_GATE`.

Each agent runs steps 1–7 on its own checkout and reports the four verdicts. Agreement on the
same `repo_commit`, state version and gate version is what "synchronized" means. Nothing in the
procedure is an authorization.
