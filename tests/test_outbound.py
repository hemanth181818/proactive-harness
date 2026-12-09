"""Clean outbound messages (2026-12-09: "the message structure should be cleaner"): the agent's model
writes the text from the item's facts, a code check guards it (numbers from the facts, no codes, no emojis, no
stacked labels), a clean template otherwise; a close due at the same moment rides along in one message; requests
the harness set up itself never reach a summary and lapse after their session."""
import json
import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import writer as W  # noqa: E402
from proactive_harness.ops import _ladder_digest_rows, ladder_tick, post_tick, submit  # noqa: E402
from proactive_harness.timeutil import iso  # noqa: E402
from test_core import at  # noqa: E402
from test_ladder import Discord  # noqa: E402
from test_learn import ev, filled_cfg  # noqa: E402


class Clean(unittest.TestCase):
    def test_labels_come_off(self):
        self.assertEqual(W.clean("<@1> Wed 9 Dec, 2 small things:\n1. From Tue 8 Dec, 12:00 pm: Arctik at 27.4x. Raise bids 20%.\n2. Still open, red: Owl stock out Fri."),
                         ("<@1>", "Arctik at 27.4x. Raise bids 20%.\nOwl stock out Fri."))
        self.assertEqual(W.clean("<@1> From yesterday 4:30 pm: tripod cover is 11 days. Order 10,873?")[1], "Tripod cover is 11 days. Order 10,873?")
        self.assertEqual(W.clean("<@1> From this afternoon (12:22 pm): x")[1], "X")
        self.assertEqual(W.clean("<@1> Pause the ad: ₹3,190, 0 orders.\nWhy: 835 clicks.\nDo: Pause it. go / later / why")[1], "Pause the ad: ₹3,190, 0 orders.\n835 clicks.\nPause it.")

    def test_check(self):
        facts = '{"what": "Arctik Pro catch all campaign earns 27.4x ROAS", "do": "Raise its bids 20%"}'
        self.assertEqual(W.check("Arctik Pro is at 27.4x ROAS. Raise its bids 20%.", facts), [])
        self.assertIn("numbers not in the facts: 30", W.check("Arctik Pro is at 27.4x. Raise bids 30%.", facts))
        self.assertIn("item code", W.check("K106 is at 27.4x.", facts))
        self.assertIn("emoji", W.check("Arctik 27.4x \U0001F680", facts))
        self.assertIn("stacked label", W.check("From this afternoon (12:22 pm): Arctik 27.4x", facts + " 12:22"))
        self.assertIn("mention", W.check("<@123> Arctik 27.4x", facts + " 123"))


