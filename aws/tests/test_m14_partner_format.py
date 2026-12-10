"""B6-3C: the approved tp.media/r partner-link format, the strict API response contract and the
Sub ID trust boundary (offline).

The format was observed in ONE controlled Partner Links API request (2026-12-01): https,
tp.media, /r, query keys exactly campaign_id, marker, p, sub_id, trs, u (campaign_id and p were
3 and 4 digits; u decoded to the exact requested destination). Every value here is synthetic:
marker 100001, trs 200002, campaign_id/p made-up digits; no real identifier or link appears.
Both mirrored copies (farecheck and notify2 partnerlinks.py) are tested. Network is never used.

Run: python3 -m unittest aws/tests/test_m14_partner_format.py
(The file name sorts after test_m14_notify_dedup.py for the boto3-stub reason given in
test_m14_notify_month_guard.py.)
"""
import copy
import dataclasses
import importlib
import json
import sys
import unittest
import urllib.parse
from datetime import timedelta
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sqs_fake = importlib.import_module(f"{__package__}.sqs_fake" if __package__ else "sqs_fake")
prod = importlib.import_module(f"{__package__}.test_m14_partner_producer" if __package__ else "test_m14_partner_producer")
dedup = prod.dedup
from farecheck import partnerlinks as fpl, runner, effects  # noqa: E402

if dedup.AVAILABLE:
    from notify2 import keys, partnerlinks as npl  # noqa: E402

MARKER, TRS, SUB = prod.MARKER, prod.TRS, "fff-alert-v1"
DEST = "https://www.aviasales.com/search/TPE1112TYO18121"
ORDER = ("campaign_id", "marker", "p", "sub_id", "trs", "u")


def tp_link(dest=DEST, order=ORDER, drop=(), extra=(), **override):
    v = {"campaign_id": "123", "marker": MARKER, "p": "4567", "sub_id": SUB, "trs": TRS, "u": dest}
    v.update(override)
    q = [(k, v[k]) for k in order if k not in drop] + list(extra)
    return "https://tp.media/r?" + urllib.parse.urlencode(q)


def modules():
    return [("farecheck", fpl)] + ([("notify2", npl)] if dedup.AVAILABLE else [])


class ApprovedFormatTests(unittest.TestCase):
    def check(self, mod, url, **kw):
        args = dict(expected_destination=DEST, marker=MARKER, trs=TRS, sub_id=SUB)
        args.update(kw)
        return mod.check_format(url, **args)

    def reject(self, mod, url, reason, **kw):
        with self.assertRaises(mod.PartnerLinkError) as e:
            self.check(mod, url, **kw)
        self.assertEqual(e.exception.reason, reason, url[:90])

    def test_the_single_approved_format(self):
        for name, mod in modules():
            with self.subTest(name):
                (f,) = mod.APPROVED_FORMATS
                self.assertEqual((f.name, f.host, f.path), ("tp-media-r-2026-12", "tp.media", "/r"))
                self.assertEqual(dict(f.params), {"campaign_id": "digits", "marker": "marker", "p": "digits",
                                                  "sub_id": "sub_id", "trs": "trs", "u": "destination"})
                self.assertNotIn("fixed", json.dumps(f.params))           # no assumed fixed value
                self.assertIn("2026-12-01", f.evidence)
                mod.validate_formats(mod.APPROVED_FORMATS)

    def test_valid_link_in_any_parameter_order(self):
        for name, mod in modules():
            with self.subTest(name):
                self.assertEqual(self.check(mod, tp_link()), "tp-media-r-2026-12")
                self.assertEqual(self.check(mod, tp_link(order=tuple(reversed(ORDER)))), "tp-media-r-2026-12")
                self.assertEqual(self.check(mod, tp_link(campaign_id="9", p="1")), "tp-media-r-2026-12")

    def test_rejections(self):
        good = tp_link()
        cases = {
            good.replace("https://tp.media", "https://evil.example.test"): "unapproved_host_or_path",
            good.replace("https://tp.media", "https://www.tp.media"): "unapproved_host_or_path",
            good.replace("https://tp.media", "https://tp.media.evil.example.test"): "unapproved_host_or_path",
            good.replace("https://tp.media", "https://aviasales.tp.st"): "unapproved_host_or_path",
            good.replace("https://tp.media", "https://TP.MEDIA"): "host",
            good.replace("/r?", "/R?"): "unapproved_host_or_path",
            good.replace("/r?", "/r/?"): "unapproved_host_or_path",
            good.replace("/r?", "/x?"): "unapproved_host_or_path",
            good.replace("https://", "http://"): "not_https",
            good.replace("https://", "https://user:pw@"): "personal_data_or_token",
            good.replace("tp.media/", "tp.media:443/"): "port",
            good + "#x": "fragment",
            tp_link(extra=[("utm", "1")]): "unexpected_query_keys",
            tp_link(extra=[("marker", MARKER)]): "duplicate_query_key",
            tp_link(marker="100002"): "marker_mismatch",
            tp_link(trs="200003"): "trs_mismatch",
            tp_link(sub_id="fff-dryrun-1"): "sub_id_mismatch",
            tp_link(dest=DEST + "x"): "destination_mismatch",
            tp_link(dest="https://www.aviasales.com/search/TPE1112OKA18121"): "destination_mismatch",
            tp_link(dest=urllib.parse.quote(DEST, safe="")): "destination_mismatch",    # double-encoded
            tp_link(dest="https://evil.example.test/"): "destination_mismatch",
        }
        for key in ORDER:
            cases[tp_link(drop=(key,))] = "unexpected_query_keys"                      # each missing key
        for bad in ("12a", "", "-1", "1" * 13, "1.5", "+1", "0x1"):
            cases[tp_link(campaign_id=bad)] = "malformed_campaign_id"
            cases[tp_link(p=bad)] = "malformed_p"
        for name, mod in modules():
            for url, reason in cases.items():
                with self.subTest(name, url=url[:80]):
                    self.reject(mod, url, reason)

    def test_sub_id_comes_only_from_the_validators_configuration(self):
        for name, mod in modules():
            with self.subTest(name):
                self.reject(mod, tp_link(), "sub_id_mismatch", sub_id=None)               # not configured
                self.reject(mod, tp_link(), "sub_id_mismatch", sub_id="fff-alert-v2")     # other config
                self.reject(mod, tp_link(sub_id="a b"), "sub_id_mismatch", sub_id="a b")  # malformed config
                self.assertEqual(self.check(mod, tp_link(sub_id="fff-alert-v2"), sub_id="fff-alert-v2"),
                                 "tp-media-r-2026-12")

    def test_format_list_rules(self):
        for name, mod in modules():
            f = mod.APPROVED_FORMATS[0]
            for params in (f.params + (("x", "sub_id"),), f.params + (("x", "trs"),), f.params + (("x", "digit"),)):
                with self.subTest(name, params=params[-1]), self.assertRaises(mod.PartnerLinkError):
                    mod.validate_formats((dataclasses.replace(f, params=params),))


