"""Watching never stops; messaging respects people (2026-12-09). Findings made at night: urgent goes now (and to
the manager after one unanswered reminder, on the clock), minor waits for the owner's working start, and anything that clears
before then is never sent. Writes stay inside their hours."""
import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))

from proactive_harness import gateway as G  # noqa: E402
from proactive_harness.ops import due_tick, post_tick, submit  # noqa: E402
from proactive_harness.timeutil import Hours  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import DMDiscord, filled_cfg  # noqa: E402

KIND = "amazon_ads.spend_cap"


class Overnight(unittest.TestCase):
    def setUp(self):
        self.cfg, self.d = filled_cfg(), DMDiscord()
        self.s = self.cfg.store
        self.owner = self.cfg.team.people[self.cfg.team.owner_of(KIND)[1]["name"]]
        self.two_am = at(9, 2)

    def ev(self, entity, sev, through=False):
        return self.s.add_event(self.cfg.team, seen_by="marketing", kind=KIND, entity=entity, severity=sev, band=sev, summary=entity,
                                numbers={"through_quiet": True} if through else None, now=self.two_am)["ref"]

    def sent_to_owner(self):
        return [t for ch, t, *_ in self.d.sent if ch == "DM" + str(self.owner[self.idf])]

    @property
    def idf(self):
        return "discord_id" if "discord_id" in self.owner else "chat_id"

    def test_spend_spike_at_2am_is_sent_now_and_the_manager_hears_if_unanswered(self):
        ref = self.ev("amazon:spend:urgent", "red", through=True)
        r = submit(self.cfg, ref=ref, decision="ping", what="Amazon ad spend is on pace for ₹92,000 today, past the urgent line.",
                   why="₹18,400 spent by 02:00.", do="Cut the fastest campaigns' budgets 20%", now=self.two_am)
        self.assertEqual(r["posts_at"], self.two_am.isoformat().replace("+00:00", "Z"))
        post_tick(self.cfg, "marketing", self.d, self.two_am)
        self.assertTrue(self.sent_to_owner()[0].endswith("\nCut the fastest campaigns' budgets 20%."))  # clean: no "Do:" label
        due_tick(self.cfg, "marketing", self.two_am + timedelta(hours=2, minutes=1))
        due_tick(self.cfg, "marketing", self.two_am + timedelta(hours=4, minutes=1))
        p = self.s.ping(ref)
        self.assertEqual((p["reminded"], p["escalated"]), (1, 1))  # on the clock at night, not working hours

    def test_minor_item_at_2am_goes_at_the_working_start(self):
        ref = self.ev("amazon:spend:pace", "amber")
        r = submit(self.cfg, ref=ref, decision="ping", what="Amazon ad spend is on pace for ₹46,000 today.", why="₹9,200 by 02:00.",
                   do="Trim the fastest campaign", now=self.two_am)
        start = Hours(self.owner).next_work_start(self.two_am)
        self.assertEqual(r["posts_at"], start.isoformat().replace("+00:00", "Z"))
        post_tick(self.cfg, "marketing", self.d, self.two_am + timedelta(hours=3))
        self.assertEqual(self.sent_to_owner(), [])
        post_tick(self.cfg, "marketing", self.d, start)
        self.assertEqual(len(self.sent_to_owner()), 1)

    def test_item_that_clears_by_6am_is_never_sent(self):
        ref = self.ev("amazon:spend:blip", "amber")
        submit(self.cfg, ref=ref, decision="ping", what="Amazon ad spend is on pace for ₹45,000 today.", why="₹9,000 by 02:00.",
               do="Trim the fastest campaign", now=self.two_am)
        self.s.db.execute("UPDATE events SET status='resolved' WHERE ref=?", (ref,))  # back under the line by 06:00
        post_tick(self.cfg, "marketing", self.d, Hours(self.owner).next_work_start(self.two_am))
        self.assertEqual(self.sent_to_owner(), [])
        row = self.s.db.execute("SELECT error FROM outbox WHERE ref=?", (ref,)).fetchone()
        self.assertEqual(row["error"], "cleared before sending")

    def test_writes_stay_inside_their_hours_even_when_urgent(self):
        self.s.set_switch("writes", "on", "test")
        row = {**self.cfg.actions["amazon_ads.campaign.budget"], "via": "local"}
        a = {"type": "amazon_ads.campaign.budget", "stops_a_loss": True, "params": {"id": "C1", "from": 1500, "to": 1200, "clicks": 300}}
        import inspect
        who = [p for p in inspect.signature(G.check).parameters if p.startswith("approver")][0]
        with self.assertRaisesRegex(G.GatewayError, "only runs 07:00-23:30"):
            G.check(self.s, self.cfg.team, {"amazon_ads.campaign.budget": row}, ref="K1", action=a, now=self.two_am,
                    **{who: self.owner[self.idf]})

    def test_holidays_have_no_working_time(self):
        from proactive_harness import timeutil as T
        h = Hours(dict(self.owner, holidays=["2026-12-09"]))
        self.assertFalse(h.working(at(9, 12)))
        self.assertEqual(h.local(h.next_work_start(at(9, 12))).date().isoformat(), "2026-12-10")
        T.HOLIDAYS = set()


if __name__ == "__main__":
    unittest.main()
