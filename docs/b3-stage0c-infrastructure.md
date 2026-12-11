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

1. **No automatic replay.** Wrapper async retries are 0: a retried wrapper run would be a new run
   with a new `as_of`, re-invoking every item.
2. **Durable record.** When fan-out is incomplete the wrapper raises `FanOutIncomplete`; Lambda
   writes the invocation record (request + error message) to `flight-wrapper-failures`. The message
   carries the counters, `as_of`, and the work-item keys (`ORIG-DEST#YYYY-MM`, no personal data)
   grouped as `rejected_items`, `ambiguous_items`, `not_attempted_items` (≤ 50 listed per class).
3. **Monitoring.** `flight-parser-wrapper-fan-out-incomplete` (log metric filter), wrapper
   errors/throttles, and `flight-wrapper-failures-not-empty`, all to the explicit alarm topic.
4. **Recovery by class.**
   - *Rejected* (definitely not queued: connection failed, throttled, function not ready, config
     error) and *not attempted* (time budget, after a config error): the next scheduled run
     (≤ 30 min) re-covers every item automatically; an operator may deliberately re-invoke a listed
     item sooner (separately approved), after fixing a config error.
   - *Ambiguous* (timeout, 5xx, unknown, unexpected response): the event may already be queued.
     Check the parser's log for that item and `as_of` first; replay only if it never ran. A duplicate
     is still handled downstream (link cache hit, same event id → `skipped:duplicate_event`, or a new
     event under the dedup floor).
5. **Not exactly-once.** Ambiguous invokes can duplicate work; missed items wait for the next run,
   and a short-lived fare can be missed. No outbox or job table is introduced.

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
| 2 Foundation | create `flight-b3-foundation`; IMPORT `flight-b3-fare-queue` (`fare_queue_import` + import-resources file) | Stage 1 | IAM simulation per §2; queue attributes unchanged; drift IN_SYNC |
| 3 Data + monitoring | create `flight-b6-partner-link-state`; create `flight-b3-monitoring` (AlarmTopicArn) | topic exists and is subscribed | table TTL; alarms OK |
| 4 Parser/wrapper package (dry run) | upload `flight-fare-check.zip` to `artifacts/flight-fare-check/<sha>.zip`; update fetch-prices (`FarecheckMode=dry_run`, schedule DISABLED) | artifact bucket; Stage 2 roles | both functions' `CodeSha256` == `ExpectedCodeSha256`; one approved dry run |
| 5 Notification v2 + timing | update fare-queue (`fare_queue_target`), then email-on-target (`TriggerState=DISABLED`), then read the live CodeSha256 and update again with `TriggerState=ENABLED`, `VerifiedCodeSha256=<observed>` | pepper parameter exists | timing invariant with live values; CFN Rule refuses ENABLED unless hashes match |
| 6 Blocked-pipeline check | parser `FarecheckMode=live`, `NotifyMessageVersion=2`; one manual wrapper run | Stage 5 | every message ends `blocked:`; zero Resend calls |
| 7 Schedule | `ScheduleState=ENABLED` | Stage 6 | 24–48 h of runs; alarms quiet |
| 8 Partner API canary | **needs a reviewed template change** (AffiliateLinkMode allows only `disabled`) | external items; canary config | test-inbox only |

## 7. Rollback plan

| Stage | Rollback | Data loss |
|---|---|---|
| 1 | none: the suspended state is the safe state (re-enabling M1 is never a fallback) | none |
| 2 | delete `flight-b3-foundation` (queues are Retain: delete them deliberately); remove the queue from `flight-b3-fare-queue` by deleting that stack (Retain keeps the queue) | none (queues empty) |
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

## 9. Remaining deployment blockers

1. Artifact bucket `flight-artifacts-<account>` existence, versioning and access (unverified).
2. `/flight/dedup-pepper` existence and type; SSM parameter key types (audit identity denied).
3. Owner checks of the audit gaps (Lambda environment, alarms, Scheduler, other buses).
4. Alarm SNS topic and its subscription (explicit `AlarmTopicArn`).
5. Change sets need `CAPABILITY_NAMED_IAM` (named roles) and a resource-import change set for the queue.
6. External: marker sharing, Partner Links API limit, Aviasales year (blocker 12), Resend window,
   Skyscanner/Trip.com authorization, booking attribution monitoring.
7. Stage 8 needs a separately reviewed template change to allow `partner_api`.
8. Worst-case notification time (§8) and wrapper dry-run time remain planning risks.
