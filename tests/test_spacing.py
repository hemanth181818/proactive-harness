"""Spacing per person: a gap between any two messages to one person (min_gap_minutes, 25), urgent items and direct
answers exempt; most important then oldest first; the intro goes alone; line questions only at a quiet moment, never
within 2 hours of a daily summary or right after a ping; the daily summary at the person's digest_at, else the
agent's, else working start + 30 minutes; in shadow mode a one-time note at the top of a batch."""
import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness.ops import SHADOW_BATCH_NOTE, digest_time, post_tick, queue_intros, submit  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import RAVI, TARA, DMDiscord, ev, filled_cfg  # noqa: E402


def cfg_live(**kw):
    c = filled_cfg(**kw)
    c.raw["min_gap_minutes"] = 25
    return c


class Gap(unittest.TestCase):
    def setUp(self):
        self.cfg, self.d = cfg_live(), DMDiscord()

    def to_ravi(self):
        return [t for ch, t, *_ in self.d.sent if ch == "DM" + RAVI]

    def ping(self, n, entity, sev="amber"):
        ref = ev(self.cfg, "amazon_ads.bleeder", entity, n, sev=sev, agent="marketing")
        submit(self.cfg, ref=ref, decision="ping", what=f"Campaign {entity}: 0.9x ROAS on ₹3,190 in 7 days.", why="835 clicks.",
               do="Cut its bids 20%", now=n)
        return ref

    def test_intro_goes_alone_then_one_message_per_gap(self):
        n = at(9, 12)
        queue_intros(self.cfg, "marketing", n)
        self.ping(n, "a")
        self.ping(n, "b")
        post_tick(self.cfg, "marketing", self.d, n)
        self.assertEqual(len(self.to_ravi()), 1)
        self.assertTrue(self.to_ravi()[0].startswith("Hi Ravi"))
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=10))
        self.assertEqual(len(self.to_ravi()), 1)                           # still inside the gap
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=25))
        self.assertEqual(len(self.to_ravi()), 2)
        self.assertIn("Campaign a", self.to_ravi()[1])                     # oldest first
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=40))
        self.assertEqual(len(self.to_ravi()), 2)
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=50))
        self.assertIn("Campaign b", self.to_ravi()[2])

    def test_urgent_skips_the_gap_and_jumps_the_queue(self):
        n = at(9, 12)
        self.ping(n, "a")
        post_tick(self.cfg, "marketing", self.d, n)
        self.ping(n + timedelta(minutes=1), "b")
        self.ping(n + timedelta(minutes=2), "red", sev="red")
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=3))
        self.assertEqual(len(self.to_ravi()), 2)
        self.assertIn("Campaign red", self.to_ravi()[1])

    def test_direct_answers_are_exempt(self):
        n = at(9, 12)
        self.ping(n, "a")
        post_tick(self.cfg, "marketing", self.d, n)
        self.cfg.store.queue(agent="marketing", ref="X", kind="thread", owner="Ravi", text="Done: bids cut 20%.", not_before=n)
        post_tick(self.cfg, "marketing", self.d, n + timedelta(minutes=1))
        self.assertEqual(self.to_ravi()[-1], "Done: bids cut 20%.")

    def test_zero_turns_spacing_off(self):
        cfg, d, n = filled_cfg(), DMDiscord(), at(9, 12)                   # min_gap_minutes 0
        for e in ("a", "b"):
            ref = ev(cfg, "amazon_ads.bleeder", e, n, agent="marketing")
            submit(cfg, ref=ref, decision="ping", what=f"Campaign {e}: 0.9x ROAS.", why="835 clicks.", do="Cut its bids 20%", now=n)
        post_tick(cfg, "marketing", d, n)
        self.assertEqual(len([t for ch, t, *_ in d.sent if ch == "DM" + RAVI]), 2)


