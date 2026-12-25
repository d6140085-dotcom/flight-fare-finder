"""B3 Stage 0-C: offline CloudFormation templates for the staged M1 -> M1.4/B6-3D migration.

NOTHING HERE IS DEPLOYED. These builders only render JSON; creating change sets, uploading
packages or applying any of it is a separate, explicitly approved stage (docs/b3-stage0c-
infrastructure.md). Account IDs in tests are synthetic.

Stacks (existing ones keep their names and every logical ID; see `impact`):
  flight-b3-foundation   NEW. Five per-function roles, the notification DLQ, the parser and
                         wrapper failure-destination queues (+ TLS-only queue policies).
  flight-b3-fare-queue   NEW, by IMPORT of the existing flight-fare-queue (created directly,
                         not by a stack). `fare_queue_import` matches the live attributes
                         recorded in the B3-A audit; `fare_queue_target` then adds the redrive
                         policy (DLQ, maxReceiveCount 5) and visibility 360 s. Retain policies.
  flight-m1-fetch-prices UPDATE (`fetch_prices_target`): parser/wrapper packaged code, handlers,
                         new roles, timeouts, concurrency, async invoke configs with OnFailure
                         destinations; the schedule stays DISABLED by default.
  flight-m1-email-on-target UPDATE (`email_on_target_target`): notification v2 package, role,
                         timeout 60 s, v2 settings; the SQS trigger (same logical ID, function and
                         queue) is DISABLED by default. Enabling it is a separate, enable-only
                         update whose parameters come from a passing read-back gate
                         (aws/scripts/deploy_verify.py); the template Rule that VerifiedCodeSha256
                         equals ExpectedCodeSha256 is only a fail-safe, not evidence.
  flight-m1-subscribe-api UPDATE (`subscribe_api_target`): only the two functions' roles change.
  flight-b3-monitoring   NEW. Alarms + the FanOutIncomplete log metric filter; the alarm topic is
                         a REQUIRED parameter (never assumed).
  flight-b6-partner-link-state (existing builder, unchanged): the table; its parser statements
                         are attached only to flight-parser-role here.

Safety properties enforced in the templates (tests in aws/tests/test_m14_b3_stage0c.py):
  * AFFILIATE_LINK_MODE allows only `disabled`: Partner API activation (B3 Stage 8) needs a
    separately reviewed template change. DELIVERY_SCOPE allows `disabled` (default) or `canary`
    (CFN Rules require message version 2 and all three canary values); `general` is impossible.
  * FARECHECK_MODE defaults to dry_run; NOTIFY_MESSAGE_VERSION defaults to 1.
  * No DynamoDB table, no data store, is created or replaced by these templates.
Usage:
  python3 aws/stacks/build_b3_stage0c.py <template> <account-id> [args...]
    templates: foundation | fare-queue-import | fare-queue-import-resources | fare-queue-target |
               fetch-prices | email-on-target | monitoring |
               subscribe-api (reads SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, as the M1 builder does)
  ArtifactGitSha / ExpectedCodeSha256 / TriggerState / VerifiedCodeSha256 / canary values are
  CloudFormation parameters supplied when a (separately approved) change set is created.
"""
import copy
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_b6_partner_link_state as b6  # noqa: E402
import build_m1_email_on_target as m1_email  # noqa: E402
import build_m1_fetch_prices as m1_fetch  # noqa: E402
import build_m1_subscribe_api as m1_subscribe  # noqa: E402

REGION = "ap-southeast-2"
ACCOUNT_RE = re.compile(r"^[0-9]{12}$")

