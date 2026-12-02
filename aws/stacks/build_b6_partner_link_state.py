"""CloudFormation template and IAM statement for B6-3D: table `partner_link_state` (NOT DEPLOYED).

Prints, and contacts nothing. Deployment belongs to B3 and needs its own reviewed change set.

Creates, and only creates:
  * DynamoDB table `partner_link_state`: partition key `pk` (String), no sort key, on-demand,
    TTL on `expires_at` (asynchronous cleanup only; correctness never depends on it), default
    encryption (no SSESpecification), Retain on delete/replace.
    Items: `rate#<marker digest>#<window>` counters (B6-3D global rate limiter); `link#...`
    cache entries are reserved for the later cache change and NOT permitted by the statement
    below.

The parser-role statement (`--policy`) is the minimum the rate limiter needs: `dynamodb:UpdateItem`
on this table only, restricted to `rate#*` partition keys. No GetItem, PutItem, DeleteItem, Query,
Scan, batch or table-management action; no change to `notification_history`, the notification
role, the wrapper role or SSM. The parser role name is not assumed here: it is verified (read-only)
before B3 and the statement is attached in the B3 change set.

Usage:
  python3 aws/stacks/build_b6_partner_link_state.py                 # table template
  python3 aws/stacks/build_b6_partner_link_state.py --policy <account-id>   # parser statement
"""
import json
import re
import sys

TABLE = "partner_link_state"
REGION = "ap-southeast-2"
STACK = "flight-b6-partner-link-state"
TAGS = [{"Key": "project", "Value": "flight-price-notifier"}, {"Key": "milestone", "Value": "b6-3d"}]


def template():
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "B6-3D partner_link_state: Partner Links API rate-limit counters (no data about users)",
        "Resources": {
            "PartnerLinkState": {
                "Type": "AWS::DynamoDB::Table",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "TableName": TABLE,
                    "BillingMode": "PAY_PER_REQUEST",
                    "AttributeDefinitions": [{"AttributeName": "pk", "AttributeType": "S"}],
                    "KeySchema": [{"AttributeName": "pk", "KeyType": "HASH"}],
                    "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True},
                    "Tags": TAGS,
                },
            },
        },
    }


def parser_statement(account):
    if not re.fullmatch(r"[0-9]{12}", account or ""):
        raise ValueError("account id must be 12 digits")
    return {
        "Sid": "B63dPartnerRateLimiter",
        "Effect": "Allow",
        "Action": ["dynamodb:UpdateItem"],
        "Resource": f"arn:aws:dynamodb:{REGION}:{account}:table/{TABLE}",
        "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["rate#*"]}},
    }


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--policy":
        json.dump({"Version": "2012-10-17", "Statement": [parser_statement(sys.argv[2])]}, sys.stdout, indent=2)
    elif len(sys.argv) == 1:
        json.dump(template(), sys.stdout, indent=2)
    else:
        sys.exit(__doc__)
