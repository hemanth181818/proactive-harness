"""Replies are read by meaning, never taught syntax. Replays a real exchange against a 2-line stale-data digest: an
acknowledgement covers both lines, a reply aimed at one is matched by its words, and only an unclear one is asked back
once, naming the items. Also: one responder per DM (claim_dm), so an agent sharing the bot stays silent."""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness.ops import _digest_refs, claim_dm, close_resolved, digest_tick, dm_reply, due_tick, post_tick, submit  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import RAVI, TARA, DMDiscord, ev, filled_cfg  # noqa: E402

SYNTAX = re.compile(r"(?i)reply\swith|its\snumber|later\s2\b|why\s3|e\.g\. later|reply in your own words|reply to the one you mean|yes\s/\sno")
FEEDS = [("pipeline:marketplacebsales", "Data feed Marketplace B sales has been stuck since Mon 23 Nov, 16 days.",
          "Data feed Marketplace B sales: stuck since Mon 23 Nov. Check the sales sync job's last run and logs."),
         ("pipeline:marketplacebpos", "Data feed Marketplace B POs has been stuck since Mon 30 Nov, 9 days.",
          "Data feed Marketplace B POs: stuck since Mon 30 Nov. Check the PO sync and whether new POs are being exported.")]
ACK_BOTH = "Thanks. I'll tell you when they're updating again."


class StaleFeedsDigest(unittest.TestCase):
    def setUp(self):
        self.cfg, self.d = filled_cfg(), DMDiscord()
        self.n = at(9, 12)
        self.refs = []
        for ent, what, line in FEEDS:
            r = ev(self.cfg, "dev.pipeline_stale", ent, self.n, agent="tech")
            self.cfg.store.db.execute("UPDATE events SET numbers=? WHERE ref=?", (json.dumps({"compose": {
                "what": what, "line": line, "closed": f"Closed: {line.split(':')[0]} is updating again."}}), r))
            self.assertTrue(submit(self.cfg, ref=r, decision="digest", what=what, line=line, now=self.n)["ok"])
            self.refs.append(r)
        digest_tick(self.cfg, "tech", at(9, 18, 40))
        post_tick(self.cfg, "tech", self.d, at(9, 18, 41))
        self.ch = "DM" + TARA
        self.digest = [m for m in self.d.sent if m[0] == self.ch][-1]
        self.assertEqual(len(self.digest[1].split("\n")), 3)  # the tag line and two numbered lines, no footer
        self.assertIsNone(SYNTAX.search(self.digest[1]))

    def say(self, text, reply_to=None, t=None):
        self.d.say(self.ch, TARA, text, reply_to=reply_to)
        return dm_reply(self.cfg, "tech", "Tara", self.d, {}, t or at(9, 18, 42))["say"]

    def test_an_acknowledgement_covers_both_lines(self):
        out = self.say("Sure buddy will check and take care")
        self.assertEqual(out, ACK_BOTH)
        for r in self.refs:
            self.assertIsNotNone(self.cfg.store.ping(r)["last_reply_at"])     # reminders stop
            self.assertTrue(self.cfg.store.switch(f"ack:{r}", ""))
        # one of them clears: she hears once
        self.cfg.store.db.execute("UPDATE events SET status='resolved' WHERE ref=?", (self.refs[1],))
        self.assertEqual(close_resolved(self.cfg, "tech", [self.refs[1]], at(10, 9)), 1)
        self.assertIn("Closed: Data feed Marketplace B POs is updating again.",
                      [r["text"] for r in self.cfg.store.db.execute("SELECT text FROM outbox WHERE kind='close'")])
        # the other is still stuck two days later: raised once more, on its own (never bundled), with no syntax
        due_tick(self.cfg, "tech", at(11, 19))
        again = [r["text"] for r in self.cfg.store.db.execute("SELECT text FROM outbox WHERE kind='remind' AND ref=?", (self.refs[0],))]
        self.assertEqual(len(again), 1)
        self.assertIsNone(SYNTAX.search(again[0]))
        self.assertNotIn(self.refs[1], [r["ref"] for r in self.cfg.store.db.execute("SELECT ref FROM outbox WHERE kind='remind'")])

    def test_the_po_one_later_snoozes_only_that_one(self):
        out = self.say("the PO one later")
        self.assertTrue(out.startswith("Ok, back on this"), out)
        self.assertEqual(self.cfg.store.event(self.refs[1])["status"], "snoozed")
        self.assertNotEqual(self.cfg.store.event(self.refs[0])["status"], "snoozed")

    def test_why_the_first_one(self):
        first = _digest_refs(self.cfg.store, self.digest_id())[0]
        out = self.say("why the first one")
        self.assertIn(json.loads(self.cfg.store.event(first)["action"])["what"], out)
        self.assertIsNone(SYNTAX.search(out))

    def digest_id(self):
        return self.cfg.store.db.execute("SELECT message_id FROM sent WHERE kind='digest' ORDER BY at DESC LIMIT 1").fetchone()[0]

    def test_hinglish_acknowledgement_covers_both(self):
        self.assertEqual(self.say("haan dono dekh leta hoon"), ACK_BOTH)

    def test_unclear_asks_back_once_naming_the_items(self):
        out = self.say("later")
        self.assertEqual(out, "The Marketplace B sales one, the Marketplace B POs one, or both?")
        out = self.say("both", t=at(9, 18, 43))
        self.assertTrue(out.startswith("Ok, back on this"), out)
        self.assertEqual({self.cfg.store.event(r)["status"] for r in self.refs}, {"snoozed"})

    def test_a_question_for_the_agent_is_left_alone(self):
        self.assertIsNone(self.say("what's the weather tomorrow in the hills"))


