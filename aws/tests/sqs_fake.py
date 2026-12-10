"""Offline SQS client stand-ins for the fare-check parser tests.

Since B6-3D enqueue hardening (farecheck/enqueue.py) a send counts only when SendMessage returns
the documented shape (dict, non-empty string MessageId, ResponseMetadata.HTTPStatusCode 200), so
fakes must return it. All values are synthetic.
"""
import itertools
from unittest import mock

_ids = itertools.count(1)


def ok():
    """A fresh, accepted SendMessage response (synthetic)."""
    return {"MessageId": f"synthetic-{next(_ids)}", "MD5OfMessageBody": "0" * 32,
            "ResponseMetadata": {"HTTPStatusCode": 200}}


def accepting(fn):
    """Wrap a recording side effect so the call also returns an accepted response."""
    def side_effect(*args, **kwargs):
        fn(*args, **kwargs)
        return ok()
    return side_effect


def client(**kw):
    """A MagicMock SQS client whose send_message accepts every message."""
    m = mock.MagicMock(**kw)
    m.send_message.side_effect = lambda *a, **k: ok()
    return m
