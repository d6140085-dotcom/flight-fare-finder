"""B3 Stage 0-A: canary safety gate (offline).

Module: farecheck/canary.py == notify2/canary.py (mirrored). The producer (fare check) and the
consumer (notification v2) enforce DELIVERY_SCOPE=canary independently: one route, one departure
month and one recipient (configured only as a SHA-256 digest). Everything here is synthetic:
recipients are user<n>@example.com / canary-inbox@example.com, marker/trs are synthetic, the
Partner Links API, SQS and Resend are fakes, history and subscriptions run on DynamoDB Local
(moto). No real API, email or AWS resource is used.

Run: python3 -m unittest aws/tests/test_m14_canary_gate.py
(The file name sorts after test_m14_notify_dedup.py for the boto3-stub reason given in
test_m14_notify_month_guard.py.)
"""
import dataclasses
import importlib
import importlib.util
import json
import re
import sys
import tempfile
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
AWS = HERE.parent
sys.path.insert(0, str(HERE))
prod = importlib.import_module(f"{__package__}.test_m14_partner_producer" if __package__ else "test_m14_partner_producer")
rl = importlib.import_module(f"{__package__}.test_m14_partner_ratelimit" if __package__ else "test_m14_partner_ratelimit")
fmt = importlib.import_module(f"{__package__}.test_m14_partner_format" if __package__ else "test_m14_partner_format")
cachet = importlib.import_module(f"{__package__}.test_m14_partner_cache" if __package__ else "test_m14_partner_cache")
sqs_fake = importlib.import_module(f"{__package__}.sqs_fake" if __package__ else "sqs_fake")
dedup = prod.dedup
from farecheck import canary as fc, config as fconfig, effects, runner  # noqa: E402

if dedup.AVAILABLE:
    from notify2 import canary as nc, config as nconfig  # noqa: E402

MARKER, TRS, SUB = prod.MARKER, prod.TRS, "fff-alert-v1"
INBOX = "canary-inbox@example.com"                       # synthetic test inbox
DIGEST = fc.recipient_digest(INBOX)
CANARY_ENV = {"DELIVERY_SCOPE": "canary", "CANARY_ROUTE": "TPE-TYO", "CANARY_MONTH": "2026-12",
              "CANARY_RECIPIENT_SHA256": DIGEST}
SCOPE = fc.Scope(mode="canary", route="TPE-TYO", month="2026-12", recipient_sha256=DIGEST)
SECRETS = (INBOX, DIGEST, DIGEST[:16], "user0@example.com", "user1@example.com", "user2@example.com")


def rows(*emails):
    return [prod.row(e) for e in emails]


