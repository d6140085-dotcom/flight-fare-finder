"""Collect a REDACTED runtime-configuration attestation for one B3 Lambda function (read-only).

Not run by any test or CI job; it is the evidence source for deploy_verify.py's runtime gate and
is run only by the independent reviewer during an approved deployment stage.

Trusted source: the AWS Lambda API itself. In ONE process it calls
  sts:GetCallerIdentity            who is reading (account, principal ARN)
  lambda:GetFunctionConfiguration  the function's live configuration ($LATEST), including
                                   CodeSha256, RevisionId, LastModified and the environment
and passes the response straight to deploy_verify.build_attestation, which keeps the values of
non-sensitive settings, records sensitive ones (TP_MARKER, TP_TRS, CANARY_RECIPIENT_SHA256) as
presence or comparison results only, and drops everything else. The raw response is never
printed, logged or written. The attestation carries the AWS RequestId and read time of the call,
which an auditor can match against the CloudTrail management event for GetFunctionConfiguration
(the Lambda API documents environment variables as omitted from CloudTrail logs, so CloudTrail
corroborates who read what and when, never the values).

Permissions: read-only, but reading environment VALUES needs the caller to be allowed to decrypt
the function's environment. The B3-A audit identity is explicitly denied kms:Decrypt, so for it
GetFunctionConfiguration returns Environment.Error and the attestation says UNREADABLE: the gate
then fails closed. No KMS permission is added by this change (docs/b3-stage0c-infrastructure.md §9.1).

Usage (writes one JSON file; prints only the output path and the evidence digest):
  python3 aws/scripts/collect_runtime_attestation.py --function flight-parser --stage fetch-prices
          --reviewed-git-sha SHA --out parser.attestation.json [--expected-canary-digest-file FILE]
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import deploy_verify as dv  # noqa: E402


def collect(*, lambda_client, sts_client, function, stage, reviewed_git_sha, expected_canary_digest=None,
            clock=lambda: datetime.now(timezone.utc)):
    """Read-only. Returns the redacted attestation; the raw response goes out of scope here."""
    if function not in dv.function_spec("000000000000"):
        raise ValueError(f"not a B3 function: {function}")
    if stage not in dv.STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    caller = sts_client.get_caller_identity()
    response = lambda_client.get_function_configuration(FunctionName=function)
    read_at = clock().strftime("%Y-%m-%dT%H:%M:%SZ")
    request_id = ((response or {}).get("ResponseMetadata") or {}).get("RequestId")
    try:
        return dv.build_attestation(function_configuration=response, caller=caller, request_id=request_id,
                                    read_at=read_at, stage=stage, reviewed_git_sha=reviewed_git_sha,
                                    expected_canary_digest=expected_canary_digest)
    finally:
        del response


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--function", required=True)
    ap.add_argument("--stage", required=True, choices=sorted(dv.STAGES))
    ap.add_argument("--reviewed-git-sha", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--expected-canary-digest-file", help="file holding the approved recipient digest (never printed)")
    args = ap.parse_args(argv)
    import boto3                                     # only here: importing this module makes no AWS call
    session = boto3.Session(region_name=dv.REGION)
    digest = (Path(args.expected_canary_digest_file).read_text(encoding="utf-8").strip()
              if args.expected_canary_digest_file else None)
    att = collect(lambda_client=session.client("lambda"), sts_client=session.client("sts"), function=args.function,
                  stage=args.stage, reviewed_git_sha=args.reviewed_git_sha, expected_canary_digest=digest)
    Path(args.out).write_text(json.dumps(att, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{args.out} evidence_sha256={att['evidence_sha256']} environment={att['environment']['status']}")
    return 0 if att["environment"]["status"] == "READ" else 1


if __name__ == "__main__":
    sys.exit(main())
