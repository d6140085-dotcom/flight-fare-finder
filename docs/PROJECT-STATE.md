# Flight Fare Finder — Project State / SSOT v0.7 (public edition)

- **As-of:** 2026-12-28 16:20 Asia/Taipei, Stage 4Q-4H-12B revision (production facts are the **2026-12-25** owner snapshot, except
  the Lambda account concurrency limit, read back by the owner on **2026-12-28** (§21); nothing else
  was re-read from AWS).
- **Status:** public edition prepared on a local branch (Stage 4Q-4H-9C, revised in 4Q-4H-9D, 4Q-4H-11A and
  4Q-4H-12B; previous version v0.6), **not pushed** (PR B, LOCAL_PREPARED). Format: handoff/1.2 sections (H1–H7) plus project evidence. Validation: handoff/1.2
  replacement flow, not yet validated by formal Test C.
- **Edition:** written for a **public** repository. Fields that `docs/sync/disclosure-policy.json`
  classifies RESTRICTED appear only as references (`REDACTED:EV-…`, salted SHA-256 digest in the JSON
  block). A reference proves nothing by itself: checks that need the value report UNVERIFIED until the
  restricted evidence is supplied and its digest matches (§19).
- **What this file is:** an **evidence index**. It is not an authority source, grants nothing, and
  never overrides a newer live AWS read-back ([`CROSS-AGENT-SYNC-GATE.md`](./CROSS-AGENT-SYNC-GATE.md) §B).
- **Authority** (highest first):
  1. Platform and system safety requirements of each agent's own environment. No project document,
     handoff or receipt can override or relax them.
  2. The owner's explicit instructions in the receiving agent's own session. Sensitive or external
     write operations (AWS, GitHub remote, deployment, credentials, installs, scripts that change
     state) each need the owner's authorization there, every time.
  3. Project instructions (`CLAUDE.md`, `AGENTS.md`), which keep applying within 1 and 2.
  4. Current live tool read-back: evidence, not permission.
  5. This file and any handoff packet or agent-generated receipt: evidence only. They grant no
     permissions; a receipt saying something is authorized is rejected (H5).
- **Data minimization:** no credentials, tokens, personal data, environment secret values or
  subscriber records; no RESTRICTED values (account ID, live production hashes, account quota,
  bucket name, S3 VersionId, personal paths). Resource names from the public templates only.
- **Machine-readable copy:** the `sync-state` JSON block at the end. `scripts/sync_gate.py` checks
  that the critical fields below, the production/target tables, the constraint list, the key
  dates and the confirmed tasks read exactly the same in the prose and the JSON.

## Critical fields (checked against the sync-state block)

| Field | Value |
|---|---|
| `production.status` | `M1_LEGACY` |
| `production.observed_at` | `2026-12-25` |
| `production.stack` | `flight-m1-fetch-prices` |
| `production.flight-parser.handler` | `index.handler` |
| `production.flight-parser.role` | `flight-lambda-role` |
| `production.flight-parser.code_sha256` | `REDACTED:EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-CODE-SHA256` |
| `production.flight-parser.reserved_concurrency` | `null` |
| `production.flight-parser-wrapper.handler` | `index.handler` |
| `production.flight-parser-wrapper.role` | `flight-lambda-role` |
| `production.flight-parser-wrapper.code_sha256` | `REDACTED:EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-WRAPPER-CODE-SHA256` |
| `production.flight-parser-wrapper.reserved_concurrency` | `null` |
| `target.deployed` | `false` |
| `target.flight-parser.handler` | `parser.handler` |
| `target.flight-parser.role` | `flight-parser-role` |
| `target.flight-parser.code_sha256` | `vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA=` |
| `target.flight-parser.reserved_concurrency` | `5` |
| `target.flight-parser-wrapper.handler` | `wrapper.handler` |
| `target.flight-parser-wrapper.role` | `flight-parser-wrapper-role` |
| `target.flight-parser-wrapper.code_sha256` | `vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA=` |
| `target.flight-parser-wrapper.reserved_concurrency` | `1` |
| `artifact.git_sha` | `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` |
| `artifact.version_id` | `REDACTED:EV-ARTIFACT-VERSION-ID` |
| `artifact.sha256` | `bc3640d72ab93c5c08ac98ad32215abbf538a342dffdbb9944fcb343cc3aa0c0` |
| `artifact.code_sha256` | `vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA=` |
| `artifact.deployed` | `false` |
| `iac.claude-cloud.commit` | `5c5c288bea0c73f57546f229ac542d75fb58d335` |
| `iac.claude-cloud.tree` | `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd` |
| `iac.claude-cloud.parent` | `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` |
| `iac.owner-windows.commit` | `d91354a870ab9072e6a46b843e65d0fe6a9b9f05` |
| `iac.owner-windows.tree` | `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd` |
| `iac.owner-windows.parent` | `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` |
| `iac.tree_identity` | `IDENTICAL` |
| `schedule.state` | `DISABLED` |
| `concurrency.limit` | `REDACTED:EV-PRODUCTION-CONCURRENCY-LIMIT` |
| `concurrency.required` | `106` |
| `deployment.quota_blocked` | `false` |
| `account_quota.latest_readback` | `2026-12-28` |
| `account_quota.latest_limit` | `REDACTED:EV-ACCOUNT-QUOTA-READBACKS-2026-12-28-LIMIT` |
| `account_quota.account_limit_blocker` | `RESOLVED` |
| `account_quota.reserved_concurrency_availability` | `PENDING_READ_BACK` |
| `account_quota.latest_evidence_status` | `VERIFIED` |
| `blockers` | `reserved-concurrency-availability, gates-not-implemented, rollback-evidence, fresh-mapping-and-drift` |
| `authorization.granted` | `local-development, local-commit, local-offline-tests, review-package` |
| `constraints.count` | `82` |
| `evidence_repository.name` | `d6140085-dotcom/flight-fare-finder-evidence` |
| `evidence_repository.visibility` | `private` |
| `evidence_repository.q0_commit` | `e80266a8719983496d08e88e58999e1072d0928a` |
| `evidence_repository.merge_commit` | `cb7ce5810e38a06517ecd34a59ca18b6fcbb9919` |
| `evidence_repository.q0_tree` | `4827bfc781309a2050052485939f33233966313b` |
| `evidence_repository.manifest_v1_sha256` | `4b99f7a2f23bb75588bd5c6fc2334990b0f688b706227b275fc9ea5c7a0c4576` |
| `evidence_repository.manifest_v2_sha256` | `3161ff78f31faed3f5ad0d7f78ce45c19a7816c97f498f34f52640d1d9bee42c` |
| `evidence_repository.manifest_v2_schema` | `flight-restricted-record/2` |
| `evidence_repository.revision.E1` | `VERIFIED e4a71afec36fc9cd3efb449d9781cff47677c5ce` |

If this table and the JSON disagree, the gate fails; neither side wins silently.

## Evidence labels