class ConfigTests(unittest.TestCase):
    """Strict, explicit, default-disabled configuration (both packages share the module)."""

    def test_disabled_by_default(self):
        for env in ({}, {"DELIVERY_SCOPE": ""}, {"DELIVERY_SCOPE": "  "}, {"DELIVERY_SCOPE": "disabled"},
                    {"DELIVERY_SCOPE": "DISABLED"}):
            with self.subTest(env=env):
                s = fc.from_env(env)
                self.assertEqual((s.mode, s.is_canary), ("disabled", False))
                self.assertIsNone(s.check(route="AAA-BBB", month="2030-01", email="user0@example.com"))
        self.assertIs(fconfig.Settings().delivery_scope, fc.DISABLED_SCOPE)
        self.assertFalse(fconfig.Settings.from_env({"FARECHECK_MODE": "live"}).delivery_scope.is_canary)

    def test_not_inferred_from_other_variables(self):
        """CANARY_* without an explicit DELIVERY_SCOPE=canary is an inconsistent configuration."""
        for name in fc.CANARY_VARS:
            with self.subTest(name), self.assertRaises(fc.CanaryConfigError) as e:
                fc.from_env({name: CANARY_ENV[name]})
            self.assertIn("only allowed with DELIVERY_SCOPE=canary", str(e.exception))
        with self.assertRaises(fc.CanaryConfigError):
            fc.from_env({k: v for k, v in CANARY_ENV.items() if k != "DELIVERY_SCOPE"})

    def test_valid_canary(self):
        s = fc.from_env(CANARY_ENV)
        self.assertEqual((s.mode, s.route, s.month, s.recipient_sha256), ("canary", "TPE-TYO", "2026-12", DIGEST))
        self.assertNotIn(DIGEST, repr(s))
        self.assertNotIn("TPE-TYO", repr(s))

    def test_missing_or_malformed_fail_closed(self):
        bad = {
            "CANARY_ROUTE": ["", "tpe-tyo", "TPE_TYO", "TPE-TYO ", "TPETYO", "TPE-TYO-OSA"],
            "CANARY_MONTH": ["", "2026-13", "2026-1", "202612", "2026-00", "12-2026"],
            "CANARY_RECIPIENT_SHA256": ["", DIGEST.upper(), DIGEST[:63], DIGEST + "0", "g" * 64, INBOX],
        }
        for name, values in bad.items():
            for v in values:
                env = dict(CANARY_ENV, **{name: v})
                if v.strip() != v and v.strip():
                    continue                               # surrounding spaces are stripped by design
                with self.subTest(name=name, value=v), self.assertRaises(fc.CanaryConfigError) as e:
                    fc.from_env(env)
                for secret in (v, DIGEST, INBOX) if v else (DIGEST, INBOX):
                    self.assertNotIn(secret, str(e.exception))

    def test_empty_values_count_as_unset(self):
        """Empty or whitespace-only CANARY_* = unset: missing in the canary scope (fail closed),
        ignored in the disabled scope (a template may pass empty parameters)."""
        empty = {name: v for name in fc.CANARY_VARS for v in ("",)}
        blank = {name: "   " for name in fc.CANARY_VARS}
        for env in (empty, blank, dict(empty, DELIVERY_SCOPE=""), dict(blank, DELIVERY_SCOPE="disabled")):
            with self.subTest(env=sorted(env.items())):
                self.assertEqual(fc.from_env(env), fc.DISABLED_SCOPE)
                self.assertFalse(fconfig.Settings.from_env(dict(env, FARECHECK_MODE="live")).delivery_scope.is_canary)
                if dedup.AVAILABLE:
                    self.assertFalse(nconfig.Settings.from_env(env).delivery_scope.is_canary)
        for name in fc.CANARY_VARS:
            for value in ("", "  "):
                with self.subTest(missing=name, value=repr(value)), self.assertRaises(fc.CanaryConfigError):
                    fc.from_env(dict(CANARY_ENV, **{name: value}))

    def test_route_and_month_alone_never_suffice(self):
        env = {k: v for k, v in CANARY_ENV.items() if k != "CANARY_RECIPIENT_SHA256"}
        with self.assertRaises(fc.CanaryConfigError):
            fc.from_env(env)
        with self.assertRaises(fc.CanaryConfigError):
            fc.Scope(mode="canary", route="TPE-TYO", month="2026-12")
        if dedup.AVAILABLE:
            with self.assertRaises(nconfig.ConfigError):
                nconfig.Settings.from_env(env)
        with self.assertRaises(fconfig.ConfigError):
            fconfig.Settings.from_env(dict(env, FARECHECK_MODE="live", NOTIFY_MESSAGE_VERSION="2"))

    def test_unknown_and_general_scopes_are_refused(self):
        for value, words in (("general", "not available in this release"), ("production", "must be"),
                             ("canary-ish", "must be"), ("on", "must be")):
            with self.subTest(value), self.assertRaises(fc.CanaryConfigError) as e:
                fc.from_env(dict(CANARY_ENV, DELIVERY_SCOPE=value) if value != "general" else {"DELIVERY_SCOPE": value})
            self.assertIn(words, str(e.exception))

    def test_settings_wrap_errors_without_values(self):
        base = {"FARECHECK_MODE": "live", "NOTIFY_MESSAGE_VERSION": "2"}
        for env in (dict(base, DELIVERY_SCOPE="canary", CANARY_ROUTE="xx", CANARY_MONTH="2026-12",
                         CANARY_RECIPIENT_SHA256=DIGEST),
                    dict(base, CANARY_RECIPIENT_SHA256=DIGEST)):
            with self.subTest(env=sorted(env)), self.assertRaises(fconfig.ConfigError) as e:
                fconfig.Settings.from_env(env)
            self.assertNotIn(DIGEST, str(e.exception))
        with self.assertRaises(fconfig.ConfigError) as e:
            fconfig.Settings.from_env(dict(CANARY_ENV, FARECHECK_MODE="live"))       # message version 1
        self.assertIn("NOTIFY_MESSAGE_VERSION=2", str(e.exception))
        self.assertEqual(fconfig.Settings.from_env(dict(CANARY_ENV, **base)).delivery_scope, SCOPE)

    @unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
    def test_notification_settings(self):
        self.assertFalse(nconfig.Settings.from_env({}).delivery_scope.is_canary)
        self.assertEqual(nconfig.Settings.from_env(CANARY_ENV).delivery_scope, nc.Scope(**dataclasses.asdict(SCOPE)))
        with self.assertRaises(nconfig.ConfigError) as e:
            nconfig.Settings.from_env(dict(CANARY_ENV, CANARY_MONTH="2026-13"))
        self.assertNotIn(DIGEST, str(e.exception))

    def test_recipient_digest(self):
        self.assertRegex(DIGEST, r"^[0-9a-f]{64}$")
        self.assertEqual(fc.recipient_digest("  Canary-Inbox@Example.COM "), DIGEST)    # normalised
        self.assertNotEqual(fc.recipient_digest("canary-inbox@example.co"), DIGEST)
        import hashlib
        self.assertNotEqual(DIGEST, hashlib.sha256(INBOX.encode()).hexdigest())         # domain-separated

    def test_check_exact_matches(self):
        ok = dict(route="TPE-TYO", month="2026-12", email=INBOX)
        self.assertIsNone(SCOPE.check(**ok))
        for change, reason in ((dict(route="TPE-OSA"), "canary_route_mismatch"),
                               (dict(route="tpe-tyo"), "canary_route_mismatch"),
                               (dict(month="2027-01"), "canary_month_mismatch"),
                               (dict(month=None), "canary_message_unsupported"),
                               (dict(email="user0@example.com"), "canary_recipient_mismatch"),
                               (dict(email="canary-inbox@example.com.evil"), "canary_recipient_mismatch"),
                               (dict(email=""), "canary_message_unsupported"),
                               (dict(email=None), "canary_message_unsupported")):
            with self.subTest(change):
                self.assertEqual(SCOPE.check(**dict(ok, **change)), reason)
        self.assertEqual(set(fc.REASONS), {"canary_route_mismatch", "canary_month_mismatch",
                                           "canary_recipient_mismatch", "canary_message_unsupported"})