class SinglePing(unittest.TestCase):
    def test_yes_but_10_percent(self):
        cfg, d = filled_cfg(), DMDiscord()
        n = at(9, 12)
        ref = ev(cfg, "amazon_ads.bleeder", "c:x", n, agent="marketing")
        act = {"type": "amazon_ads.campaign.bids", "label": "Lamp X catch-all",
               "params": {"id": "1", "name": "Lamp X catch-all", "from": 10, "to": 8}}
        submit(cfg, ref=ref, decision="ping", what="Amazon campaign Lamp X catch-all: 0.9x ROAS on ₹3,190 in 7 days.",
               why="835 clicks.", do="Cut its bids 20%", action=act, now=n)
        post_tick(cfg, "marketing", d, n)
        d.say("DM" + RAVI, RAVI, "yes but 10%")
        out = dm_reply(cfg, "marketing", "Ravi", d, {}, at(9, 12, 5))["say"]
        self.assertIn("10%", out)
        self.assertIsNone(SYNTAX.search(out))


class OneResponder(unittest.TestCase):
    def test_the_agent_stays_out_when_the_harness_answered(self):
        h = StaleFeedsDigest("test_an_acknowledgement_covers_both_lines")
        h.setUp()
        h.d.say(h.ch, TARA, "Sure buddy will check and take care")
        r = claim_dm(h.cfg, "tech", h.d, text="Sure buddy will check and take care", user_id=TARA, now=at(9, 18, 42))
        self.assertTrue(r["handled"])                                   # the harness answered; the agent stays silent
        self.assertEqual(h.d.sent[-1][1], ACK_BOTH)
        sent = len(h.d.sent)
        again = claim_dm(h.cfg, "tech", h.d, text="Sure buddy will check and take care", user_id=TARA, now=at(9, 18, 42))
        self.assertTrue(again["handled"])                               # asked again (e.g. after the tick answered): still the harness's
        self.assertEqual(len(h.d.sent), sent)                           # and answered only once
        h.d.say(h.ch, TARA, "what's the weather in the hills")
        self.assertFalse(claim_dm(h.cfg, "tech", h.d, text="what's the weather in the hills", user_id=TARA, now=at(9, 18, 44))["handled"])

    def test_the_tick_does_not_answer_a_claimed_message_twice(self):
        from proactive_harness.ops import read_dms
        h = StaleFeedsDigest("test_an_acknowledgement_covers_both_lines")
        h.setUp()
        h.d.say(h.ch, TARA, "haan dono dekh leta hoon")
        self.assertTrue(claim_dm(h.cfg, "tech", h.d, text="haan dono dekh leta hoon", user_id=TARA, now=at(9, 18, 42))["handled"])
        sent = len(h.d.sent)
        self.assertEqual(read_dms(h.cfg, "tech", h.d, {}, at(9, 18, 45)), 0)
        self.assertEqual(len(h.d.sent), sent)


if __name__ == "__main__":
    unittest.main()