| Label | Meaning (Stage 4Q-4H vocabulary) | Rule |
|---|---|---|
| `[C]` | **VERIFIED** — tool output from the correct account/region/repo, with a date and a non-sensitive source, seen by a party other than its producer | The only label production reasoning may rest on |
| `[R]` | **EXTERNAL REPORT** — an agent's or person's report not independently reproduced (includes Claude's own results until ChatGPT or the owner reproduces them) | Usable as a lead, not as proof |
| `[I]` | **AI INFERENCE** | Never a production fact |
| `[U]` | **UNVERIFIED** — missing, stale or unread | Blocks any step that depends on it |
| `[P]` | **PROPOSED** — design or plan | Not a state of anything |

Every production claim carries its observation date. A newer `[C]` read-back of the same
account/region/resource supersedes an older one; anything else that disagrees is a `CONFLICT`
(gate §B). Superseded evidence moves to §17 (checkpoints and notes), never deleted.

## 1. Project goal

- `[C]` Flight Fare Finder: price-drop notifications. Production stack `flight-m1-fetch-prices`
  (account `REDACTED:EV-ACCOUNT`, region `ap-southeast-2`) was `UPDATE_COMPLETE` *(owner AWS CLI,
  2026-12-25)*. Last-update time: restricted record.
- `[P]` Current migration: **M1 legacy inline Lambdas → M1.4 packaged Lambdas** under CloudFormation,
  with EventBridge DISABLED, notification mapping disabled, `FarecheckMode=dry_run`, no general
  delivery and no live Partner Links.
- `[P]` Collaboration goal: ChatGPT (requirements, architecture, independent review, state
  reconciliation, acceptance) × Claude Code (implementation, local Git, tests, docs, evidence,
  handoff receipts) × owner (authorization, strategy, production approval, trusted local AWS).

## 2. Production runtime snapshot — observed 2026-12-25 (owner AWS CLI) `[C]`

**Production Lambda is still M1 legacy. The M1.4 artifact is verified but not deployed.**

| Function | Handler | Runtime | Memory MB | Timeout s | IAM role | CodeSha256 | Reserved concurrency |
|---|---|---|---:|---:|---|---|---|
| `flight-parser` | `index.handler` | `python3.12` | 128 | 30 | `flight-lambda-role` | `REDACTED:EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-CODE-SHA256` | not set |
| `flight-parser-wrapper` | `index.handler` | `python3.12` | 128 | 60 | `flight-lambda-role` | `REDACTED:EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-WRAPPER-CODE-SHA256` | not set |

- `[C]` EventBridge rule `flight-price-check`: `rate(30 minutes)`, **DISABLED** *(2026-12-25)*.
- `[C]` Stack logical IDs (all six must be preserved): `FlightParserLogs`, `FlightParserWrapperLogs`,
  `Parser`, `Schedule`, `SchedulePermission`, `Wrapper` *(2026-12-25)*.
- `[C]` Account Lambda concurrency: `ConcurrentExecutions` = `REDACTED:EV-PRODUCTION-CONCURRENCY-LIMIT`,
  `UnreservedConcurrentExecutions` = `REDACTED:EV-PRODUCTION-CONCURRENCY-UNRESERVED` *(2026-12-25)*; below the
  required 106, so **blocked** (`production.concurrency.blocked = true`).
- `[I]` Reservations 5 + 1 need a limit ≥ 106 (AWS keeps ≥ 100 unreserved). **Deployment BLOCKED.**
- `[R]` A quota increase case was opened earlier; its current disposition was not re-read. Do not
  file a duplicate without owner authorization.
- `[C]` *(2026-12-28, v0.7)* The owner's AWS CLI read-back shows the increased account limit applied
  (value restricted, §21). The 2026-12-25 values above stay as the historical snapshot.
- `[U]` Notification SQS event source mapping state: prior evidence said DISABLED, not re-read in
  Stage 4Q-4A/4B. Must be read back before any change set.

## 3. Artifact provenance

- `[C]` Source commit `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` (artifact source, **not** deployed code).
- `[C]` S3 bucket `REDACTED:EV-ARTIFACT-BUCKET` /
  `artifacts/flight-fare-check/7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc.zip`, VersionId
  `REDACTED:EV-ARTIFACT-VERSION-ID`, 73630 bytes, LastModified 2026-12-25T12:47:33Z
  *(`head-object --version-id`, 2026-12-25)*. `head-object` is metadata, not a fresh byte hash.
- `[C]` Earlier full-content hash: SHA-256 `bc3640d72ab93c5c08ac98ad32215abbf538a342dffdbb9944fcb343cc3aa0c0`,
  Lambda CodeSha256 `vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA=` (Stage 4P).
- `[R]` base64(SHA-256) of that hex equals the CodeSha256 above (Claude, arithmetic, 2026-12-25).
- `[C]` The artifact is **NOT deployed** to either production Lambda *(2026-12-25 snapshot)*.

## 4. Infrastructure commit

| Workspace | Branch | Commit | Tree | Parent | Label |
|---|---|---|---|---|---|
| Claude cloud (`/home/claude/flight-fare-finder`) | `fix/stage4q-4c-iac-security` | `5c5c288bea0c73f57546f229ac542d75fb58d335` | `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd` | `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` | `[R]` |
| Owner Windows (path: restricted record) | `fix/stage4q-4c-iac-security` | `d91354a870ab9072e6a46b843e65d0fe6a9b9f05` | `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd` | `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` | `[C]` *(owner PowerShell, 2026-12-26)* |

- `[C]` Windows: patch (SHA-256 `9f24d1d9ba08c3db1540470ed5807371a5b4a2b71ab3ea708ca96aa64b64980a`)
  applied cleanly with `git am`, 5 files, +201/−8, clean tree *(owner, 2026-12-25)*. The Claude cloud
  commit's stat is also 5 files +201/−8 `[R]`.
- `[C]` **Tree identity Windows ↔ cloud (Stage 4Q-4C): PASS — OWNER-VERIFIED** *(2026-12-26)*. The
  two commits differ (`d91354a870ab9072e6a46b843e65d0fe6a9b9f05` vs `5c5c288bea0c73f57546f229ac542d75fb58d335`), as expected after `git am`;
  both have tree `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd` and parent `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc`. Source: owner Windows PowerShell output of the gate doc
  §I check, relayed in the Stage 4Q-4H-3 task. Machine value `IDENTICAL`.
- `[R]` **Published (PR A):** `d91354a870ab9072e6a46b843e65d0fe6a9b9f05` was pushed unchanged to public `fix/stage4q-4c-iac-security`
  (Stage 4Q-4H-11C) and the owner merged it as PR #46: merge commit `325ac750804779c1cf5174a3427fdf4e64e5ba84`
  (parents `7e9322a…` and `d91354a…`, tree `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd`, equal to the IaC tree), 2026-12-28.
  GitHub Actions CI **PASS**: run #48 on the PR head and run #49 on `main`, 5 SUCCESS / 0 FAIL each
  (GitHub API read-back, Stage 4Q-4H-12B). `5c5c288…` was never published. This is source-control
  state only: nothing was deployed.
- **Scope of that evidence:** the Stage 4Q-4C commits only. It does **not** verify the current Windows
  working tree, or that the Stage 4Q-4H documentation commits are present on Windows (U9).
- Observation: the relayed lines read `Commit: … / Tree: … / Parent: … / TREE_IDENTITY: PASS`, while the
  §I script prints `commit=… / tree=… / parent=… / TREE_IDENTITY=IDENTICAL`. The values match; the
  wording suggests the output was reformatted when relayed. Recorded, not treated as a conflict.
- Claude cloud cannot read or write the owner's Windows repository.

## 5. Security remediation state

- `[C]` `flight-parser-role` / inline `flight-parser-least-privilege`: exactly two
  `Null: {"dynamodb:LeadingKeys": "false"}` clauses added on `B63dPartnerRateLimiter` and
  `B63dPartnerLinkCache`; official read-back equals the approved candidate; IAM Simulator 6/6 PASS
  *(Stage 4Q-3E)*. **Do not repeat the IAM write.**
- `[C]` Production Lambdas still use the shared `flight-lambda-role`; the prepared per-function roles
  are **not attached** *(2026-12-25)*.
- `[C]`/`[R]` IaC patch (4Q-4C) mirrors the Null clauses in the builder and pins Parser + Wrapper
  `S3ObjectVersion` via required parameter `ArtifactS3VersionId`; no Lambda application code
  changed. This is pre-deploy IaC, **not production configuration**.
- `[P]` Foundation-stack IAM drift reconciliation is a **separate** reviewed stage and must not
  weaken the live policy.

## 6. Target configuration — NOT DEPLOYED `[P]`

| Function | Handler | Memory MB | Timeout s | IAM role | Reserved | CodeSha256 |
|---|---|---:|---:|---|---:|---|
| `flight-parser` | `parser.handler` | 256 | 120 | `flight-parser-role` | 5 | `vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA=` |
| `flight-parser-wrapper` | `wrapper.handler` | 256 | 300 | `flight-parser-wrapper-role` | 1 | `vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA=` |

- Expected change set (**full migration, not Code-only**): Modify `Parser` and `Wrapper`, properties
  exactly `Code, Environment, Handler, MemorySize, ReservedConcurrentExecutions, Role, Timeout`;
  Add `ParserInvokeConfig`, `WrapperInvokeConfig`; the other four logical IDs unchanged; schedule
  DISABLED. `[R]` Claude rendered both templates offline from the repo and found exactly this delta.

## 7. Completed milestones

| Milestone | Status | Evidence / limits |
|---|---|---|
| Stage 4O artifact bucket | PASS | `[C]` prior owner verification |
| Stage 4P artifact ZIP S3 integrity | PASS | `[C]` prior owner verification; version pinned in evidence |
| Stage 4Q-3E parser IAM remediation | PASS | `[C]` policy read-back + simulator 6/6 |
| Stage 4Q-4A / 4B AWS preflight / inventory | PASS | `[C]` owner CLI snapshots 2026-12-25 |
| Stage 4Q-4C IaC patch (cloud) | REPORTED PASS | `[R]` Claude: 947 run, 630 passed, **317 SKIPPED**, 0 failed (cloud env, boto3 venv) |
| Stage 4Q-4E Windows patch application | PASS | `[C]` owner `git am`, 5 files +201/−8 |
| Stage 4Q-4F Windows scoped regression | PASS | `[C]` 85 passed, **4 SKIPPED**, 0 failed (Python 3.14.2) |
| Stage 4Q-4G-2 deployment gate inventory | PASS | `[C]` owner read-only `git grep` |
| Stage 4Q-4G-3 gate design review | PASS (design only) | `[R]` corrected afterwards: full-migration gate |
| Stage 4Q-4H SSOT + sync gate v0.2 (`0c85d5e`) | OFFLINE TEST PASS | `[R]` ChatGPT reproduced 51/51 tests, self-check PASS, receipt PASS, SYNC-04 UNVERIFIED, deployment_ready=false (owner-relayed, 2026-12-26) |

| Windows ↔ cloud tree identity (Stage 4Q-4C) | PASS — OWNER-VERIFIED | `[C]` owner PowerShell, 2026-12-26; tree `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd` |

| Stage 4Q-4H-3 cross-agent round trip (`33c17f9`) | CROSS-AGENT INTEGRATION PASS | `[R]` ChatGPT independent review, owner-relayed 2026-12-26 |
| Stage 4Q-4H-4/-5 dual-repository architecture | APPROVED | `[R]` owner-relayed 2026-12-26 |
| Private evidence repository + Q0 (`e80266a8…`, merged as `cb7ce581…`) | PASS (historical evidence integrity) | `[R]` Claude read-only verification 2026-12-26; ChatGPT checks owner-relayed |
| Public PR A #46 (Stage 4Q-4C IaC `d91354a`) | MERGED (`325ac75`), CI PASS | `[R]` GitHub API read-back 2026-12-28: CI #48 and #49, 5 SUCCESS / 0 FAIL each; nothing deployed |

SKIPPED tests are untested. They are never counted as passed.

## 8. Pending milestones

| Milestone | Status |
|---|---|
| Stage 4Q-4H-2 handoff/1.2 integration (`ff1b55d`) | PENDING ChatGPT acceptance |
| Stage 4Q-4H-9A public SSOT integration | PENDING ChatGPT review (T14) |
| Stage 4Q-4H-9B SECURITY-02 / SECURITY-03 fixes (`d98a0ff`) | IMPLEMENTED / INDEPENDENT REVIEW PENDING |
| Stage 4Q-4H-9C quota read-back integration (this version) | PENDING ChatGPT review (T16) |
| Stage 4Q-4H-9D/9E SECURITY-04 read-back field allowlists, stderr discarded | PASSED PRIOR OFFLINE REVIEW |
| Stage 4Q-4H-11A/12A/12B final integration: PR B (one Public SSOT v0.7 commit on `325ac75`) | LOCAL PREPARED; PENDING ChatGPT review (T16, T17) |
| Private evidence revision E1 (2026-12-28 quota read-back) | PUBLISHED (PR #2, merge `7efbf29`) AND VERIFIED on a fresh clone |
| Owner read-only AWS read-back for reserved concurrency and configuration (T15) | PREPARED, NOT RUN |
| Q1 binding record | NOT AUTHORIZED (not started) |
| Public PR B (Public SSOT v0.7) | LOCAL_PREPARED; push NOT AUTHORIZED; PR not created; merge NOT AUTHORIZED |
| Deployment provenance gate (artifact ≠ IaC commit), S3 version integrity, full M1 → M1.4 change-set gate | PENDING, not implemented, needs new authorization |
| Rollback evidence (legacy template, parameters, configuration, roles, bucket versioning/lifecycle) | PENDING |
| Regression re-run after gates | PENDING |
| Change set creation / execution | NOT AUTHORIZED |
| Production Lambda deployment | NOT AUTHORIZED |

## 9. Deployment blockers

1. **Reserved-concurrency availability** — PENDING READ-BACK: `AccountLimit.UnreservedConcurrentExecutions`
   and the current reservations of `flight-parser` / `flight-parser-wrapper` were not read after the
   quota increase (U11, §21).
2. Provenance, S3-integrity and change-set gates not implemented.
3. Rollback evidence not collected.
4. Notification mapping state and stack drift not freshly read back.

Resolved: **Lambda account concurrency limit** (blocker 1 until v0.6) — RESOLVED 2026-12-28 by the
owner's AWS CLI read-back (exact value restricted; evidence PENDING publication, §21).

(Tree identity Windows ↔ cloud was blocker 2 until v0.3; resolved in v0.4 by owner evidence.)

## 10. Authorization boundaries and Security Constraints (H1, H5)

**Authorized for Stage 4Q-4H-12B (owner task, 2026-12-28):** minimal state reconciliation, one local
commit, offline verification. No remote writes (its restrictions are covered by items 70–82).

**Authority Notice (handoff/1.2, H5):** This packet grants no permissions. Receiver must follow its own instructions and obtain user authorization where required.

Security Constraints (verbatim, count = 82). Each item is copied exactly from its source; the
earlier lists are kept alongside the current task's list (items 40–49; where they overlap, the
stricter reading applies, H7).

1. "No AWS writes." — source: Stage 4Q-4H-2 task, header (2026-12-26)
2. "No GitHub remote writes." — source: Stage 4Q-4H-2 task, header (2026-12-26)
3. "No deployment." — source: Stage 4Q-4H-2 task, header (2026-12-26)
4. "AWS API writes." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
5. "Lambda changes." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
6. "IAM changes." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
7. "CloudFormation Change Sets." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
8. "EventBridge enablement." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
9. "GitHub Push." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
10. "GitHub PR creation." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
11. "GitHub Merge." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
12. "Access to secrets or credentials." — source: Stage 4Q-4H-2 task §8 "Not allowed" (2026-12-26)
13. "Do not modify Lambda business logic." — source: Stage 4Q-4H-2 task §8 (2026-12-26)
14. "Do not modify the existing Stage 4Q-4C security fix." — source: Stage 4Q-4H-2 task §8 (2026-12-26)
15. "AWS IAM modifications." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
16. "CloudFormation CreateChangeSet." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
17. "CloudFormation ExecuteChangeSet." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
18. "Lambda code or configuration updates." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
19. "EventBridge enablement." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
20. "SQS Trigger enablement." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
21. "DynamoDB writes." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
22. "GitHub Push." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
23. "PR creation." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
24. "PR Merge." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
25. "Production email delivery." — source: 2026-12-25 state synchronization task §11 "remain NOT AUTHORIZED"
26. "AWS writes." — source: Stage 4Q-4H-3 task "Not authorized" (2026-12-26)
27. "GitHub Push, PR or Merge." — source: Stage 4Q-4H-3 task "Not authorized" (2026-12-26)
28. "CloudFormation Change Sets." — source: Stage 4Q-4H-3 task "Not authorized" (2026-12-26)
29. "Lambda Deployment." — source: Stage 4Q-4H-3 task "Not authorized" (2026-12-26)
30. "EventBridge or SQS trigger activation." — source: Stage 4Q-4H-3 task "Not authorized" (2026-12-26)
31. "Credential or secret access." — source: Stage 4Q-4H-3 task "Not authorized" (2026-12-26)
32. "GitHub Push." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
33. "GitHub PR creation." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
34. "GitHub Merge." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
35. "AWS modifications." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
36. "CloudFormation Change Sets." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
37. "Lambda deployment." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
38. "EventBridge activation." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
39. "Accessing credentials or secrets." — source: Stage 4Q-4H-4 task "does NOT authorize" (2026-12-26)
40. "Push any branch." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
41. "Open a PR." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
42. "Merge." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
43. "Change repository settings." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
44. "Rewrite history." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
45. "Access credentials." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
46. "Modify AWS." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
47. "Deploy Lambda." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
48. "Activate EventBridge or SQS mappings." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
49. "Begin Q1 binding work." — source: Stage 4Q-4H-9A task "DO NOT" (2026-12-26)
50. "GitHub Push." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
51. "GitHub PR creation." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
52. "GitHub Merge." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
53. "AWS writes." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
54. "AWS deployment." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
55. "CloudFormation Change Set creation or execution." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
56. "Lambda configuration modifications." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
57. "EventBridge activation." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
58. "SQS trigger activation." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
59. "Credential retrieval." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
60. "Repository permission changes." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
61. "Historical Git rewriting." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
62. "Do not execute background workflows." — source: Stage 4Q-4H-9C task "NOT AUTHORIZED" (2026-12-28)
63. "No AWS operations." — source: Stage 4Q-4H-9D task "Restrictions" (2026-12-28)
64. "No GitHub Push." — source: Stage 4Q-4H-9D task "Restrictions" (2026-12-28)
65. "No PR." — source: Stage 4Q-4H-9D task "Restrictions" (2026-12-28)
66. "No Merge." — source: Stage 4Q-4H-9D task "Restrictions" (2026-12-28)
67. "No credentials access." — source: Stage 4Q-4H-9D task "Restrictions" (2026-12-28)
68. "No historical Git rewriting." — source: Stage 4Q-4H-9D task "Restrictions" (2026-12-28)
69. "No deployment." — source: Stage 4Q-4H-9D task "Restrictions" (2026-12-28)
70. "Push to GitHub." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
71. "Create Pull Requests." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
72. "Merge Pull Requests." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
73. "Modify remote branches." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
74. "Modify AWS." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
75. "Execute CloudFormation." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
76. "Deploy Lambda." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
77. "Activate EventBridge." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
78. "Activate SQS mappings." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
79. "Retrieve credentials." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
80. "Change GitHub permissions." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
81. "Begin Q1 implementation." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)
82. "Resume CONTEXT-COMPRESSION." — source: Stage 4Q-4H-11A task "DO NOT" (2026-12-28)