class ApiContractTests(unittest.TestCase):
    REQ = [DEST]

    def ok(self):
        return {"code": "success", "status": 200,
                "result": {"trs": int(TRS), "marker": int(MARKER), "shorten": False,
                           "links": [{"url": DEST, "code": "success", "partner_url": tp_link(), "campaign_id": 123}]}}

    def test_observed_success_shape_is_accepted(self):
        for name, mod in modules():
            with self.subTest(name):
                self.assertEqual(mod.check_api_response(self.ok(), self.REQ, marker=MARKER, trs=TRS), {DEST: tp_link()})
                body = self.ok()
                del body["result"]["links"][0]["campaign_id"], body["status"]           # both optional
                mod.check_api_response(body, self.REQ, marker=MARKER, trs=TRS)

    def test_strict_fields(self):
        def m(fn):
            b = self.ok()
            fn(b)
            return b
        link = lambda b: b["result"]["links"][0]                                        # noqa: E731
        cases = {
            "api_malformed_campaign_id": [m(lambda b: link(b).update(campaign_id=v))
                                          for v in (True, "123", 0, -5, 10 ** 12, 1.5, None)],
            "api_unexpected_field": [m(lambda b: link(b).update(tracking="x")), m(lambda b: b["result"].update(extra=1)),
                                     m(lambda b: b.update(meta={}))],
            "api_missing_field": [m(lambda b: b["result"].pop("shorten")), m(lambda b: b["result"].pop("trs"))],
            "api_no_partner_url": [m(lambda b: link(b).pop("partner_url"))],
            "api_unexpected_status": [m(lambda b: b.update(status=201)), m(lambda b: b.update(status=True))],
            "api_not_success": [{"code": "incorrect_request_body", "error": "invalid traffic source", "status": 400},
                                {"error": "unauthorized"}, "<html>", [], None],
            "api_link_failed": [m(lambda b: link(b).update(code="failed", message="can't create partner link",
                                                           partner_url=""))],
        }
        for name, mod in modules():
            for reason, bodies in cases.items():
                for body in bodies:
                    with self.subTest(name, reason=reason, body=str(body)[:60]):
                        with self.assertRaises(mod.PartnerLinkError) as e:
                            mod.check_api_response(body, self.REQ, marker=MARKER, trs=TRS)
                        self.assertEqual(e.exception.reason, reason)

    def test_error_reasons_never_carry_response_data(self):
        body = {"code": "success", "status": 200, "result": {"trs": int(TRS), "marker": int(MARKER), "shorten": False,
                                                              "links": [{"url": DEST, "code": "success",
                                                                         "partner_url": tp_link(), "secret": MARKER}]}}
        for name, mod in modules():
            with self.assertRaises(mod.PartnerLinkError) as e:
                mod.check_api_response(body, self.REQ, marker=MARKER, trs=TRS)
            self.assertNotIn(MARKER, str(e.exception))
            self.assertNotIn("tp.media", str(e.exception))