# ---- names (verified live in the B3-A audit unless noted) -------------------------------------
PARSER, WRAPPER, NOTIFICATION = "flight-parser", "flight-parser-wrapper", "flight-fare-notification"
SAVE, LIST = "flight-save-subscription", "flight-list-subscriptions"
FUNCTIONS = (PARSER, WRAPPER, NOTIFICATION, SAVE, LIST)
ROLE = {f: f"{f}-role" for f in FUNCTIONS}
SHARED_ROLE = "flight-lambda-role"                         # kept during migration, never extended
FARE_QUEUE = "flight-fare-queue"
DLQ, PARSER_FAILURES, WRAPPER_FAILURES = "flight-fare-queue-dlq", "flight-parser-failures", "flight-wrapper-failures"
TABLE_SUBSCRIPTIONS, TABLE_HISTORY = "subscriptions", "notification_history"
SSM_TP, SSM_RESEND, SSM_PEPPER = "/flight/travelpayouts", "/flight/resend", "/flight/dedup-pepper"
# documented (docs/deploy/github-actions-oidc.md), NOT verified to exist: a B3 deployment blocker
ARTIFACT_BUCKET = "flight-artifacts-{account}"
ARTIFACT_KEYS = {"fare-check": "artifacts/flight-fare-check/${ArtifactGitSha}.zip",
                 "notification": "artifacts/flight-fare-notification-v2/${ArtifactGitSha}.zip"}

# ---- target settings (B3-B design; not verified live) ------------------------------------------
RETENTION_14D = 1_209_600
FARE_QUEUE_LIVE = {"VisibilityTimeout": 180, "MessageRetentionPeriod": 345_600, "SqsManagedSseEnabled": True,
                   "MaximumMessageSize": 1_048_576, "DelaySeconds": 0, "ReceiveMessageWaitTimeSeconds": 0}
NOTIFY = {"timeout": 60, "claim_seconds": 180, "visibility": 360, "max_message_age_hours": 20,
          "max_receive_count": 5, "batch_size": 5, "max_concurrency": 2}
RESEND_IDEMPOTENCY_HOURS_ASSUMED = 24                     # external assumption (unconfirmed)
PARSER_CFG = {"timeout": 120, "memory": 256, "reserved": 5, "retries": 2, "max_age": 1500}
WRAPPER_CFG = {"timeout": 300, "memory": 256, "reserved": 1, "retries": 0, "max_age": 1500}
GIT_SHA_RE = r"^[0-9a-f]{40}$"
CODE_SHA_RE = r"^[A-Za-z0-9+/]{43}=$"
S3_VERSION_ID_RE = r"^[A-Za-z0-9._-]{1,1024}$"          # Stage 4Q-4C: S3 object VersionId (non-empty)


def _acct(account):
    if not ACCOUNT_RE.match(account or ""):
        raise ValueError("account id must be 12 digits")
    return account


def arn(service, account, resource):
    return f"arn:aws:{service}:{REGION}:{account}:{resource}"


def role_arn(account, function):
    return f"arn:aws:iam::{account}:role/{ROLE[function]}"


def queue_arn(account, name):
    return arn("sqs", account, name)


def table_arn(account, name):
    return arn("dynamodb", account, f"table/{name}")


def param_arn(account, name):
    return arn("ssm", account, f"parameter{name}")


# ---- IAM ---------------------------------------------------------------------------------------
TRUST = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"},
                                                 "Action": "sts:AssumeRole"}]}


