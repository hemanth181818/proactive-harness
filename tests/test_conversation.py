"""Lines learned in conversation, the team channel, and owners by channel (Tara's mapping, 2026-12-09)."""
import json
import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))

from proactive_harness import learn as L  # noqa: E402
from proactive_harness.ops import dm_reply, post_tick, queue_intros, submit  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import TARA, RAVI, MINA, DMDiscord, ev, filled_cfg  # noqa: E402


class Questions(unittest.TestCase):
    def setUp(self):
        self.cfg, self.d = filled_cfg(ask_lines=True), DMDiscord()

    def ping(self, n, entity="campaign:a"):
        ref = ev(self.cfg, "amazon_ads.bleeder", entity, n, agent="marketing")
        submit(self.cfg, ref=ref, decision="ping", what="Mouse A catch-all campaign: 0.9x ROAS on ₹3,190 in 7 days.", why="835 clicks.",
               do="Cut its bids 20%", now=n)
        post_tick(self.cfg, "marketing", self.d, n)
        return ref

    def to_mina(self):  # (Ravi owns Amazon ads)
        return [t for ch, t, *_ in self.d.sent if ch == "DM" + RAVI]

    def test_one_plain_question_after_a_ping_then_nothing_more_that_day(self):
        n = at(9, 12)
        self.ping(n)
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=16))
        self.assertFalse(self.to_mina()[-1].endswith("?"))                 # not right after the ping: a quiet moment first
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=61))
        q = self.to_mina()[-1]
        self.assertTrue(q.endswith("?"), q)
        self.assertNotIn("guess", q)
        self.assertNotRegex(q, r"^\d\.")
        self.ping(n + timedelta(hours=2), "campaign:b")
        post_tick(self.cfg, "marketing", self.d, n + timedelta(hours=3))
        self.assertEqual(sum(1 for t in self.to_mina() if t.endswith("?") and "Do:" not in t), 1)  # one a day at most

    def test_a_number_saves_the_line_and_a_yes_keeps_it(self):
        n = at(9, 12)
        self.ping(n)
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=61))
        q = self.cfg.store.db.execute("SELECT ref FROM outbox WHERE kind='question'").fetchone()["ref"]
        _, kind, key = q.split(":", 2)
        mid = self.cfg.store.db.execute("SELECT message_id FROM sent WHERE kind='question'").fetchone()[0]
        self.d.say("DM" + RAVI, RAVI, "make it 1500", reply_to=mid)
        out = dm_reply(self.cfg, "marketing", "Ravi", self.d, {}, n + timedelta(minutes=65))["say"]
        self.assertTrue(out.startswith("Saved: "), out)
        self.assertEqual(L.get(self.cfg, kind, key, "Ravi"), (1500.0, "confirmed"))

    def test_no_question_about_a_kind_that_hasnt_come_up(self):
        n = at(9, 12)
        self.assertFalse(self.cfg.store.db.execute("SELECT 1 FROM outbox WHERE kind='question'").fetchone())
        L._ask_ensure(self.cfg.store)
        self.assertFalse(L.maybe_ask(self.cfg, "marketing", "Mina", "not.a.kind", n))

    def test_what_else_to_watch_once_a_few_days_in(self):
        cfg = filled_cfg(ask_watch=True)
        n = at(7, 12)
        queue_intros(cfg, "marketing", n)
        self.assertFalse(L.maybe_ask_watch(cfg, "marketing", "Mina", n + timedelta(days=1)))
        self.assertTrue(L.maybe_ask_watch(cfg, "marketing", "Mina", n + timedelta(days=3)))
        self.assertFalse(L.maybe_ask_watch(cfg, "marketing", "Mina", n + timedelta(days=5)))  # once
        t = cfg.store.db.execute("SELECT text FROM outbox WHERE kind='question'").fetchone()[0]
        self.assertEqual(t, "Is there anything else you'd like me to keep an eye on for you?")


class Channel(unittest.TestCase):
    def test_an_item_involving_several_people_is_one_team_post(self):
        cfg, d = filled_cfg(team_channel_id="C-TEAM", team_channel_name="team", channel_agents=["marketing", "supply"], channel_via="supply"), DMDiscord()
        n = at(9, 12)
        ref = cfg.store.add_event(cfg.team, seen_by="marketing", kind="amazon_ads.spend_low_cover", entity="product:x", severity="amber",
                                  band="x", summary="x", numbers={"involves": ["Asha"]}, now=n)["ref"]
        r = submit(cfg, ref=ref, decision="ping", what="Amazon ads still spend ₹1,900 a day on Lamp with 4 days of stock left.",
                   why="Restock lands in 12 days.", do="Cut its bids 20% until stock lands", now=n)
        self.assertEqual(r["result"], "channel")
        post_tick(cfg, "marketing", d, n)
        posts = [(ch, t) for ch, t, *_ in d.sent if ch == "C-TEAM"]
        self.assertEqual(len(posts), 1)
        self.assertTrue(posts[0][1].startswith(f"<@{RAVI}> <@{cfg.team.people['Asha']['discord_id']}> Amazon ads still spend"))
        self.assertFalse([1 for ch, *_ in d.sent if ch.startswith("DM")])  # not also a DM

    def test_finance_and_friday_post_through_supply_and_shadow_says_where(self):
        cfg, d = filled_cfg(team_channel_id="C-TEAM", team_channel_name="team", channel_agents=["marketing", "supply"], channel_via="supply", shadow_to=TARA), DMDiscord()
        from proactive_harness.chat import ShadowGuard
        n = at(9, 12)
        ref = cfg.store.add_event(cfg.team, seen_by="tech", kind="dev.pipeline_stale", entity="pipeline:x", severity="amber",
                                  band="x", summary="x", numbers={"involves": ["Leo", "Ravi"]}, now=n)["ref"]
        submit(cfg, ref=ref, decision="ping", what="Shopify sales have been stuck since 7 Dec, 2 days.", why="Until it syncs, D2C numbers are stale.",
               do="Treat D2C numbers as stale until it syncs", now=n)
        row = cfg.store.db.execute("SELECT agent FROM outbox WHERE kind='channel'").fetchone()
        self.assertEqual(row["agent"], "supply")
        post_tick(cfg, "supply", ShadowGuard(d, TARA), n)
        self.assertTrue(d.sent[-1][1].startswith("[test → would post in #team, tagging Tara, Leo, Ravi]"))


if __name__ == "__main__":
    unittest.main()