def tp_api(sub_id=SUB, campaign="123"):
    """A fake API answering with a tp.media/r link built from the request (synthetic values)."""
    def answer(req):
        url = req["links"][0]["url"]
        link = tp_link(dest=url, sub_id=req["links"][0]["sub_id"] if sub_id is None else sub_id, campaign_id=campaign)
        return {"code": "success", "status": 200,
                "result": {"trs": req["trs"], "marker": req["marker"], "shorten": False,
                           "links": [{"url": url, "code": "success", "partner_url": link, "campaign_id": int(campaign)}]}}
    return answer


@unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
class TrustBoundaryRoundTripTests(dedup.Base):
    """Producer -> SQS message -> notification, with the SHIPPED approved format (no injection)."""
    def produce(self, settings_kw=None, api=None):
        sqs = sqs_fake.client()
        runner.run_parser(dict(prod.EVENT), settings=prod.settings(**(settings_kw or {})), catalog=prod.CATALOG,
                          token=prod.TOKEN, reader=effects.ListReader([prod.row("user@example.com")]), now=prod.NOW,
                          transport=lambda u, h, t: prod.fare(), client_factory=lambda n: sqs, log=lambda m: None,
                          partner={"transport": prod.FakeApi(api or tp_api(sub_id=None)), "sleep": lambda s: None,
                                   "limiter": prod.AllowLimiter(), "cache": prod.NullCache()})
        return [json.loads(c.kwargs["MessageBody"]) for c in sqs.send_message.call_args_list]

    def consumer(self, sub_id=SUB):
        d = self.deps(affiliate_link_mode="partner_api")
        return dataclasses.replace(d, partner_trs=TRS, marker=MARKER, partner_sub_id=sub_id)    # shipped formats

    def at(self, minutes=1):
        return prod.NOW + timedelta(minutes=minutes)

    def test_shipped_format_round_trip_pin_and_dedup(self):
        (m,) = self.produce()
        self.assertTrue(m["aviasales_partner_url"].startswith("https://tp.media/r?"))
        d = self.consumer()
        self.resend.statuses = [429]                                       # release, pin survives
        with self.assertRaises(dedup.service.Retry):
            self.run_msg(m, self.at(), d=d)
        rerun = dict(m, aviasales_partner_url=tp_link(dest=urllib.parse.parse_qs(
            urllib.parse.urlsplit(m["aviasales_partner_url"]).query)["u"][0], campaign_id="999"))
        self.assertEqual(self.run_msg(rerun, self.at(2), d=d), "sent")    # same event: pinned link wins
        self.assertIn(m["aviasales_partner_url"].replace("&", "&amp;"), self.resend.requests[-1]["body"]["html"])
        self.assertNotIn("campaign_id=999", self.resend.requests[-1]["body"]["text"])
        self.assertEqual(self.run_msg(m, self.at(60), d=d), "skipped:duplicate_event")
        later = dict(m, as_of="2026-11-06T13:30:00Z")
        self.assertEqual(self.run_msg(later, self.at(31), d=d), "skipped:deduped")
        self.assertEqual(len(self.resend.deliveries), 1)

    def test_untrusted_sqs_sub_id_is_never_used(self):
        """The message can't choose the expected Sub ID: a link carrying another Sub ID is blocked
        even if the message also names that Sub ID; nothing is claimed or recorded."""
        (m,) = self.produce()
        for attack in (dict(m, aviasales_partner_url=m["aviasales_partner_url"].replace(SUB, "fff-dryrun-1")),
                       dict(m, aviasales_partner_url=m["aviasales_partner_url"].replace(SUB, "fff-dryrun-1"),
                            sub_id="fff-dryrun-1", partner_sub_id="fff-dryrun-1")):
            with self.subTest(sorted(attack)):
                self.assertEqual(self.run_msg(attack, self.at(), d=self.consumer()),
                                 "blocked:partner_link_invalid:sub_id_mismatch")
        self.assertEqual((self.resend.requests, list(self.items())), ([], []))

    def test_producer_consumer_sub_id_mismatch_fails_closed(self):
        (m,) = self.produce(settings_kw={"partner_sub_id": "fff-alert-v2"})              # producer config
        self.assertIn("sub_id=fff-alert-v2", m["aviasales_partner_url"])
        self.assertEqual(self.run_msg(m, self.at(), d=self.consumer()), "blocked:partner_link_invalid:sub_id_mismatch")
        self.assertEqual(self.run_msg(m, self.at(), d=self.consumer(sub_id=None)),
                         "blocked:partner_link_invalid:sub_id_mismatch")
        self.assertEqual((self.resend.requests, list(self.items())), ([], []))

    def test_producer_refuses_a_link_with_another_sub_id(self):
        sqs_bodies = self.produce(api=tp_api(sub_id="fff-dryrun-1"))
        self.assertEqual(sqs_bodies, [])

    def test_month_guard_unchanged(self):
        (m,) = self.produce()
        bad = dict(m, month="2027-01")                                     # fare departs 2026-12
        with self.assertRaises(keys.InvalidMessage):
            self.run_msg(bad, self.at(), d=self.consumer())
        self.assertEqual((self.resend.requests, list(self.items())), ([], []))


if __name__ == "__main__":
    unittest.main()