class Outbound(unittest.TestCase):
    def setUp(self):
        self.cfg, self.d = filled_cfg(), Discord()
        self.n = at(8, 12)
        self.ref = ev(self.cfg, "amazon_ads.winner", "c1", self.n, agent="marketing")
        self.assertTrue(submit(self.cfg, ref=self.ref, decision="ping", what="Arctik Pro catch all campaign earns 27.4x ROAS.", why="46 orders.",
                               do="Raise its bids 20%", now=self.n)["ok"])
        self.orig = W._call
        self.prompts = []

    def tearDown(self):
        W._call = self.orig

    def model(self, draft):
        self.cfg.raw["classifier"] = {"command": ["fake", "{agent}"], "timeout": 5}
        W._call = lambda cmd, prompt, timeout: (self.prompts.append(prompt), draft)[1]

    def test_model_text_is_sent_when_it_passes(self):
        self.model("Arctik Pro is at 27.4x ROAS on 46 orders. Raise its bids 20%.")
        post_tick(self.cfg, "marketing", self.d, self.n)
        self.assertTrue(self.d.sent[-1][1].endswith("> Arctik Pro is at 27.4x ROAS on 46 orders. Raise its bids 20%."), self.d.sent[-1][1])
        self.assertTrue(self.d.sent[-1][1].startswith("<@"))  # the tag stays first, written by code
        self.assertIn("teammate", self.prompts[0])  # short, like a teammate's message
        row = self.cfg.store.db.execute("SELECT text, meta FROM outbox WHERE kind='ping'").fetchone()
        self.assertIn('"written": "model"', row["meta"])
        self.assertEqual(row["text"], self.d.sent[-1][1])  # what was sent is what's stored

    def test_an_invented_number_falls_back_to_the_clean_template(self):
        self.model("Arctik Pro is at 27.4x ROAS. Raise its bids 35%.")
        post_tick(self.cfg, "marketing", self.d, self.n)
        t = self.d.sent[-1][1]
        self.assertNotIn("35", t)
        self.assertIn("27.4x", t)
        self.assertIn('"written": "template"', self.cfg.store.db.execute("SELECT meta FROM outbox WHERE kind='ping'").fetchone()["meta"])

    def test_a_close_due_at_the_same_moment_rides_along(self):
        other = ev(self.cfg, "amazon_ads.winner", "c2", self.n, agent="marketing")
        owner = self.cfg.store.event(self.ref)["owner"]
        self.cfg.store.queue(agent="marketing", ref=other, kind="close", owner=owner, text="Closed: the Hive campaign is back under target.", not_before=self.n)
        post_tick(self.cfg, "marketing", self.d, self.n)
        self.assertEqual(len(self.d.sent), 1)
        self.assertIn("27.4x", self.d.sent[0][1])
        self.assertIn("Hive campaign is back under target", self.d.sent[0][1])
        r = self.cfg.store.db.execute("SELECT sent_at, error FROM outbox WHERE kind='close'").fetchone()
        self.assertTrue(r["sent_at"])
        self.assertTrue(r["error"].startswith("sent inside outbox"))
        self.assertEqual(post_tick(self.cfg, "marketing", self.d, self.n + timedelta(minutes=30)), [])  # never sent twice


class Requests(unittest.TestCase):
    def test_a_request_never_reaches_a_summary_and_lapses_after_its_session(self):
        cfg = filled_cfg()
        s = cfg.store
        n = at(9, 12)
        ref = s.add_request(agent="marketing", owner=next(iter(cfg.team.people)), action_type="ads.bid", entity="Test of ad changes", summary="Test of ad changes", now=n)
        s.db.execute("UPDATE events SET status='posted' WHERE ref=?", (ref,))
        s.db.execute("INSERT INTO pings(ref,agent,channel_id,message_id,thread_id,posted_at,in_digest) VALUES(?,?,?,?,?,?,1)", (ref, "marketing", "c", "m", "c", iso(n)))
        self.assertEqual(_ladder_digest_rows(cfg, "marketing", n + timedelta(hours=1)), {})
        ladder_tick(cfg, "marketing", n + timedelta(hours=2))
        self.assertEqual(s.event(ref)["status"], "posted")
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM outbox WHERE ref=?", (ref,)).fetchone()[0], 0)  # no reminders
        ladder_tick(cfg, "marketing", n + timedelta(hours=6, minutes=1))
        self.assertEqual(s.event(ref)["status"], "expired")


if __name__ == "__main__":
    unittest.main()


