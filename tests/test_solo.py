"""Solo mode (2026-12-09): one person with their own agent is a first-class install, not a cut-down team."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proactive_harness import learn as L  # noqa: E402
from proactive_harness.ops import Config, due_tick, intro_text, not_actionable, post_tick, submit  # noqa: E402
from proactive_harness.scaffold import write_install  # noqa: E402

UTC = timezone.utc


class Chat:
    def __init__(self):
        self.sent = []

    def open_dm(self, u):
        return "DM" + u

    def dm(self, u, text, mentions=True, attach=None, reply_to=None):
        self.sent.append((u, text))
        return "DM" + u, str(len(self.sent))

    def latest(self, ch, limit=10):
        return []


def solo_install(**person):
    d = tempfile.mkdtemp()
    write_install(d, owner="Sam", owner_id="U1", agents=["me"], tz="UTC")
    def rw(name, fn):
        p = os.path.join(d, name)
        with open(p) as f:
            obj = json.load(f)
        fn(obj)
        with open(p, "w") as f:
            json.dump(obj, f)
    rw("harness.json", lambda c: c.update(shadow_to=None))
    rw("team.json", lambda t: t["people"][0].update(working_hours="09:00-18:00", working_days="mon-fri", quiet_hours="22:00-07:00", **person))
    return d, Config(os.path.join(d, "harness.json"))


class Solo(unittest.TestCase):
    def test_init_is_solo_by_default_with_no_manager(self):
        d, cfg = solo_install()
        self.assertTrue(cfg.solo)
        with open(os.path.join(d, "team.json")) as f:
            self.assertNotIn("manager", json.load(f)["people"][0])
        self.assertEqual(cfg.team.owner_of("bills.due_soon")[1]["name"], "Sam")  # every kind is Sam's
        d2 = tempfile.mkdtemp()
        write_install(d2, owner="Sam", owner_id="U1", solo=False)
        self.assertFalse(Config(os.path.join(d2, "harness.json")).solo)

    def test_plain_personal_wording(self):
        d, cfg = solo_install()
        self.assertTrue(intro_text(cfg, "me", "Sam").startswith("Hi Sam, Me here. I'll keep an eye on the things I watch for you"))
        self.assertNotIn("reply", intro_text(cfg, "me", "Sam").lower())
        cal = L.calibration_text(cfg, "me", "Sam")
        self.assertTrue(cal.startswith("Here's when I'll message you."))
        self.assertNotIn("team", cal)

    def test_a_tech_fault_is_still_yours(self):
        d, cfg = solo_install()
        ref = cfg.store.add_event(cfg.team, seen_by="me", kind="tech.stale_data", entity="x", severity="amber", band="x", summary="s")["ref"]
        self.assertIsNone(not_actionable(cfg, cfg.store.event(ref), "Check the sync job", "", datetime(2026, 12, 9, 10, tzinfo=UTC)))

    def test_three_reminders_then_the_nudge_in_place_of_a_manager_then_close(self):
        d, cfg = solo_install()
        s, ch = cfg.store, Chat()
        t0 = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)  # Monday 15:00
        ref = s.add_event(cfg.team, seen_by="me", kind="bills.due_soon", entity="bill:power", severity="amber", band="x", summary="power bill",
                          numbers={"compose": {"deadline": True}}, now=t0)["ref"]
        submit(cfg, ref=ref, decision="ping", what="Your power bill of $84 is due Thursday.", why="It isn't paid yet.", do="Pay it today", now=t0)
        post_tick(cfg, "me", ch, t0)
        # R1 5 working hours after Mon 15:00 (day ends 18:00): Tue 11:00; R2 5 working hours later: Tue 16:00;
        # R3 at the next working-day start: Wed 09:00; the nudge 5 working hours later: Wed 14:00
        h = timedelta(hours=1)
        for when in (t0 + 19.98 * h, t0 + 20 * h, t0 + 25 * h, t0 + 42 * h, t0 + 46.98 * h, t0 + 47 * h):
            due_tick(cfg, "me", when)
            post_tick(cfg, "me", ch, when)
        texts = [t for _, t in ch.sent]
        self.assertEqual(len(texts), 5, texts)                                           # nothing at 10:59 or 13:59
        self.assertTrue(all(t.startswith("Still open:") for t in texts[1:4]), texts)  # the three reminders
        self.assertTrue(texts[4].startswith("Still waiting on this: "), texts)        # Wed 14:00: the nudge
        self.assertNotIn("hasn't picked this up", " ".join(texts))                    # nobody else is ever asked
        self.assertEqual({u for u, _ in ch.sent}, {"U1"})
        due_tick(cfg, "me", t0 + timedelta(days=3, hours=1))
        self.assertEqual(s.event(ref)["status"], "expired")                           # then it closes

    def test_urgent_at_night_is_reminded_then_nudged_on_the_clock(self):
        d, cfg = solo_install(red_in_quiet_hours=True)
        s, ch = cfg.store, Chat()
        t0 = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)
        ref = s.add_event(cfg.team, seen_by="me", kind="cards.unusual_charge", entity="charge:1", severity="red", band="x", summary="charge", now=t0)["ref"]
        r = submit(cfg, ref=ref, decision="ping", what="A $1,240 charge from an unknown shop hit your card at 01:52.",
                   why="Your usual charges there are under $40.", do="Freeze the card in your bank app", now=t0)
        self.assertEqual(r["posts_at"], "2026-12-09T02:00:00Z")
        post_tick(cfg, "me", ch, t0)
        due_tick(cfg, "me", t0 + timedelta(hours=2, minutes=1))
        due_tick(cfg, "me", t0 + timedelta(hours=4, minutes=1))
        p = s.ping(ref)
        self.assertEqual((p["reminded"], p["escalated"]), (1, 1))


class RemindAfter(unittest.TestCase):
    def test_remind_after_hours_is_configurable(self):
        d, cfg = solo_install()
        cfg.raw["remind_after_hours"] = 2
        s, ch = cfg.store, Chat()
        t0 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)  # Tue 10:00
        ref = s.add_event(cfg.team, seen_by="me", kind="bills.due_soon", entity="b", severity="amber", band="x", summary="b",
                          numbers={"compose": {"deadline": True}}, now=t0)["ref"]
        submit(cfg, ref=ref, decision="ping", what="Your phone bill of $30 is due Friday.", why="It isn't paid yet.", do="Pay it today", now=t0)
        post_tick(cfg, "me", ch, t0)
        due_tick(cfg, "me", t0 + timedelta(hours=1, minutes=59))
        self.assertEqual(s.ping(ref)["reminded"], 0)
        due_tick(cfg, "me", t0 + timedelta(hours=2))
        self.assertEqual(s.ping(ref)["reminded"], 1)


class SoloEveryItem(unittest.TestCase):
    def test_an_item_without_a_deadline_gets_the_same_sequence_and_a_question_stays_a_question(self):
        from proactive_harness import compose as C
        self.assertTrue(C.render(owner_id="1", what="Your 3 pm with Asha clashes with the dentist at 3:15.",
                                 why="Both are on Thursday.", do="Move the dentist to 5 pm?", ref="M101").endswith("Do: Move the dentist to 5 pm?"))
        d, cfg = solo_install()
        s, ch = cfg.store, Chat()
        t0 = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
        ref = s.add_event(cfg.team, seen_by="me", kind="price.below_line", entity="p:1", severity="amber", band="x", summary="price", now=t0)["ref"]
        submit(cfg, ref=ref, decision="ping", what="The desk lamp you watch is $38, under your $40 line.", why="It was $52 last week.",
               do="Buy it today?", now=t0)
        post_tick(cfg, "me", ch, t0)
        for when in (t0 + timedelta(hours=20), t0 + timedelta(hours=25), t0 + timedelta(hours=42), t0 + timedelta(hours=47)):
            due_tick(cfg, "me", when)
            post_tick(cfg, "me", ch, when)
        texts = [t for _, t in ch.sent]
        self.assertTrue(all(t.startswith("Still open:") for t in texts[1:4]) and texts[4].startswith("Still waiting on this: "), texts)
        due_tick(cfg, "me", t0 + timedelta(days=3, hours=1))
        self.assertEqual(s.event(ref)["status"], "expired")


if __name__ == "__main__":
    unittest.main()
