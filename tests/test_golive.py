"""Go-live pieces (2026-12-09): intro DMs once per agent per person, "stop all", and the one-ref live test."""
import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import gateway as G  # noqa: E402
from proactive_harness import learn as L  # noqa: E402
from proactive_harness.ops import dm_reply, post_tick, queue_intros, served  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import TARA, RAVI, DMDiscord, filled_cfg  # noqa: E402


class Intros(unittest.TestCase):
    def test_once_per_person_before_the_calibration_and_shadow_counted_apart(self):
        cfg, d, n = filled_cfg(), DMDiscord(), at(9, 12)
        self.assertIn("Ravi", served(cfg, "supply"))
        self.assertIn("Owen", served(cfg, "supply"))  # a reader and a backup are served too
        first = queue_intros(cfg, "supply", n)
        self.assertEqual(queue_intros(cfg, "supply", n), [])  # never resent
        L.queue_calibrations(cfg, "supply", n)
        post_tick(cfg, "supply", d, n)
        to_ravi = [t for ch, t, *_ in d.sent if ch == "DM" + RAVI]
        self.assertTrue(to_ravi[0].startswith("Supply here. I'll DM you about "), to_ravi[0])
        self.assertIn("\nJust reply in your own words: yes, later, why, or tell me what to change.", to_ravi[0])
        self.assertTrue(to_ravi[1].startswith("Ravi, confirm the lines"))
        self.assertEqual(sorted(first), sorted(served(cfg, "supply")))
        shadow = filled_cfg(shadow_to=TARA)
        shadow.store.db.execute("CREATE TABLE IF NOT EXISTS intros (agent TEXT, person TEXT, shadow INTEGER, queued_at TEXT, PRIMARY KEY (agent, person, shadow))")
        self.assertTrue(queue_intros(shadow, "marketing", n))


class IntroText(unittest.TestCase):
    def test_only_the_persons_own_area(self):
        from proactive_harness.ops import intro_text
        cfg = filled_cfg()
        k = cfg.team.kinds
        for kind in list(k):
            k[kind] = dict(k[kind], area={"meta": "Meta ad spend", "google_ads": "Google ad spend", "amazon_ads": "Amazon ad spend"}.get(kind.split(".")[0], kind.split(".")[0]))
        t = intro_text(cfg, "marketing", "Mina").split("\n")[0]
        self.assertEqual(t, "Marketing here. I'll DM you about Meta ad spend and Google ad spend when something needs you, in 3 lines.")
        t = intro_text(cfg, "marketing", "Ravi").split("\n")[0]
        self.assertTrue(t.startswith("Marketing here. I'll DM you about Amazon ad spend when something needs you"), t)
        self.assertIn("If Mina can't take Meta ad spend and Google ad spend, I'll pass it to you.", t)
        cfg.team.people["Leo"]["intro"] = {"marketing": "Marketing here. I'll DM you when the website needs you, in 3 lines."}
        self.assertTrue(intro_text(cfg, "marketing", "Leo").startswith("Marketing here. I'll DM you when the website needs you"))


class StopAll(unittest.TestCase):
    def test_tara_stop_all_switches_writes_off(self):
        cfg, d, n = filled_cfg(stop_all_by=["Tara"]), DMDiscord(), at(9, 12)
        cfg.store.set_switch("writes", "on", "test")
        d.say("DM" + TARA, TARA, "stop all")
        out = dm_reply(cfg, "tech", "Tara", d, {}, n)["say"]
        self.assertEqual(out, "Done: every change is off. Nothing runs until writes are switched back on.")
        self.assertEqual(cfg.store.switch("writes", "off"), "off")
        cfg.store.set_switch("writes", "on", "test")
        d.say("DM" + RAVI, RAVI, "stop all")  # only the named people
        dm_reply(cfg, "marketing", "Ravi", d, {}, n + timedelta(minutes=1))
        self.assertEqual(cfg.store.switch("writes", "off"), "on")


class OnlyRef(unittest.TestCase):
    def test_a_row_switched_on_for_one_test_ref_refuses_every_other(self):
        cfg = filled_cfg()
        cfg.store.set_switch("writes", "on", "test")
        row = {**cfg.actions["amazon_ads.campaign.bids"], "via": "local", "only_ref": "K900"}
        table = {"amazon_ads.campaign.bids": row}
        a = {"type": "amazon_ads.campaign.bids", "params": {"id": "C1", "from": 8, "to": 7.2, "clicks": 300}}
        ravi = cfg.team.people["Ravi"]["discord_id"]
        self.assertEqual(G.check(cfg.store, cfg.team, table, ref="K900", action=a, approver_chat=ravi, now=at(9, 12))["via"], "local")
        with self.assertRaisesRegex(G.GatewayError, "only switched on for one test change"):
            G.check(cfg.store, cfg.team, table, ref="K901", action=a, approver_chat=ravi, now=at(9, 12))


if __name__ == "__main__":
    unittest.main()


class ReadDMs(unittest.TestCase):
    def test_live_tick_reads_dms_itself_when_switched_on(self):
        from proactive_harness.ops import read_dms, submit
        from test_learn import ev
        cfg, d, n = filled_cfg(), DMDiscord(), at(9, 12)
        ref = ev(cfg, "meta.zero_order_spend", "ad:1", n, agent="marketing")
        submit(cfg, ref=ref, decision="ping", what="Ad 1 spent ₹3,190 with 0 orders.", why="835 clicks.", do="Pause it", now=n)
        post_tick(cfg, "marketing", d, n)
        sam = cfg.team.people["Mina"]["discord_id"]
        d.say("DM" + sam, sam, "baad mein")
        self.assertEqual(read_dms(cfg, "marketing", d, {}, n + timedelta(minutes=1)), 1)
        self.assertTrue(d.sent[-1][1].startswith("Ok"), d.sent[-1][1])


class ReadDMsSafety(unittest.TestCase):
    def test_history_before_our_first_message_is_never_replayed_and_stop_all_works_in_any_dm(self):
        from proactive_harness.ops import read_dms, submit
        from test_learn import ev
        cfg, d, n = filled_cfg(stop_all_by=["Tara"]), DMDiscord(), at(9, 12)
        sam = cfg.team.people["Mina"]["discord_id"]
        d.say("DM" + sam, sam, "yes")  # old chat with the agent, before Proactive Harness ever wrote here
        ref = ev(cfg, "meta.zero_order_spend", "ad:1", n, agent="marketing")
        submit(cfg, ref=ref, decision="ping", what="Ad 1 spent ₹3,190 with 0 orders.", why="835 clicks.", do="Pause it", now=n)
        post_tick(cfg, "marketing", d, n)
        self.assertEqual(read_dms(cfg, "marketing", d, {}, n + timedelta(minutes=1)), 0)
        self.assertEqual(cfg.store.event(ref)["status"], "posted")
        cfg.store.set_switch("writes", "on", "test")
        read_dms(cfg, "marketing", d, {}, n + timedelta(minutes=2))  # first look at Tara's marketing DM: marks the start
        d.say("DM" + TARA, TARA, "stop all")
        self.assertEqual(read_dms(cfg, "marketing", d, {}, n + timedelta(minutes=3)), 1)
        self.assertEqual(cfg.store.switch("writes", "off"), "off")