class DeploymentLockTests(unittest.TestCase):
    """General delivery does not exist in this release: the deployed handlers refuse every
    delivery-capable configuration outside DELIVERY_SCOPE=canary."""

    def test_parser_lock(self):
        live = {"FARECHECK_MODE": "live", "NOTIFY_MESSAGE_VERSION": "2"}
        partner = dict(live, AFFILIATE_LINK_MODE="partner_api", TP_MARKER=MARKER, TP_TRS=TRS,
                       PARTNER_STATE_TABLE="partner_link_state")
        with self.assertRaises(fconfig.ConfigError) as e:
            fconfig.require_delivery_scope(fconfig.Settings.from_env(partner))
        self.assertIn("DELIVERY_SCOPE=canary", str(e.exception))
        fconfig.require_delivery_scope(fconfig.Settings.from_env(dict(partner, **CANARY_ENV)))
        fconfig.require_delivery_scope(fconfig.Settings.from_env(live))                 # disabled links: ok
        fconfig.require_delivery_scope(fconfig.Settings.from_env(dict(partner, FARECHECK_MODE="dry_run")))
        src = (AWS / "lambdas" / "flight-fare-check" / "parser.py").read_text(encoding="utf-8")
        self.assertLess(src.index("config.Settings.from_env()"), src.index("config.require_delivery_scope(settings)"))
        self.assertLess(src.index("config.require_delivery_scope(settings)"), src.index("guarded_factory"))

    @unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
    def test_notification_lock(self):
        for mode in ("direct", "partner_api"):
            with self.subTest(mode), self.assertRaises(nconfig.ConfigError):
                nconfig.require_delivery_scope(nconfig.Settings.from_env({"AFFILIATE_LINK_MODE": mode}))
            nconfig.require_delivery_scope(nconfig.Settings.from_env(dict(CANARY_ENV, AFFILIATE_LINK_MODE=mode)))
        nconfig.require_delivery_scope(nconfig.Settings.from_env({}, link_mode_default="disabled"))
        src = (AWS / "lambdas" / "flight-fare-notification-v2" / "handler.py").read_text(encoding="utf-8")
        self.assertIn("config.require_delivery_scope(settings)", src)


