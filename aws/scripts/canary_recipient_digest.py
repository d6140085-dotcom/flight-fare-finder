"""Compute CANARY_RECIPIENT_SHA256 for the B3 canary test inbox (offline; sends nothing).

The address is read without echo and never printed, logged or written to disk; only the
digest (farecheck/notify2 canary.recipient_digest) is printed. Set the same digest on the fare
check and on the notification Lambda together with DELIVERY_SCOPE=canary, CANARY_ROUTE and
CANARY_MONTH (a reviewed, separately approved configuration change).

Usage: python3 aws/scripts/canary_recipient_digest.py
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lambdas" / "flight-fare-check"))
from farecheck import canary  # noqa: E402


def main(read=getpass.getpass, out=print):
    address = read("Test inbox address (not echoed): ")
    if "@" not in address or not address.strip():
        out("not an email address; nothing computed")
        return 2
    out(canary.recipient_digest(address))
    return 0


if __name__ == "__main__":
    sys.exit(main())
