"""is_proactive_harness_message: the agents stay silent only on replies to Proactive Harness messages (2026-12-09)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness.ops import post_tick, queue_intros, submit  # noqa: E402
from proactive_harness.recognise import is_proactive_harness_message  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import DMDiscord, ev, filled_cfg  # noqa: E402


class Recognise(unittest.TestCase):
    def test_sent_messages_and_shapes_yes_ordinary_chat_no(self):
        cfg, d, n = filled_cfg(), DMDiscord(), at(9, 12)
        ref = ev(cfg, "meta.zero_order_spend", "ad:1", n, agent="marketing")
        submit(cfg, ref=ref, decision="ping", what="Ad 1 spent ₹3,190 with 0 orders.", why="835 clicks.", do="Pause it", now=n)
        queue_intros(cfg, "marketing", n)
        post_tick(cfg, "marketing", d, n)
        cfg.store.db.execute("UPDATE outbox SET sent_at=datetime('now')")  # the test clock is in the past
        db = cfg.store_path if hasattr(cfg, "store_path") else cfg._p(cfg.raw["db"])
        ping = [t for _, t, *_ in d.sent if "Ad 1 spent" in t][0]
        self.assertTrue(is_proactive_harness_message(ping, ledger=db)["proactive_harness"])
        mid = cfg.store.db.execute("SELECT message_id FROM sent LIMIT 1").fetchone()[0]
        self.assertTrue(is_proactive_harness_message("", message_id=mid, ledger=db)["proactive_harness"])
        self.assertTrue(is_proactive_harness_message("Still open: Ad 1, ₹3,400 spent, 0 orders. Pause it?", ledger=db)["proactive_harness"])
        for chat in ("Do you want me to pull last week's ROAS for Controller too?", "Here is the stock for Keyboard H: 120 units in WH.",
                     "Should I draft the PO now?", ""):
            self.assertFalse(is_proactive_harness_message(chat, ledger=db)["proactive_harness"], chat)


if __name__ == "__main__":
    unittest.main()
