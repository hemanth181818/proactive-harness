"""Round 2 (2026-12-08): thresholds the owner confirms, the self-learning loop, no visible refs, reply matching by
reply-to / the only open ping / digest line numbers, and the thing itself attached. Offline, with the filled/ files."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import compose as C  # noqa: E402
from proactive_harness import learn as L  # noqa: E402
from proactive_harness.chat.base import ShadowGuard  # noqa: E402
from proactive_harness.ops import Config, digest_tick, dm_reply, due_tick, post_tick, shadow_replies, submit  # noqa: E402
from test_core import at  # noqa: E402
from test_shadow import RecordingDiscord  # noqa: E402

TARA, RAVI, ASHA, MINA = "100000000000000002", "100000000000000003", "100000000000000004", "100000000000000008"


def filled_cfg(**extra):
    d = tempfile.mkdtemp()
    for f in ("team.md", "actions.json", "thresholds.json"):
        shutil.copy(os.path.join(ROOT, "examples", "d2c-brand", f), d)
    c = json.load(open(os.path.join(ROOT, "examples", "d2c-brand", "harness.json"), encoding="utf-8"))
    c.update({"db": "ops.db", "team_md": "team.md", "actions": "actions.json", "thresholds": "thresholds.json"})
    c.pop("shadow_to", None)
    c.pop("classifier", None)  # tests never call a real model
    c.setdefault("ask_lines", False)  # line questions are tested on their own
    c.setdefault("ask_watch", False)
    c["min_gap_minutes"] = 0                 # spacing is tested on its own (tests/test_spacing.py)
    c.setdefault("shadow_batch_note", False)
    c.update(extra)
    with open(os.path.join(d, "proactive-harness.json"), "w") as f:
        json.dump(c, f)
    return Config(os.path.join(d, "proactive-harness.json"))


class DMDiscord(RecordingDiscord):
    """Records sends, supports reply-to on human messages."""

    def say(self, ch, author, text, reply_to=None):
        self.messages.setdefault(ch, []).append({"id": self._id(), "author_id": author, "bot": False, "content": text, "reply_to": reply_to})

    def post_in_thread(self, tid, text, attach=None):
        return self.post(tid, text, attach=attach)

    def post(self, channel, text, mentions=True, attach=None):
        mid = super().post(channel, text, mentions)
        self.sent[-1] = (channel, text, mentions, attach)
        return mid

    def dm(self, user_id, text, mentions=True, attach=None):
        ch = self.open_dm(user_id)
        return ch, self.post(ch, text, mentions, attach)


def ev(cfg, kind, entity, n, sev="amber", tv=None, value=1.0, agent="finance"):
    numbers = {"tv": tv or {}}
    return cfg.store.add_event(cfg.team, seen_by=agent, kind=kind, entity=entity, severity=sev, band="x",
                               summary=f"{entity} moved", metric="m", value=value, direction="down_bad", numbers=numbers, now=n)["ref"]


class Thresholds(unittest.TestCase):
    def setUp(self):
        self.cfg = filled_cfg()

    def test_defaults_and_sources(self):
        self.assertEqual(L.get(self.cfg, "meta.zero_order_spend", "spend"), (2500, "confirmed"))
        self.assertEqual(L.get(self.cfg, "amazon_ads.bleeder", "min_spend"), (1000, "proposed"))
        self.assertTrue(L.unconfirmed(self.cfg, "amazon_ads.bleeder", ["min_spend"]))

    def test_calibration_parse(self):
        P = lambda t, people=("Ravi",), agent="marketing": L.parse_calibration(self.cfg, agent, t, list(people))
        self.assertEqual(P("ok all"), {"person": "Ravi", "ok_all": True, "changes": []})
        self.assertEqual(P("ok", people=("Ravi", "Mina")), {"person": None, "ok_all": True, "changes": []})
        self.assertEqual(P("1 red 60000")["changes"], [("amazon_ads.spend_cap", "red", 60000.0)])
        self.assertEqual(P("2 1500")["changes"], [("amazon_ads.bleeder", "min_spend", 1500.0)])
        self.assertEqual(P("2 roas 2.5, 3 15")["changes"], [("amazon_ads.bleeder", "roas", 2.5), ("amazon_ads.bleeder", "cut_pct", 15.0)])
        self.assertEqual(P("2 1500", people=("Ravi", "Mina")), {"needs_person": True})
        self.assertIsNone(P("9 1500"))
        self.assertIsNone(P("2 zebra 1500"))
        self.assertEqual(P("bleeder 1500")["changes"], [("amazon_ads.bleeder", "min_spend", 1500.0)])
        self.assertEqual(P("bleeder ₹1,500, cut 15%")["changes"], [("amazon_ads.bleeder", "min_spend", 1500.0), ("amazon_ads.bleeder", "cut_pct", 15.0)])
        self.assertEqual(P("red cover 10", people=("Asha",), agent="supply")["changes"], [("supply.order_now", "red_cover", 10.0)])
        self.assertIsNone(P("red cover 10", agent="supply"))  # ordering is Asha's now, not Ravi's
        self.assertEqual(P("Asha: ok all", people=("Ravi", "Asha"), agent="supply")["person"], "Asha")
        self.assertEqual(P("ok all, bleeder 2k")["changes"], [("amazon_ads.bleeder", "min_spend", 2000.0)])
        self.assertIsNone(P("what does bleeder mean?"))
        self.assertIsNone(P("go"))
        self.assertIsNone(P("zebra 10"))

    def test_calibration_dm_reply_changes_the_next_run(self):
        from watchers.supply import reorder

        class SQ:
            LABELS = {"marketplace_a": "Marketplace A (VC)", "marketplace_b": "Marketplace B"}
        row = {"uc_sku_name": "Lamp L", "canonical_sku": "SL1", "unicommerce": 856, "marketplace_a": 59,
               "marketplace_a_drr": 47.43, "marketplace_b": 0, "marketplace_b_drr": 0, "shopify_drr": 6.29}
        before = reorder([row], SQ, self.cfg)[0]
        self.assertEqual(before.extra["qty"], 667)
        self.assertIn("(line not yet confirmed by you)", before.why)
        n = at(8, 12)
        self.assertEqual(sorted(L.queue_calibrations(self.cfg, "supply", n)), ["Asha", "Ravi"])
        self.assertEqual(L.queue_calibrations(self.cfg, "supply", n), [])  # once per owner per agent
        d = DMDiscord()
        post_tick(self.cfg, "supply", d, n)
        cal = [t for ch, t, *_ in d.sent if ch == "DM" + RAVI][0]
        self.assertTrue(cal.startswith("Ravi, confirm the lines I'll ping you on."))
        self.assertEqual(L.check_plain(cal), [])
        d.say("DM" + RAVI, RAVI, "reserve 45")
        out = dm_reply(self.cfg, "supply", "Ravi", d, {}, n + timedelta(minutes=1))
        self.assertEqual(out["say"], "Saved: D2C reserve at 45 days, from the next check.")
        after = reorder([row], SQ, self.cfg)[0]
        self.assertEqual(after.extra["reserve"], 284)  # 45 x 6.29
        self.assertEqual(after.extra["qty"], 572)
        self.assertNotIn("not yet confirmed", after.why)


class NoRefs(unittest.TestCase):
    def setUp(self):
        self.cfg = filled_cfg()
        self.d = DMDiscord()
        self.n = at(8, 12)

    def ping(self, entity, what="Marketplace B payout for 25 Nov is ₹38,200 short.", attach=None):
        ref = ev(self.cfg, "finance.recon_gap", entity, self.n)
        r = submit(self.cfg, ref=ref, decision="ping", what=what, why="14 returned orders have no return scan.",
                   do="Raise a claim for the 14 orders", now=self.n, attach=attach)
        self.assertTrue(r["ok"], r)
        return ref

    def test_no_ref_in_any_visible_text(self):
        ref = self.ping("a")
        post_tick(self.cfg, "finance", self.d, self.n)
        t = self.d.sent[-1][1]
        self.assertNotIn(ref, t)
        self.assertTrue(t.endswith("Raise a claim for the 14 orders."))

    def test_reply_to_picks_the_ping_and_plain_reply_asks_which(self):
        a = self.ping("a")
        b = self.ping("b", what="Pay Later B payout for 26 Nov is ₹12,400 short.")
        post_tick(self.cfg, "finance", self.d, self.n)
        mid_a = self.cfg.store.ping(a)["message_id"]
        ch = "DM" + ASHA
        self.d.say(ch, ASHA, "later")
        self.assertEqual(dm_reply(self.cfg, "finance", "Asha", self.d, {}, self.n)["say"], "The Marketplace B payout for 25 Nov one, the Pay Later B payout for 26 Nov one, or both?")
        self.d.say(ch, ASHA, "later", reply_to=mid_a)
        self.assertTrue(dm_reply(self.cfg, "finance", "Asha", self.d, {}, self.n)["say"].startswith("Ok, back on this"))
        self.assertEqual(self.cfg.store.event(a)["status"], "snoozed")
        self.assertEqual(self.cfg.store.event(b)["status"], "posted")
        self.d.say(ch, ASHA, "go")  # a and b are both still open (snoozed counts): a go is never guessed
        self.assertEqual(dm_reply(self.cfg, "finance", "Asha", self.d, {}, self.n)["say"], "The Marketplace B payout for 25 Nov one, the Pay Later B payout for 26 Nov one, or both?")
        self.d.say(ch, ASHA, "go", reply_to=self.cfg.store.ping(b)["message_id"])
        self.assertIn("Over to you", dm_reply(self.cfg, "finance", "Asha", self.d, {}, self.n)["say"])

    def test_digest_lines_are_numbered_and_replies_are_read_by_meaning(self):
        refs = []
        for i, w in enumerate(["Pay Later B ₹1,200 late", "Gateway C ₹3,400 late", "COD ₹5,600 late"]):
            r = ev(self.cfg, "finance.recon_gap", f"d{i}", self.n)
            self.assertTrue(submit(self.cfg, ref=r, decision="digest", what=w, now=self.n)["ok"])
            refs.append(r)
        digest_tick(self.cfg, "finance", at(8, 11))
        post_tick(self.cfg, "finance", self.d, at(8, 11))
        t = self.d.sent[-1][1]
        self.assertIn("\nGateway C ₹3,400 late\n", t)  # natural lines: no header, no numbers
        self.assertTrue(t.endswith("\nCOD ₹5,600 late"))  # no footer
        self.assertFalse(any(r in t for r in refs))
        ch = "DM" + ASHA
        self.d.say(ch, ASHA, "the Gateway C one later")
        self.assertTrue(dm_reply(self.cfg, "finance", "Asha", self.d, {}, at(8, 11, 5))["say"].startswith("Ok, back on this"))
        self.assertEqual(self.cfg.store.event(refs[1])["status"], "snoozed")
        mid = self.cfg.store.ping(refs[2])["message_id"]
        self.d.say(ch, ASHA, "why the COD one", reply_to=mid)
        self.assertEqual(dm_reply(self.cfg, "finance", "Asha", self.d, {}, at(8, 11, 6))["say"], "COD ₹5,600 late")  # never the internal summary
        self.d.say(ch, ASHA, "later", reply_to=mid)
        self.assertEqual(dm_reply(self.cfg, "finance", "Asha", self.d, {}, at(8, 11, 7))["say"],
                         "Which one: the Pay Later B ₹1,200 one, the Gateway C ₹3,400 one or the COD ₹5,600 one?")  # asked naturally, no syntax

    def test_attachment_rides_with_the_ping(self):
        att = {"title": "Open the ad in Ads Manager", "link": "https://adsmanager.facebook.com/x", "image_url": "https://example.com/a.jpg"}
        self.ping("a", attach=att)
        post_tick(self.cfg, "finance", self.d, self.n)
        self.assertEqual(self.d.sent[-1][3], att)
        self.assertEqual(len(self.d.sent[-1][1].split("\n")), 3)  # the image never counts as a line


class Loop(unittest.TestCase):
    def setUp(self):
        self.cfg = filled_cfg()
        self.d = DMDiscord()

    def posted(self, kind, entity, n, tv=None, value=1.0):
        ref = ev(self.cfg, kind, entity, n, tv=tv, value=value)
        self.assertTrue(submit(self.cfg, ref=ref, decision="ping", what=f"{entity} is ₹38,200 short.", why="14 orders open.",
                               do="Raise a claim", now=n)["ok"])
        post_tick(self.cfg, "finance", self.d, n)
        return ref

    def test_stop_asks_once_and_stores_the_answer(self):
        n = at(8, 12)
        ref = self.posted("finance.recon_gap", "a", n)
        ch = "DM" + ASHA
        self.d.say(ch, ASHA, "stop")
        say = dm_reply(self.cfg, "finance", "Asha", self.d, {}, n)["say"]
        self.assertEqual(say, "Ok, dropped. What should I watch instead, or what was off?")
        self.d.say(ch, ASHA, "the COD remittances matter more than Gateway A")
        self.assertIn("Noted. I'll use it", dm_reply(self.cfg, "finance", "Asha", self.d, {}, n + timedelta(minutes=2))["say"])
        row = self.cfg.store.db.execute("SELECT * FROM feedback WHERE ref=? AND what='instead'", (ref,)).fetchone()
        self.assertEqual(row["text"], "the COD remittances matter more than Gateway A")
        self.d.say(ch, ASHA, "and another thing")
        self.assertIsNone(dm_reply(self.cfg, "finance", "Asha", self.d, {}, n + timedelta(minutes=3))["say"])  # asked once

    def test_stop_with_reason_is_recorded_without_asking(self):
        n = at(8, 12)
        ref = self.posted("finance.recon_gap", "a", n)
        self.d.say("DM" + ASHA, ASHA, "stop, Gateway A is always late in the first week")
        self.assertEqual(dm_reply(self.cfg, "finance", "Asha", self.d, {}, n)["say"], "Ok, dropped. Noted why.")
        self.assertEqual(self.cfg.store.db.execute("SELECT text FROM feedback WHERE ref=?", (ref,)).fetchone()[0], "Gateway A is always late in the first week")

    def test_outcome_scoring(self):
        n = at(8, 12)
        ref = self.posted("finance.recon_gap", "a", n, value=2.0)
        self.d.say("DM" + ASHA, ASHA, "done")
        dm_reply(self.cfg, "finance", "Asha", self.d, {}, n)
        self.cfg.store.reading("a", "m", 2.6, now=n + timedelta(hours=20))
        due_tick(self.cfg, "finance", n + timedelta(days=1, minutes=1))
        o = self.cfg.store.db.execute("SELECT verdict, base, value FROM outcomes WHERE ref=? AND horizon='1d'", (ref,)).fetchone()
        self.assertEqual(tuple(o), ("worked", 2.0, 2.6))
        e = self.cfg.store.event(ref)
        self.assertEqual(L.record_outcome(self.cfg, e, "7d", 2.0, 1.5), "didnt")
        self.assertEqual(L.record_outcome(self.cfg, e, "7d", 2.0, 2.05), "unclear")
        self.assertEqual(L.record_outcome(self.cfg, e, "7d", 2.0, None), "unclear")

    def test_learned_size_from_approvals(self):
        n = at(8, 12)
        for i, sz in enumerate((15, 15, 25)):
            r = self.posted("finance.recon_gap", f"s{i}", n + timedelta(minutes=i))
            self.d.say("DM" + ASHA, ASHA, f"go {sz}%", reply_to=self.cfg.store.ping(r)["message_id"])
            dm_reply(self.cfg, "finance", "Asha", self.d, {}, n + timedelta(minutes=i, seconds=30))
        self.assertEqual(L.size(self.cfg, "Asha", "finance.recon_gap", 20), (20, False))
        L.learn(self.cfg, "Asha", n + timedelta(hours=1))
        self.assertEqual(L.size(self.cfg, "Asha", "finance.recon_gap", 20), (20, False))  # proposed: not used before a yes
        q = self.cfg.store.db.execute("SELECT text FROM outbox WHERE kind='learn' AND text LIKE 'You approved%'").fetchone()[0]
        self.assertEqual(q, "You approved recon changes of 25%, 15%, 15%. Want me to suggest 15% from now on?")
        self.assertEqual(L.accept_proposal(self.cfg, "Asha"), "Done: I'll suggest 15% for recon changes from now on.")
        self.assertEqual(L.size(self.cfg, "Asha", "finance.recon_gap", 20), (15.0, True))
        self.assertIn("I suggest 15% for recon changes", L.my_rules(self.cfg, "Asha"))

    def test_unanswered_kind_moves_to_digest_only_after_a_yes_and_forget_undoes_it(self):
        n = at(8, 12)
        r0 = self.posted("finance.recon_gap", "i0", n)
        self.cfg.store.react("Asha", "finance.recon_gap", "no_reply", r0, now=n + timedelta(days=3))
        L.learn(self.cfg, "Asha", n + timedelta(days=3))
        self.assertEqual(L.rules(self.cfg, "Asha"), [])  # one expiry teaches nothing
        for i in range(1, 3):
            r = self.posted("finance.recon_gap", f"i{i}", n + timedelta(minutes=i))
            self.cfg.store.react("Asha", "finance.recon_gap", "no_reply", r, now=n + timedelta(days=3))
        L.learn(self.cfg, "Asha", n + timedelta(days=3, hours=1))
        self.assertIsNone(L.rule_active(self.cfg, "Asha", "finance.recon_gap", "digest"))  # proposed, not applied
        q = self.cfg.store.db.execute("SELECT text FROM outbox WHERE kind='learn'").fetchone()[0]
        self.assertEqual(q, "You didn't answer 3 recon pings in 2 weeks. Want them in your daily summary instead?")
        post_tick(self.cfg, "finance", self.d, n + timedelta(days=3, hours=1))
        self.d.say("DM" + ASHA, ASHA, "haan theek hai")
        self.assertEqual(dm_reply(self.cfg, "finance", "Asha", self.d, {}, n + timedelta(days=3, hours=2))["say"],
                         "Done: recon pings go to your daily summary from now on.")
        self.assertTrue(L.rule_active(self.cfg, "Asha", "finance.recon_gap", "digest"))
        ref = ev(self.cfg, "finance.recon_gap", "next", n + timedelta(days=2))
        self.assertEqual(submit(self.cfg, ref=ref, decision="ping", what="Recon ₹9,900 short.", now=n + timedelta(days=2))["result"], "digest")
        self.assertIn("\n1. recon pings go to your daily summary", L.my_rules(self.cfg, "Asha"))
        self.assertEqual(L.check_plain(L.my_rules(self.cfg, "Asha")), [])
        self.assertTrue(L.forget(self.cfg, "Asha", 1).startswith("Forgotten"))
        self.assertIsNone(L.rule_active(self.cfg, "Asha", "finance.recon_gap", "digest"))

    def test_threshold_learned_from_stops_is_confirmed_before_use(self):
        n = at(8, 12)
        for i, sp in enumerate((1200, 1500, 1800)):
            r = ev(self.cfg, "amazon_ads.bleeder", f"b{i}", n, tv={"min_spend": sp}, agent="marketing")
            self.cfg.store.react("Ravi", "amazon_ads.bleeder", "stop", r, now=n)
        L.learn(self.cfg, "Ravi", n)
        self.assertEqual(L.value(self.cfg, "amazon_ads.bleeder", "min_spend"), 1000)  # proposed, not applied yet
        q = self.cfg.store.db.execute("SELECT text FROM outbox WHERE kind='learn' AND text LIKE 'You stopped%'").fetchone()[0]
        self.assertEqual(q, "You stopped 3 losing-money campaign pings under ₹1,900. Want ₹1,900 as your line?")
        post_tick(self.cfg, "marketing", self.d, n)
        self.d.say("DM" + RAVI, RAVI, "yes")
        self.assertEqual(dm_reply(self.cfg, "marketing", "Ravi", self.d, {}, n)["say"], "Saved: losing-money line at ₹1,900, from the next check.")
        self.assertEqual(L.get(self.cfg, "amazon_ads.bleeder", "min_spend"), (1900, "confirmed"))

    def test_weekly_lines_pass_compose_and_ride_the_monday_digest(self):
        n = at(7, 12)  # Monday 7 Dec
        for i in range(3):
            r = self.posted("finance.recon_gap", f"i{i}", n - timedelta(days=2, minutes=-i))
            self.cfg.store.react("Asha", "finance.recon_gap", "no_reply", r, now=n - timedelta(days=1))
        L.learn(self.cfg, "Asha", n - timedelta(hours=1))
        lines = L.weekly_lines(self.cfg, "Asha", n)
        self.assertEqual(lines, ["recon pings could go to your daily summary (you didn't answer 3 recon pings in 2 weeks); waiting for your yes."])
        for l in lines:
            C.check(l, max_lines=1)
        digest_tick(self.cfg, "finance", n)
        t = self.cfg.store.db.execute("SELECT text FROM outbox WHERE kind='digest'").fetchone()[0]
        self.assertIn("recon pings could go to your daily summary", t)

    def test_shadow_calibration_goes_to_tara_labelled_and_reply_to_applies_it(self):
        cfg = filled_cfg(shadow_to=TARA)
        raw = DMDiscord()
        d = ShadowGuard(raw, TARA)
        n = at(8, 12)
        L.queue_calibrations(cfg, "marketing", n)
        shadow_replies(cfg, "marketing", d, {}, n)  # marks the start
        post_tick(cfg, "marketing", d, n)
        sent = [(ch, t) for ch, t, *_ in raw.sent]
        self.assertTrue(all(ch == "DM" + TARA for ch, _ in sent))
        self.assertEqual([t.split("\n")[0] for _, t in sent], ["[test → would DM Ravi]", "[test → would DM Mina]"])
        sam = cfg.store.db.execute("SELECT message_id FROM sent WHERE kind='calibration' AND person='Mina'").fetchone()[0]
        raw.say("DM" + TARA, TARA, "ok all")
        shadow_replies(cfg, "marketing", d, {}, n)
        self.assertEqual(raw.sent[-1][1], "[test reply]\nWhose line is that for?")
        raw.say("DM" + TARA, TARA, "roas band 2", reply_to=sam)
        shadow_replies(cfg, "marketing", d, {}, n)
        self.assertEqual(raw.sent[-1][1], "[test reply]\nSaved for Mina: ROAS spread at 2, from the next check.")
        self.assertEqual(L.get(cfg, "meta.roas_drop", "band", "Mina"), (2.0, "confirmed"))
        raw.say("DM" + TARA, TARA, "Ravi: ok all")
        shadow_replies(cfg, "marketing", d, {}, n)
        self.assertEqual(L.get(cfg, "amazon_ads.bleeder", "min_spend", "Ravi"), (1000, "confirmed"))


class DMOnly(unittest.TestCase):
    """2026-12-08: all four agents are DM-only; a refused DM is recorded and goes to Tara instead."""

    def test_config_is_dm_only(self):
        cfg = filled_cfg()
        self.assertEqual({a: c["delivery"] for a, c in cfg.agents.items()}, dict.fromkeys(("marketing", "supply", "finance", "tech"), "dm"))
        self.assertTrue(all(not c.get("ping_channel_id") for c in cfg.agents.values()))

    def test_marketing_ping_is_a_dm_to_the_owner(self):
        cfg, d, n = filled_cfg(), DMDiscord(), at(8, 12)
        ref = ev(cfg, "meta.zero_order_spend", "ad:1", n, agent="marketing")
        self.assertTrue(submit(cfg, ref=ref, decision="ping", what="Ad 1 spent ₹3,190 with 0 orders.", why="835 clicks.", do="Pause it", now=n)["ok"])
        post_tick(cfg, "marketing", d, n)
        self.assertEqual(d.sent[-1][0], "DM" + MINA)
        self.assertEqual(d.threads, [])

    def test_refused_dm_is_recorded_and_tara_is_told(self):
        from proactive_harness.chat.base import ChatError
        cfg, n = filled_cfg(), at(8, 12)

        class Refuses(DMDiscord):
            def dm(self, user_id, text, mentions=True, attach=None):
                if str(user_id) == MINA:
                    raise ChatError("POST /channels/x/messages: HTTP 403 code 50007", 403, 50007)
                return super().dm(user_id, text, mentions, attach)
        d = Refuses()
        ref = ev(cfg, "meta.zero_order_spend", "ad:1", n, agent="marketing")
        submit(cfg, ref=ref, decision="ping", what="Ad 1 spent ₹3,190 with 0 orders.", why="835 clicks.", do="Pause it", now=n)
        post_tick(cfg, "marketing", d, n)
        row = cfg.store.db.execute("SELECT error, sent_at FROM outbox WHERE ref=?", (ref,)).fetchone()
        self.assertEqual(tuple(row), ("can't DM Mina: Discord 403 code 50007", None))
        self.assertEqual(d.sent[-1][0], "DM" + TARA)
        self.assertTrue(d.sent[-1][1].startswith("I can't DM Mina (Discord 403 code 50007), so this didn't reach them."))
        post_tick(cfg, "marketing", d, n + timedelta(minutes=1))
        self.assertEqual(len(d.sent), 1)  # not retried every minute

    def test_stale_data_is_not_in_ravis_supply_lines(self):
        cfg = filled_cfg()
        self.assertNotIn("Stale data", L.calibration_text(cfg, "supply", "Ravi"))
        self.assertIn("Stale other data: VC POs 1 day (my guess)", L.calibration_text(cfg, "tech", "Tara"))


class Wording(unittest.TestCase):
    def setUp(self):
        from datetime import date
        self.cfg = filled_cfg()
        self.today = date(2026, 12, 8)

    def ship(self, items):
        from datetime import date
        from watchers.supply import china_inbound

        class SQ:
            def cmd_incoming(self, _):
                return {"shipments": [{"title": "Mouse L", "po_number": "PO/202607/273", "status": "In Transit", "mode": "sea",
                                       "qty": 2000, "eta_warehouse": date(2026, 12, 6)}]}
        return china_inbound(self.cfg, SQ(), items, self.today)[0]

    def test_lynx_real_numbers_no_stock_risk(self):
        f = self.ship([{"name": "MOUSE L", "total": 2545, "drr_7d": 3.0, "incoming": None}])
        self.assertEqual(f.what, "Mouse L (2,000 units) is 2 days late; no stock risk yet, we have stock until Wed 4 Apr 2029.")
        self.assertEqual(f.do, "Get a new ETA from the forwarder this week")

    def test_slip_is_stockout_minus_today_minus_buffer(self):
        from watchers.supply import slip_days
        self.assertEqual(slip_days(20, 7), 13)
        f = self.ship([{"name": "MOUSE L", "total": 60, "drr_7d": 3.0, "incoming": None}])
        self.assertEqual(f.what, "Mouse L (2,000 units) is 2 days late; we run out Mon 28 Dec, so it can slip 13 more days.")
        self.assertEqual(f.do, "Chase the forwarder today; we're out before any realistic new ETA")

    def test_lost_sales_upper_bound_only_when_cover_under_lead(self):
        from watchers.supply import order_now
        row = {"uc_sku_name": "Webcam W4", "canonical_sku": "SKU-WEBCAM", "total_inventory": 44, "overall_drr_7d": 16,
               "overall_drr_14d": 16, "overall_drr": 16, "action": "ORDER NOW"}
        dt = {"order_model": {"target_doh": 90, "lead_time_days": 90}, "order_now": {"doh_days": 90}}
        f = order_now(self.cfg, [row], dt, {"SKU-WEBCAM": {"price": 5299}}, self.today)[0]
        self.assertIn("a PO takes 90 days, so up to ~₹73.8L if we're out until the PO lands", f.why)
        self.assertEqual(f.what, "We should order 1,396 of Webcam W4 now; it runs out around Thu 10 Dec.")
        C.render(owner_id="1", what=f.what, why=f.why, do=f.do, ref="S101")
        row2 = dict(row, incoming_sea=1400)  # stock plus incoming covers the lead time: the agent holds, no lost-sales line
        g = order_now(self.cfg, [row2], dt, {"SKU-WEBCAM": {"price": 5299}}, self.today)[0]
        self.assertEqual(g.severity, "info")
        self.assertNotIn("up to", g.what + g.why)

    def test_young_meta_ad_is_watched_not_paused_under_2x(self):
        from watchers.marketing import meta_zero_orders

        class LK:
            def __init__(self, spend):
                self.spend = spend

            def meta_account_cpa(self, days):
                return 597.0

            def meta_zero_order_ads(self, days, line):
                return [{"ad": "Video_UGC_Controller U", "spend": self.spend, "clicks": 488, "impressions": 45665,
                         "live_since": "2026-12-08", "link": "https://adsmanager.facebook.com/x", "image_url": None, "status": "active"}]
        f = meta_zero_orders(self.cfg, LK(2047), self.today)[0]
        self.assertTrue(f.what.startswith("Watching the new Meta ad Video_UGC_Controller U: ₹2,047 and 0 orders since it went live today."))
        self.assertEqual(f.decision, "digest")
        self.assertIn("(went live today; orders may still be attributing)", f.why)
        g = meta_zero_orders(self.cfg, LK(6200), self.today)[0]
        self.assertTrue(g.what.startswith("I'd pause the Meta ad"))
        self.assertEqual(g.decision, "ping")
        C.render(owner_id="1", what=g.what, why=g.why, do=g.do, ref="K101")


class HouseStyle(unittest.TestCase):
    """Tara: no emojis or symbols, no fluff, pointers when a message lists several things."""

    def test_ravi_marketing_calibration_text(self):
        cfg = filled_cfg()
        t = L.calibration_text(cfg, "marketing", "Ravi").split("\n")
        self.assertEqual(t[1], "1. Daily Amazon ad spend: warn when we're on pace for over ₹40,000 · urgent over ₹50,000 (my guess) · checked every 15 min (my guess)")
        self.assertEqual(t[2], "2. Campaigns losing money: ₹1,000+ spend in 7 days (my guess) · 0 orders or ROAS < 2x (my guess) · after 100 clicks")
        self.assertEqual(t[-1], "All fine, or anything to change?")
        self.assertFalse(any("Reply" in l or "e.g." in l for l in t))  # no reply syntax anywhere

    def test_september_normal_line_and_its_choices(self):
        cfg = filled_cfg()
        t = L.calibration_text(cfg, "supply", "Asha").split("\n")
        self.assertIn("4. Sales vs normal: compared with September, before the October sale · flag 20% below or 30% above, on items selling 10+ a day", t)
        self.assertIn("Owen sees these for information. Keep comparing with September?", t)
        out = L.apply_calibration(cfg, "supply", L.understand_calibration(cfg, "supply", "use last month instead", ["Asha"]))
        self.assertEqual(L.get(cfg, "supply.drr_vs_bau", "window", "Asha"), (28.0, "confirmed"))
        self.assertIn("compare with the last 4 weeks, sale days left out", out)
        self.assertEqual(L.parse_calibration(cfg, "marketing", "1 every 30", ["Ravi"])["changes"], [("amazon_ads.spend_cap", "check_every", 30.0)])

    def test_every_calibration_passes_the_list_check(self):
        cfg = filled_cfg()
        for a in ("marketing", "supply", "tech", "finance"):
            for p in L.agent_people(cfg, a):
                t = L.calibration_text(cfg, a, p)
                self.assertEqual(L.check_plain(t), [], (a, p, t))
                self.assertNotIn("\u270e", t)

    def test_no_emoji_or_filler_anywhere(self):
        ok = "<@1> Webcam W4 has 3 days of stock.\nWhy: 44 units at 16 a day.\nDo: Raise a PO for 1,396. go / later / why"
        C.check(ok)
        for bad in (ok.replace("stock.", "stock \U0001F534"), ok.replace("Why:", "Why: \u2705"),
                    "<@1> Down: supply gateway \U0001F534 at 15:27", "<@1> I hope this helps, 3 days left",
                    "<@1> Before I ping you, 3 lines to confirm"):
            with self.assertRaises(C.ComposeError, msg=bad):
                C.check(bad)
        with self.assertRaises(C.ComposeError):
            C.check_list("Ravi, confirm:\n1. Spend cap: over ₹40,000 \u270e")
        with self.assertRaises(C.ComposeError):
            C.check_list("Pick one:\n1. a\n3. b")

    def test_digest_footers(self):
        one = C.digest("1", [("Mouse L: 2 days late, no stock risk yet. Get a new ETA this week.", "S108")])
        self.assertEqual(one, "<@1> Today, 1 small thing:\n1. Mouse L: 2 days late, no stock risk yet. Get a new ETA this week.")
        two = C.digest("1", [("a 1. Do a.", "S1"), ("b 2. Do b.", "S2")])
        self.assertNotIn("Reply", two)
        self.assertNotIn("That's all", two)
        learned = C.digest("1", [], extra=["recon pings go to your daily summary (you let 3 of 3 go)."])
        self.assertEqual(learned.split("\n")[1], "1. recon pings go to your daily summary (you let 3 of 3 go).")

    def test_one_item_digest_plain_later_needs_no_number(self):
        cfg, d, n = filled_cfg(), DMDiscord(), at(8, 12)
        r = ev(cfg, "finance.recon_gap", "x", n)
        submit(cfg, ref=r, decision="digest", what="Pay Later B ₹1,200 late", now=n)
        digest_tick(cfg, "finance", at(8, 11))
        post_tick(cfg, "finance", d, at(8, 11))
        mid = cfg.store.ping(r)["message_id"]
        d.say("DM" + ASHA, ASHA, "later", reply_to=mid)
        self.assertTrue(dm_reply(cfg, "finance", "Asha", d, {}, at(8, 11, 5))["say"].startswith("Ok, back on this"))


class Actionable(unittest.TestCase):
    """A ping or digest line goes only to someone who can act on it."""

    def setUp(self):
        self.cfg, self.n = filled_cfg(), at(8, 12)

    def sub(self, kind, entity, numbers=None, do="Check the SP-API vendor PO sync job and its credentials", line=""):
        ref = self.cfg.store.add_event(self.cfg.team, seen_by="x", kind=kind, entity=entity, severity="amber", band="x",
                                       summary="VC PO sync stuck since 21 Nov", numbers=numbers or {}, now=self.n)["ref"]
        return ref, submit(self.cfg, ref=ref, decision="ping", what="Amazon VC PO sync has been stuck since 21 Nov, 17 days.",
                           why="Latest row 21 Nov.", do=do, line=line, now=self.n)

    def test_tech_fault_goes_to_tara(self):
        _, r = self.sub("dev.pipeline_stale", "pipeline:vcpo")
        self.assertEqual(r["result"], "queued")
        self.assertEqual(self.cfg.store.db.execute("SELECT owner FROM outbox").fetchone()[0], "Tara")

    def test_tech_fault_never_reaches_a_business_owner(self):
        ref, r = self.sub("supply.pipeline_stale", "pipeline:vcpo", numbers={"tech": True})
        self.assertEqual(r["result"], "dropped: a technical fault goes to the tech owner, not a business owner")
        ref2, r2 = self.sub("supply.reorder", "sku:x:marketplace_a")  # a business kind whose Do asks to fix tech
        self.assertEqual(r2["result"], "dropped: it asks a business owner to fix tech")
        self.assertEqual(self.cfg.store.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)

    def test_one_blind_line_a_day_as_a_digest_line(self):
        blind = "VC POs can't be seen since 21 Nov; check Vendor Central directly before accepting today."
        _, r = self.sub("supply.reorder", "blind:vcpo", numbers={"blind": True}, do="Check Vendor Central before accepting POs today", line=blind)
        self.assertEqual(r["result"], "digest")
        _, r2 = self.sub("supply.reorder", "blind:fk", numbers={"blind": True}, do="Use Seller Hub for Marketplace B sales today",
                         line="Marketplace B sales read low since 24 Nov; use Seller Hub numbers today.")
        self.assertEqual(r2["result"], "dropped: one blind-data line a day per business owner")


class PlainWords(unittest.TestCase):
    """Tara, 2026-12-09: no internal labels as the subject; spell metrics out for people outside ads."""

    def test_internal_labels_are_refused(self):
        for bad in ("<@1> Cooler A winner: 27.4x ROAS on ₹3,230.", "<@1> Bleeder: Controller Lite spent ₹3,000.",
                    "<@1> Meta ROAS 3.1x is outside its band on 7 Dec.", "<@1> Spend cap hit: ₹43,000 on 7 Dec.",
                    "<@1> Low cover on Webcam W4, 4 days left.", "<@1> 3 items moved to your digest today."):
            with self.assertRaises(C.ComposeError, msg=bad):
                C.check(bad, max_lines=1)
        with self.assertRaises(C.ComposeError):
            C.check_list("Ravi:\n1. Winners: ROAS > 15x")

    def test_every_calibration_is_plain_and_team_terms_are_kept(self):
        cfg = filled_cfg()
        for a in ("marketing", "supply", "tech", "finance"):
            for p in L.agent_people(cfg, a):
                t = L.calibration_text(cfg, a, p)
                self.assertEqual(L.check_plain(t), [], (a, p, t))
                self.assertNotIn("sales per", t)  # ROAS, DRR, DOH are the team's own words: not spelled out
        C.check("<@1> Webcam W4 DOH is 4 at a DRR of 16; Meta ROAS 3.1x.", max_lines=1)

    def test_strong_campaign_ping_is_plain(self):
        from watchers.marketing import winners

        class KQ:
            def _by_campaign(self, rows):
                return [{"campaign": "SP/Cooler A/Non-Branded/Auto/Catch All", "spend": 3230, "sales": 88502, "roas": 27.4,
                         "orders": 46, "clicks": 1153}]

            def _product(self, name):
                return "Cooler A"

        class LK:
            def amazon_campaign(self, name):
                return {"id": "900000000000003", "budget": 2500.0, "status": "enabled", "link": "https://advertising.amazon.in/x"}
        from datetime import date
        f = winners(filled_cfg(), KQ(), LK(), date(2026, 12, 7), [], {"Cooler A": 47.7})[0]
        self.assertEqual(f.what, "Cooler A catch-all campaign: 27.4x ROAS, only ₹461 of its ₹2,500/day spent.")
        self.assertEqual(f.remind, "Cooler A catch-all, 27.4x ROAS, ₹461 of ₹2,500/day spent. Raise bids 20%?")
        C.render(owner_id="100000000000000003", what=f.what, why=f.why, do=f.do, ref="K101")
        C.check(f.line, max_lines=1)


if __name__ == "__main__":
    unittest.main()