class ProducerTests(prod.Offline):
    """The fare check enqueues only the canary recipient, before any partner-link work."""

    def produce(self, emails, scope=SCOPE, event=None, mode="partner_api", api=None):
        self.store, self.api = cachet.Store(), prod.FakeApi(api or fmt.tp_api(sub_id=None))
        sqs, logs = sqs_fake.client(), []
        kw = {} if scope is None else {"delivery_scope": scope}
        out = runner.run_parser(dict(event or prod.EVENT), settings=prod.settings(mode, **kw), catalog=prod.CATALOG,
                                token=prod.TOKEN, reader=effects.ListReader(rows(*emails)), now=prod.NOW,
                                transport=lambda u, h, t: prod.fare(), client_factory=lambda n: sqs, log=logs.append,
                                partner={"transport": self.api, "sleep": lambda s: None,
                                         "limiter": rl.limiter(self.store), "cache": cachet.cache(self.store)})
        self.logs = logs
        msgs = [json.loads(c.kwargs["MessageBody"]) for c in sqs.send_message.call_args_list]
        text = "\n".join(map(str, logs)) + json.dumps(out)
        for secret in (DIGEST, *emails):
            self.assertNotIn(secret, text)
        return out, msgs

    def assert_no_partner_work(self):
        self.assertEqual((self.api.calls, cachet.permits(self.store), self.store.gets, self.store.puts), ([], 0, 0, 0))

    def test_only_the_canary_recipient_among_shared_route_month_subscribers(self):
        out, msgs = self.produce(["user0@example.com", INBOX, "user1@example.com", "user2@example.com"])
        self.assertEqual([m["email"] for m in msgs], [INBOX])
        self.assertEqual((out["canary_rejected"], out["matched"], len(self.api.calls), cachet.permits(self.store)),
                         (3, 1, 1, 1))
        self.assertTrue(msgs[0]["aviasales_partner_url"].startswith("https://tp.media/r?"))
        self.assertTrue(any("canary gate rejected 3 of 4 recipient(s)" in x for x in self.logs))

    def test_wrong_recipients_route_or_month_enqueue_nothing_and_touch_no_partner_state(self):
        cases = {
            "wrong recipients": (["user0@example.com", "user1@example.com"], SCOPE),
            "wrong route": ([INBOX], dataclasses.replace(SCOPE, route="TPE-OSA")),
            "wrong month": ([INBOX], dataclasses.replace(SCOPE, month="2027-01")),
            "empty recipient set": ([], SCOPE),
        }
        for name, (emails, scope) in cases.items():
            with self.subTest(name):
                out, msgs = self.produce(emails, scope=scope)
                self.assertEqual((msgs, out["matched"]), ([], 0))
                self.assert_no_partner_work()
                self.assertEqual(out.get("enqueue", {}).get("recipients_total", 0), 0)

    def test_canary_message_is_unchanged_by_the_gate(self):
        """Event-id inputs, month and the validated partner link are exactly what the ungated
        producer builds for the same recipient."""
        _, (gated,) = self.produce([INBOX, "user0@example.com"])
        _, ungated = self.produce([INBOX], scope=None)
        self.assertEqual(gated, ungated[0])

    def test_month_guard_still_runs_first(self):
        out, msgs = self.produce([INBOX], event=dict(prod.EVENT, month="2027-01"),
                                 scope=dataclasses.replace(SCOPE, month="2027-01"))
        self.assertEqual(msgs, [])                       # the fare is a December fare: month guard
        self.assert_no_partner_work()

    def test_invalid_partner_url_still_fails_closed_for_the_canary(self):
        out, msgs = self.produce([INBOX], api=fmt.tp_api(sub_id="fff-dryrun-1"))
        self.assertEqual(msgs, [])
        self.assertTrue(out["partner_link"].startswith("partner_link_invalid"))

    def test_disabled_scope_is_unchanged(self):
        out, msgs = self.produce(["user0@example.com", INBOX], scope=None)
        self.assertEqual(sorted(m["email"] for m in msgs), sorted(["user0@example.com", INBOX]))
        self.assertNotIn("canary_rejected", out)

    def test_dry_run(self):
        out, msgs = self.produce(["user0@example.com", INBOX], event=dict(prod.EVENT, dry_run=True))
        self.assertEqual((msgs, out["dry_run"], out["matched"], out["canary_rejected"]), ([], True, 1, 1))
        self.assert_no_partner_work()                    # dry run never calls the Partner Links API
        out, msgs = self.produce(["user0@example.com", INBOX], event=dict(prod.EVENT, dry_run=True), scope=None)
        self.assertEqual((msgs, out["matched"]), ([], 2))