class Questions(unittest.TestCase):
    def test_question_waits_for_a_quiet_moment_and_never_near_a_summary(self):
        cfg, d = cfg_live(ask_lines=True), DMDiscord()
        n = at(9, 12)
        cfg.store.queue(agent="marketing", ref="D", kind="digest", owner="Ravi", text="Today: 1 small thing.", not_before=n)
        post_tick(cfg, "marketing", d, n)
        cfg.store.queue(agent="marketing", ref="ASK:amazon_ads.bleeder:min_spend", kind="question", owner="Ravi",
                        text="Should I flag a losing Amazon campaign once it has spent ₹1,000 in a week?", not_before=n)
        for m in (30, 60, 119):
            post_tick(cfg, "marketing", d, n + timedelta(minutes=m))
        self.assertFalse(any(t.endswith("?") for ch, t, *_ in d.sent))    # within 2 hours of the summary
        post_tick(cfg, "marketing", d, n + timedelta(minutes=121))
        self.assertTrue(d.sent[-1][1].endswith("?"))

    def test_digest_time_is_their_own_then_the_agents_then_working_start_plus_30(self):
        cfg = cfg_live()
        p = dict(cfg.team.people["Ravi"], working_hours="10:00-19:00")
        p.pop("digest_at", None)
        self.assertEqual(digest_time(cfg, "marketing", p), (9, 30))       # the agent's digest_at in harness.json
        cfg.agents["marketing"].pop("digest_at", None)
        self.assertEqual(digest_time(cfg, "marketing", p), (10, 30))      # working start + 30
        self.assertEqual(digest_time(cfg, "marketing", dict(p, working_hours="23:45-08:00")), (0, 15))
        self.assertEqual(digest_time(cfg, "marketing", dict(p, digest_at="09:15")), (9, 15))


class ShadowBatch(unittest.TestCase):
    def test_one_note_at_the_top_of_a_batch_and_no_gap_in_shadow(self):
        cfg, d, n = filled_cfg(shadow_to=TARA, shadow_batch_note=True, min_gap_minutes=25), DMDiscord(), at(9, 12)
        for e in ("a", "b"):
            ref = ev(cfg, "amazon_ads.bleeder", e, n, agent="marketing")
            submit(cfg, ref=ref, decision="ping", what=f"Campaign {e}: 0.9x ROAS.", why="835 clicks.", do="Cut its bids 20%", now=n)
        post_tick(cfg, "marketing", d, n)
        texts = [t for ch, t, *_ in d.sent]
        self.assertEqual(texts[0], "[test: in live use these would arrive spread across the day]")
        self.assertEqual(texts[0], SHADOW_BATCH_NOTE)
        self.assertEqual(len(texts), 3)                                    # both pings at once: test time is compressed
        for e in ("c", "d"):
            ref = ev(cfg, "amazon_ads.bleeder", e, n, agent="marketing")
            submit(cfg, ref=ref, decision="ping", what=f"Campaign {e}: 0.9x ROAS.", why="835 clicks.", do="Cut its bids 20%", now=n)
        post_tick(cfg, "marketing", d, n + timedelta(minutes=5))
        self.assertEqual(sum(1 for ch, t, *_ in d.sent if t == SHADOW_BATCH_NOTE), 1)  # once, not per batch minute

    def test_the_note_can_be_turned_off(self):
        cfg, d, n = filled_cfg(shadow_to=TARA, shadow_batch_note=False), DMDiscord(), at(9, 12)
        for e in ("a", "b"):
            ref = ev(cfg, "amazon_ads.bleeder", e, n, agent="marketing")
            submit(cfg, ref=ref, decision="ping", what=f"Campaign {e}: 0.9x ROAS.", why="835 clicks.", do="Cut its bids 20%", now=n)
        post_tick(cfg, "marketing", d, n)
        self.assertFalse(any(t == SHADOW_BATCH_NOTE for ch, t, *_ in d.sent))


if __name__ == "__main__":
    unittest.main()
