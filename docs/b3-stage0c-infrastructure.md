# B3 Stage 0-C — offline infrastructure templates

Status: **offline templates only, NOT DEPLOYED.** Builder: `aws/stacks/build_b3_stage0c.py`;
tests: `aws/tests/test_m14_b3_stage0c.py`. Rendering a template changes nothing in AWS; every stage
below needs its own explicit approval, a reviewed change set and the verification listed.

Inputs: the B3-A read-only audit (2026-12-11), the B3-B design, the B6-3D safety contract, the
Stage 0-A canary gate (#43) and the Stage 0-B client hardening (#44).

## 1. Resource inventory

| Resource | Today (B3-A) | Owner after B3 | Template |
|---|---|---|---|
| `flight-parser`, `flight-parser-wrapper` | stack `flight-m1-fetch-prices`, M1 inline code, shared role | same stack, same names | `fetch_prices_target` |
| EventBridge `flight-price-check` | same stack, DISABLED | unchanged (default DISABLED) | unchanged |
| `flight-fare-notification` + SQS trigger | stack `flight-m1-email-on-target`, M1 code, trigger **Enabled** | same stack, same mapping | M1 builder (Stage 1), then `email_on_target_target` |
| `flight-save-subscription`, `flight-list-subscriptions` | stack `flight-m1-subscribe-api` | same stack, roles only | `subscribe_api_target` |
| `flight-fare-queue` | created directly (no stack), visibility 180, no DLQ | **imported** into `flight-b3-fare-queue` (Retain) | `fare_queue_import`, then `fare_queue_target` |
| `flight-lambda-role` | created directly, shared by 5 functions | unchanged, unused after migration; deleted only by a later approval | none (never extended) |
| 5 per-function roles | absent | `flight-b3-foundation` | `foundation` |
| `flight-fare-queue-dlq`, `flight-parser-failures`, `flight-wrapper-failures` | absent | `flight-b3-foundation` (Retain) | `foundation` |
| `partner_link_state` | absent | `flight-b6-partner-link-state` (existing builder) | `build_b6_partner_link_state.py` |
| Alarms + fan-out metric filter | unknown (alarms not readable by the audit identity) | `flight-b3-monitoring` | `monitoring` |
| `subscriptions`, `notification_history` | created directly | unchanged (no template touches a table) | none |
| Artifact bucket `flight-artifacts-<account>` | **not verified to exist** (documented in `docs/deploy/github-actions-oidc.md`) | owner bootstrap | none (blocker) |

## 2. IAM role matrix (`role_statements`)

Trust: `lambda.amazonaws.com` only. Logs: `logs:CreateLogStream` / `logs:PutLogEvents` on the
function's own log group (`.../log-group:/aws/lambda/<function>:*`; the groups already exist).
SSM: `ssm:GetParameter` on the listed parameters only, plus `kms:Decrypt` on `*` conditioned on
`kms:ViaService = ssm.ap-southeast-2.amazonaws.com` and `kms:EncryptionContext:PARAMETER_ARN` = those
parameters (only needed if a parameter uses a customer-managed key; the parameters' key and type are
unknown because the audit identity cannot describe parameters).

| Role | DynamoDB | SQS | Other |
|---|---|---|---|
| `flight-parser-role` | `Scan` subscriptions; `partner_link_state`: `UpdateItem` on `rate#*`, `GetItem`/`PutItem` on `link#*` (`dynamodb:LeadingKeys`) | `SendMessage` flight-fare-queue, flight-parser-failures | SSM `/flight/travelpayouts` |
| `flight-parser-wrapper-role` | `Scan` subscriptions | `SendMessage` flight-wrapper-failures | `lambda:InvokeFunction` flight-parser; SSM `/flight/travelpayouts` (dry run) |
| `flight-fare-notification-role` | `GetItem`/`Query`/`PutItem`/`UpdateItem` notification_history; `GetItem` subscriptions | `ReceiveMessage`/`DeleteMessage`/`GetQueueAttributes` flight-fare-queue | SSM `/flight/resend`, `/flight/dedup-pepper` |
| `flight-save-subscription-role` | `UpdateItem` subscriptions | — | — |
| `flight-list-subscriptions-role` | `Query` subscriptions | — | — |

`partner_link_state` permissions exist on `flight-parser-role` only; the shared role is never
extended. `/flight/dedup-pepper` is documented but its existence is unverified (blocker).

## 3. Queues and failure destinations

| Queue | Purpose | Settings | Producer | Consumer |
|---|---|---|---|---|
| `flight-fare-queue` (existing) | notification messages | Standard, SSE-SQS, retention 4 d; target: visibility **360 s**, redrive → DLQ, **maxReceiveCount 5** | parser | notification trigger (max concurrency 2, batch 5, partial-batch failures) |
| `flight-fare-queue-dlq` | notification messages that failed 5 receives (contain addresses) | Standard, SSE-SQS, 14 d, `RedriveAllowPolicy` byQueue = flight-fare-queue, TLS-only policy, Retain | SQS redrive | none (manual review) |
| `flight-parser-failures` | parser async OnFailure records (work item + data-free error) | Standard, SSE-SQS, 14 d, redrive denyAll, TLS-only, Retain | Lambda destination (parser role) | none |
| `flight-wrapper-failures` | wrapper async OnFailure records (FanOutIncomplete) | same | Lambda destination (wrapper role) | none |

Parser async: `MaximumRetryAttempts` 2, `MaximumEventAgeInSeconds` 1500 (shorter than the 30-min
schedule). Wrapper async: retries **0**, max age 1500. All failure paths are separate and none has an
automatic consumer.

## 4. Wrapper failure-recovery policy

**What Lambda keeps (AWS Lambda developer guide, "Capturing records of Lambda asynchronous
invocations").** For an async invocation that fails, the OnFailure destination receives an
*invocation record*: `requestContext` (request id, function ARN, `condition`, approximate invoke
count), `requestPayload` (the original event) and `responsePayload` (for an unhandled error:
`errorMessage`, `errorType`, `stackTrace`). Lambda does not retry a failed delivery; it emits
`DestinationDeliveryFailures` (permissions, size limits, unsupported target). The wrapper's
`requestPayload` is only the EventBridge schedule event: **it holds no work items**; the work-item
set is computed at run time from a Scan of `subscriptions` and cannot be recomputed later (the
table changes). So the record is useful only because the wrapper puts the set in `errorMessage`.

**Two outputs, two purposes (`farecheck/fanout.py`, `runner.py`):**

| Output | Where | Content | Use |
|---|---|---|---|
| run-start log line | wrapper log (30-day retention) | `fan-out start as_of=… window=… intended_count=N intended_sha256=… keys=<all keys>` | intended set even if the wrapper later dies |
| per-item log lines | wrapper log | `fan-out: item i/N <key>: <reason> (<class>)` for every non-accepted item | partial evidence after a crash |
| summary log line | wrapper log; `WrapperFanOutIncomplete` metric filter | counters, reasons, ≤ 50 keys per class (`MAX_LOG_KEYS`) | alarm + human triage; **not** a recovery record |
| recovery record | `FanOutIncomplete` message → `responsePayload.errorMessage` → `flight-wrapper-failures` (14 d) | JSON `FANOUT_RECOVERY_RECORD v1`: `as_of`, window, counters, `intended_count`, `intended_sha256`, `complete`, **all** keys by class `accepted` / `rejected` / `ambiguous` / `not_attempted` | exact reconstruction |

The record is bounded (`RECOVERY_MAX_BYTES` 64 KiB). With the template cap `MAX_WORK_ITEMS=500` and
15-character keys it is ≈ 10 KiB (tests: 100, 300, 500 items). If it ever would not fit, the
accepted list is dropped first and the record says `complete:false, omitted:[accepted]`; beyond
that every list is cut and it says `truncated:true` with `listed_counts`. `intended_count` and
`intended_sha256` are always kept, so `fanout.reconstruct()` reports `exact:false` rather than
presenting a partial list as the run. An exact reconstruction requires: complete record, every
class list equal to its counter, no key in two classes, and the SHA-256 over the sorted union equal
to `intended_sha256`.

**Manual recovery procedure (each replay separately approved; nothing is replayed automatically):**
1. Alarm (`fan-out-incomplete`, `flight-wrapper-failures-not-empty` or wrapper Errors) → receive
   the destination message (read-only receive; do not delete until the incident is closed).
2. `fanout.parse_recovery_message(record["responsePayload"]["errorMessage"])` → `reconstruct()`.
   If `exact` is false, treat every not-listed item as **unknown** (handled like ambiguous).
3. *Rejected* (definitely not queued) and *not attempted*: re-covered by the next run that
   selects their window (every run when the set ≤ 500; otherwise once per `windows` runs, each
   30 min, as recorded in `window`). An operator may re-invoke them sooner, with the record's
   `as_of`, after fixing any configuration error.
4. *Ambiguous* (timeout, 5xx, unknown, unconfirmed response) and *unknown*: the event may already
   be queued. Search the parser log for `<key>` around `as_of`; replay only if the parser never ran
   for it. A duplicate is still suppressed downstream (link cache, event id
   `skipped:duplicate_event`, dedup floor); never claim exactly-once.
5. *Wrapper died before raising* (Lambda timeout, out of memory, crash; `errorMessage` is Lambda's
   own text, `parse_recovery_message` returns None): take the intended set from the run-start log
   line (check its SHA-256), mark items with a per-item failure line by that class, and treat all
   others as unknown (step 4). The next runs re-cover them as in step 3.
6. `DestinationDeliveryFailures` on the wrapper (new alarm): the record was lost; use step 5.

**Limitations (explicit):** no outbox or job table (not authorized); a crash between invokes loses
per-item accepted/not-attempted detail (unknown items cost a manual parser-log check); a missed item
waits for its window's next run and a short-lived fare can be missed; log retention is 30 days and
the queue's 14 days.

## 5. CloudFormation change impact (from `impact()`; existing logical IDs all kept)

| Stack | Resource | Change | Replacement risk |
|---|---|---|---|
| fetch-prices | `Parser`, `Wrapper` | Code (inline → S3), Handler, Role, Timeout, MemorySize, ReservedConcurrentExecutions, Environment | none (FunctionName unchanged) |
| fetch-prices | `ParserInvokeConfig`, `WrapperInvokeConfig` | **added** | — |
| fetch-prices | `Schedule`, `SchedulePermission`, log groups | unchanged | none |
| email-on-target | `FareQueueTrigger` | Stage 1: `Enabled` true → false (live template → M1 builder); Stage 5: ScalingConfig, MaximumBatchingWindowInSeconds, then `Enabled` via TriggerState | none (EventSourceArn and logical ID unchanged; no second mapping) |
| email-on-target | `Notification` | Code, Handler, Role, Timeout, MemorySize, Environment | none |
| subscribe-api | `SaveFn`, `ListFn` | Role only | none |
| fare-queue | `FareQueue` | import unchanged (Retain), then RedrivePolicy + VisibilityTimeout | none (QueueName unchanged) |

Drift: every change goes through these stacks (no console edits). Import first records the queue
exactly as it is live. A failed stack update rolls back to the previous template; because Stage 1
leaves the trigger disabled and the schedule stays disabled, a rollback to M1 inline code cannot
deliver anything.

## 6. Deployment-stage mapping (each separately approved)

| Stage | Change set | Prerequisites | Verify |
|---|---|---|---|
| 1 Legacy suspension | update `flight-m1-email-on-target` with the M1 builder (TriggerState=DISABLED) | queue depth 0; no producer; mapping UUID recorded | mapping `Disabled`; no notification invocations |
| 2 Foundation | create `flight-b3-foundation`; then (separately) IMPORT `flight-b3-fare-queue` per §10 | Stage 1 | IAM simulation per §2; `deploy_verify queue-import` passes before, `verify_queue_import_result` (IMPORT_COMPLETE + drift IN_SYNC) after |
| 3 Data + monitoring | create `flight-b6-partner-link-state`; create `flight-b3-monitoring` (AlarmTopicArn) | topic exists and is subscribed | table TTL; alarms OK |
| 4 Parser/wrapper package (dry run) | upload `flight-fare-check.zip` to `artifacts/flight-fare-check/<sha>.zip`; update fetch-prices (`FarecheckMode=dry_run`, schedule DISABLED) | artifact bucket; Stage 2 roles; account concurrency ≥ 106; an environment-read path (§9.1) | `deploy_verify functions --stage fetch-prices` (§9, §9.1) passes, schedule and trigger observed DISABLED; one approved dry run |
| 5 Notification v2 + timing | (a) fare-queue target (change-set gate `fare-queue-target`); (b) email-on-target with `TriggerState=DISABLED`; (c) read-back gate `notification-pre-enable` | pepper parameter exists; DLQ exists (Stage 2); an environment-read path (§9.1) | every gate in §9 and §9.1 passes; trigger and schedule still DISABLED at the end of the stage; timing invariant with live values |
| 6 Trigger + blocked-pipeline check (**defined, not active**) | (d) enable-only update with the pre-enable report's `enable_parameters` (change-set gate `enable-trigger`); (e) `notification-post-enable`; parser `FarecheckMode=live`, `NotifyMessageVersion=2`; one manual wrapper run | a reviewed change activating Stage 6 (`FUTURE_RUNTIME_REQUIREMENTS`) | every message ends `blocked:`; zero Resend calls |
| 7 Schedule | `ScheduleState=ENABLED` | Stage 6 | 24–48 h of runs; alarms quiet |
| 8 Partner API canary | **needs a reviewed template change** (AffiliateLinkMode allows only `disabled`) | external items; canary config | test-inbox only |

## 7. Rollback plan

| Stage | Rollback | Data loss |
|---|---|---|
| 1 | none: the suspended state is the safe state (re-enabling M1 is never a fallback) | none |
| 2 | delete `flight-b3-foundation` only after every later stage is rolled back (later stacks reference its roles and queues by ARN); queues are Retain (delete deliberately). Import failures: §10 | none (queues empty) |
| 3 | delete the monitoring stack; the partner table is Retain | none |
| 4 | previous fetch-prices template (M1 inline code, shared role) with the schedule DISABLED | none |
| 5 | email-on-target with `TriggerState=DISABLED` first; then the previous template; fare-queue target → import template (removes the redrive) | messages wait in the queue (4 d) |
| 6–7 | `FarecheckMode=dry_run`, `ScheduleState=DISABLED`, `TriggerState=DISABLED` | none |

Only a version verified compliant may serve as a rollback target for notification code. No alias or
published M1 version is created.

## 8. Notification timing (`timing_check`)

Target: timeout 60 s < `CLAIM_SECONDS` 180 < visibility 360 (= 6 × timeout); 60 + 180 = 240 < 360
(120 s slack); `MAX_MESSAGE_AGE_HOURS` 20 < Resend idempotency window (24 h, **assumed**);
`maxReceiveCount` 5 (≥ 30 min of redelivery before the DLQ). A duplicate SQS delivery is skipped by
the exclusive claim and event id; a failed Resend call returns the message; a DLQ redrive older than
20 h is skipped as stale.

**Not resolved:** one message's worst-case planning path (≈ 5 history calls × 9 s, Resend 10 s,
subscription re-check 11 s ≈ 66 s) exceeds the 60 s timeout. Recovery relies on the Lambda timeout,
claim expiry (180 s), redelivery after visibility (360 s) and the Resend Idempotency-Key.

**Deployment acceptance test (Stage 8 canary, test inbox only, separately approved):**
1. *Timeout recovery:* for one approved run, lower only the notification function's Lambda
   timeout (e.g. to 5 s; the declared `LAMBDA_TIMEOUT_SECONDS` stays 60, so the claim invariant
   still holds conservatively) so the canary message's invocation is cut off during processing.
   Expect: the claim expires (180 s), SQS redelivers after visibility (360 s), the redelivery sends
   or replays with the same Idempotency-Key, and the inbox receives **exactly one** email;
   `notification_history` records one send. Restore the timeout afterwards.
2. *Duplicate suppression:* enqueue the identical canary message body twice (approved manual
   `SendMessage`). Expect one `sent` and one `skipped:duplicate_event`, one email.
3. *DLQ and alarm path:* confirm the queue's `RedrivePolicy` (DLQ, maxReceiveCount 5) by read-only
   inspection, and exercise the alarm action with an approved `SetAlarmState` on
   `flight-fare-queue-dlq-not-empty` (no message is failed on purpose in production).
Each needs explicit approval at the time; none is run by this change.

## 9. Artifact provenance and the trigger gate

A CloudFormation parameter is only what the deployer typed, so `VerifiedCodeSha256 ==
ExpectedCodeSha256` (template Rule `TriggerNeedsVerifiedV2Code`) is a **fail-safe, not evidence**:
it rejects a missing (`""`, the default), malformed (AllowedPattern) or mismatching value before any
resource changes. The evidence comes from an independent read-back (`aws/scripts/deploy_verify.py`,
offline; it never calls AWS and only reads JSON files of read-only CLI output):

1. **Bind to the commit.** The reviewer (not the deployer) checks out the reviewed main commit and
   runs `deploy_verify.py manifest --git-sha <sha>`; it refuses a dirty tree or `HEAD != sha` and
   rebuilds both deterministic packages → `code_sha256` per artifact, S3 key
   `artifacts/<artifact>/<sha>.zip`. Anyone can reproduce the same hashes from the same commit.
2. **Deploy with the trigger DISABLED** (`ArtifactGitSha=<sha>`, `ExpectedCodeSha256` from the
   manifest). What was uploaded to S3 does not matter for the check: Lambda copies the code at
   update time and reports its own `CodeSha256`.
3. **Read back** (read-only: `lambda get-function-configuration` with `Environment` stripped,
   `cloudformation describe-stacks`, `lambda get-event-source-mapping --uuid <recorded at Stage 1>`)
   and run `deploy_verify.py functions --stage notification-pre-enable`. It fails closed unless the
   live `CodeSha256` equals the **rebuilt** hash, handler/role/runtime/timeout/memory match, no
   layers, `State Active`, `LastUpdateStatus Successful`, `$LATEST`, stack `*_COMPLETE` with the
   reviewed `ArtifactGitSha`, trigger still DISABLED, and the mapping is the same UUID and queue.
4. **Enable only from the report (Stage 6, defined but not active).** Until a reviewed change
   activates Stage 6, the pre-enable report carries no `enable_parameters` and the `enable-trigger`
   change-set gate refuses. Once active, a passing report is the only source of `enable_parameters`
   (`TriggerState=ENABLED`, `VerifiedCodeSha256=<observed>`, unchanged `ArtifactGitSha` and
   `ExpectedCodeSha256`). Create the change set, then `deploy_verify.py change-set --kind
   enable-trigger`: exactly one Modify of `FareQueueTrigger`, property `Enabled` only, no
   replacement, parameters equal to the report. Any code change in the same update is refused,
   so the read-back cannot go stale.
5. **Post-enable read-back** (`notification-post-enable`): same hash, mapping `Enabled`, same UUID.

Parser/wrapper (Stage 4) use the same read-back with `--stage fetch-prices` (both functions, one
package, `FarecheckMode=dry_run`, `ScheduleState=DISABLED`). A wrong or missing hash at any step
stops the stage; nothing is enabled. A separate deployment-verifier service was not needed; if one
is wanted later it would run exactly these checks with a read-only role.

### 9.1 Runtime configuration attestation

**Why.** `CodeSha256` proves which code runs, not how it is configured: a function running the
reviewed code with `AFFILIATE_LINK_MODE=partner_api`, `DELIVERY_SCOPE=canary`,
`FARECHECK_MODE=live` or a short `CLAIM_SECONDS` would pass the code check. The code itself still
refuses unsafe delivery (handler locks, canary gate), but the gate must not *assume* the
environment the templates declare: drift, a console edit or a wrong parameter would go unseen.

**Evidence source.** Only the Lambda API: `aws/scripts/collect_runtime_attestation.py` (read-only;
run by the independent reviewer from the reviewed commit) calls `sts:GetCallerIdentity` and
`lambda:GetFunctionConfiguration` in one process and hands the response straight to
`deploy_verify.build_attestation`. The raw response is never printed, logged or written.

**Redaction (allowlist).** The attestation keeps the key *names*; *values* only for keys the B3
templates define (`public_keys()`); `TP_MARKER`, `TP_TRS`, `CANARY_RECIPIENT_SHA256` and every
unknown key are presence-only. The recipient digest is compared inside the collector against an
approved digest file (VERIFIED / MISMATCH / UNSET / UNVERIFIED) and never output. An unreadable
environment keeps only Lambda's error code, not its message. Credentials, tokens and the pepper
are not in the environment at all (SSM parameter names only).

**Binding.** Each attestation records the function ARN (account and Region), caller account and
ARN, `CodeSha256`, `RevisionId`, `LastModified`, the AWS `RequestId`, the read time, the stage, the
reviewed Git SHA and a SHA-256 over its own content. The gate fails closed unless:
the attestation is collector output with a request id and an intact digest; the ARN is exactly the
function in this account and `ap-southeast-2`; the caller is in this account; stage and commit
match; `CodeSha256` equals the rebuilt package and, with `RevisionId` and `LastModified`, the
separate configuration read-back (same revision); the read is at most 30 min old, not in the future
(2 min skew) and not before the last modification; and **every** contract setting is VERIFIED.

**Contract.** Per stage and function, the template's environment rendered with the stage's
parameter values, cross-checked against a hard-coded safety layer (`SAFETY`), so a template
regression cannot relax it. Only the settings a function reads are required; any key the stage
does not define is a MISMATCH.

| Stage | Function | Delivery-safety settings (all must be VERIFIED; plus every other key the template defines) |
|---|---|---|
| 4 `fetch-prices` | parser | `AFFILIATE_LINK_MODE=disabled`, `DELIVERY_SCOPE=disabled`, `FARECHECK_MODE=dry_run`, `NOTIFY_MESSAGE_VERSION=1`, canary keys empty, `TP_MARKER`/`TP_TRS` absent |
| 4 | wrapper | `FARECHECK_MODE=dry_run` (no affiliate/delivery keys: it reads none) |
| 5 `notification-pre-enable` | notification | `AFFILIATE_LINK_MODE=disabled`, `DELIVERY_SCOPE=disabled`, `EMAIL_TEMPLATE=reference`, `CLAIM_SECONDS=180`, `QUEUE_VISIBILITY_SECONDS=360`, `LAMBDA_TIMEOUT_SECONDS=60`, `LEGACY_HISTORY_READ=1`, `LEGACY_DUAL_WRITE=1`, `RECHECK_SUBSCRIPTION=1`, `MAX_MESSAGE_AGE_HOURS=20`, canary keys empty |

Both active stages also require read-backs showing the schedule rule `flight-price-check` DISABLED
and the SQS mapping (recorded UUID) Disabled; Stage 5 also requires the fare queue at visibility
360 s with redrive to the DLQ after 5 receives, equal to the attested `QUEUE_VISIBILITY_SECONDS`,
and the timing invariant evaluated with the live timeout, claim and visibility. General delivery
stays unavailable: no stage contract and no template allows `DELIVERY_SCOPE=general`.

**Stage 6 and later: defined, not active** (`FUTURE_RUNTIME_REQUIREMENTS`; the verifier refuses
them): Stage 6 adds the trigger enable and `FARECHECK_MODE=live`, `NOTIFY_MESSAGE_VERSION=2` with
affiliate and delivery still disabled; Stage 7 only `ScheduleState=ENABLED`; Stage 8 needs a reviewed
template change for `partner_api`, `DELIVERY_SCOPE=canary` with the approved route, month and
recipient digest on parser and notification, and marker/TRS presence-only.

**What it can and cannot prove.** The values come from the Lambda API, not from a person, and
anything not in the collector's format is rejected. But the files are produced on the reviewer's
machine: the digest detects corruption and casual edits, it is **not a signature**, and a reviewer
who fabricated every file could pass the gate. The trust anchors are the reviewer's independence
from the deployer and CloudTrail: the `RequestId`, caller and time can be matched to the
`GetFunctionConfiguration` management event (the Lambda API documents environment variables as
omitted from CloudTrail logs, so CloudTrail never shows the values). This is evidence, not proof.

**Permissions: currently fails closed.** The B3-A audit identity is explicitly denied
`kms:Decrypt`, so `GetFunctionConfiguration` returns `Environment.Error` and the attestation says
`UNREADABLE`: every runtime setting is UNVERIFIED and Stages 4 and 5 cannot pass. No KMS permission
is added here. Before Stage 4 the owner must choose one read path (separately approved):
(a) the owner runs the collector with their own administrator credentials (no IAM change; the
collector never outputs values), or (b) a narrowly scoped read grant for the reviewer:
`kms:Decrypt` only on the key that encrypts these functions' environments, only via
`lambda.ap-southeast-2.amazonaws.com`, only for the encryption context of these three function
names, which also requires changing the guardrail's explicit deny. Neither is implemented.

## 10. Fare-queue import safety

**Contract (AWS CloudFormation User Guide, "Import AWS resources into a CloudFormation stack
manually").** On import CloudFormation validates only that the resource exists, that the template
properties follow the resource schema, that required properties are present and that the resource
belongs to no other stack in the Region; **it does not compare the template with the live
configuration**, and an import operation creates, deletes and changes nothing. Every imported
resource needs a `DeletionPolicy`; a resource can be in one stack only; drift detection after the
import is the check that template and live queue match. `AWS::SQS::Queue` supports import and drift
detection (Resource type support table). `MaximumMessageSize` 1,048,576 is within the documented
range (1,024–1,048,576).

**Template (`fare_queue_import`):** one resource `FareQueue`, `DeletionPolicy`/`UpdateReplacePolicy`
Retain, the B3-A live values (visibility 180, retention 345,600, max size 1,048,576, delay 0, wait 0,
SSE-SQS), **no** RedrivePolicy, Tags, Outputs, Parameters or Rules. Import resources file:
`ResourceType AWS::SQS::Queue`, `LogicalResourceId FareQueue`, identifier `QueueUrl`
(`https://sqs.ap-southeast-2.amazonaws.com/<account>/flight-fare-queue`). The queue's redrive and
360 s visibility come later, in `fare_queue_target`, a normal UPDATE in Stage 5 behind the
`fare-queue-target` change-set gate (only `RedrivePolicy`, `VisibilityTimeout`; no replacement).

**PENDING (live state, verify immediately before the import; read-only):**
- `sqs get-queue-attributes --attribute-names All`: equal to the template; no RedrivePolicy,
  KMS key or RedriveAllowPolicy; queue empty and idle (trigger disabled at Stage 1).
- `sqs list-queue-tags`: none (else add them to the template first).
- `cloudformation describe-stack-resources --physical-resource-id <QueueUrl>`: no owning stack.
- `cloudformation get-template-summary` on the import template: `ResourceIdentifiers ["QueueUrl"]`
  for `FareQueue` (confirms the identifier contract from AWS, not from this repo).
- Then `deploy_verify.py queue-import` must pass. A queue access policy, if present, is not part
  of `AWS::SQS::Queue` and is left unchanged (reported as a note).

**Failure and rollback:**
| Failure | State | Action |
|---|---|---|
| change set creation fails (not found, schema, owned elsewhere, identifier) | stack `REVIEW_IN_PROGRESS`, nothing imported | delete the change set and the empty stack; fix the template; re-run the gates |
| execution fails | `IMPORT_ROLLBACK_COMPLETE`; queue untouched, not in the stack | delete the stack (it holds no resource); investigate |
| `IMPORT_ROLLBACK_FAILED` | unknown | stop; no further stack operation without review (Retain keeps the queue if the stack is deleted) |
| imported but drift ≠ IN_SYNC | queue in the stack, template ≠ live | do not apply the target; either a separately approved template correction to the live values or delete the stack (Retain → queue stays, back to the start) |
| target update fails (e.g. DLQ missing) | `UPDATE_ROLLBACK_COMPLETE`, queue back to import values | fix the dependency (Stage 2 DLQ) and retry under the gate |

Ownership: after the import only `flight-b3-fare-queue` defines the queue; the M1 stacks, the
foundation DLQ's `RedriveAllowPolicy` and the parser reference it by literal URL/ARN, which is not
ownership. Roll back later stages before deleting the foundation stack.

## 11. Remaining deployment blockers

1. Artifact bucket `flight-artifacts-<account>` existence, versioning and access (unverified).
2. `/flight/dedup-pepper` existence and type; SSM parameter key types (audit identity denied).
3. Owner checks of the audit gaps (Lambda environment, alarms, Scheduler, other buses).
4. Alarm SNS topic and its subscription (explicit `AlarmTopicArn`).
5. Change sets need `CAPABILITY_NAMED_IAM` (named roles) and a resource-import change set for the queue.
6. External: marker sharing, Partner Links API limit, Aviasales year (blocker 12), Resend window,
   Skyscanner/Trip.com authorization, booking attribution monitoring.
7. Stage 8 needs a separately reviewed template change to allow `partner_api`.
8. Worst-case notification time (§8) and wrapper dry-run time remain planning risks.
9. **Lambda account concurrency (PENDING):** reserved concurrency 5 + 1 needs an account limit of
   at least 106 (Lambda keeps 100 unreserved); new accounts may start lower. Read-only check:
   `lambda get-account-settings`. Otherwise Stage 4 fails and rolls back.
10. **Fare-queue import facts (PENDING):** live attributes, tags, ownership and the identifier
    summary (§10) must be re-read immediately before the import.
11. **Recovery-record delivery (PENDING):** no AWS document found states an `errorMessage` length
    limit for destination records; the record is kept ≤ 64 KiB. Confirm once, separately approved,
    in the Stage 6 blocked-pipeline check: one wrapper run in live mode whose `PARSER_FUNCTION`
    temporarily names a function that does not exist (nothing can be invoked; the first item is
    rejected as a configuration error, the rest not attempted) must leave an exact record in
    `flight-wrapper-failures`. (Throttling the parser is not a test: an asynchronous invoke is
    accepted with 202 even when the function is throttled.)
12. **Runtime-setting read path (PENDING, §9.1):** the audit identity cannot read Lambda
    environments (explicit `kms:Decrypt` deny), so the runtime gate fails closed until the owner
    approves read path (a) or (b).
