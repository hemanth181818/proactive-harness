"""Calibration replies in the person's own words (2026-12-09): no reply syntax is ever required.
Each row: reply -> the change (kind, key, value), "all" for all fine, None for not about the lines; and whether it
is saved straight away or asked back once ("Spend alert at ₹50,000 instead of ₹40,000?")."""
import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import learn as L  # noqa: E402
from proactive_harness.ops import dm_reply, post_tick  # noqa: E402
from test_core import at  # noqa: E402
from test_learn import RAVI, ASHA, DMDiscord, filled_cfg  # noqa: E402

K, S = ("marketing", "Ravi"), ("supply", "Asha")
TABLE = [
    ("all good", K, "all", True), ("yes fine", K, "all", True), ("looks good", K, "all", True), ("no changes", K, "all", True),
    ("sab theek hai", K, "all", True), ("ok", S, "all", True),
    ("keep september", S, ("supply.drr_vs_bau", "window", 0.0), True),
    ("use last month instead", S, ("supply.drr_vs_bau", "window", 28.0), True),
    ("last 4 weeks", S, ("supply.drr_vs_bau", "window", 28.0), True),
    ("make the spend alert 50k", K, ("amazon_ads.spend_cap", "cap", 50000.0), True),
    ("spend alert 50,000", K, ("amazon_ads.spend_cap", "cap", 50000.0), True),
    ("spend check every 30 min", K, ("amazon_ads.spend_cap", "check_every", 30.0), True),
    ("check every 10 mins", K, ("amazon_ads.spend_cap", "check_every", 10.0), True),
    ("bleeder line 1500", K, ("amazon_ads.bleeder", "min_spend", 1500.0), True),
    ("losing money line 1800", K, ("amazon_ads.bleeder", "min_spend", 1800.0), True),
    ("change 2 to 1500", K, ("amazon_ads.bleeder", "min_spend", 1500.0), True),
    ("2 1500", K, ("amazon_ads.bleeder", "min_spend", 1500.0), True),
    ("urgent 70k", K, ("amazon_ads.spend_cap", "red", 70000.0), True),
    ("cut bids 15%", K, ("amazon_ads.bleeder", "cut_pct", 15.0), True),
    ("no orders today 2000", K, ("amazon_ads.no_orders_today", "spend", 2000.0), True),
    ("budget used 85%", K, ("amazon_ads.capped_winner", "usage_pct", 85.0), True),
    ("doing very well at 3.5", K, ("amazon_ads.winner", "roas", 3.5), True),
    ("lead time 75 days", S, ("supply.order_now", "lead_time", 75.0), True),
    ("warn 60k", K, ("amazon_ads.spend_cap", "cap", 60000.0), False),  # a short word: asked back once
    ("what does this mean?", K, None, None), ("1500", K, None, None),
]


class Table(unittest.TestCase):
    def test_table(self):
        cfg = filled_cfg()
        self.assertGreaterEqual(len(TABLE), 25)
        bad = []
        for text, (agent, person), want, sure in TABLE:
            r = L.understand_calibration(cfg, agent, text, [person])
            if want is None:
                got = None if r is None else r
                if got is not None:
                    bad.append((text, r))
                continue
            got = "all" if r and r["ok_all"] and not r["changes"] else (r["changes"][0] if r and r["changes"] else r)
            if got != want or (not r.get("ask")) != sure:
                bad.append((text, r, want, sure))
        self.assertEqual(bad, [])

    def test_ok_but_keeps_the_rest(self):
        r = L.understand_calibration(filled_cfg(), "marketing", "ok but bleeder 2k", ["Ravi"])
        self.assertEqual((r["ok_all"], r["changes"]), (True, [("amazon_ads.bleeder", "min_spend", 2000.0)]))

    def test_model_reads_the_list_and_is_always_asked_back(self):
        seen = []

        def model(text, choices):
            seen.append(choices)
            return {"line": "amazon_ads.spend_cap.cap", "value": 55000, "confidence": 0.9}
        r = L.understand_calibration(filled_cfg(), "marketing", "push the daily one a bit higher, like 55", ["Ravi"], model=model)
        self.assertIn("amazon_ads.spend_cap.cap: spend alert, now ₹40,000", seen[0])
        self.assertEqual(r["ask"], "Change the spend alert to ₹55,000? yes / no")

    def test_model_restates_an_out_of_scope_ask(self):
        r = L.understand_calibration(filled_cfg(), "marketing", "can you keep tabs on the marketplace b side too", ["Ravi"],
                                     model=lambda t, c: {"line": None, "value": None, "request": "also watch Marketplace B ads", "confidence": 0.8})
        self.assertEqual((r["changes"], r["ask"]), ([], "You want me to also watch Marketplace B ads? I don't track that yet. Should I add it?"))
        self.assertIsNone(L.understand_calibration(filled_cfg(), "marketing", "how was your weekend", ["Ravi"], model=lambda t, c: None))