class Images(unittest.TestCase):
    """2026-12-09 ("this comes with creative right?"): a message about an ad carries its image in every
    kind: ping, reminder, summary, close; a summary of two ads carries both."""
    IMG = {"title": "Open the ad in Ads Manager", "link": "https://adsmanager.facebook.com/x", "image_url": "https://example.com/a.jpg"}
    IMG2 = {"title": "Open the other ad", "link": "https://adsmanager.facebook.com/y", "image_url": "https://example.com/b.jpg"}

    def setUp(self):
        from test_learn import DMDiscord
        self.cfg, self.d = filled_cfg(), DMDiscord()
        self.n = at(8, 12)
        self.a = ev(self.cfg, "amazon_ads.winner", "c1", self.n, agent="marketing")
        self.b = ev(self.cfg, "amazon_ads.winner", "c2", self.n, agent="marketing")
        self.assertTrue(submit(self.cfg, ref=self.a, decision="ping", what="Arctik Pro catch all campaign earns 27.4x ROAS.", why="46 orders.",
                               do="Raise its bids 20%", attach=self.IMG, now=self.n)["ok"])
        self.assertTrue(submit(self.cfg, ref=self.b, decision="digest", what="Hive campaign earns 15.2x ROAS.", attach=self.IMG2, now=self.n)["ok"])
        self.owner = self.cfg.store.event(self.a)["owner"]

    def send(self, kind, text, **meta):
        s = self.cfg.store
        k = len(self.d.sent)
        s.queue(agent="marketing", ref=meta.pop("ref", self.a), kind=kind, owner=self.owner, text=text, not_before=self.n, meta=meta or None)
        for i in range(4):
            post_tick(self.cfg, "marketing", self.d, self.n + timedelta(minutes=i))
        out = [x for x in self.d.sent[k:] if text.split(":")[0] in x[1] or kind == "digest"]
        self.assertTrue(out, (kind, self.d.sent[k:]))
        return out[-1][3]

    def test_every_kind_carries_the_image(self):
        post_tick(self.cfg, "marketing", self.d, self.n)
        self.assertEqual(self.d.sent[-1][3], self.IMG)                                        # the ping
        self.assertEqual(json.loads(self.cfg.store.event(self.b)["action"])["attach"], self.IMG2)  # a digest item keeps its own
        self.assertEqual(self.send("remind", "Arctik Pro still at 27.4x. Raise its bids 20%?"), self.IMG)
        self.assertEqual(self.send("close", "Closed: Arctik Pro is back under target."), self.IMG)
        both = self.send("digest", "<@1> Arctik Pro at 27.4x.\nHive at 15.2x.", ref=self.a, refs=[self.a, self.b])
        self.assertEqual(both, [self.IMG, self.IMG2])

    def test_the_image_survives_the_model_writer(self):
        self.cfg.raw["classifier"] = {"command": ["fake", "{agent}"], "timeout": 5}
        orig = W._call
        W._call = lambda cmd, prompt, timeout: "Arctik Pro is at 27.4x ROAS. Want me to raise its bids 20%?"
        try:
            post_tick(self.cfg, "marketing", self.d, self.n)
        finally:
            W._call = orig
        self.assertTrue(self.d.sent[-1][1].endswith("Want me to raise its bids 20%?"))
        self.assertEqual(self.d.sent[-1][3], self.IMG)


class Offers(unittest.TestCase):
    def test_the_writer_is_told_what_the_agent_can_actually_do(self):
        cfg = filled_cfg()
        n = at(8, 12)
        ref = ev(cfg, "amazon_ads.winner", "c1", n, agent="marketing")
        action = {"type": "amazon_ads.campaign.bids", "label": "Arctik bids", "params": {"id": "1", "name": "Arctik Pro", "from": 10, "to": 12}}
        self.assertTrue(submit(cfg, ref=ref, decision="ping", what="Arctik Pro catch all campaign earns 27.4x ROAS.", why="46 orders.",
                               do="Raise its bids 20%", action=action, now=n)["ok"])
        prompts = []
        cfg.raw["classifier"] = {"command": ["fake"], "timeout": 5}
        orig = W._call
        W._call = lambda cmd, prompt, timeout: (prompts.append(prompt), "")[1]
        try:
            cfg.store.set_switch("writes", "off", "test")
            post_tick(cfg, "marketing", Discord(), n)
            self.assertIn("you can't make this change yourself", prompts[-1])  # writes off: no offer to run it
            cfg.actions["amazon_ads.campaign.bids"]["via"] = "local"
            cfg.store.set_switch("writes", "on", "test")
            cfg.store.db.execute("UPDATE outbox SET sent_at=NULL, meta=NULL WHERE kind='ping'")
            post_tick(cfg, "marketing", Discord(), n + timedelta(minutes=1))
            self.assertIn("make this change myself if they say yes: Will raise bids on Arctik Pro", prompts[-1])
            self.assertIn("Want me to", prompts[-1])
        finally:
            W._call = orig