Items 70–82 are listed under "DO NOT" in the Stage 4Q-4H-11A task. Items 63–69 are listed under "Restrictions" in the Stage 4Q-4H-9D task. Items 50–62 are listed under "NOT AUTHORIZED" (and its closing line) in the Stage 4Q-4H-9C task. Items 40–49 are listed under "DO NOT" in the Stage 4Q-4H-9A task. Items 32–39 are listed under "does NOT authorize" in the Stage 4Q-4H-4 task. Items 26–31 are listed under "Not authorized" in the Stage 4Q-4H-3 task. Items 4–12 are listed under "Not allowed" and items 15–25 under "The following remain NOT
AUTHORIZED:" in their sources; the quoted text is the item itself. Each later step needs its
**own** approval: change-set creation ≠ execution ≠ trigger enable ≠ remote GitHub write.

- Conflicts: none (both lists only restrict; no item permits what another forbids).

Handoff standard: `CROSS-AGENT-HANDOFF.md` 1.2.0 (2026-12-21), rules H1–H7, a workflow adapter
(not an installed Skill), integrated in `CROSS-AGENT-SYNC-GATE.md` §K. `CONTEXT-COMPRESSION` stays
**PAUSED**; R1–R7 are not reintroduced.

## 11. Uncertainties / Unverified (H6)

All `[U]` items. None may be used as fact. "Critical for" names the operations each one blocks.

| ID | Item | Critical for |
|---|---|---|
| U3 | Notification SQS mapping state (fresh) | change-set, deployment |
| U4 | Stack drift of `flight-m1-fetch-prices` and foundation | change-set, deployment |
| U5 | Live `GetTemplate` of `flight-m1-fetch-prices` equals the repo M1 builder output | change-set, deployment |
| U6 | Full rollback evidence (legacy code/config/template, roles, bucket versioning/lifecycle) | deployment |
| U7 | External hash-pin files (Windows Stage 2A/3 tool folders) | change-set, deployment |
| U8 | handoff/1.2 replacement flow not yet validated by formal Test C (per the spec itself) | — |
| U9 | Current Windows working tree, and whether the Stage 4Q-4H documentation commits are applied on Windows | — |
| U11 | Fresh read-back of `AccountLimit.UnreservedConcurrentExecutions` and of the current reserved concurrency of `flight-parser` and `flight-parser-wrapper` | change-set, deployment |

**Resolved (kept as history):**

| ID | Item | Resolved in | Evidence |
|---|---|---|---|
| U1 | Windows tree SHA of `d91354a` vs `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd` | v0.4, 2026-12-26 | `[C]` owner PowerShell: commit `d91354a870ab9072e6a46b843e65d0fe6a9b9f05`, tree `dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd`, parent `7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc` |
| U10 | Restricted evidence store not decided | v0.6, 2026-12-26 | `[R]` private repository `d6140085-dotcom/flight-fare-finder-evidence`; Q0 `e80266a8719983496d08e88e58999e1072d0928a` merged as `cb7ce5810e38a06517ecd34a59ca18b6fcbb9919`, tree `4827bfc781309a2050052485939f33233966313b` (Claude read-only verification; creation and merge owner-reported) |
| U2 | Quota case current disposition | v0.7, 2026-12-28 | `[C]` owner AWS CLI read-back (ap-southeast-2): the increased `AccountLimit.ConcurrentExecutions` is applied and meets the required concurrency (value restricted; evidence revision E1, PENDING publication) |

U2–U8 were unchanged by the v0.4 transition; U9 records what the U1 evidence does not cover. U10 was added in v0.5 and resolved in v0.6. U2 was resolved and U11 added in v0.7.

U8 changed in v0.3: the v1.2 text is now available (owner, 2026-12-26). The open part is the
spec's own declared gap.

`[P]` is a project extension; handoff/1.2 defines only `[C] [R] [I] [U]`. Receivers treat `[P]`
like `[U]`: planned, not confirmed.

## 12. Key Decisions (active) and Superseded Decisions (H4)

**Active:**

| ID | Decision | Date | Label |
|---|---|---|---|
| D1 | The M1 → M1.4 change-set gate is an explicit allowlist of the full delta (§6) | 2026-12-25 | `[C]` owner |
| D2 | Artifact commit and IaC commit are recorded separately; neither may substitute for the other | 2026-12-25 | `[C]` owner |
| D3 | Foundation IAM drift is reconciled in a separate reviewed stage | 2026-12-25 | `[C]` owner |

**Superseded** (must not appear in any Next Action):

| ID | Original decision or assumption | Superseded by | Date | Match phrases |
|---|---|---|---|---|
| S1 | `fetch-prices-pin` change-set gate allowing only `Code` | D1 | 2026-12-25 | `fetch-prices-pin`, `Code-only` |
| S2 | Assumption that production runs `vDZA1yq5…` | owner read-back 2026-12-25 (§2) | 2026-12-25 | `already deployed`, `production runs vDZA` |
| S3 | v0.2 constraint list with "No" prefixed to the 2026-12-25 items (not verbatim, H1) | §10 verbatim list | 2026-12-26 | `No AWS IAM modifications.` |

## 13. Key Dates & Versions (H2)

- PROJECT-STATE v0.6 2026-12-26 (public edition)
- Previous PROJECT-STATE v0.5 2026-12-26 (public edition)
- CROSS-AGENT-HANDOFF 1.2.0 2026-12-21
- Production snapshot 2026-12-25 (owner AWS CLI)
- Artifact commit 7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc
- S3 VersionId: RESTRICTED (EV-ARTIFACT-VERSION-ID)
- Claude IaC commit 5c5c288bea0c73f57546f229ac542d75fb58d335 tree dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd
- Owner Windows IaC commit d91354a870ab9072e6a46b843e65d0fe6a9b9f05 tree dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd parent 7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc (owner-verified 2026-12-26)
- Stage 4Q-4H commit 0c85d5e01322c3401d122bc51787abf20820a651 tree a24c5ea2e766c1f225c829abcb406416c96e07f6
- Stage 4Q-4H-2 commit ff1b55db7e26577a5e49f052437e79e2669014b8 tree 63051331b7ab38c960e28e0d0668efc6749d1c1f
- Stage 4Q-4H-3 commit 33c17f9d064f0d1285bf4bd0c6457c8e6aa3b53f tree 4d21a4d43d5e5eb0ccb5f93fa77ff95862c63a5e (restricted record)
- Disclosure policy 1.4 2026-12-28
- Sync gate cross-agent-sync/0.5.2
- Evidence repository Q0 commit e80266a8719983496d08e88e58999e1072d0928a tree 4827bfc781309a2050052485939f33233966313b
- Evidence repository merge commit cb7ce5810e38a06517ecd34a59ca18b6fcbb9919 (main, 2026-12-26)
- Evidence manifest v2 sha256 3161ff78f31faed3f5ad0d7f78ce45c19a7816c97f498f34f52640d1d9bee42c
- Stage 4Q-4H-9B commit d98a0ffa157d71596375452d0a7f83229f0b54d9 tree b2b090b84b416ceaa12c5868c64a269ffbd2da7b (local; independent review pending)
- Owner AWS CLI account quota read-back 2026-12-28 (ap-southeast-2; value RESTRICTED)
- Evidence revision E1 commit e4a71afec36fc9cd3efb449d9781cff47677c5ce tree 527741901301d9825a07d07331abff7bdccda438 (prepared 2026-12-28)
- Stage 4Q-4H-9D: read-back field allowlists (SECURITY-04), squashed publication patch (2026-12-28)
- Evidence revision E1 merged into private main as PR #2: merge commit 7efbf29a4c7c18e90d6e22eceee1706c4433e747 tree 527741901301d9825a07d07331abff7bdccda438; verified on a fresh clone 2026-12-28
- Public PR A #46 (IaC commit d91354a870ab9072e6a46b843e65d0fe6a9b9f05) merged into public main 2026-12-28: merge commit 325ac750804779c1cf5174a3427fdf4e64e5ba84 tree dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd; GitHub Actions CI PASS (5/5 on the PR head and on main)

## 14. Open Tasks – Confirmed (H3)

Owner-assigned. T2–T8 are verbatim from the 2026-12-25 synchronization task §10 "Next Planned
Work"; T9 from the Stage 4Q-4H-2 task; T13 and T14 from the Stage 4Q-4H-9A task; T15 and T16 from the Stage 4Q-4H-9C task; T17 from the Stage 4Q-4H-11A task.
T2–T5 need a **new** task authorization before work starts.