@unittest.skipUnless(dedup.AVAILABLE, "boto3/moto not available")
class ConsumerTests(dedup.Base):
    """The notification enforces the gate on every message itself, before history or Resend."""

    def setUp(self):
        super().setUp()
        self.store = cachet.Store()

    def messages(self, emails):
        """Real producer output (canary off: e.g. a stale message from before the canary, or an
        unexpected producer) with the shipped partner-link format."""
        sqs = sqs_fake.client()
        runner.run_parser(dict(prod.EVENT), settings=prod.settings(), catalog=prod.CATALOG, token=prod.TOKEN,
                          reader=effects.ListReader(rows(*emails)), now=prod.NOW, transport=lambda u, h, t: prod.fare(),
                          client_factory=lambda n: sqs, log=lambda m: None,
                          partner={"transport": prod.FakeApi(fmt.tp_api(sub_id=None)), "sleep": lambda s: None,
                                   "limiter": rl.limiter(self.store), "cache": cachet.cache(self.store)})
        return {json.loads(c.kwargs["MessageBody"])["email"]: json.loads(c.kwargs["MessageBody"])
                for c in sqs.send_message.call_args_list}

    def consumer(self, scope=None):
        d = self.deps(affiliate_link_mode="partner_api",
                      delivery_scope=nc.Scope(**dataclasses.asdict(scope or SCOPE)))
        return dataclasses.replace(d, partner_trs=TRS, marker=MARKER, partner_sub_id=SUB)

    def history_rows(self):
        return self.hist.scan()["Count"]

    def at(self, minutes):
        return prod.NOW + timedelta(minutes=minutes)

    def assert_clean_logs(self):
        text = "\n".join(map(str, self.logs))
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def test_only_the_canary_recipient_is_sent(self):
        msgs = self.messages(["user0@example.com", INBOX, "user1@example.com"])
        d = self.consumer()
        results = {e: self.run_msg(m, self.at(i + 1), d=d) for i, (e, m) in enumerate(sorted(msgs.items()))}
        self.assertEqual(results, {INBOX: "sent", "user0@example.com": "rejected:canary_recipient_mismatch",
                                   "user1@example.com": "rejected:canary_recipient_mismatch"})
        self.assertEqual(self.resend.deliveries, [INBOX])
        self.assert_clean_logs()

    def test_rejections_touch_no_history_and_call_no_resend(self):
        msgs = self.messages(["user0@example.com", INBOX])
        cases = {
            "wrong recipient (stale/unexpected message)": (msgs["user0@example.com"], SCOPE),
            "wrong route": (msgs[INBOX], dataclasses.replace(SCOPE, route="TPE-OSA")),
            "wrong month": (msgs[INBOX], dataclasses.replace(SCOPE, month="2027-01")),
            "v1 message without explicit month": ({k: v for k, v in msgs[INBOX].items() if k != "month"}, SCOPE),
        }
        for name, (m, scope) in cases.items():
            with self.subTest(name):
                r = self.run_msg(m, self.at(1), d=self.consumer(scope))
                self.assertTrue(r.startswith("rejected:canary_"), r)
                self.assertEqual((self.resend.deliveries, self.history_rows()), ([], 0))
        self.assert_clean_logs()

    def test_duplicate_deliveries(self):
        msgs = self.messages(["user0@example.com", INBOX])
        d = self.consumer()
        self.assertEqual(self.run_msg(msgs[INBOX], self.at(1), d=d), "sent")
        self.assertEqual(self.run_msg(msgs[INBOX], self.at(2), d=d), "skipped:duplicate_event")   # unchanged dedup
        for i in range(3):
            self.assertEqual(self.run_msg(msgs["user0@example.com"], self.at(3 + i), d=d),
                             "rejected:canary_recipient_mismatch")
        self.assertEqual(self.resend.deliveries, [INBOX])

    def test_existing_dedup_floor_unchanged_for_the_canary(self):
        msgs = self.messages([INBOX])
        d = self.consumer()
        self.assertEqual(self.run_msg(msgs[INBOX], self.at(1), d=d), "sent")
        later = dict(msgs[INBOX], as_of="2026-11-06T13:30:00Z")
        self.assertEqual(self.run_msg(later, self.at(31), d=d), "skipped:deduped")

    def test_invalid_partner_url_still_blocked_for_the_canary(self):
        msgs = self.messages([INBOX])
        bad = dict(msgs[INBOX], aviasales_partner_url=fmt.tp_link(sub_id="fff-dryrun-1"))
        r = self.run_msg(bad, self.at(1), d=self.consumer())
        self.assertTrue(r.startswith("blocked:"), r)
        self.assertEqual((self.resend.deliveries, self.history_rows()), ([], 0))

    def test_deployed_handler_drops_rejections_permanently(self):
        """handler.handle (the SQS entry point): a non-allowlisted message is not a batch failure
        (SQS deletes it; no retry loop), calls no Resend, writes no history, is never reported as
        sent, and its log line carries a data-free reason and no address."""
        npl = importlib.import_module(f"{__package__}.test_m14_notify_partner_links" if __package__
                                      else "test_m14_notify_partner_links")
        h = npl.load_handler()
        msgs = self.messages(["user0@example.com", INBOX])
        d = self.consumer()
        event = {"Records": [{"messageId": f"mid-{i}", "body": json.dumps(msgs["user0@example.com"]),
                              "attributes": {"SentTimestamp": str(int(prod.NOW.timestamp() * 1000))}}
                             for i in range(3)]}                         # incl. two redeliveries
        for attempt in range(2):
            self.assertEqual(h.handle(event, d, now_fn=lambda: self.at(1)), {"batchItemFailures": []})
        self.assertEqual((self.resend.deliveries, self.history_rows()), ([], 0))
        rejected = [x for x in self.logs if "rejected (canary_recipient_mismatch" in x]
        self.assertEqual(len(rejected), 6)
        self.assertFalse(any(re.search(r": sent[ :]", x) for x in self.logs))   # service's "sent" outcome line
        self.assert_clean_logs()
        ok = {"Records": [{"messageId": "mid-ok", "body": json.dumps(msgs[INBOX]),
                           "attributes": {"SentTimestamp": str(int(prod.NOW.timestamp() * 1000))}}]}
        self.assertEqual(h.handle(ok, d, now_fn=lambda: self.at(2)), {"batchItemFailures": []})
        self.assertEqual(self.resend.deliveries, [INBOX])
        self.assertEqual(sum(bool(re.search(r": sent[ :]", x)) for x in self.logs), 1)   # the pattern does match a send

    def test_disabled_scope_is_unchanged(self):
        msgs = self.messages(["user0@example.com", INBOX])
        d = dataclasses.replace(self.deps(affiliate_link_mode="partner_api"), partner_trs=TRS, marker=MARKER,
                                partner_sub_id=SUB)
        for i, m in enumerate(msgs.values()):
            self.assertEqual(self.run_msg(m, self.at(i + 1), d=d), "sent")