# out of scope, unclear and mixed: never dropped, never put on the nearest line; one confirm-back each
# (reply, person, request restated, changes, ok_all, the confirm-back line)
OUT = [
    ("also watch Marketplace B ads", K, "also watch marketplace b ads", [], False, "You want me to also watch marketplace b ads? I don't track that yet. Should I add it?"),
    ("send me this at 9 am", K, "send these at 9 am", [], False, "You want me to send these at 9 am? I don't do that yet. Should I add it?"),
    ("what about returns?", S, "also watch returns", [], False, "You want me to also watch returns? I don't track that yet. Should I add it?"),
    ("watch myntra stock too", S, "also watch myntra stock", [], False, "You want me to also watch myntra stock? I don't track that yet. Should I add it?"),
    ("ok, and also track RTO rates", S, "also watch rto rates", [], True, "You want me to also watch rto rates? I don't track that yet. Should I add it?"),
    ("all fine but make spend 50k and also watch returns", K, "also watch returns", [("amazon_ads.spend_cap", "cap", 50000.0)], True,
     "Change the spend alert to ₹50,000 and keep the rest as they are, and also watch returns (I don't do that yet, so I'd add it)? yes / no"),
    ("bleeder 1500, also watch marketplace b ads", K, "also watch marketplace b ads", [("amazon_ads.bleeder", "min_spend", 1500.0)], False,
     "Change the losing-money line to ₹1,500, and also watch marketplace b ads (I don't do that yet, so I'd add it)? yes / no"),
    ("warn 45k", K, None, [("amazon_ads.spend_cap", "cap", 45000.0)], False, "Change the spend alert to ₹45,000? yes / no"),
    ("red 60k", K, None, [("amazon_ads.spend_cap", "red", 60000.0)], False, "Change the urgent line to ₹60,000? yes / no"),
    ("returns above 5%", S, "also watch returns above 5%", [], False,
     "You want me to also watch returns above 5%? I don't track that yet. Should I add it?"),
    ("refunds over 2k", K, "also watch refunds over 2k", [], False, "You want me to also watch refunds over 2k? I don't track that yet. Should I add it?"),
    ("csat below 4", S, "also watch csat below 4", [], False, "You want me to also watch csat below 4? I don't track that yet. Should I add it?"),
    ("sales above 40%", S, None, [("supply.drr_vs_bau", "surge_pct", 40.0)], False, "Change the surge line to 40%? yes / no"),
]


class OutOfScope(unittest.TestCase):
    def test_table(self):
        cfg = filled_cfg()
        self.assertGreaterEqual(len(OUT), 10)
        bad = []
        for text, (agent, person), req, changes, ok_all, ask in OUT:
            r = L.understand_calibration(cfg, agent, text, [person]) or {}
            got = (r.get("request"), r.get("changes"), r.get("ok_all"), r.get("ask"))
            if got != (req, changes, ok_all, ask):
                bad.append((text, got))
        self.assertEqual(bad, [])


