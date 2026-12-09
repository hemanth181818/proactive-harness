"""The three SDK examples (shopify-stock, ads-no-orders, stale-data) load, find something in their bundled sample
data in dry mode, and every finding renders as a 3-line message that passes the composer's checks."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from proactive_harness import compose as C  # noqa: E402
from proactive_harness import learn as L  # noqa: E402
from proactive_harness.ops import Config  # noqa: E402
from proactive_harness.sdk.runtime import run_watchers  # noqa: E402

EXAMPLES = ("shopify-stock", "ads-no-orders", "stale-data")


class ExampleWatchers(unittest.TestCase):
    def setUp(self):
        self._saved = (C.CUR, C.TZ, C._VISIBLE_REF, C._LABELS)  # Config() reconfigures the composer globally
        self.tmp = tempfile.mkdtemp()
        self.cfgs = []

    def tearDown(self):
        C.CUR, C.TZ, C._VISIBLE_REF, C._LABELS = self._saved
        for c in self.cfgs:
            c.store.db.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _install(self, name: str) -> Config:
        """A throwaway copy of the example, so the ledger it creates never lands in the repo."""
        d = os.path.join(self.tmp, name)
        shutil.copytree(os.path.join(ROOT, "examples", name), d,
                        ignore=shutil.ignore_patterns("ledger.db*", "state", "logs", "__pycache__"))
        p = os.path.join(d, "harness.json")
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
        for w in raw.get("watchers", []):
            if w.get("run", "").startswith("python3 "):  # the interpreter running the tests, on any OS
                w["run"] = f'"{sys.executable}" ' + w["run"][len("python3 "):] if os.name == "nt" else \
                    f"{sys.executable} " + w["run"][len("python3 "):]
        with open(p, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        cfg = Config(p)
        self.cfgs.append(cfg)
        return cfg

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
                    text = C.render(owner_id="100000000000000009", what=x["what"], why=x["why"] or None,
                                    do=x["do"] or None, ref=f"{letter}101")
                    C.check(text)
                    self.assertLessEqual(len(text.split("\n")), 3)
                    self.assertTrue(text.split("\n")[1].startswith("Why: "), text)
                    self.assertTrue(text.split("\n")[2].startswith("Do: "), text)
                # nothing was recorded in dry mode
                self.assertEqual(cfg.store.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)

    def test_each_example_has_a_clean_calibration_message(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                cfg = self._install(name)
                for agent in cfg.agents:
                    for person in L.agent_people(cfg, agent):
                        text = L.calibration_text(cfg, agent, person)
                        self.assertEqual(L.check_plain(text), [], text)

    def test_writes_are_off_and_every_action_row_hands_over_steps(self):
        for name in EXAMPLES:
            with self.subTest(example=name):
                cfg = self._install(name)
                self.assertEqual(cfg.store.switch("writes", "off"), "off")
                self.assertTrue(cfg.shadow_to)
                self.assertTrue(cfg.actions)
                for t, row in cfg.actions.items():
                    self.assertEqual(row.get("via"), "steps", f"{name}: {t}")


def _freshness_module():
    p = os.path.join(ROOT, "examples", "stale-data", "watchers", "freshness.py")
    spec = importlib.util.spec_from_file_location("example_freshness_for_tests", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TimeAwareFreshness(unittest.TestCase):
    """A source that lands after a set hour is not stale before then."""

    def setUp(self):
        self.f = _freshness_module()
        self.tz = timezone(timedelta(hours=-5))
        self.src = {"name": "orders table", "lands_after": "06:00", "grace_hours": 3}
        self.yesterday_load = datetime(2026, 12, 8, 6, 40, tzinfo=self.tz)

    def test_yesterdays_load_is_fresh_before_todays_is_due(self):
        self.assertIsNone(self.f.check(self.src, self.yesterday_load, datetime(2026, 12, 9, 8, 59, tzinfo=self.tz)))

    def test_late_once_the_grace_has_passed(self):
        late = self.f.check(self.src, self.yesterday_load, datetime(2026, 12, 9, 9, 1, tzinfo=self.tz))
        self.assertIsNotNone(late)
        self.assertFalse(late["red"])
        self.assertEqual(late["due_by"].strftime("%H:%M"), "09:00")

    def test_todays_load_clears_it(self):
        self.assertIsNone(self.f.check(self.src, datetime(2026, 12, 9, 6, 30, tzinfo=self.tz),
                                       datetime(2026, 12, 9, 12, 0, tzinfo=self.tz)))

    def test_two_missed_loads_are_red(self):
        late = self.f.check(self.src, datetime(2026, 12, 7, 6, 30, tzinfo=self.tz), datetime(2026, 12, 9, 10, 0, tzinfo=self.tz))
        self.assertTrue(late["red"])

    def test_rolling_source(self):
        src = {"name": "ad spend table", "every_hours": 6}
        now = datetime(2026, 12, 9, 12, 0, tzinfo=self.tz)
        self.assertIsNone(self.f.check(src, now - timedelta(hours=5), now))
        self.assertFalse(self.f.check(src, now - timedelta(hours=7), now)["red"])
        self.assertTrue(self.f.check(src, None, now)["red"])


if __name__ == "__main__":
    unittest.main()
