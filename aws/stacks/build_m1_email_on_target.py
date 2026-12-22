"""Build the CloudFormation template for M1 Part 1.3 (email on target).

Stack flight-m1-email-on-target: the flight-fare-notification Lambda (inline code = repo code),
its log group, and the SQS trigger on flight-fare-queue (partial-batch retries).
City and airline display names come from aws/config/names.json and are passed as the CITIES and
AIRLINES environment variables (the inline code has no room for them).

Before creating/updating with the trigger: the role must allow sqs:ReceiveMessage,
DeleteMessage and GetQueueAttributes on the queue, the queue's VisibilityTimeout must exceed
the Lambda timeout, and stale messages should be purged.

B3 Stage 0-C: the SQS trigger's state is the stack parameter TriggerState, and this M1 template
allows only DISABLED (the default). The M1 notification code is not compliant for reference-fare
emails (docs/m1.4-b3-suspension-rollback.md), so the repository can no longer render a template
that enables it; updating the live stack with this template is B3 Stage 1 (legacy suspension).
The mapping keeps its logical ID, function and queue, so the update changes only `Enabled` (no
replacement, no second mapping). Enabling the trigger is possible only in the B3 target template
(aws/stacks/build_b3_stage0c.py), for the verified v2 package.

Usage: python3 aws/stacks/build_m1_email_on_target.py <account-id> > template.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_m1_fetch_prices import REGION, source  # noqa: E402

FN = "flight-fare-notification"
NAMES = json.loads((Path(__file__).resolve().parents[1] / "config" / "names.json").read_text(encoding="utf-8"))


def template(account):
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Flight Price Notifier M1 Part 1.3: email on target (SQS -> dedup -> Resend)",
        "Parameters": {
            "TriggerState": {
                "Type": "String",
                "Default": "DISABLED",
                "AllowedValues": ["DISABLED"],
                "Description": "SQS trigger state. The legacy M1 code may never be enabled again (B3); "
                               "the v2 target template enables it after verification.",
            }
        },
        "Conditions": {"TriggerEnabled": {"Fn::Equals": [{"Ref": "TriggerState"}, "ENABLED"]}},
        "Resources": {
            "NotificationLogs": {
                "Type": "AWS::Logs::LogGroup",
                "Properties": {"LogGroupName": f"/aws/lambda/{FN}", "RetentionInDays": 30},
            },
            "Notification": {
                "Type": "AWS::Lambda::Function",
                "DependsOn": ["NotificationLogs"],
                "Properties": {
                    "FunctionName": FN,
                    "Runtime": "python3.12",
                    "Handler": "index.handler",
                    "Role": f"arn:aws:iam::{account}:role/flight-lambda-role",
                    "Timeout": 30,
                    "MemorySize": 128,
                    "Environment": {"Variables": {
                        "RESEND_PARAM": "/flight/resend",
                        "NOTIFY_FLOOR_HOURS": "24",
                        "REALERT_PCT": "20",
                        "REALERT_ABS_TWD": "2000",
                        "CITIES": json.dumps(NAMES["cities"], ensure_ascii=False, separators=(",", ":")),
                        "AIRLINES": json.dumps(NAMES["airlines"], ensure_ascii=False, separators=(",", ":")),
                    }},
                    "Code": {"ZipFile": source(FN)},
                },
            },
            "FareQueueTrigger": {
                "Type": "AWS::Lambda::EventSourceMapping",
                "Properties": {
                    "FunctionName": {"Ref": "Notification"},
                    "EventSourceArn": f"arn:aws:sqs:{REGION}:{account}:flight-fare-queue",
                    "BatchSize": 5,
                    "FunctionResponseTypes": ["ReportBatchItemFailures"],
                    "Enabled": {"Fn::If": ["TriggerEnabled", True, False]},   # only DISABLED is allowed here
                },
            },
        },
    }


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        sys.exit(__doc__)
    json.dump(template(sys.argv[1]), sys.stdout, separators=(",", ":"), ensure_ascii=False)
