"""Natural replies (2026-12-09): a teammate's reply, in English or Hinglish, understood the way a person would.
Each row: reply -> (intent, change, sure enough to act without asking back)."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness.replies import CONFIRM_AT, understand  # noqa: E402
from proactive_harness.timeutil import Hours  # noqa: E402

N = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)  # 11:30 IST
H = Hours({"tz": "+05:30", "working_hours": "10:00-19:30", "working_days": "mon-sat", "quiet_hours": "21:30-09:00"})

TABLE = [
    # approve
    ("yes", "go", None, True), ("Yes!", "go", None, True), ("yess", "go", None, True), ("sure", "go", None, True),
    ("ok", "go", None, True), ("okay", "go", None, True), ("okk", "go", None, True), ("do it", "go", None, True),
    ("go ahead", "go", None, True), ("Go", "go", None, True), ("fine", "go", None, True), ("sounds good", "go", None, True),
    ("yes please", "go", None, True), ("👍", "go", None, True), ("✅", "go", None, True), ("haan", "go", None, True),
    ("haan kar do", "go", None, True), ("kar do", "go", None, True), ("theek hai", "go", None, True), ("thik hai bhai", "go", None, True),
    ("chalega", "go", None, True), ("ok bhai kar do", "go", None, True), ("yup go", "go", None, True), ("lgtm", "go", None, True),
    # approve with a change
    ("yes but 10%", "go", {"pct": 10.0}, True), ("ok but only 15%", "go", {"pct": 15.0}, True), ("do 15% instead", "go", {"pct": 15.0}, True),
    ("cut it to ₹6", "go", {"to": 6.0}, True), ("set it to rs 2500", "go", {"to": 2500.0}, True), ("send 500 not 667", "go", {"qty": 500.0}, True),
    ("haan 20% kar do", "go", {"pct": 20.0}, True), ("yes, make it 400", "go", {"qty": 400.0}, True), ("raise it to ₹3,000", "go", {"to": 3000.0}, True),
    ("10% maybe?", "go", {"pct": 10.0}, False),
    # snooze
    ("later", "later", None, True), ("later 2h", "later", None, True), ("later tomorrow", "later", None, True), ("tomorrow", "later", None, True),
    ("after lunch", "later", None, True), ("not now", "later", None, True), ("kal dekhte hain", "later", None, True), ("baad mein", "later", None, True),
    ("abhi nahi", "later", None, True), ("let me check", "later", None, True), ("evening", "later", None, True),
    # question
    ("why", "why", None, True), ("why?", "why", None, True), ("how come", "why", None, True), ("kyun", "why", None, True),
    ("kyu?", "why", None, True), ("what's the data", "why", None, True), ("details", "why", None, True),
    # decline
    ("no", "stop", None, True), ("nope", "stop", None, True), ("skip", "stop", None, True), ("leave it", "stop", None, True),
    ("nahi", "stop", None, True), ("mat karo", "stop", None, True), ("rehne do", "stop", None, True), ("don't", "stop", None, True), ("👎", "stop", None, True),
    # done by hand
    ("done", "done", None, True), ("already did", "done", None, True), ("ho gaya", "done", None, True), ("kar diya", "done", None, True),
    ("done already", "done", None, True),
    # not a reply to the ping (the agent answers these)
    ("what does settlement mean here?", "text", None, False), ("can you share last month's numbers", "text", None, False),
]


class Table(unittest.TestCase):
    def test_table(self):
        self.assertGreaterEqual(len(TABLE), 60)
        bad = []
        for text, kind, change, sure in TABLE:
            p = understand(text, now=N, hours=H)
            got = (p.kind, p.change, p.kind != "text" and p.confidence >= CONFIRM_AT)
            if got != (kind, change, sure):
                bad.append((text, got, (kind, change, sure)))
        self.assertEqual(bad, [])

    def test_snooze_times(self):
        lunch = understand("after lunch", now=N, hours=H).until
        self.assertEqual(lunch.isoformat(), "2026-12-09T09:00:00+00:00")  # 14:30 IST
        kal = understand("kal dekhte hain", now=N, hours=H).until
        self.assertEqual(kal.isoformat(), "2026-12-10T04:30:00+00:00")  # tomorrow 10:00 IST

    def test_model_layer_is_only_a_fallback_and_bounded(self):
        calls = []

        def model(text):
            calls.append(text)
            return {"intent": "approve", "change": None, "confidence": 0.6}
        self.assertEqual(understand("yes", now=N, hours=H, model=model).kind, "go")
        self.assertEqual(calls, [])  # the phrase layer answered; no model call
        p = understand("go for the smaller one I guess", now=N, hours=H, model=model)
        self.assertEqual((p.kind, p.source, p.confidence >= CONFIRM_AT), ("go", "model", False))  # not sure: ask back
        self.assertEqual(understand("tell me more about Q3", now=N, hours=H, model=lambda t: None).kind, "text")
        sure_model = lambda t: {"intent": "approve_with_change", "change": None, "confidence": 0.99}
        self.assertLess(understand("go for the smaller cut I guess", now=N, hours=H, model=sure_model).confidence, CONFIRM_AT)  # never runs on a model's yes


if __name__ == "__main__":
    unittest.main()


class OnWrites(unittest.TestCase):
    """A write never runs on a guess; an approve with a change re-sizes it and re-checks the limits."""

    def setUp(self):
        from test_core import FakeDiscord, FakeMeta, make_cfg
        self.cfg, self.d, self.meta = make_cfg(), FakeDiscord(), FakeMeta()
        self.cfg.store.set_switch("writes", "on", "test")

    def ping(self, n):
        from proactive_harness.ops import post_tick, submit
        s = self.cfg.store
        ref = s.add_event(self.cfg.team, seen_by="marketing", kind="meta.roas_drop", entity="campaign:mousea", severity="amber", band="1.5-2",
                          summary="ROAS 1.9", metric="roas", value=1.9, direction="down_bad", now=n)["ref"]
        submit(self.cfg, ref=ref, decision="ping", what="ROAS on Mouse A fell 3.1 → 1.9 since Fri.", why="Add-to-cart rate halved.",
               do="Cut Ad set B budget ₹12,000 → ₹10,000/day",
               action={"type": "meta.adset.budget", "label": "Ad set B daily budget", "params": {"id": "AS1", "from": 12000, "to": 10000}}, now=n)
        post_tick(self.cfg, "marketing", self.d, n)
        return ref, s.ping(ref)["thread_id"]

    def say(self, tid, text, n):
        from proactive_harness.ops import process_threads
        from test_core import A_ID
        self.d.say(tid, A_ID, text)
        process_threads(self.cfg, "marketing", self.d, {"meta": self.meta}, n)
        return self.d.posted[-1][1]

    def test_ambiguous_reply_on_a_write_asks_back_and_writes_nothing(self):
        from test_core import at
        n = at(7, 11)
        ref, tid = self.ping(n)
        out = self.say(tid, "10% maybe?", n + timedelta(minutes=1))
        self.assertEqual(out, "Set Ad set B daily budget: ₹12,000 → ₹10,800 now? yes / no")
        self.assertEqual(self.meta.writes, 0)
        out = self.say(tid, "yes", n + timedelta(minutes=2))
        self.assertEqual(self.meta.writes, 1)
        self.assertEqual(self.meta.state["AS1"]["daily_budget"], 10800.0)
        self.assertIn("₹10,800", out)

    def test_yes_but_10_pct_resizes_and_runs_once(self):
        from test_core import at
        n = at(7, 11)
        ref, tid = self.ping(n)
        self.say(tid, "haan but 10%", n + timedelta(minutes=1))
        self.assertEqual((self.meta.writes, self.meta.state["AS1"]["daily_budget"]), (1, 10800.0))

    def test_a_change_over_the_limit_is_refused(self):
        from test_core import at
        n = at(7, 11)
        ref, tid = self.ping(n)
        out = self.say(tid, "yes but 50%", n + timedelta(minutes=1))  # the 20% budget limit
        self.assertEqual(self.meta.writes, 0)
        self.assertIn("can't run it", out)

    def test_unsure_on_a_non_write_item_gets_the_same_check(self):
        from proactive_harness.ops import post_tick, process_threads, submit
        from test_core import A_ID, at
        n = at(7, 11)
        s = self.cfg.store
        ref = s.add_event(self.cfg.team, seen_by="marketing", kind="meta.ctr", entity="ad:9", severity="amber", band="x", summary="CTR", now=n)["ref"]
        submit(self.cfg, ref=ref, decision="ping", what="CTR on ad 9 fell to 0.4% from 1.2%.", why="Same creative for 30 days.",
               do="Swap in a new creative", now=n)
        post_tick(self.cfg, "marketing", self.d, n)
        tid = s.ping(ref)["thread_id"]
        self.d.say(tid, A_ID, "maybe 20% less spend?")
        process_threads(self.cfg, "marketing", self.d, {}, n + timedelta(minutes=1))
        self.assertEqual(self.d.posted[-1][1], "Swap in a new creative (20%)? yes / no")
        self.d.say(tid, A_ID, "no")
        process_threads(self.cfg, "marketing", self.d, {}, n + timedelta(minutes=2))
        self.assertEqual(self.d.posted[-1][1], "Ok, leaving it.")
        self.assertEqual(s.event(ref)["status"], "posted")