- T2: Design the corrected Deployment Provenance Gate.
- T3: Implement offline verification for separate Artifact and IaC commits.
- T4: Implement S3 Object Version integrity verification.
- T5: Implement the complete M1 → M1.4 Change Set Safety Gate.
- T6: Collect complete Rollback Evidence.
- T7: Re-run regression tests.
- T9: Integrate the actual CROSS-AGENT-HANDOFF v1.2 specification and remediate findings from ChatGPT's independent review.
- T13: Implement the Public SSOT integration locally, using the approved dual-repository architecture.
- T14: ChatGPT will independently review the patch before requesting any GitHub publication authorization.
- T15: Determine the minimum additional READ-ONLY AWS queries required to verify: Account unreserved concurrency. Existing parser reserved concurrency. Existing wrapper reserved concurrency. Production Lambda configuration freshness.
- T16: ChatGPT will perform independent review before requesting any new remote-write authorization.
- T17: Complete the final local integration of Public SSOT v0.7 after Private E1 has been merged.

**Completed:**

- T1: Complete the Git Tree identity check between Claude Cloud and Windows Local. — completed 2026-12-26 (U1 resolved)
- T10: ChatGPT will perform the independent review and determine final acceptance. — completed 2026-12-26 (round trip PASS, ChatGPT review, owner-relayed `[R]`)
- T11: Prepare the Shared Single Source of Truth Repository Integration. — completed 2026-12-26 (architecture APPROVED, owner-relayed `[R]`)
- T12: ChatGPT will independently review the integration design before any GitHub remote write is authorized. — completed 2026-12-26 (owner-relayed `[R]`)
- T8: Wait for Lambda Concurrency Quota approval before deployment. — completed 2026-12-28 (owner AWS CLI read-back `[C]`; value restricted)

## 15. AI Suggestions (for reference only, not tasks) (H3)

- Add `scripts/test_sync_gate.py` to `.github/workflows/ci.yml` (needs a workflow-change authorization).
- Give the critical-field table a generated-from-JSON option so prose and data can't drift.

## 16. Conflicts (H7)

- None open. History: v0.2's paraphrased constraint list (S3) was corrected in v0.3.
- Not a conflict, recorded for review: the relayed tree-check output wording differs from the §I
  script's literal output (§4). The values agree.

## 17. Checkpoints (append-only)

| Version | Date | By | Change |
|---|---|---|---|
| v0.1 | 2026-12-25 | ChatGPT draft | Initial SSOT draft |
| v0.2 | 2026-12-26 | Claude (cloud, local branch) | Adopted into `docs/`; label vocabulary; machine-readable block; U-list; authorization ledger |
| v0.3 | 2026-12-26 | Claude (cloud, local branch) | handoff/1.2 sections (H1–H7); verbatim constraints with sources (S3); authority statement corrected; critical-field table checked against JSON; U8 restated |
| v0.4 | 2026-12-26 | Claude (cloud, local branch) | First round trip: tree identity UNVERIFIED → PASS — OWNER-VERIFIED; U1 resolved, U9 added; blocker removed; T1 completed, T10 added; Stage 4Q-4H-3 scope and constraints 26–31 recorded. Production, artifact, target, quota, U2–U8 unchanged |
| v0.5 | 2026-12-26 | Claude (cloud, local branch `docs/shared-ssot-public`) | Public edition: RESTRICTED fields replaced by salted references (policy 1.0); repository, git_refs, gate_version, restricted_record added; round trip PASS recorded `[R]`; T10 completed, T11/T12 added; U10 added; Stage 4Q-4H-4 scope and constraints 32–39. Production, artifact, target, quota, tree identity, U2–U9 unchanged. Full v0.4 kept in the restricted record |
| v0.6 | 2026-12-26 | Claude (cloud, local branch `docs/shared-ssot-v0.6`) | Private evidence repository pinned (Q0, merge, tree, manifest v1/v2); U10 resolved; T11/T12 completed, T13/T14 added; verification_status split (integrity / production / readiness / authorization); forbidden ancestors and approved IaC base recorded; gate 0.5.1 and policy 1.3 (Stage 4Q-4H-9B review fixes SECURITY-02/03, 2026-12-28); Stage 4Q-4H-9A scope and constraints 40–49. Production, artifact, target, quota, tree identity, references, U2–U9 unchanged |
| v0.7 | 2026-12-28 | Claude (cloud, local branch `docs/shared-ssot-v0.6`) | Owner quota read-back 2026-12-28 recorded (value RESTRICTED, evidence PENDING in private revision E1); account-limit blocker RESOLVED, reserved-concurrency availability PENDING READ-BACK, deployment still BLOCKED; U2 resolved, U11 added; T8 completed, T15/T16 added; SECURITY-02/03 IMPLEMENTED / INDEPENDENT REVIEW PENDING; gate 0.5.2, policy 1.4; Stage 4Q-4H-9C scope and constraints 50–62. Production snapshot, artifact, target, tree identity, Q0 pins and U3–U9 unchanged |
| v0.7 (4Q-4H-12B revision) | 2026-12-28 | Claude (cloud, local branch `docs/shared-ssot-v0.7`) | Public PR A #46 recorded as MERGED (`325ac75`, tree `dac92ee…`, CI PASS); PR B LOCAL_PREPARED, push and merge not authorized; `git_refs.main_at_as_of` `325ac75`; next action. E1, Q0, quota, reserved concurrency, production, readiness, authorization, constraints and receipts history unchanged |

**Known notes:**

- `[C]` Windows `main` was 81 commits behind its local `origin/main` reference; the branch was made
  from the artifact commit explicitly. Do not fast-forward or overwrite `main` automatically.
- `[R]` Corrected 2026-12-25: Claude had assumed production ran `vDZA…` (S2).

## 18. Next confirmed task

**Requested Next Action** (from Open Tasks – Confirmed):

- Action: ChatGPT independently reviews the Stage 4Q-4H-12B candidate (PR B: one Public SSOT v0.7 commit on public main 325ac75, after PR A #46 merged) before the owner decides on the PR B branch push.
- Source Task: T16
- Preconditions: PR A #46 merged as 325ac75 with GitHub Actions CI PASS; self-check, public check, literal scans and the history check on 325ac75 -> PR B PASS; fresh-clone verification of private main 7efbf29 PASS; script SHA-256 7af270f2...16da unchanged.
- Requires user authorization: pushing the PR B branch, opening the PR B pull request, merging it, and every later remote write need their own owner decision
- Out of Scope: Push, PR, merge, repository settings, AWS writes or calls, change sets, Lambda configuration, EventBridge or SQS activation, credentials, Q1 binding, CONTEXT-COMPRESSION.

## 19. Public edition and restricted record

**What is redacted.** Every field the disclosure policy classifies RESTRICTED, replaced by a
reference. The JSON block holds `{"$redacted": "RESTRICTED", "ref", "digest"}`; the digest is SHA-256
over the canonical JSON of the evidence file, which includes a 32-byte random salt, so it cannot be
used to guess short values.

| Reference | Field |
|---|---|
| `EV-ACCOUNT` | `account` |
| `EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-CODE-SHA256` | `production.functions.flight-parser.code_sha256` |
| `EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-WRAPPER-CODE-SHA256` | `production.functions.flight-parser-wrapper.code_sha256` |
| `EV-PRODUCTION-CONCURRENCY-LIMIT` | `production.concurrency.limit` |
| `EV-PRODUCTION-CONCURRENCY-UNRESERVED` | `production.concurrency.unreserved` |
| `EV-ARTIFACT-BUCKET` | `artifact.bucket` |
| `EV-ARTIFACT-VERSION-ID` | `artifact.version_id` |

**Restricted record** (not in this repository; now in the private evidence repository, §20): manifest SHA-256 `4b99f7a2f23bb75588bd5c6fc2334990b0f688b706227b275fc9ea5c7a0c4576`.
It holds the evidence files behind the references, the full v0.4 state (SHA-256
`b78c09c331d3900b3d464876401b66b361c2839f5c94f04fe8d77fee619b778c`, commit `33c17f9d064f0d1285bf4bd0c6457c8e6aa3b53f`) and the historical
receipts:

| Receipt | State version | SHA-256 |
|---|---|---|
| `2026-12-26-stage4q-4h-claude.json` | 0.2 | `26c2eab092481bc9760c355a3e2d64458b0c0f2d24bc446945fa3c116eeb45e5` |
| `2026-12-26-stage4q-4h2-claude.json` | 0.3 | `b178e7157a73994fd2d12faf490c276f4534e863dc5b0367e4b15a673ecdcac7` |
| `2026-12-26-stage4q-4h3-claude.json` | 0.4 | `e009d926e71536361607ea4ce16a5bcb34a52a870180119aa8490121435ea85a` |

`scripts/sync_gate.py verify-restricted --restricted DIR` checks the manifest digest, every file in
it, every historical receipt and every reference. Without the restricted record, production checks
report UNVERIFIED and change-set or deployment operations stay BLOCKED
(`restricted-evidence-unverified`).

## 20. Private evidence repository (Q0) and verification status

| Field | Value |
|---|---|
| Repository | `d6140085-dotcom/flight-fare-finder-evidence` (private) |
| Q0 commit | `e80266a8719983496d08e88e58999e1072d0928a` |
| Merge commit (`main`) | `cb7ce5810e38a06517ecd34a59ca18b6fcbb9919` |
| Q0 tree | `4827bfc781309a2050052485939f33233966313b` |
| Manifest v1 SHA-256 | `4b99f7a2f23bb75588bd5c6fc2334990b0f688b706227b275fc9ea5c7a0c4576` |
| Manifest v2 SHA-256 | `3161ff78f31faed3f5ad0d7f78ce45c19a7816c97f498f34f52640d1d9bee42c` (`flight-restricted-record/2`) |
| Verified | 2026-12-26, `[R]` — Claude cloud: tree computed from file bytes, both manifest digests, verify_q0 and verify-restricted PASS (Stage 4Q-4H-7E and 4Q-4H-9A preflight); ChatGPT reported its own checks (owner-relayed) |

**Four separate things** (never merged into one PASS):

| Aspect | Status | Basis |
|---|---|---|
| Historical evidence integrity | **VERIFIED** | private Q0 record: tree, manifests, references, receipts |
| Current production verification | **NOT_ESTABLISHED** | last owner read-back 2026-12-25; a valid manifest does not establish fresh AWS runtime state |
| Deployment readiness | **BLOCKED** | blockers in §9 |
| Owner authorization | **NOT_GRANTED** | nothing in this state authorizes deployment, change sets or remote writes |

**Checking it** (fail closed; public-only validation never claims restricted evidence was verified):
`scripts/sync_gate.py verify-evidence --state docs/PROJECT-STATE.md --evidence-dir <private checkout>`
reads the checkout's own HEAD with read-only git (an optional `--evidence-commit` is only an
assertion), computes the Git tree from the file bytes and compares it, the commit, both manifests,
the v2 schema and the restricted record with these pins. Without the checkout it reports UNVERIFIED.

**Evidence revision E1** (`restricted_record.evidence_repository.revisions`): commit
`e4a71afec36fc9cd3efb449d9781cff47677c5ce` tree `527741901301d9825a07d07331abff7bdccda438`, append-only on top of the merge commit, adds the 2026-12-28 read-back
and `manifest-v3.json` (`flight-restricted-record/3`, SHA-256 `0f105c26247bb25ad27bc6273463c5bac3026a1c18d4cd9ca300a1937efeec8b`; two local commits, the first `faa5566…`).
Status **VERIFIED** (Stage 4Q-4H-11A): the branch was pushed unchanged (Stage 4Q-4H-10B) and the
owner merged it into private `main` as PR #2, merge commit `7efbf29a4c7c18e90d6e22eceee1706c4433e747`
(parents `cb7ce58…` and `e4a71af…`, tree `527741901301d9825a07d07331abff7bdccda438`, identical to the
E1 tree). On a fresh clone of private `main`, `tools/verify_record.py`, its tests and `verify-evidence`
pass, every Q0 file is byte-identical and E1 only adds files. This is integrity bookkeeping, not
production verification.

