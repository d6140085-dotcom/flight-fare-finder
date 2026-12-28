"""CloudFormation template and IAM statement for B6-3D: table `partner_link_state` (NOT DEPLOYED).

Prints, and contacts nothing. Deployment belongs to B3 and needs its own reviewed change set.

Creates, and only creates:
  * DynamoDB table `partner_link_state`: partition key `pk` (String), no sort key, on-demand,
    TTL on `expires_at` (asynchronous cleanup only; correctness never depends on it), default
    encryption (no SSESpecification), Retain on delete/replace.
    Items: `rate#<marker digest>#<window>` counters (B6-3D global rate limiter) and
    `link#v1#<sha256>` partner-link cache entries (B6-3D link cache).

The parser-role statements (`--policy`) are the minimum the rate limiter and the link cache need,
on this table only: `dynamodb:UpdateItem` restricted to `rate#*` partition keys (counters), and
`dynamodb:GetItem` + `dynamodb:PutItem` restricted to `link#*` partition keys (cache). No
DeleteItem, Query, Scan, batch or table-management action; UpdateItem is never allowed on
`link#*` nor Get/PutItem on `rate#*`; no change to `notification_history`, the notification
role, the wrapper role or SSM. The parser role name is not assumed here: it is verified (read-only)
before B3 and the statement is attached in the B3 change set.

Safety properties:
  * Nothing is created by importing this module, running it, or running the tests: it only
    builds a dict and prints JSON. There is no boto3 import and no AWS call.
  * Creating the table needs an explicit, reviewed B3 action (a CloudFormation create-stack /
    change set for stack `flight-b6-partner-link-state`). Because the template names the table,
    creation FAILS if a table named `partner_link_state` already exists: CloudFormation never
    adopts or overwrites an existing table.
  * DeletionPolicy and UpdateReplacePolicy are Retain: deleting or replacing the stack leaves the
    table (and its counters) in place; removing it is a separate, deliberate action. The data is
    rebuildable (rate counters expire), so no backup is configured.
  * The IAM statement is printed only; it is attached to the parser role (name verified
    read-only before B3) in the B3 change set, and grants nothing on `notification_history` or
    any other table, and nothing on SSM.

B3 prerequisites (not authorized here): parser role name and current policies verified
read-only; table name free; the B3 change set reviewed; `AFFILIATE_LINK_MODE` stays `disabled`
until the staged activation (docs/m1.4-b6-3d-safety-contract.md section 3.4).
Rollback: set `AFFILIATE_LINK_MODE=disabled` (no DynamoDB or API use at all), then detach the
statement if needed; the retained table is harmless and can be deleted later after review.

Usage:
  python3 aws/stacks/build_b6_partner_link_state.py                 # table template
  python3 aws/stacks/build_b6_partner_link_state.py --policy <account-id>   # parser statements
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
        "Description": "B6-3D partner_link_state: Partner Links API rate-limit counters and link cache (no data about users)",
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


def _table_arn(account):
    if not re.fullmatch(r"[0-9]{12}", account or ""):
        raise ValueError("account id must be 12 digits")
    return f"arn:aws:dynamodb:{REGION}:{account}:table/{TABLE}"


def parser_statement(account):
    """Rate limiter: atomic counter updates on rate# keys only."""
    return {
        "Sid": "B63dPartnerRateLimiter",
        "Effect": "Allow",
        "Action": ["dynamodb:UpdateItem"],
        "Resource": _table_arn(account),
        "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["rate#*"]},
                      # Stage 4Q-4C: ForAllValues is vacuously true when the key is absent, so require it
                      "Null": {"dynamodb:LeadingKeys": "false"}},
    }


def cache_statement(account):
    """Link cache: read and conditional write on link# keys only."""
    return {
        "Sid": "B63dPartnerLinkCache",
        "Effect": "Allow",
        "Action": ["dynamodb:GetItem", "dynamodb:PutItem"],
        "Resource": _table_arn(account),
        "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["link#*"]},
                      # Stage 4Q-4C: ForAllValues is vacuously true when the key is absent, so require it
                      "Null": {"dynamodb:LeadingKeys": "false"}},
    }


def parser_statements(account):
    return [parser_statement(account), cache_statement(account)]


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--policy":
        json.dump({"Version": "2012-10-17", "Statement": parser_statements(sys.argv[2])}, sys.stdout, indent=2)
    elif len(sys.argv) == 1:
        json.dump(template(), sys.stdout, indent=2)
    else:
        sys.exit(__doc__)