class Flow(unittest.TestCase):
    def setUp(self):
        self.cfg, self.d, self.n = filled_cfg(), DMDiscord(), at(8, 12)
        L.queue_calibrations(self.cfg, "marketing", self.n)
        L.queue_calibrations(self.cfg, "supply", self.n)
        post_tick(self.cfg, "marketing", self.d, self.n)
        post_tick(self.cfg, "supply", self.d, self.n)

    def say(self, who, agent, person, text, m=1):
        self.d.say("DM" + who, who, text)
        return dm_reply(self.cfg, agent, person, self.d, {}, self.n + timedelta(minutes=m))["say"]

    def test_the_calibration_dm_has_no_reply_syntax(self):
        for agent, who in (("marketing", RAVI), ("supply", ASHA)):
            t = [x for ch, x, *_ in self.d.sent if ch == "DM" + who][0]
            self.assertTrue(t.endswith("All fine, or anything to change?"))
            self.assertNotIn('"', t)
            self.assertNotIn("Reply", t)

    def test_plain_change_is_saved_and_confirmed_in_one_line(self):
        self.assertEqual(self.say(RAVI, "marketing", "Ravi", "make the spend alert 50k"), "Saved: spend alert at ₹50,000, from the next check.")
        self.assertEqual(L.get(self.cfg, "amazon_ads.spend_cap", "cap", "Ravi"), (50000.0, "confirmed"))

    def test_unsure_change_is_asked_back_once(self):
        self.assertEqual(self.say(RAVI, "marketing", "Ravi", "warn 50k"), "Change the spend alert to ₹50,000? yes / no")
        self.assertEqual(L.get(self.cfg, "amazon_ads.spend_cap", "cap", "Ravi")[0], 40000)  # nothing saved yet
        self.assertEqual(self.say(RAVI, "marketing", "Ravi", "haan", 2), "Saved: spend alert at ₹50,000, from the next check.")
        self.assertEqual(L.get(self.cfg, "amazon_ads.spend_cap", "cap", "Ravi"), (50000.0, "confirmed"))

    def test_still_unclear_after_the_check_keeps_the_line(self):
        self.say(RAVI, "marketing", "Ravi", "warn 50k")
        self.assertEqual(self.say(RAVI, "marketing", "Ravi", "hmm let me think about the weekend", 2), "Kept the spend alert at ₹40,000.")
        self.assertEqual(L.get(self.cfg, "amazon_ads.spend_cap", "cap", "Ravi")[0], 40000)
        self.say(RAVI, "marketing", "Ravi", "warn 50k", 3)
        self.assertEqual(self.say(RAVI, "marketing", "Ravi", "no", 4), "Ok, kept the spend alert at ₹40,000.")

    def test_out_of_scope_yes_opens_a_personal_watch(self):
        from proactive_harness import interview as I
        self.assertEqual(self.say(RAVI, "marketing", "Ravi", "also watch Marketplace B ads"),
                         "You want me to also watch marketplace b ads? I don't track that yet. Should I add it?")
        out = self.say(RAVI, "marketing", "Ravi", "haan", 2)
        self.assertEqual(out, "Let's set up a watch for marketplace b ads. How often should I check it? Live, hourly, daily or weekly.")
        st = I.state(self.cfg.store, agent="marketing", person="Ravi")
        self.assertEqual((st["status"], st["step"], st["draft"]), ("open", 1, {"what": "also watch marketplace b ads"}))

    def test_mixed_reply_applies_only_after_one_yes(self):
        self.assertTrue(self.say(RAVI, "marketing", "Ravi", "all fine but make spend 50k and also watch returns").endswith("? yes / no"))
        self.assertEqual(L.get(self.cfg, "amazon_ads.spend_cap", "cap", "Ravi")[0], 40000)  # nothing yet
        out = self.say(RAVI, "marketing", "Ravi", "yes", 2).split("\n")
        self.assertEqual(out[0], "Saved: spend alert at ₹50,000, from the next check. The rest stay as they are.")
        self.assertTrue(out[1].startswith("Let's set up a watch for returns."))
        self.assertEqual(L.get(self.cfg, "amazon_ads.spend_cap", "cap", "Ravi"), (50000.0, "confirmed"))
        self.assertEqual(L.get(self.cfg, "amazon_ads.bleeder", "min_spend", "Ravi"), (1000, "confirmed"))

    def test_all_fine(self):
        self.assertEqual(self.say(RAVI, "marketing", "Ravi", "all good"), "Saved: all the lines as they are.")
        self.assertEqual(L.get(self.cfg, "amazon_ads.bleeder", "min_spend", "Ravi"), (1000, "confirmed"))

    def test_keep_september_and_last_month(self):
        self.assertIn("compare with September", self.say(ASHA, "supply", "Asha", "keep september"))
        self.assertEqual(self.say(ASHA, "supply", "Asha", "use last month instead", 2),
                         "Saved: compare with the last 4 weeks, sale days left out, from the next check.")

    def test_rules_and_forget_in_plain_words(self):
        for i, sp in enumerate((1200, 1500, 1800)):
            from test_learn import ev
            r = ev(self.cfg, "amazon_ads.bleeder", f"b{i}", self.n, tv={"min_spend": sp}, agent="marketing")
            self.cfg.store.react("Ravi", "amazon_ads.bleeder", "stop", r, now=self.n)
        L.learn(self.cfg, "Ravi", self.n)
        out = self.say(RAVI, "marketing", "Ravi", "what have you learned about me?")
        self.assertIn("1. ", out)
        self.assertIn("Tell me if any of these is wrong and I'll drop it.", out)
        n_before = len(L.rules(self.cfg, "Ravi"))
        self.assertTrue(self.say(RAVI, "marketing", "Ravi", "stop doing that", 2).startswith("Forgotten"))
        self.assertEqual(len(L.rules(self.cfg, "Ravi")), n_before - 1)


if __name__ == "__main__":
    unittest.main()
