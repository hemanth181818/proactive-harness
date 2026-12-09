"""The five personal examples (calendar, bills, deliveries, price watch, inbox) are one-person installs. Each loads,
finds something in its bundled sample data in dry mode, and every finding renders as a 3-line message that passes
the composer's checks. Writes are off, every action row hands over steps, and no finding carries a gateway action."""
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from proactive_harness import compose as C  # noqa: E402
from proactive_harness import learn as L  # noqa: E402
from proactive_harness.ops import Config  # noqa: E402
from proactive_harness.sdk.runtime import Context, run_watchers, specs  # noqa: E402
from proactive_harness.timeutil import utcnow  # noqa: E402

EXAMPLES = ("personal-calendar", "personal-bills", "personal-deliveries", "personal-price-watch", "personal-inbox")


class PersonalExamples(unittest.TestCase):
    def setUp(self):
        self._saved = (C.CUR, C.TZ, C._VISIBLE_REF, C._LABELS)  # Config() reconfigures the composer globally
        self.tmp = tempfile.mkdtemp()
        self.cfgs = []

    def tearDown(self):
        C.CUR, C.TZ, C._VISIBLE_REF, C._LABELS = self._saved
        for c in self.cfgs:
            c.store.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _install(self, name: str, tag: str = "") -> Config:
        """A throwaway copy of the example, so the ledger it creates never lands in the repo."""
        d = os.path.join(self.tmp, name + tag)
        shutil.copytree(os.path.join(ROOT, "examples", name), d,
                        ignore=shutil.ignore_patterns("ledger.db*", "state", "logs", "__pycache__"))
        cfg = Config(os.path.join(d, "harness.json"))
        self.cfgs.append(cfg)
        return cfg

    def test_each_example_is_one_person_with_no_manager(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                with open(os.path.join(ROOT, "examples", name, "harness.json"), encoding="utf-8") as f:
                    raw = json.load(f)
                with open(os.path.join(ROOT, "examples", name, "team.json"), encoding="utf-8") as f:
                    team = json.load(f)
                self.assertIs(raw.get("solo"), True, name)
                self.assertTrue(raw.get("shadow_to"), name)
                self.assertEqual(len(team["people"]), 1, name)
                self.assertNotIn("manager", team["people"][0], name)
                self.assertNotIn("escalate_to", team, name)
                for kind, row in team["kinds"].items():
                    self.assertNotIn("escalate_also", row, f"{name}: {kind}")
                    self.assertEqual(row["owner"], team["people"][0]["name"], f"{name}: {kind}")

    def test_each_example_finds_something_and_renders(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                cfg = self._install(name)
                res = run_watchers(cfg, dry=True)
                self.assertTrue(res, f"{name}: no watchers ran")
                for r in res:
                    self.assertNotIn("skipped", r, f"{name}: {r.get('skipped')}")
                self.assertGreaterEqual(sum(r["found"] for r in res), 1, name)
                shown = [x for r in res for x in r["new"] + r["changed"]]
                self.assertGreaterEqual(len(shown), 1, name)
                letter = next(iter(cfg.agents.values()))["ref_prefix"]
                for x in shown:
                    text = C.render(owner_id="300000000000000009", what=x["what"], why=x["why"] or None,
                                    do=x["do"] or None, ref=f"{letter}101")
                    C.check(text)
                    lines = text.split("\n")
                    self.assertEqual(len(lines), 3, text)
                    self.assertIn("you", lines[0].lower(), f"line 1 speaks to the person: {text}")
                    self.assertTrue(lines[1].startswith("Why: "), text)
                    self.assertTrue(lines[2].startswith("Do: "), text)
                    for banned in ("owner", "team", "business"):
                        self.assertNotIn(banned, text.lower(), text)
                self.assertEqual(cfg.store.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)

    def test_the_same_answer_every_day(self):
        """The examples fix "now" in harness.json, so two runs a year apart find the same things."""
        from datetime import timedelta
        for name in EXAMPLES:
            with self.subTest(example=name):
                a = run_watchers(self._install(name, "-a"), dry=True)
                b = run_watchers(self._install(name, "-b"), now=utcnow() + timedelta(days=365), dry=True)
                self.assertEqual([[x["what"] for x in r["new"]] for r in a], [[x["what"] for x in r["new"]] for r in b])

    def test_findings_carry_no_gateway_action_and_hand_over_steps(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                cfg = self._install(name)
                state = os.path.join(cfg.base, "state")
                n = 0
                for sp in specs(cfg):
                    for f in sp["fn"](Context(cfg, sp["agent"], sp["kind"], utcnow(), state)) or []:
                        n += 1
                        self.assertIsNone(f.action, f"{name}: {f.entity}")
                        self.assertTrue(f.steps, f"{name}: {f.entity}")
                        self.assertLessEqual(len(f.steps.split("\n")), 4, f.steps)
                self.assertGreaterEqual(n, 1, name)

    def test_writes_are_off_and_every_action_row_hands_over_steps(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                cfg = self._install(name)
                self.assertEqual(cfg.store.switch("writes", "off"), "off")
                self.assertTrue(cfg.shadow_to)
                self.assertTrue(cfg.actions)
                for t, row in cfg.actions.items():
                    self.assertEqual(row.get("via"), "steps", f"{name}: {t}")

    def test_each_example_has_a_clean_calibration_message(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                cfg = self._install(name)
                for agent in cfg.agents:
                    for person in L.agent_people(cfg, agent):
                        text = L.calibration_text(cfg, agent, person)
                        self.assertEqual(L.check_plain(text), [], text)


if __name__ == "__main__":
    unittest.main()
