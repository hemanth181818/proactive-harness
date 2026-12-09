"""The follow-up ladder for unanswered pings (2026-12-08), on Asha's Tripod order: next-morning reminder as a
reply, backup (Owen) after 2 working days or at once when it turns red, daily digest lines after that, a
closing line when it clears on its own; and the no-deadline path (one digest line, expiry after 3 days)."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import compose as C  # noqa: E402
from proactive_harness.ops import digest_tick, due_tick, post_tick  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import DMDiscord, ASHA, ev, filled_cfg  # noqa: E402
from watchers.base import emit  # noqa: E402
from watchers.judge import judge  # noqa: E402
from watchers.supply import order_now  # noqa: E402

OWEN = "100000000000000001"
DT = {"order_model": {"target_doh": 90, "lead_time_days": 90}, "order_now": {"doh_days": 90}}
DRR = 136.788  # weighted DRR from 8 Dec (gives the 10,736 order on 1,575 units)


class Discord(DMDiscord):
    def post(self, channel, text, mentions=True, attach=None, reply_to=None):
        mid = super().post(channel, text, mentions, attach)
        self.sent[-1] = (channel, text, mentions, attach, reply_to)
        return mid

    def dm(self, user_id, text, mentions=True, attach=None, reply_to=None):
        ch = self.open_dm(user_id)
        return ch, self.post(ch, text, mentions, attach, reply_to)


def tripod(stock):
    return {"uc_sku_name": "Tripod Y with Phone Clamp", "canonical_sku": "SKU-TRIPOD-Y", "total_inventory": stock,
            "overall_drr_7d": DRR, "overall_drr_14d": DRR, "overall_drr": DRR, "action": "ORDER NOW"}


class Ladder(unittest.TestCase):
    def setUp(self):
        self.cfg, self.d, self.state = filled_cfg(), Discord(), tempfile.mkdtemp()

    def run_watch(self, stock, when, today):
        fs = order_now(self.cfg, [tripod(stock)] if stock is not None else [], DT, {}, today)
        r = emit(self.cfg, "supply", "supply.order_now", fs, first_n=3, per_run_n=3, ping_n=1, state_dir=self.state, now=when)
        judge(self.cfg, "supply", when)
        return r

    def tick(self, when):
        due_tick(self.cfg, "supply", when)
        digest_tick(self.cfg, "supply", when)
        before = len(self.d.sent)
        post_tick(self.cfg, "supply", self.d, when)
        return self.d.sent[before:]

    def first_ping(self):
        n = at(8, 16, 30)  # Tue 8 Dec
        self.run_watch(1575, n, date(2026, 12, 8))
        out = self.tick(n)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], "DM" + ASHA)
        self.assertTrue(out[0][1].startswith(f"<@{ASHA}> We should order 10,736 of Tripod Y with Phone Clamp now; it runs out around 19 Dec."))
        return self.cfg.store.db.execute("SELECT ref FROM events").fetchone()[0], out[0]

    def test_reminder_backup_digest_and_close(self):
        ref, ping = self.first_ping()
        mid = self.cfg.store.ping(ref)["message_id"]
        self.assertEqual(self.tick(at(8, 18)), [])                       # same evening: nothing
        self.run_watch(1438, at(9, 10, 5), date(2026, 12, 9))           # next run: cover went down
        self.assertEqual(self.tick(at(9, 10, 5)), [])                    # Wed 10:05: not yet
        out = self.tick(at(9, 12))                                      # 5 working hours after Tue 16:30: Wed 12:00
        self.assertEqual([(o[0], o[1], o[4]) for o in out], [("DM" + ASHA,
            "Still open: Tripod Y with Phone Clamp order. Cover is now 11 days, runs out 19 Dec. Order 10,873?", mid)])
        C.check(out[0][1], max_lines=1)
        self.assertEqual(self.tick(at(9, 16)), [])                      # nothing more yet
        out = self.tick(at(9, 17))                                      # 5 working hours after the reminder: the backup
        self.assertEqual([(o[0], o[1]) for o in out], [
            ("DM" + OWEN, "Asha hasn't picked this up: Tripod Y with Phone Clamp runs out 19 Dec, needs a PO of 10,873 today to limit the gap. Can you take it?"),
            ("DM" + ASHA, "Passed to Owen as well.")])
        self.assertEqual(out[1][4], mid)
        out = self.tick(at(10, 10, 1))                                  # Thu: one digest line each, no more DMs
        self.assertEqual(sorted(o[0] for o in out), sorted(["DM" + OWEN, "DM" + ASHA]))
        for o in out:
            self.assertTrue(o[1].endswith("\n1. Still open: Tripod Y with Phone Clamp order. Cover is now 11 days, runs out 19 Dec. Order 10,873?"), o[1])
        self.assertEqual(self.tick(at(10, 15)), [])
        r = self.run_watch(None, at(10, 16), date(2026, 12, 10))        # a PO / incoming appeared: it clears
        self.assertEqual(r["closed"], 2)
        out = self.tick(at(10, 16))
        self.assertEqual([(o[0], o[1]) for o in out], [("DM" + ASHA, "Closed: Tripod Y with Phone Clamp now has a PO or incoming stock."),
                                                      ("DM" + OWEN, "Closed: Tripod Y with Phone Clamp now has a PO or incoming stock.")])
        self.assertEqual(self.tick(at(14, 11)), [])                     # then nothing

    def test_turning_red_escalates_at_once_without_a_changed_ping(self):
        ref, _ = self.first_ping()
        self.run_watch(1438, at(9, 10, 5), date(2026, 12, 9))
        self.tick(at(9, 12))                                            # the reminder
        self.run_watch(900, at(9, 15), date(2026, 12, 9))               # cover 6 days at 137/day: red
        self.assertEqual(self.cfg.store.event(ref)["severity"], "red")
        out = self.tick(at(9, 15))
        self.assertEqual([o[0] for o in out], ["DM" + OWEN, "DM" + ASHA])
        self.assertTrue(out[0][1].startswith("Asha hasn't picked this up: Tripod Y with Phone Clamp runs out 15 Dec, needs a PO of 11,411 today"))
        self.assertFalse(any("Changed:" in o[1] for o in self.d.sent))

    def test_a_reply_stops_the_ladder(self):
        ref, _ = self.first_ping()
        mid = self.cfg.store.ping(ref)["message_id"]
        self.d.say("DM" + ASHA, ASHA, "later tomorrow", reply_to=mid)
        from proactive_harness.ops import dm_reply
        dm_reply(self.cfg, "supply", "Asha", self.d, {}, at(8, 17))
        self.assertEqual(self.tick(at(9, 10, 5))[0][1].split(":")[0], f"<@{ASHA}> Back on this")  # the snooze, not a reminder
        self.assertEqual(self.tick(at(11, 10, 5)), [])


class NoDeadline(unittest.TestCase):
    def test_one_digest_line_then_no_reply_after_3_days(self):
        cfg, d = filled_cfg(), Discord()
        n = at(8, 12)
        ref = ev(cfg, "amazon_ads.winner", "c1", n, agent="marketing")
        from proactive_harness.ops import submit
        self.assertTrue(submit(cfg, ref=ref, decision="ping", what="Cooler A catch all campaign earns 27.4x ROAS.", why="46 orders.",
                               do="Raise its bids 20%", line="Cooler A catch all campaign: 27.4x ROAS. Raise bids 20%.", now=n)["ok"])
        post_tick(cfg, "marketing", d, n)
        for when in (at(9, 9, 31), at(10, 9, 31)):
            due_tick(cfg, "marketing", when)
            digest_tick(cfg, "marketing", when)
            post_tick(cfg, "marketing", d, when)
        digests = [s[1] for s in d.sent if "small thing" in s[1]]
        self.assertEqual(digests, ["<@100000000000000003> Today, 1 small thing:\n1. Still open: Cooler A catch all campaign: 27.4x ROAS. Raise bids 20%."])
        due_tick(cfg, "marketing", at(11, 12, 5))
        self.assertEqual(cfg.store.event(ref)["status"], "expired")
        self.assertEqual([r[0] for r in cfg.store.db.execute("SELECT reaction FROM reactions WHERE ref=?", (ref,))], ["no_reply"])


class Fixes1209(unittest.TestCase):
    """09 Dec: no false 'stuck' alert before a source's usual landing time; no outgoing line cut off with '...'."""

    def test_amazon_ads_report_not_stale_at_0900(self):
        from datetime import datetime, timezone
        from watchers.dev import FIX
        from watchers.supply import stale_findings
        st = {"freshness": [{"source": "Amazon Ads daily report", "latest": "2026-12-07", "age_days": 2, "sla_days": 1}]}
        labels = {lab: (key, table, blind, "ping") for lab, (key, table, blind, fix) in FIX.items()}
        cfg = filled_cfg()
        nine = datetime(2026, 12, 9, 3, 30, tzinfo=timezone.utc)      # 09:00 IST: 12-08's file isn't due until ~10:30
        self.assertEqual(stale_findings(cfg, st, "dev.pipeline_stale", labels, nine), [])
        late = datetime(2026, 12, 9, 5, 15, tzinfo=timezone.utc)      # 10:45 IST: it should have landed
        self.assertEqual(len(stale_findings(cfg, st, "dev.pipeline_stale", labels, late)), 1)
        st3 = {"freshness": [{"source": "Amazon Ads daily report", "latest": "2026-12-06", "age_days": 3, "sla_days": 1}]}
        self.assertEqual(len(stale_findings(cfg, st3, "dev.pipeline_stale", labels, nine)), 1)  # 2 days late is late at 09:00 too

    def test_reminder_uses_short_name_and_ends_in_the_call(self):
        from watchers.marketing import cname
        from proactive_harness.ops import _remind_text
        self.assertEqual(cname("SP/Cooler A/Non-Branded/Auto/Catch All"), "Cooler A catch-all campaign")
        self.assertEqual(cname("SP_Monitor P_Auto_CatchAll"), "Monitor P catch-all campaign")
        self.assertEqual(cname("SP / Monitor M / Clearance / Auto / Discovery"), "Monitor M clearance campaign")
        cfg, n = filled_cfg(), at(9, 12)
        long_what = ("The Cooler A/Non-Branded/Auto/Catch All campaign earns 27.4x ROAS but spends ₹461 of its ₹2,500/day, "
                     "so budget isn't the limit; 46 orders from 1,153 clicks in 7 days; 48 days of stock")
        remind = "Cooler A catch-all, 27.4x ROAS, ₹461 of ₹2,500/day spent. Raise bids 20%?"
        ref = cfg.store.add_event(cfg.team, seen_by="marketing", kind="amazon_ads.winner", entity="c", severity="green", band="x",
                                  summary=long_what, numbers={"compose": {"remind": remind, "what": long_what}}, now=n)["ref"]
        self.assertEqual(_remind_text(cfg.store.event(ref)),
                         "Still open: Cooler A catch-all, 27.4x ROAS, ₹461 of ₹2,500/day spent. Raise bids 20%?")
        ref2 = cfg.store.add_event(cfg.team, seen_by="marketing", kind="amazon_ads.winner", entity="d", severity="green", band="x",
                                   summary=long_what, numbers={"compose": {"what": long_what}}, now=n)["ref"]
        t = _remind_text(cfg.store.event(ref2))  # no remind text and too long: shortened by clauses, never cut off
        self.assertFalse(t.rstrip().endswith(("\u2026", "...")), t)
        C.check(t, max_lines=1)

    def test_no_outgoing_line_ends_cut_off(self):
        with self.assertRaises(C.ComposeError):
            C.check("<@1> Still open: Cooler A/Non-Branded/Auto/Catch All earns 27.4x ROAS but spends ₹461 of its \u2026", max_lines=1)
        with self.assertRaises(C.ComposeError):
            C.check_list("Digest:\n1. Still open: Cooler A earns 27.4x\u2026")
        self.assertEqual(C.fit("a 1, b 2; c 3", 9), "a 1, b 2.")
        self.assertEqual(C.fit("Order 10,873?", 40), "Order 10,873?")
        # every message a full ladder run sends: none cut off
        lad = Ladder("test_reminder_backup_digest_and_close")
        lad.setUp()
        lad.test_reminder_backup_digest_and_close()
        for s in lad.d.sent:
            for line in s[1].split("\n"):
                self.assertFalse(line.rstrip().endswith(("\u2026", "...")), line)


if __name__ == "__main__":
    unittest.main()