def _logs(account, function):
    return {"Sid": "OwnLogGroup", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": arn("logs", account, f"log-group:/aws/lambda/{function}:*")}


def _ssm(account, names):
    arns = [param_arn(account, n) for n in names]
    return [{"Sid": "ReadOwnParameters", "Effect": "Allow", "Action": "ssm:GetParameter", "Resource": arns},
            # only needed if a parameter uses a customer-managed key; scoped to SSM and these parameters
            {"Sid": "DecryptOwnParametersViaSsm", "Effect": "Allow", "Action": "kms:Decrypt", "Resource": "*",
             "Condition": {"StringEquals": {"kms:ViaService": f"ssm.{REGION}.amazonaws.com",
                                            "kms:EncryptionContext:PARAMETER_ARN": arns}}}]


def role_statements(account):
    """Exact statements per function role (least privilege; see docs/b3-stage0c-infrastructure.md)."""
    a = _acct(account)
    fare_q, subs, hist = queue_arn(a, FARE_QUEUE), table_arn(a, TABLE_SUBSCRIPTIONS), table_arn(a, TABLE_HISTORY)
    return {
        PARSER: [_logs(a, PARSER), *_ssm(a, [SSM_TP]),
                 {"Sid": "ReadSubscriptions", "Effect": "Allow", "Action": "dynamodb:Scan", "Resource": subs},
                 {"Sid": "EnqueueFareMatches", "Effect": "Allow", "Action": "sqs:SendMessage", "Resource": fare_q},
                 {"Sid": "AsyncFailureDestination", "Effect": "Allow", "Action": "sqs:SendMessage",
                  "Resource": queue_arn(a, PARSER_FAILURES)},
                 *b6.parser_statements(a)],                       # rate# UpdateItem, link# Get/PutItem only
        WRAPPER: [_logs(a, WRAPPER), *_ssm(a, [SSM_TP]),        # SSM: in-process dry run only
                  {"Sid": "ReadSubscriptions", "Effect": "Allow", "Action": "dynamodb:Scan", "Resource": subs},
                  {"Sid": "FanOutToParser", "Effect": "Allow", "Action": "lambda:InvokeFunction",
                   "Resource": arn("lambda", a, f"function:{PARSER}")},
                  {"Sid": "AsyncFailureDestination", "Effect": "Allow", "Action": "sqs:SendMessage",
                   "Resource": queue_arn(a, WRAPPER_FAILURES)}],
        NOTIFICATION: [_logs(a, NOTIFICATION), *_ssm(a, [SSM_RESEND, SSM_PEPPER]),
                       {"Sid": "ConsumeFareQueue", "Effect": "Allow",
                        "Action": ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"], "Resource": fare_q},
                       {"Sid": "NotificationHistory", "Effect": "Allow",
                        "Action": ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem"],
                        "Resource": hist},
                       {"Sid": "RecheckSubscription", "Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": subs}],
        SAVE: [_logs(a, SAVE), {"Sid": "SaveSubscription", "Effect": "Allow", "Action": "dynamodb:UpdateItem", "Resource": subs}],
        LIST: [_logs(a, LIST), {"Sid": "ListSubscriptions", "Effect": "Allow", "Action": "dynamodb:Query", "Resource": subs}],
    }


def _queue(name, retention, redrive_allow, account):
    return {"Type": "AWS::SQS::Queue", "DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain",
            "Properties": {"QueueName": name, "SqsManagedSseEnabled": True, "MessageRetentionPeriod": retention,
                           "RedriveAllowPolicy": redrive_allow}}


def _tls_only(logical, name, account):
    return {"Type": "AWS::SQS::QueuePolicy", "Properties": {
        "Queues": [{"Ref": logical}],
        "PolicyDocument": {"Version": "2012-10-17", "Statement": [{
            "Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "sqs:*",
            "Resource": queue_arn(account, name), "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}}}


def foundation(account):
    a = _acct(account)
    statements = role_statements(a)
    res = {}
    for fn in FUNCTIONS:
        logical = "Role" + "".join(w.title() for w in fn.split("-"))
        res[logical] = {"Type": "AWS::IAM::Role", "Properties": {
            "RoleName": ROLE[fn], "AssumeRolePolicyDocument": TRUST,
            "Description": f"B3 per-function execution role for {fn} (replaces the shared role for this function)",
            "Policies": [{"PolicyName": f"{fn}-least-privilege",
                          "PolicyDocument": {"Version": "2012-10-17", "Statement": statements[fn]}}]}}
    res["NotificationDlq"] = _queue(DLQ, RETENTION_14D, {"redrivePermission": "byQueue",
                                                         "sourceQueueArns": [queue_arn(a, FARE_QUEUE)]}, a)
    res["ParserFailures"] = _queue(PARSER_FAILURES, RETENTION_14D, {"redrivePermission": "denyAll"}, a)
    res["WrapperFailures"] = _queue(WRAPPER_FAILURES, RETENTION_14D, {"redrivePermission": "denyAll"}, a)
    for logical, name in (("NotificationDlq", DLQ), ("ParserFailures", PARSER_FAILURES), ("WrapperFailures", WRAPPER_FAILURES)):
        res[f"{logical}Policy"] = _tls_only(logical, name, a)
    return {"AWSTemplateFormatVersion": "2010-09-09",
            "Description": "B3 foundation: per-function roles and failure queues (offline template; Stage 2)",
            "Resources": res,
            "Outputs": {k: {"Value": {"Fn::GetAtt": [k, "Arn"]}} for k in res if res[k]["Type"] != "AWS::SQS::QueuePolicy"}}


# ---- the existing fare queue (import, then target) ---------------------------------------------
def fare_queue_import(account):
    _acct(account)
    return {"AWSTemplateFormatVersion": "2010-09-09",
            "Description": "B3: import the existing flight-fare-queue unchanged (Stage 2, IMPORT change set)",
            "Resources": {"FareQueue": {"Type": "AWS::SQS::Queue", "DeletionPolicy": "Retain",
                                        "UpdateReplacePolicy": "Retain",
                                        "Properties": {"QueueName": FARE_QUEUE, **FARE_QUEUE_LIVE}}}}


def fare_queue_import_resources(account):
    a = _acct(account)
    return [{"ResourceType": "AWS::SQS::Queue", "LogicalResourceId": "FareQueue",
             "ResourceIdentifier": {"QueueUrl": f"https://sqs.{REGION}.amazonaws.com/{a}/{FARE_QUEUE}"}}]


def fare_queue_target(account):
    a = _acct(account)
    t = fare_queue_import(a)
    t["Description"] = "B3: flight-fare-queue with notification DLQ redrive and 360 s visibility (Stage 5)"
    p = t["Resources"]["FareQueue"]["Properties"]
    p["VisibilityTimeout"] = NOTIFY["visibility"]
    p["RedrivePolicy"] = {"deadLetterTargetArn": queue_arn(a, DLQ), "maxReceiveCount": NOTIFY["max_receive_count"]}
    return t


# ---- shared parameters --------------------------------------------------------------------------
def _common_parameters():
    return {
        "ArtifactGitSha": {"Type": "String", "AllowedPattern": GIT_SHA_RE,
                           "Description": "Reviewed main commit whose deterministic package is in the artifact bucket"},
        "ExpectedCodeSha256": {"Type": "String", "AllowedPattern": CODE_SHA_RE,
                               "Description": "base64 SHA-256 of that package (package script output `code_sha256`)"},
        "AffiliateLinkMode": {"Type": "String", "Default": "disabled", "AllowedValues": ["disabled"],
                              "Description": "Partner API activation needs a separately reviewed template change"},
        "DeliveryScope": {"Type": "String", "Default": "disabled", "AllowedValues": ["disabled", "canary"]},
        "CanaryRoute": {"Type": "String", "Default": ""},
        "CanaryMonth": {"Type": "String", "Default": ""},
        "CanaryRecipientSha256": {"Type": "String", "Default": "", "NoEcho": True},
    }


def _canary_env():
    return {"AFFILIATE_LINK_MODE": {"Ref": "AffiliateLinkMode"}, "DELIVERY_SCOPE": {"Ref": "DeliveryScope"},
            "CANARY_ROUTE": {"Ref": "CanaryRoute"}, "CANARY_MONTH": {"Ref": "CanaryMonth"},
            "CANARY_RECIPIENT_SHA256": {"Ref": "CanaryRecipientSha256"}}


def _canary_rule(extra=None):
    assertions = [{"Assert": {"Fn::Not": [{"Fn::Equals": [{"Ref": p}, ""]}]},
                   "AssertDescription": f"DeliveryScope=canary requires {p}"}
                  for p in ("CanaryRoute", "CanaryMonth", "CanaryRecipientSha256")]
    return {"RuleCondition": {"Fn::Equals": [{"Ref": "DeliveryScope"}, "canary"]}, "Assertions": assertions + (extra or [])}


def _code(account, which):
    return {"S3Bucket": ARTIFACT_BUCKET.format(account=account), "S3Key": {"Fn::Sub": ARTIFACT_KEYS[which]}}


def _pinned_code(account, which):
    """Stage 4Q-4C: _code() plus the S3 object version, so CloudFormation deploys exactly the verified object.
    Only fetch_prices_target() uses it; the notification template keeps _code() unchanged."""
    return {**_code(account, which), "S3ObjectVersion": {"Ref": "ArtifactS3VersionId"}}


def _invoke_config(fn_logical, cfg, destination_arn):
    return {"Type": "AWS::Lambda::EventInvokeConfig", "Properties": {
        "FunctionName": {"Ref": fn_logical}, "Qualifier": "$LATEST",
        "MaximumRetryAttempts": cfg["retries"], "MaximumEventAgeInSeconds": cfg["max_age"],
        "DestinationConfig": {"OnFailure": {"Destination": destination_arn}}}}


# ---- flight-m1-fetch-prices target --------------------------------------------------------------
def fetch_prices_target(account):
    a = _acct(account)
    t = copy.deepcopy(m1_fetch.template(a))
    t["Description"] = "Flight Price Notifier B3: packaged M1.4 parser + wrapper (schedule DISABLED by default)"
    t["Parameters"].update(_common_parameters())
    t["Parameters"]["FarecheckMode"] = {"Type": "String", "Default": "dry_run", "AllowedValues": ["dry_run", "live"]}
    t["Parameters"]["NotifyMessageVersion"] = {"Type": "String", "Default": "1", "AllowedValues": ["1", "2"],
                                               "Description": "2 only after notification v2 is deployed (Stage 5)"}
    # Stage 4Q-4C: no Default, so the deployer must supply it; the pattern rejects the empty string
    t["Parameters"]["ArtifactS3VersionId"] = {
        "Type": "String", "MinLength": 1, "MaxLength": 1024, "AllowedPattern": S3_VERSION_ID_RE,
        "Description": "REQUIRED: S3 VersionId of artifacts/flight-fare-check/<ArtifactGitSha>.zip (head-object "
                       "VersionId; not the Lambda CodeSha256). Pins Parser and Wrapper to that exact object"}
    t["Rules"] = {"CanaryNeedsCompleteConfig": _canary_rule([{
        "Assert": {"Fn::Equals": [{"Ref": "NotifyMessageVersion"}, "2"]},
        "AssertDescription": "DeliveryScope=canary requires NotifyMessageVersion=2"}]),
        "ArtifactVersionPinned": {"Assertions": [{
            "Assert": {"Fn::Not": [{"Fn::Equals": [{"Ref": "ArtifactS3VersionId"}, "null"]}]},
            "AssertDescription": "ArtifactS3VersionId must be a real version ('null' means an unversioned object)"}]}}
    r = t["Resources"]
    p = r["Parser"]["Properties"]
    p.update({"Handler": "parser.handler", "Role": role_arn(a, PARSER), "Timeout": PARSER_CFG["timeout"],
              "MemorySize": PARSER_CFG["memory"], "ReservedConcurrentExecutions": PARSER_CFG["reserved"],
              "Code": _pinned_code(a, "fare-check")})
    p["Environment"] = {"Variables": {
        "FARE_QUEUE_URL": f"https://sqs.{REGION}.amazonaws.com/{a}/{FARE_QUEUE}", "TP_PARAM": SSM_TP,
        "FARECHECK_MODE": {"Ref": "FarecheckMode"}, "FARE_API": "v1", "SCHEDULE_PERIOD_MINUTES": "30",
        "NOTIFY_MESSAGE_VERSION": {"Ref": "NotifyMessageVersion"}, **_canary_env()}}
    w = r["Wrapper"]["Properties"]
    w.update({"Handler": "wrapper.handler", "Role": role_arn(a, WRAPPER), "Timeout": WRAPPER_CFG["timeout"],
              "MemorySize": WRAPPER_CFG["memory"], "ReservedConcurrentExecutions": WRAPPER_CFG["reserved"],
              "Code": _pinned_code(a, "fare-check")})
    w["Environment"] = {"Variables": {
        "FARECHECK_MODE": {"Ref": "FarecheckMode"}, "PARSER_FUNCTION": PARSER, "TP_PARAM": SSM_TP, "FARE_API": "v1",
        "MAX_WORK_ITEMS": "500", "DRY_RUN_MAX_ITEMS": "50", "SCHEDULE_PERIOD_MINUTES": "30"}}
    r["ParserInvokeConfig"] = _invoke_config("Parser", PARSER_CFG, queue_arn(a, PARSER_FAILURES))
    r["WrapperInvokeConfig"] = _invoke_config("Wrapper", WRAPPER_CFG, queue_arn(a, WRAPPER_FAILURES))
    t["Outputs"] = {"ExpectedCodeSha256": {"Value": {"Ref": "ExpectedCodeSha256"},
                                           "Description": "Compare with both functions' live CodeSha256 after the update"}}
    return t


# ---- flight-m1-email-on-target target -----------------------------------------------------------
def email_on_target_target(account):
    a = _acct(account)
    t = copy.deepcopy(m1_email.template(a))
    t["Description"] = "Flight Price Notifier B3: notification v2 package (SQS trigger DISABLED by default)"
    t["Parameters"].update(_common_parameters())
    t["Parameters"]["TriggerState"] = {
        "Type": "String", "Default": "DISABLED", "AllowedValues": ["ENABLED", "DISABLED"],
        "Description": "ENABLED only after the v2 package is verified live (VerifiedCodeSha256)"}
    t["Parameters"]["VerifiedCodeSha256"] = {
        "Type": "String", "Default": "", "AllowedPattern": r"^$|^[A-Za-z0-9+/]{43}=$",
        "Description": "ONLY from a passing deploy_verify notification-pre-enable report (the OBSERVED live "
                       "CodeSha256); a typed value is not evidence. Required to enable"}
    t["Rules"] = {
        "CanaryNeedsCompleteConfig": _canary_rule(),
        "TriggerNeedsVerifiedV2Code": {
            "RuleCondition": {"Fn::Equals": [{"Ref": "TriggerState"}, "ENABLED"]},
            "Assertions": [{"Assert": {"Fn::Equals": [{"Ref": "VerifiedCodeSha256"}, {"Ref": "ExpectedCodeSha256"}]},
                            "AssertDescription": "TriggerState=ENABLED requires VerifiedCodeSha256 == ExpectedCodeSha256 "
                                                 "(fail-safe against a wrong or missing hash; the evidence is the "
                                                 "deploy_verify read-back gate, docs/b3-stage0c-infrastructure.md §9)"}]}}
    r = t["Resources"]
    n = r["Notification"]["Properties"]
    env = dict(n["Environment"]["Variables"])                 # RESEND_PARAM, floors, CITIES, AIRLINES
    env.update({"DEDUP_PEPPER_PARAM": SSM_PEPPER, "EMAIL_TEMPLATE": "reference",
                "CLAIM_SECONDS": str(NOTIFY["claim_seconds"]), "LAMBDA_TIMEOUT_SECONDS": str(NOTIFY["timeout"]),
                "QUEUE_VISIBILITY_SECONDS": str(NOTIFY["visibility"]),
                "MAX_MESSAGE_AGE_HOURS": str(NOTIFY["max_message_age_hours"]),
                "LEGACY_HISTORY_READ": "1", "LEGACY_DUAL_WRITE": "1", "RECHECK_SUBSCRIPTION": "1", **_canary_env()})
    n.update({"Handler": "handler.handler", "Role": role_arn(a, NOTIFICATION), "Timeout": NOTIFY["timeout"],
              "MemorySize": 256, "Code": _code(a, "notification"), "Environment": {"Variables": env}})
    e = r["FareQueueTrigger"]["Properties"]
    e.update({"BatchSize": NOTIFY["batch_size"], "MaximumBatchingWindowInSeconds": 0,
              "FunctionResponseTypes": ["ReportBatchItemFailures"],
              "ScalingConfig": {"MaximumConcurrency": NOTIFY["max_concurrency"]}})
    t["Outputs"] = {"ExpectedCodeSha256": {"Value": {"Ref": "ExpectedCodeSha256"}}}
    return t


# ---- flight-m1-subscribe-api target (roles only) ------------------------------------------------
def subscribe_api_target(account, supabase_url, publishable_key):
    a = _acct(account)
    t = copy.deepcopy(m1_subscribe.template(a, supabase_url, publishable_key))
    t["Resources"]["SaveFn"]["Properties"]["Role"] = role_arn(a, SAVE)
    t["Resources"]["ListFn"]["Properties"]["Role"] = role_arn(a, LIST)
    return t


# ---- monitoring ---------------------------------------------------------------------------------
NAMESPACE = "FlightFareFinder"


def _alarm(name, namespace, metric, dims, stat, threshold, description):
    return {"Type": "AWS::CloudWatch::Alarm", "Properties": {
        "AlarmName": name, "AlarmDescription": description, "Namespace": namespace, "MetricName": metric,
        "Dimensions": [{"Name": k, "Value": v} for k, v in dims.items()], "Statistic": stat, "Period": 300,
        "EvaluationPeriods": 1, "Threshold": threshold, "ComparisonOperator": "GreaterThanOrEqualToThreshold",
        "TreatMissingData": "notBreaching",
        "AlarmActions": [{"Ref": "AlarmTopicArn"}], "OKActions": [{"Ref": "AlarmTopicArn"}]}}


def monitoring(account):
    _acct(account)
    res = {"WrapperFanOutIncompleteFilter": {"Type": "AWS::Logs::MetricFilter", "Properties": {
        "LogGroupName": f"/aws/lambda/{WRAPPER}", "FilterPattern": '"fan-out incomplete"',
        "MetricTransformations": [{"MetricNamespace": NAMESPACE, "MetricName": "WrapperFanOutIncomplete",
                                   "MetricValue": "1"}]}}}
    for fn, label in ((PARSER, "Parser"), (WRAPPER, "Wrapper"), (NOTIFICATION, "Notification")):
        for metric in ("Errors", "Throttles"):
            res[f"{label}{metric}Alarm"] = _alarm(f"{fn}-{metric.lower()}", "AWS/Lambda", metric, {"FunctionName": fn},
                                                  "Sum", 1, f"{fn} {metric} >= 1 in 5 min")
    res["ParserAsyncEventsDroppedAlarm"] = _alarm(f"{PARSER}-async-events-dropped", "AWS/Lambda", "AsyncEventsDropped",
                                                  {"FunctionName": PARSER}, "Sum", 1, "parser events dropped (age/retries)")
    for fn, label in ((PARSER, "Parser"), (WRAPPER, "Wrapper")):
        # Lambda does not retry a failed destination delivery: without this alarm a lost failure
        # record (permissions, size, missing queue) would be silent.
        res[f"{label}DestinationDeliveryFailuresAlarm"] = _alarm(
            f"{fn}-destination-delivery-failures", "AWS/Lambda", "DestinationDeliveryFailures", {"FunctionName": fn},
            "Sum", 1, f"{fn}: an async failure record could not be delivered to its OnFailure queue")
    res["WrapperFanOutIncompleteAlarm"] = _alarm(f"{WRAPPER}-fan-out-incomplete", NAMESPACE, "WrapperFanOutIncomplete",
                                                 {}, "Sum", 1, "wrapper run did not confirm every work item")
    for q, label in ((DLQ, "NotificationDlq"), (PARSER_FAILURES, "ParserFailures"), (WRAPPER_FAILURES, "WrapperFailures")):
        res[f"{label}DepthAlarm"] = _alarm(f"{q}-not-empty", "AWS/SQS", "ApproximateNumberOfMessagesVisible",
                                           {"QueueName": q}, "Maximum", 1, f"{q} holds failed records")
    res["FareQueueOldestMessageAlarm"] = _alarm(f"{FARE_QUEUE}-oldest-message", "AWS/SQS", "ApproximateAgeOfOldestMessage",
                                                {"QueueName": FARE_QUEUE}, "Maximum", 1800, "notification backlog >= 30 min")
    return {"AWSTemplateFormatVersion": "2010-09-09",
            "Description": "B3 monitoring: Lambda, queue and fan-out alarms (offline template; Stage 3)",
            "Parameters": {"AlarmTopicArn": {"Type": "String",
                                             "AllowedPattern": rf"^arn:aws:sns:{REGION}:[0-9]{{12}}:[A-Za-z0-9_-]{{1,256}}$",
                                             "Description": "REQUIRED: the SNS topic that receives every alarm"}},
            "Resources": res}


# ---- notification timing invariants ---------------------------------------------------------------
def timing_check(notify=None, resend_hours=RESEND_IDEMPOTENCY_HOURS_ASSUMED):
    """Raises ValueError if the planned notification timing breaks an invariant; returns the facts."""
    c = dict(NOTIFY, **(notify or {}))
    t, claim, vis = c["timeout"], c["claim_seconds"], c["visibility"]
    problems = []
    if not t < claim < vis:
        problems.append("need Lambda timeout < CLAIM_SECONDS < VisibilityTimeout")
    if not t + claim < vis:
        problems.append("need Lambda timeout + CLAIM_SECONDS < VisibilityTimeout")
    if vis < 6 * t:
        problems.append("AWS guidance: VisibilityTimeout >= 6 x function timeout for SQS triggers")
    if not c["max_message_age_hours"] < resend_hours:
        problems.append("MAX_MESSAGE_AGE_HOURS must stay below the Resend idempotency window")
    if c["max_receive_count"] < 5:
        problems.append("maxReceiveCount must be >= 5")
    if problems:
        raise ValueError("; ".join(problems))
    return {"timeout": t, "claim": claim, "visibility": vis, "slack_s": vis - t - claim,
            "max_redrive_window_s": c["max_receive_count"] * vis}


# ---- change impact --------------------------------------------------------------------------------
REPLACEMENT_PROPS = {
    "AWS::Lambda::Function": {"FunctionName", "PackageType"},
    "AWS::Lambda::EventSourceMapping": {"EventSourceArn", "StartingPosition", "SelfManagedEventSource",
                                        "AmazonManagedKafkaEventSourceConfig", "SelfManagedKafkaEventSourceConfig"},
    "AWS::Events::Rule": {"Name", "EventBusName"},
    "AWS::Lambda::Permission": {"Action", "FunctionName", "Principal", "SourceArn", "SourceAccount", "EventSourceToken"},
    "AWS::Logs::LogGroup": {"LogGroupName"},
    "AWS::SQS::Queue": {"QueueName", "FifoQueue"},
    "AWS::IAM::Role": {"RoleName", "Path"},
    "AWS::DynamoDB::Table": {"TableName", "KeySchema"},
    "AWS::ApiGatewayV2::Api": {"ProtocolType"},
}


def impact(before, after):
    """{logical: {"action": unchanged|modify|add|REMOVE, "changed": [...], "replacement_risk": [...]}}"""
    b, a = before.get("Resources", {}), after.get("Resources", {})
    out = {}
    for lid in sorted(set(b) | set(a)):
        if lid not in a:
            out[lid] = {"action": "REMOVE", "changed": [], "replacement_risk": ["removed"]}
            continue
        if lid not in b:
            out[lid] = {"action": "add", "type": a[lid]["Type"], "changed": [], "replacement_risk": []}
            continue
        if a[lid]["Type"] != b[lid]["Type"]:
            out[lid] = {"action": "REMOVE", "changed": ["Type"], "replacement_risk": ["Type changed"]}
            continue
        pb, pa = b[lid].get("Properties", {}), a[lid].get("Properties", {})
        changed = sorted(k for k in set(pb) | set(pa) if pb.get(k) != pa.get(k))
        risk = sorted(set(changed) & REPLACEMENT_PROPS.get(a[lid]["Type"], set()))
        out[lid] = {"action": "modify" if changed else "unchanged", "type": a[lid]["Type"], "changed": changed,
                    "replacement_risk": risk}
    return out


def _main(argv):
    if len(argv) < 3:
        sys.exit(__doc__)
    kind, account = argv[1], argv[2]
    if kind == "foundation":
        out = foundation(account)
    elif kind == "fare-queue-import":
        out = fare_queue_import(account)
    elif kind == "fare-queue-import-resources":
        out = fare_queue_import_resources(account)
    elif kind == "fare-queue-target":
        out = fare_queue_target(account)
    elif kind == "fetch-prices":
        out = fetch_prices_target(account)
    elif kind == "email-on-target":
        out = email_on_target_target(account)
    elif kind == "subscribe-api":
        out = subscribe_api_target(account, os.environ["SUPABASE_URL"], os.environ["SUPABASE_PUBLISHABLE_KEY"])
    elif kind == "monitoring":
        out = monitoring(account)
    else:
        sys.exit(__doc__)
    json.dump(out, sys.stdout, separators=(",", ":"), ensure_ascii=False)


if __name__ == "__main__":
    _main(sys.argv)