class ToolingTests(unittest.TestCase):
    def test_digest_script_prints_only_the_digest(self):
        spec = importlib.util.spec_from_file_location("canary_digest", AWS / "scripts" / "canary_recipient_digest.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out = []
        self.assertEqual(mod.main(read=lambda prompt: " Canary-Inbox@Example.com ", out=out.append), 0)
        self.assertEqual(out, [DIGEST])
        out = []
        self.assertEqual(mod.main(read=lambda prompt: "not-an-address", out=out.append), 2)
        self.assertNotIn("not-an-address", "".join(out))

    def test_both_packages_ship_the_gate(self):
        for script, name in (("package_fare_check.py", "farecheck/canary.py"),
                             ("package_notification_v2.py", "notify2/canary.py")):
            spec = importlib.util.spec_from_file_location(f"pkg_{name}", AWS / "scripts" / script)
            pkg = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(pkg)
            with tempfile.TemporaryDirectory() as d:
                self.assertIn(name, zipfile.ZipFile(pkg.build(Path(d))["zip"]).namelist())

    def test_mirrored_copies_are_identical(self):
        a = (AWS / "lambdas" / "flight-fare-check" / "farecheck" / "canary.py").read_bytes()
        b = (AWS / "lambdas" / "flight-fare-notification-v2" / "notify2" / "canary.py").read_bytes()
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