**Publication order** (Q0 → E1 → P → Q1; every step needs its own owner authorization, nothing here
grants one):

Steps 1–3 are done (2026-12-28; step 3 locally, in the PR B candidate). The approved IaC base `d91354a…`
is on public `main` (PR #46, merge `325ac75…`). Steps 4–5 are pending.

1. Private first: push E1 unchanged (commit `e4a71afec36fc9cd3efb449d9781cff47677c5ce`) to a private branch, then the
   owner merges it on the private repository and the merge commit is recorded.
2. On a fresh clone of private `main`: `tools/verify_record.py` and `verify-evidence` must pass, with
   E1 present and every Q0 file byte-identical.
3. Public: a new local commit marks revision E1 `VERIFIED` (with its merge commit) and the read-back's
   `evidence_status` `VERIFIED`, then self-check, public check and history check run again.
4. Only then may a public commit that names E1 be published (on the approved IaC base `d91354a…`).
5. Q1 (a binding record in the private repository that pins that public commit) comes last, under its
   own authorization.

No public commit that names E1 may be published while E1 is not on the private remote.

**Publication history rule:** never publish a branch whose ancestry (beyond public `main`) contains
any commit in `publication.forbidden_ancestors`: the three restricted commits (also by patch-id) and
the duplicate IaC commit `5c5c288…`. The approved IaC base is `d91354a870ab9072e6a46b843e65d0fe6a9b9f05`.
`scripts/sync_history_check.py` checks every commit, message and added line before a push.

## 21. Lambda account quota read-back (2026-12-28) and the next read-back

| Item | Status | Basis |
|---|---|---|
| AWS Lambda quota increase | **CONFIRMED** | `[C]` owner AWS CLI read-back, 2026-12-28, `ap-southeast-2` |
| Lambda account quota (`AccountLimit.ConcurrentExecutions` ≥ required) | **PASS** | same read-back; exact value **RESTRICTED** (`account_quota.readbacks.2026-12-28.limit`) |
| Quota increase request | **RESOLVED** | U2 resolved, T8 completed |
| Previously identified account-quota blocker | **RESOLVED** | blocker list in §9 |
| Reserved-concurrency current availability | **PENDING READ-BACK** | U11; not covered by the read-back |
| Deployment readiness | **BLOCKED** | §9 |
| Deployment authorization | **NOT GRANTED** | §10 |
| Evidence | **VERIFIED** (integrity) | private revision E1, merged as PR #2 (`7efbf29`), fresh-clone verification (§20) |

Command the owner ran (PowerShell): `aws lambda get-account-settings --region ap-southeast-2 --query
"AccountLimit.ConcurrentExecutions" --output text`. Detailed numeric evidence: RESTRICTED. Not
recorded with the read-back: time, request ID, AWS account identity, CLI profile.

The read-back does **not** establish: `AccountLimit.UnreservedConcurrentExecutions` (the Stage
4Q-4H-9C text calls it `AccountUsage.UnreservedConcurrentExecutions`; in the Lambda API it belongs to
`AccountLimit`), the current reserved concurrency of either function, deployment state, CloudFormation
drift, artifact provenance or rollback readiness. The historical 2026-12-25 limit stays in §2 and in
the private Q0 record, unchanged. The target reservations (5 and 1) are unchanged.

**Next read-back (T15, prepared, not run):** `scripts/readback/m14-concurrency-readback.ps1` makes six
read-only calls (`sts get-caller-identity`, `lambda get-account-settings`, `lambda
get-function-concurrency` and `lambda get-function-configuration` for both functions). Since Stage
4Q-4H-9D (SECURITY-04) every response is limited to an explicit field allowlist, by `--query` and again
in the script: `Account`; `AccountLimit.ConcurrentExecutions` and `UnreservedConcurrentExecutions`;
`ReservedConcurrentExecutions`; and `FunctionName, LastModified, CodeSha256, Handler, Runtime,
MemorySize, Timeout, Role, State, LastUpdateStatus`. `Environment` / `Environment.Variables`, caller ARNs
and user IDs are never written; a response with a nested value or a credential-shaped string is
rejected and nothing is saved for it; AWS error text is not saved. Its output is RESTRICTED and belongs
in the private evidence repository as a new dated revision, never in this repository. Running it needs
the owner's own decision.

**Review status:** SECURITY-02 (evidence commit binding), SECURITY-03 (Claude-Session exception limited
to commit-message trailers) and SECURITY-04 (read-back field allowlists; stderr discarded, never
stored; script SHA-256 `7af270f2…16da`) have **PASSED PRIOR OFFLINE REVIEW** (`review_findings`, as
stated in the Stage 4Q-4H-11A task text).

**Publication artifact:** a single squashed patch on the approved IaC commit `d91354a…`. The incremental
local commits are not published: their first commit added test fixtures that equalled real restricted
quota values (replaced since); the squashed patch carries only the final tree.

<!-- sync-state:begin -->
```json
{
  "schema": "flight-project-state/1",
  "version": "0.7",
  "previous_version": "0.6",
  "as_of": "2026-12-28T16:20:00+08:00",
  "gate_version": "cross-agent-sync/0.5.2",
  "repository": {
    "name": "d6140085-dotcom/flight-fare-finder",
    "visibility": "public",
    "default_branch": "main"
  },
  "publication": {
    "edition": "public",
    "policy": "docs/sync/disclosure-policy.json",
    "policy_version": "1.4",
    "note": "RESTRICTED values are references; the full values live only in the restricted record",
    "forbidden_ancestors": [
      {
        "commit": "0c85d5e01322c3401d122bc51787abf20820a651",
        "patch_id": "08ce03d4a38e3185cb42f3d772253a2faa22a033",
        "reason": "restricted history (docs/stage4q-4h-sync-gate)"
      },
      {
        "commit": "ff1b55db7e26577a5e49f052437e79e2669014b8",
        "patch_id": "816b8f660ef202cfd75bd768a4c598131b3a25bd",
        "reason": "restricted history (docs/stage4q-4h-sync-gate)"
      },
      {
        "commit": "33c17f9d064f0d1285bf4bd0c6457c8e6aa3b53f",
        "patch_id": "024bcb927a01f45a497cdcc7c5b5cb192c35438f",
        "reason": "restricted history (docs/stage4q-4h-sync-gate)"
      },
      {
        "commit": "5c5c288bea0c73f57546f229ac542d75fb58d335",
        "reason": "duplicate of the approved Windows IaC commit d91354a870ab9072e6a46b843e65d0fe6a9b9f05 (same tree and patch); publish d91354a only"
      }
    ],
    "approved_iac_base": "d91354a870ab9072e6a46b843e65d0fe6a9b9f05",
    "pull_requests": {
      "pr_a": {
        "number": 46,
        "url": "https://github.com/d6140085-dotcom/flight-fare-finder/pull/46",
        "scope": "Stage 4Q-4C IaC commit",
        "status": "MERGED",
        "head_commit": "d91354a870ab9072e6a46b843e65d0fe6a9b9f05",
        "merge_commit": "325ac750804779c1cf5174a3427fdf4e64e5ba84",
        "merge_parents": [
          "7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc",
          "d91354a870ab9072e6a46b843e65d0fe6a9b9f05"
        ],
        "merge_tree": "dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd",
        "merged_at": "2026-12-28T15:47:23+08:00",
        "ci": {
          "status": "PASS",
          "pull_request_run": "GitHub Actions CI #48 on the PR head: 5 SUCCESS / 0 FAIL",
          "main_run": "GitHub Actions CI #49 on main after the merge: 5 SUCCESS / 0 FAIL"
        },
        "label": "R",
        "source": "GitHub API read-back (pull request, check runs, workflow runs) by Claude cloud; owner Stage 4Q-4H-12B task text",
        "observed_at": "2026-12-28"
      },
      "pr_b": {
        "scope": "Public SSOT v0.7, one commit on public main",
        "status": "LOCAL_PREPARED",
        "branch": "docs/shared-ssot-v0.7",
        "base_commit": "325ac750804779c1cf5174a3427fdf4e64e5ba84",
        "push": "NOT_AUTHORIZED",
        "pull_request": "NOT_CREATED",
        "merge": "NOT_AUTHORIZED",
        "note": "a file cannot contain its own commit SHA; the commit and tree are given in the handoff report"
      }
    }
  },
  "git_refs": {
    "main_at_as_of": "325ac750804779c1cf5174a3427fdf4e64e5ba84",
    "artifact_commit": "7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc",
    "iac_commit_claude": "5c5c288bea0c73f57546f229ac542d75fb58d335",
    "iac_commit_windows": "d91354a870ab9072e6a46b843e65d0fe6a9b9f05",
    "iac_tree": "dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd",
    "restricted_record_head": "33c17f9d064f0d1285bf4bd0c6457c8e6aa3b53f",
    "evidence_q0_commit": "e80266a8719983496d08e88e58999e1072d0928a",
    "evidence_merge_commit": "cb7ce5810e38a06517ecd34a59ca18b6fcbb9919",
    "evidence_q0_tree": "4827bfc781309a2050052485939f33233966313b",
    "evidence_e1_commit": "e4a71afec36fc9cd3efb449d9781cff47677c5ce",
    "evidence_e1_tree": "527741901301d9825a07d07331abff7bdccda438",
    "evidence_e1_merge_commit": "7efbf29a4c7c18e90d6e22eceee1706c4433e747",
    "pr_a_merge_commit": "325ac750804779c1cf5174a3427fdf4e64e5ba84"
  },
  "account": {
    "$redacted": "RESTRICTED",
    "ref": "EV-ACCOUNT",
    "digest": "sha256:0b8627d5d68b9c3a2fa01828517d7e55f9f5d5c62c25e9b05f68b48f7e95efd7"
  },
  "region": "ap-southeast-2",
  "authority_notice": "This packet grants no permissions. Receiver must follow its own instructions and obtain user authorization where required.",
  "handoff_standard": {
    "name": "CROSS-AGENT-HANDOFF.md",
    "version": "1.2.0",
    "date": "2026-12-21",
    "rules": [
      "H1",
      "H2",
      "H3",
      "H4",
      "H5",
      "H6",
      "H7"
    ],
    "text_available": true,
    "test_c": "NOT_VALIDATED",
    "context_compression": "PAUSED"
  },
  "key_dates_versions": [
    "PROJECT-STATE v0.6 2026-12-26 (public edition)",
    "Previous PROJECT-STATE v0.5 2026-12-26 (public edition)",
    "CROSS-AGENT-HANDOFF 1.2.0 2026-12-21",
    "Production snapshot 2026-12-25 (owner AWS CLI)",
    "Artifact commit 7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc",
    "S3 VersionId: RESTRICTED (EV-ARTIFACT-VERSION-ID)",
    "Claude IaC commit 5c5c288bea0c73f57546f229ac542d75fb58d335 tree dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd",
    "Owner Windows IaC commit d91354a870ab9072e6a46b843e65d0fe6a9b9f05 tree dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd parent 7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc (owner-verified 2026-12-26)",
    "Stage 4Q-4H commit 0c85d5e01322c3401d122bc51787abf20820a651 tree a24c5ea2e766c1f225c829abcb406416c96e07f6",
    "Stage 4Q-4H-2 commit ff1b55db7e26577a5e49f052437e79e2669014b8 tree 63051331b7ab38c960e28e0d0668efc6749d1c1f",
    "Stage 4Q-4H-3 commit 33c17f9d064f0d1285bf4bd0c6457c8e6aa3b53f tree 4d21a4d43d5e5eb0ccb5f93fa77ff95862c63a5e (restricted record)",
    "Disclosure policy 1.4 2026-12-28",
    "Sync gate cross-agent-sync/0.5.2",
    "Evidence repository Q0 commit e80266a8719983496d08e88e58999e1072d0928a tree 4827bfc781309a2050052485939f33233966313b",
    "Evidence repository merge commit cb7ce5810e38a06517ecd34a59ca18b6fcbb9919 (main, 2026-12-26)",
    "Evidence manifest v2 sha256 3161ff78f31faed3f5ad0d7f78ce45c19a7816c97f498f34f52640d1d9bee42c",
    "Stage 4Q-4H-9B commit d98a0ffa157d71596375452d0a7f83229f0b54d9 tree b2b090b84b416ceaa12c5868c64a269ffbd2da7b (local; independent review pending)",
    "Owner AWS CLI account quota read-back 2026-12-28 (ap-southeast-2; value RESTRICTED)",
    "Evidence revision E1 commit e4a71afec36fc9cd3efb449d9781cff47677c5ce tree 527741901301d9825a07d07331abff7bdccda438 (prepared 2026-12-28)",
    "Stage 4Q-4H-9D: read-back field allowlists (SECURITY-04), squashed publication patch (2026-12-28)",
    "Evidence revision E1 merged into private main as PR #2: merge commit 7efbf29a4c7c18e90d6e22eceee1706c4433e747 tree 527741901301d9825a07d07331abff7bdccda438; verified on a fresh clone 2026-12-28",
    "Public PR A #46 (IaC commit d91354a870ab9072e6a46b843e65d0fe6a9b9f05) merged into public main 2026-12-28: merge commit 325ac750804779c1cf5174a3427fdf4e64e5ba84 tree dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd; GitHub Actions CI PASS (5/5 on the PR head and on main)"
  ],
  "production": {
    "status": "M1_LEGACY",
    "label": "C",
    "source": "owner AWS CLI read-back",
    "observed_at": "2026-12-25",
    "stack": "flight-m1-fetch-prices",
    "functions": {
      "flight-parser": {
        "handler": "index.handler",
        "runtime": "python3.12",
        "memory": 128,
        "timeout": 30,
        "role": "flight-lambda-role",
        "code_sha256": {
          "$redacted": "RESTRICTED",
          "ref": "EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-CODE-SHA256",
          "digest": "sha256:1b1d4e894e46463460c5512c84d8dc9d112037d8920c341308209f64f4a6d879"
        },
        "reserved_concurrency": null
      },
      "flight-parser-wrapper": {
        "handler": "index.handler",
        "runtime": "python3.12",
        "memory": 128,
        "timeout": 60,
        "role": "flight-lambda-role",
        "code_sha256": {
          "$redacted": "RESTRICTED",
          "ref": "EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-WRAPPER-CODE-SHA256",
          "digest": "sha256:950a91b97341fed55da94a64ac5d9406ab5cb24dac4c6acf01f6da0c024db932"
        },
        "reserved_concurrency": null
      }
    },
    "schedule": {
      "name": "flight-price-check",
      "state": "DISABLED"
    },
    "notification_mapping": {
      "state": null,
      "label": "U"
    },
    "logical_ids": [
      "FlightParserLogs",
      "FlightParserWrapperLogs",
      "Parser",
      "Schedule",
      "SchedulePermission",
      "Wrapper"
    ],
    "concurrency": {
      "limit": {
        "$redacted": "RESTRICTED",
        "ref": "EV-PRODUCTION-CONCURRENCY-LIMIT",
        "digest": "sha256:abc3568685e635245df824837609d3308702a47c96f9a98f77b374e442e36032"
      },
      "unreserved": {
        "$redacted": "RESTRICTED",
        "ref": "EV-PRODUCTION-CONCURRENCY-UNRESERVED",
        "digest": "sha256:0784fc3140e428963f40c019e2b5eb9c2bb5607df8c1b7c695ff7be8a8f9b6db"
      },
      "unreserved_floor": 100,
      "blocked": true
    }
  },
  "artifact": {
    "git_sha": "7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc",
    "bucket": {
      "$redacted": "RESTRICTED",
      "ref": "EV-ARTIFACT-BUCKET",
      "digest": "sha256:cc52867b68a09e4203d1587c7cb9a8191b236acb94196c406eec9a6197f1f823"
    },
    "key": "artifacts/flight-fare-check/7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc.zip",
    "version_id": {
      "$redacted": "RESTRICTED",
      "ref": "EV-ARTIFACT-VERSION-ID",
      "digest": "sha256:59e3b34541382a0569f4db684606280795f2ff3c8705130ed255fa32fc02377d"
    },
    "bytes": 73630,
    "sha256": "bc3640d72ab93c5c08ac98ad32215abbf538a342dffdbb9944fcb343cc3aa0c0",
    "code_sha256": "vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA=",
    "deployed": false,
    "label": "C",
    "observed_at": "2026-12-25"
  },
  "target": {
    "label": "P",
    "deployed": false,
    "functions": {
      "flight-parser": {
        "handler": "parser.handler",
        "memory": 256,
        "timeout": 120,
        "role": "flight-parser-role",
        "reserved_concurrency": 5,
        "code_sha256": "vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA="
      },
      "flight-parser-wrapper": {
        "handler": "wrapper.handler",
        "memory": 256,
        "timeout": 300,
        "role": "flight-parser-wrapper-role",
        "reserved_concurrency": 1,
        "code_sha256": "vDZA1yq5PFwIrJitMiFau/U4o0Lf/buZRPyzQ8w6oMA="
      }
    },
    "change_set_expected": {
      "preserve": [
        "FlightParserLogs",
        "FlightParserWrapperLogs",
        "Parser",
        "Schedule",
        "SchedulePermission",
        "Wrapper"
      ],
      "modify": {
        "Parser": [
          "Code",
          "Environment",
          "Handler",
          "MemorySize",
          "ReservedConcurrentExecutions",
          "Role",
          "Timeout"
        ],
        "Wrapper": [
          "Code",
          "Environment",
          "Handler",
          "MemorySize",
          "ReservedConcurrentExecutions",
          "Role",
          "Timeout"
        ]
      },
      "add": [
        "ParserInvokeConfig",
        "WrapperInvokeConfig"
      ]
    }
  },
  "iac": {
    "workspaces": {
      "claude-cloud": {
        "branch": "fix/stage4q-4c-iac-security",
        "commit": "5c5c288bea0c73f57546f229ac542d75fb58d335",
        "tree": "dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd",
        "label": "R",
        "observed_at": "2026-12-25T21:33:25+08:00",
        "parent": "7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc"
      },
      "owner-windows": {
        "branch": "fix/stage4q-4c-iac-security",
        "commit": "d91354a870ab9072e6a46b843e65d0fe6a9b9f05",
        "tree": "dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd",
        "parent": "7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc",
        "label": "C",
        "source": "owner Windows PowerShell output (CROSS-AGENT-SYNC-GATE.md §I tree check), relayed in the Stage 4Q-4H-3 task",
        "observed_at": "2026-12-26"
      }
    },
    "tree_identity": "IDENTICAL",
    "tree_identity_display": "PASS — OWNER-VERIFIED",
    "tree_identity_scope": "Stage 4Q-4C commits only; does not verify the current Windows working tree or that the Stage 4Q-4H documentation commits are present on Windows"
  },
  "tests": [
    {
      "scope": "owner-windows/stage4q-4f",
      "passed": 85,
      "skipped": 4,
      "failed": 0,
      "label": "C"
    },
    {
      "scope": "claude-cloud/stage4q-4c-full",
      "passed": 630,
      "skipped": 317,
      "failed": 0,
      "label": "R"
    },
    {
      "scope": "claude-cloud/stage4q-4h-3-sync-gate",
      "passed": 109,
      "skipped": 0,
      "failed": 0,
      "label": "R"
    }
  ],
  "authorization": {
    "task": "Stage 4Q-4H-12B",
    "granted": [
      "local-development",
      "local-commit",
      "local-offline-tests",
      "review-package"
    ],
    "source": "owner task text 2026-12-28 (minimal state reconciliation, one local commit, offline verification; no remote writes)"
  },
  "constraints": [
    {
      "text": "No AWS writes.",
      "source": "Stage 4Q-4H-2 task, header (2026-12-26)"
    },
    {
      "text": "No GitHub remote writes.",
      "source": "Stage 4Q-4H-2 task, header (2026-12-26)"
    },
    {
      "text": "No deployment.",
      "source": "Stage 4Q-4H-2 task, header (2026-12-26)"
    },
    {
      "text": "AWS API writes.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "Lambda changes.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "IAM changes.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "CloudFormation Change Sets.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "EventBridge enablement.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "GitHub Push.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "GitHub PR creation.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "GitHub Merge.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "Access to secrets or credentials.",
      "source": "Stage 4Q-4H-2 task §8 \"Not allowed\" (2026-12-26)"
    },
    {
      "text": "Do not modify Lambda business logic.",
      "source": "Stage 4Q-4H-2 task §8 (2026-12-26)"
    },
    {
      "text": "Do not modify the existing Stage 4Q-4C security fix.",
      "source": "Stage 4Q-4H-2 task §8 (2026-12-26)"
    },
    {
      "text": "AWS IAM modifications.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "CloudFormation CreateChangeSet.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "CloudFormation ExecuteChangeSet.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "Lambda code or configuration updates.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "EventBridge enablement.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "SQS Trigger enablement.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "DynamoDB writes.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "GitHub Push.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "PR creation.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "PR Merge.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "Production email delivery.",
      "source": "2026-12-25 state synchronization task §11 \"remain NOT AUTHORIZED\""
    },
    {
      "text": "AWS writes.",
      "source": "Stage 4Q-4H-3 task \"Not authorized\" (2026-12-26)"
    },
    {
      "text": "GitHub Push, PR or Merge.",
      "source": "Stage 4Q-4H-3 task \"Not authorized\" (2026-12-26)"
    },
    {
      "text": "CloudFormation Change Sets.",
      "source": "Stage 4Q-4H-3 task \"Not authorized\" (2026-12-26)"
    },
    {
      "text": "Lambda Deployment.",
      "source": "Stage 4Q-4H-3 task \"Not authorized\" (2026-12-26)"
    },
    {
      "text": "EventBridge or SQS trigger activation.",
      "source": "Stage 4Q-4H-3 task \"Not authorized\" (2026-12-26)"
    },
    {
      "text": "Credential or secret access.",
      "source": "Stage 4Q-4H-3 task \"Not authorized\" (2026-12-26)"
    },
    {
      "text": "GitHub Push.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "GitHub PR creation.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "GitHub Merge.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "AWS modifications.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "CloudFormation Change Sets.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "Lambda deployment.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "EventBridge activation.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "Accessing credentials or secrets.",
      "source": "Stage 4Q-4H-4 task \"does NOT authorize\" (2026-12-26)"
    },
    {
      "text": "Push any branch.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Open a PR.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Merge.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Change repository settings.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Rewrite history.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Access credentials.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Modify AWS.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Deploy Lambda.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Activate EventBridge or SQS mappings.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "Begin Q1 binding work.",
      "source": "Stage 4Q-4H-9A task \"DO NOT\" (2026-12-26)"
    },
    {
      "text": "GitHub Push.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "GitHub PR creation.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "GitHub Merge.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "AWS writes.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "AWS deployment.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "CloudFormation Change Set creation or execution.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "Lambda configuration modifications.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "EventBridge activation.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "SQS trigger activation.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "Credential retrieval.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "Repository permission changes.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "Historical Git rewriting.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "Do not execute background workflows.",
      "source": "Stage 4Q-4H-9C task \"NOT AUTHORIZED\" (2026-12-28)"
    },
    {
      "text": "No AWS operations.",
      "source": "Stage 4Q-4H-9D task \"Restrictions\" (2026-12-28)"
    },
    {
      "text": "No GitHub Push.",
      "source": "Stage 4Q-4H-9D task \"Restrictions\" (2026-12-28)"
    },
    {
      "text": "No PR.",
      "source": "Stage 4Q-4H-9D task \"Restrictions\" (2026-12-28)"
    },
    {
      "text": "No Merge.",
      "source": "Stage 4Q-4H-9D task \"Restrictions\" (2026-12-28)"
    },
    {
      "text": "No credentials access.",
      "source": "Stage 4Q-4H-9D task \"Restrictions\" (2026-12-28)"
    },
    {
      "text": "No historical Git rewriting.",
      "source": "Stage 4Q-4H-9D task \"Restrictions\" (2026-12-28)"
    },
    {
      "text": "No deployment.",
      "source": "Stage 4Q-4H-9D task \"Restrictions\" (2026-12-28)"
    },
    {
      "text": "Push to GitHub.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Create Pull Requests.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Merge Pull Requests.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Modify remote branches.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Modify AWS.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Execute CloudFormation.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Deploy Lambda.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Activate EventBridge.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Activate SQS mappings.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Retrieve credentials.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Change GitHub permissions.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Begin Q1 implementation.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    },
    {
      "text": "Resume CONTEXT-COMPRESSION.",
      "source": "Stage 4Q-4H-11A task \"DO NOT\" (2026-12-28)"
    }
  ],
  "blockers": [
    "reserved-concurrency-availability",
    "gates-not-implemented",
    "rollback-evidence",
    "fresh-mapping-and-drift"
  ],
  "unverified": [
    {
      "id": "U3",
      "item": "Notification SQS mapping state (fresh)",
      "critical_for": [
        "change-set",
        "deployment"
      ]
    },
    {
      "id": "U4",
      "item": "Stack drift of flight-m1-fetch-prices and foundation",
      "critical_for": [
        "change-set",
        "deployment"
      ]
    },
    {
      "id": "U5",
      "item": "Live GetTemplate of flight-m1-fetch-prices equals the repo M1 builder output",
      "critical_for": [
        "change-set",
        "deployment"
      ]
    },
    {
      "id": "U6",
      "item": "Full rollback evidence",
      "critical_for": [
        "deployment"
      ]
    },
    {
      "id": "U7",
      "item": "External hash-pin files (Windows Stage 2A/3 tool folders)",
      "critical_for": [
        "change-set",
        "deployment"
      ]
    },
    {
      "id": "U8",
      "item": "handoff/1.2 replacement flow not yet validated by formal Test C",
      "critical_for": []
    },
    {
      "id": "U9",
      "item": "Current Windows working tree, and whether the Stage 4Q-4H documentation commits are applied on Windows",
      "critical_for": []
    },
    {
      "id": "U11",
      "item": "Fresh read-back of AccountLimit.UnreservedConcurrentExecutions and of the current reserved concurrency of flight-parser and flight-parser-wrapper",
      "critical_for": [
        "change-set",
        "deployment"
      ]
    }
  ],
  "resolved_uncertainties": [
    {
      "id": "U1",
      "item": "Windows tree SHA of d91354a vs dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd",
      "resolved_in": "0.4",
      "date": "2026-12-26",
      "evidence": "Windows commit d91354a870ab9072e6a46b843e65d0fe6a9b9f05 tree dac92eeee5018b8879bcf05e4cb92aa7cc49f6fd parent 7e9322a003f332fa45e3e0c9e4fc3b73d8621ebc",
      "label": "C",
      "source": "owner Windows PowerShell output (CROSS-AGENT-SYNC-GATE.md §I tree check), relayed in the Stage 4Q-4H-3 task"
    },
    {
      "id": "U10",
      "item": "Restricted evidence store: location and access not yet decided (proposed: a private repository); until then the restricted record is owner-held and in the Claude cloud workspace",
      "resolved_in": "0.6",
      "date": "2026-12-26",
      "evidence": "private repository d6140085-dotcom/flight-fare-finder-evidence created by the owner; Q0 e80266a8719983496d08e88e58999e1072d0928a merged as cb7ce5810e38a06517ecd34a59ca18b6fcbb9919, tree 4827bfc781309a2050052485939f33233966313b",
      "label": "R",
      "source": "Claude cloud read-only verification (git fetch, tree and manifest hashes); owner-reported creation and merge"
    },
    {
      "id": "U2",
      "item": "Quota case current disposition",
      "resolved_in": "0.7",
      "date": "2026-12-28",
      "evidence": "owner AWS CLI read-back 2026-12-28 (ap-southeast-2): the increased AccountLimit.ConcurrentExecutions is applied and meets the required concurrency (value RESTRICTED; evidence revision E1, PENDING publication)",
      "label": "C",
      "source": "owner AWS CLI output relayed in the Stage 4Q-4H-9C task text"
    }
  ],
  "decisions_active": [
    {
      "id": "D1",
      "decision": "full-delta allowlist change-set gate",
      "date": "2026-12-25",
      "label": "C"
    },
    {
      "id": "D2",
      "decision": "artifact and IaC commits recorded separately",
      "date": "2026-12-25",
      "label": "C"
    },
    {
      "id": "D3",
      "decision": "foundation IAM drift reconciled in a separate stage",
      "date": "2026-12-25",
      "label": "C"
    }
  ],
  "superseded_decisions": [
    {
      "id": "S1",
      "decision": "fetch-prices-pin Code-only change-set gate",
      "superseded_by": "D1",
      "date": "2026-12-25",
      "match": [
        "fetch-prices-pin",
        "Code-only"
      ]
    },
    {
      "id": "S2",
      "decision": "assumption that production runs vDZA",
      "superseded_by": "owner read-back 2026-12-25",
      "date": "2026-12-25",
      "match": [
        "already deployed",
        "production runs vDZA"
      ]
    },
    {
      "id": "S3",
      "decision": "v0.2 paraphrased constraint list",
      "superseded_by": "v0.3 verbatim list",
      "date": "2026-12-26",
      "match": [
        "No AWS IAM modifications."
      ]
    }
  ],
  "open_tasks_confirmed": [
    {
      "id": "T2",
      "task": "Design the corrected Deployment Provenance Gate."
    },
    {
      "id": "T3",
      "task": "Implement offline verification for separate Artifact and IaC commits."
    },
    {
      "id": "T4",
      "task": "Implement S3 Object Version integrity verification."
    },
    {
      "id": "T5",
      "task": "Implement the complete M1 → M1.4 Change Set Safety Gate."
    },
    {
      "id": "T6",
      "task": "Collect complete Rollback Evidence."
    },
    {
      "id": "T7",
      "task": "Re-run regression tests."
    },
    {
      "id": "T9",
      "task": "Integrate the actual CROSS-AGENT-HANDOFF v1.2 specification and remediate findings from ChatGPT's independent review."
    },
    {
      "id": "T13",
      "task": "Implement the Public SSOT integration locally, using the approved dual-repository architecture."
    },
    {
      "id": "T14",
      "task": "ChatGPT will independently review the patch before requesting any GitHub publication authorization."
    },
    {
      "id": "T15",
      "task": "Determine the minimum additional READ-ONLY AWS queries required to verify: Account unreserved concurrency. Existing parser reserved concurrency. Existing wrapper reserved concurrency. Production Lambda configuration freshness."
    },
    {
      "id": "T16",
      "task": "ChatGPT will perform independent review before requesting any new remote-write authorization."
    },
    {
      "id": "T17",
      "task": "Complete the final local integration of Public SSOT v0.7 after Private E1 has been merged."
    }
  ],
  "completed_tasks": [
    {
      "id": "T1",
      "task": "Complete the Git Tree identity check between Claude Cloud and Windows Local.",
      "completed": "2026-12-26",
      "evidence": "U1 resolved (owner-verified tree)"
    },
    {
      "id": "T10",
      "task": "ChatGPT will perform the independent review and determine final acceptance.",
      "completed": "2026-12-26",
      "evidence": "Cross-agent round trip PASS, ChatGPT independent review (owner-relayed) [R]"
    },
    {
      "id": "T11",
      "task": "Prepare the Shared Single Source of Truth Repository Integration.",
      "completed": "2026-12-26",
      "evidence": "dual-repository architecture APPROVED (Stage 4Q-4H-5, owner-relayed) [R]"
    },
    {
      "id": "T12",
      "task": "ChatGPT will independently review the integration design before any GitHub remote write is authorized.",
      "completed": "2026-12-26",
      "evidence": "ChatGPT review and owner approval of the architecture (owner-relayed) [R]"
    },
    {
      "id": "T8",
      "task": "Wait for Lambda Concurrency Quota approval before deployment.",
      "completed": "2026-12-28",
      "evidence": "owner AWS CLI read-back 2026-12-28: increased account limit applied (value RESTRICTED) [C]"
    }
  ],
  "ai_suggestions": [
    "Add scripts/test_sync_gate.py to .github/workflows/ci.yml",
    "Give the critical-field table a generated-from-JSON option"
  ],
  "conflicts": [],
  "next_action": {
    "action": "ChatGPT independently reviews the Stage 4Q-4H-12B candidate (PR B: one Public SSOT v0.7 commit on public main 325ac75, after PR A #46 merged) before the owner decides on the PR B branch push.",
    "source_task": "T16",
    "preconditions": "PR A #46 merged as 325ac75 with GitHub Actions CI PASS; self-check, public check, literal scans and the history check on 325ac75 -> PR B PASS; fresh-clone verification of private main 7efbf29 PASS; script SHA-256 7af270f2...16da unchanged.",
    "requires_user_authorization": "pushing the PR B branch, opening the PR B pull request, merging it, and every later remote write need their own owner decision",
    "out_of_scope": "Push, PR, merge, repository settings, AWS writes or calls, change sets, Lambda configuration, EventBridge or SQS activation, credentials, Q1 binding, CONTEXT-COMPRESSION."
  },
  "verification_status": {
    "historical_evidence_integrity": {
      "status": "VERIFIED",
      "label": "R",
      "date": "2026-12-26",
      "scope": "private record: Q0 (tree, manifests v1/v2, evidence references, historical receipts) and evidence revision E1 (manifest v3, append-only), on a fresh clone of private main 7efbf29",
      "verified_at": "2026-12-28"
    },
    "current_production_verification": {
      "status": "NOT_ESTABLISHED",
      "last_read_back": "2026-12-25",
      "label": "C",
      "note": "a valid manifest does not establish fresh AWS runtime state; the 2026-12-28 owner read-back covers AccountLimit.ConcurrentExecutions only",
      "latest_partial_read_back": "2026-12-28 (account concurrency limit only)"
    },
    "deployment_readiness": {
      "status": "BLOCKED",
      "reason": "see blockers"
    },
    "owner_authorization": {
      "status": "NOT_GRANTED",
      "note": "this state grants no deployment, change-set or remote-write permission"
    }
  },
  "transition": {
    "from": "0.6",
    "to": "0.7",
    "date": "2026-12-28",
    "evidence_changes": [
      "account_quota.readbacks.2026-12-28 added: owner AWS CLI read-back of AccountLimit.ConcurrentExecutions (ap-southeast-2), value RESTRICTED (reference EV-ACCOUNT-QUOTA-READBACKS-2026-12-28-LIMIT), evidence PENDING [C]",
      "restricted_record.evidence_repository.revisions: E1 prepared locally, PENDING_PUBLICATION [R]",
      "restricted_record.evidence_repository.revisions E1: VERIFIED (PR #2 merge 7efbf29, fresh-clone verification 2026-12-28) [R]; account_quota.readbacks.2026-12-28.evidence_status VERIFIED",
      "publication.pull_requests.pr_a: PR #46 MERGED as 325ac75 (tree dac92ee, equal to the IaC tree), GitHub Actions CI PASS [R]"
    ],
    "dependent_changes": [
      "account_quota: account limit check PASS, account-limit blocker RESOLVED, increase request RESOLVED, reserved-concurrency availability PENDING_READ_BACK",
      "blockers: 'quota' replaced by 'reserved-concurrency-availability'; deployment readiness stays BLOCKED",
      "unverified: U2 resolved; U11 added (fresh unreserved and reserved-concurrency read-back)",
      "open_tasks_confirmed: T8 completed; T15 and T16 added from the Stage 4Q-4H-9C task",
      "review_findings: SECURITY-02 and SECURITY-03 IMPLEMENTED / INDEPENDENT REVIEW PENDING",
      "review_findings SECURITY-02/03/04: PASSED PRIOR OFFLINE REVIEW (owner task text) [C]",
      "publication.pull_requests.pr_b: LOCAL_PREPARED on 325ac75; push and merge are not authorized"
    ],
    "bookkeeping_changes": [
      "gate_version cross-agent-sync/0.5.2 (evidence revisions, PENDING references, dated quota read-backs)",
      "publication.policy_version 1.4 (account_quota and review_findings classified; read-back limits RESTRICTED)",
      "git_refs: evidence E1 commit and tree",
      "key_dates_versions",
      "authorization (Stage 4Q-4H-9C scope)",
      "constraints 50-62 appended (Stage 4Q-4H-9C, verbatim)",
      "verification_status notes",
      "next_action",
      "version/as_of",
      "review_findings: SECURITY-04 added (Stage 4Q-4H-9D)",
      "authorization (Stage 4Q-4H-9D scope)",
      "constraints 63-69 appended (Stage 4Q-4H-9D, verbatim)",
      "as_of (Stage 4Q-4H-9D revision of unpublished v0.7)",
      "git_refs.evidence_e1_merge_commit; evidence_repository.main_commit/main_tree",
      "authorization (Stage 4Q-4H-11A scope)",
      "constraints 70-82 appended (Stage 4Q-4H-11A, verbatim)",
      "open_tasks_confirmed: T17 added",
      "next_action",
      "as_of (Stage 4Q-4H-11A revision of unpublished v0.7)",
      "git_refs.main_at_as_of 325ac75; git_refs.pr_a_merge_commit",
      "authorization (Stage 4Q-4H-12B scope)",
      "key_dates_versions: PR A merge",
      "next_action",
      "as_of (Stage 4Q-4H-12B revision of unpublished v0.7)"
    ],
    "unchanged": [
      "production (M1 legacy, 2026-12-25 snapshot, including its historical concurrency references)",
      "artifact (NOT DEPLOYED)",
      "target (reserved concurrency 5 and 1)",
      "tree identity (PASS - OWNER-VERIFIED)",
      "Q0 pins and digests",
      "historical receipts",
      "U3-U9",
      "deployment readiness BLOCKED",
      "authorization NOT_GRANTED"
    ]
  },
  "restricted_record": {
    "classification": "RESTRICTED",
    "location": "private evidence repository (see evidence_repository); the Claude cloud workspace and the owner hold copies",
    "manifest_sha256": "4b99f7a2f23bb75588bd5c6fc2334990b0f688b706227b275fc9ea5c7a0c4576",
    "evidence_refs": [
      "EV-ACCOUNT",
      "EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-CODE-SHA256",
      "EV-PRODUCTION-FUNCTIONS-FLIGHT-PARSER-WRAPPER-CODE-SHA256",
      "EV-PRODUCTION-CONCURRENCY-LIMIT",
      "EV-PRODUCTION-CONCURRENCY-UNRESERVED",
      "EV-ARTIFACT-BUCKET",
      "EV-ARTIFACT-VERSION-ID"
    ],
    "full_state": {
      "version": "0.4",
      "sha256": "b78c09c331d3900b3d464876401b66b361c2839f5c94f04fe8d77fee619b778c",
      "commit": "33c17f9d064f0d1285bf4bd0c6457c8e6aa3b53f"
    },
    "historical_receipts": [
      {
        "name": "2026-12-26-stage4q-4h-claude.json",
        "state_version": "0.2",
        "sha256": "26c2eab092481bc9760c355a3e2d64458b0c0f2d24bc446945fa3c116eeb45e5"
      },
      {
        "name": "2026-12-26-stage4q-4h2-claude.json",
        "state_version": "0.3",
        "sha256": "b178e7157a73994fd2d12faf490c276f4534e863dc5b0367e4b15a673ecdcac7"
      },
      {
        "name": "2026-12-26-stage4q-4h3-claude.json",
        "state_version": "0.4",
        "sha256": "e009d926e71536361607ea4ce16a5bcb34a52a870180119aa8490121435ea85a"
      }
    ],
    "evidence_repository": {
      "name": "d6140085-dotcom/flight-fare-finder-evidence",
      "visibility": "private",
      "q0_commit": "e80266a8719983496d08e88e58999e1072d0928a",
      "merge_commit": "cb7ce5810e38a06517ecd34a59ca18b6fcbb9919",
      "q0_tree": "4827bfc781309a2050052485939f33233966313b",
      "manifest_v1_sha256": "4b99f7a2f23bb75588bd5c6fc2334990b0f688b706227b275fc9ea5c7a0c4576",
      "manifest_v2_sha256": "3161ff78f31faed3f5ad0d7f78ce45c19a7816c97f498f34f52640d1d9bee42c",
      "manifest_v2_schema": "flight-restricted-record/2",
      "branch": "main",
      "verified_at": "2026-12-26",
      "label": "R",
      "verified_by": "Claude cloud: tree computed from file bytes, both manifest digests, verify_q0 and verify-restricted PASS (Stage 4Q-4H-7E and 4Q-4H-9A preflight); ChatGPT reported its own checks (owner-relayed)",
      "scope": "historical evidence integrity only; not current production state",
      "revisions": [
        {
          "id": "E1",
          "title": "2026-12-28 owner Lambda account quota read-back",
          "status": "VERIFIED",
          "commit": "e4a71afec36fc9cd3efb449d9781cff47677c5ce",
          "commits": [
            "faa55665468d67ea2b802b08d0c5d9b7730edb1d",
            "e4a71afec36fc9cd3efb449d9781cff47677c5ce"
          ],
          "tree": "527741901301d9825a07d07331abff7bdccda438",
          "base_commit": "cb7ce5810e38a06517ecd34a59ca18b6fcbb9919",
          "merge_commit": "7efbf29a4c7c18e90d6e22eceee1706c4433e747",
          "manifest_v3_sha256": "0f105c26247bb25ad27bc6273463c5bac3026a1c18d4cd9ca300a1937efeec8b",
          "manifest_v3_schema": "flight-restricted-record/3",
          "adds": [
            "evidence/EV-ACCOUNT-QUOTA-READBACKS-2026-12-28-LIMIT.json",
            "manifest-v3.json",
            "snapshots/2026-12-28/production-runtime/lambda-get-account-settings.json",
            "tools/test_verify_record.py",
            "tools/verify_record.py"
          ],
          "evidence_refs": [
            "EV-ACCOUNT-QUOTA-READBACKS-2026-12-28-LIMIT"
          ],
          "prepared_at": "2026-12-28",
          "label": "R",
          "note": "published: branch pushed 2026-12-28 (Stage 4Q-4H-10B), merged into private main by the owner as PR #2 (merge commit 7efbf29, parents cb7ce58 and e4a71af, tree equal to the E1 tree); append-only on the Q0 merge. Verification is bookkeeping integrity only, not production verification",
          "published_at": "2026-12-28",
          "pull_request": 2,
          "branch": "e1/quota-readback-2026-12-28",
          "verified_at": "2026-12-28",
          "verified_by": "Claude cloud, fresh clone of private main (HEAD 7efbf29, tree 5277419), approved verifiers tools/verify_record.py and the public gate verify-evidence (Stage 4Q-4H-11A)",
          "prepared_by": "Claude cloud"
        }
      ],
      "main_commit": "7efbf29a4c7c18e90d6e22eceee1706c4433e747",
      "main_tree": "527741901301d9825a07d07331abff7bdccda438"
    }
  },
  "account_quota": {
    "label": "C",
    "account_limit_check": "PASS",
    "account_limit_blocker": "RESOLVED",
    "increase_request": "RESOLVED",
    "reserved_concurrency_availability": "PENDING_READ_BACK",
    "historical": {
      "field": "production.concurrency.limit",
      "observed_at": "2026-12-25",
      "status": "below the required concurrency at that date (historical; its evidence record is unchanged)"
    },
    "readbacks": {
      "2026-12-28": {
        "limit": {
          "$redacted": "RESTRICTED",
          "ref": "EV-ACCOUNT-QUOTA-READBACKS-2026-12-28-LIMIT",
          "digest": "sha256:c02777c42b9fe94ce3b87adc36a9f8c507950ace65245b3fff0023ccbec203c5"
        },
        "meets_required": true,
        "setting": "AccountLimit.ConcurrentExecutions",
        "region": "ap-southeast-2",
        "command": "aws lambda get-account-settings --region ap-southeast-2 --query \"AccountLimit.ConcurrentExecutions\" --output text",
        "label": "C",
        "source": "owner AWS CLI read-back, output relayed in the Stage 4Q-4H-9C task text",
        "classification": "CONFIRMED - OWNER-PROVIDED AWS CLI OUTPUT",
        "observed_at": "2026-12-28",
        "evidence_status": "VERIFIED",
        "evidence_revision": "E1",
        "detailed_numeric_evidence": "RESTRICTED",
        "unverified_metadata": [
          "observation time",
          "request ID",
          "AWS account identity (no sts get-caller-identity)",
          "CLI profile and version"
        ],
        "not_established": [
          "AccountLimit.UnreservedConcurrentExecutions (the task text names it AccountUsage.UnreservedConcurrentExecutions; in the Lambda GetAccountSettings API it is a field of AccountLimit)",
          "current reserved concurrency of flight-parser and flight-parser-wrapper",
          "current deployment state",
          "CloudFormation drift status",
          "artifact deployment provenance",
          "rollback readiness"
        ],
        "evidence_verified": "integrity of the private record (revision E1, merged as 7efbf29) verified on a fresh clone 2026-12-28; the value itself is the owner's AWS CLI output and was not re-collected from AWS"
      }
    }
  },
  "review_findings": [
    {
      "id": "SECURITY-02",
      "title": "evidence commit binding",
      "status": "PASSED PRIOR OFFLINE REVIEW",
      "commit": "d98a0ffa157d71596375452d0a7f83229f0b54d9",
      "since": "gate cross-agent-sync/0.5.1",
      "label": "C",
      "note": "Claude-reported test results; ChatGPT verified the patch-package hashes, full execution review pending",
      "review": "independent offline review by ChatGPT, as stated in the Stage 4Q-4H-11A task text"
    },
    {
      "id": "SECURITY-03",
      "title": "Claude-Session exception limited to commit-message trailers",
      "status": "PASSED PRIOR OFFLINE REVIEW",
      "commit": "d98a0ffa157d71596375452d0a7f83229f0b54d9",
      "since": "disclosure policy 1.3",
      "label": "C",
      "note": "Claude-reported test results; ChatGPT verified the patch-package hashes, full execution review pending",
      "review": "independent offline review by ChatGPT, as stated in the Stage 4Q-4H-11A task text"
    },
    {
      "id": "SECURITY-04",
      "title": "read-back script output limited to an explicit field allowlist",
      "status": "PASSED PRIOR OFFLINE REVIEW",
      "commit": "5dd0521f9c9a9d5a4cce82a87ecd078c707fdf44",
      "since": "read-back script, Stage 4Q-4H-9D",
      "label": "C",
      "note": "--query projection plus an in-script allowlist of scalar fields; Environment and caller ARNs never written; tested against a mocked AWS CLI only (no AWS call); Windows PowerShell 5.1 compatibility checked statically",
      "review": "independent offline review by ChatGPT, as stated in the Stage 4Q-4H-11A task text",
      "script_sha256": "7af270f290d3b41ec408a13b62a1e2e0c62d82813336169262bcf8edce9f16da"
    }
  ]
}
```
<!-- sync-state:end -->
