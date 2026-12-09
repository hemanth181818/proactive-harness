"""CLI, init, service and Hermes connect: what a new user runs first. No network, nothing outside a temp dir."""
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import cli, hermes, service  # noqa: E402
from proactive_harness.ops import Config  # noqa: E402


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc = cli.main(list(argv))
    return rc, out.getvalue()


class Init(unittest.TestCase):
    def setUp(self):
        self.d = os.path.join(tempfile.mkdtemp(), "ph")
        rc, out = run("init", self.d, "--chat", "slack", "--owner", "Sam", "--owner-id", "U1", "--agent", "ops", "--yes")
        self.assertEqual(rc, 0, out)
        self.cfg_path = os.path.join(self.d, "harness.json")

    def test_writes_a_working_install_in_shadow_mode_with_writes_off(self):
        cfg = Config(self.cfg_path)
        self.assertEqual((cfg.shadow_to, cfg.store.switch("writes", "off"), cfg.raw["chat"]["platform"]), ("U1", "off", "slack"))
        mode = stat.S_IMODE(os.stat(os.path.join(self.d, "secrets.env")).st_mode)
        if os.name != "nt":
            self.assertEqual(mode, 0o600)
        self.assertIn("SLACK_BOT_TOKEN=\n", open(os.path.join(self.d, "secrets.env")).read())
        rc, out = run("--config", self.cfg_path, "watch", "--dry")
        self.assertEqual(rc, 0)
        self.assertIsInstance(json.loads(out), list)

    def test_init_twice_keeps_edits(self):
        p = os.path.join(self.d, "team.json")
        t = json.load(open(p)); t["people"][0]["daily_cap"] = 9; json.dump(t, open(p, "w"))
        run("init", self.d, "--yes")
        self.assertEqual(json.load(open(p))["people"][0]["daily_cap"], 9)

    def test_selftest_reports_the_missing_token_by_name(self):
        rc, out = run("--config", self.cfg_path, "selftest")
        self.assertEqual(rc, 1)
        self.assertIn("chat token MISSING (SLACK_BOT_TOKEN)", out)

    def test_switch_kill_status(self):
        self.assertEqual(run("--config", self.cfg_path, "switch", "writes", "on")[1].strip(), "writes=on")
        run("--config", self.cfg_path, "kill", "all")
        st = json.loads(run("--config", self.cfg_path, "status")[1])
        self.assertEqual((st["writes"], st["all"], st["shadow"]), ("on", "off", True))

    def test_service_and_hermes_dry_runs_touch_nothing(self):
        for plat in ("linux", "darwin", "win32"):
            path, content = service.unit(self.cfg_path, plat, python="/usr/bin/python3")
            self.assertIn("serve", content)
            self.assertIn(os.path.abspath(self.cfg_path), content)
        home = tempfile.mkdtemp()
        lines = []
        self.assertEqual(hermes.connect(self.cfg_path, "ops", dry_run=True, home=home, out=lines.append), 0)
        self.assertTrue(any("mcp add proactive-harness" in l for l in lines))
        self.assertEqual(os.listdir(home), [])

    def test_hermes_connect_installs_the_skill_and_points_at_the_profile_env(self):
        home = tempfile.mkdtemp()
        calls = []
        hermes.connect(self.cfg_path, "ops", home=home, run=lambda cmd, **k: calls.append(cmd) or type("R", (), {"returncode": 0})(), out=lambda *_: None)
        skill = os.path.join(home, "profiles", "ops", "skills", "proactive-harness", "SKILL.md")
        body = open(skill).read()
        self.assertIn("`context`", body)                 # the agent answers, with the harness's facts
        self.assertNotIn("[SILENT]", body)               # nothing tells the agent to stay quiet
        c = json.load(open(self.cfg_path))
        self.assertEqual(c["agents"]["ops"]["env_file"], os.path.join(home, "profiles", "ops", ".env"))
        self.assertEqual(c["read_replies"], "agent")


class Misc(unittest.TestCase):
    def test_version_and_missing_config(self):
        self.assertEqual(run("version")[1].strip(), "proactive-harness 0.1.0")
        self.assertEqual(run("--config", "/nonexistent/harness.json", "status")[0], 2)


if __name__ == "__main__":
    unittest.main()


class Validate(unittest.TestCase):
    def test_validate_only_reaches_the_platform_with_the_flag_and_changes_nothing(self):
        from test_ads_writes import FakeMetaHTTP
        from proactive_harness import adapters as A
        d = os.path.join(tempfile.mkdtemp(), "ph")
        run("init", d, "--owner", "Sam", "--owner-id", "U1", "--yes")
        cfg = Config(os.path.join(d, "harness.json"))
        fake = FakeMetaHTTP()
        ads = {"meta": A.Meta("t", ["111"], opener=fake, validate_only=True)}
        a = cli.build_parser().parse_args(["validate", "meta.adset.budget", "AS1", "11000"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.cmd_validate(cfg, a, adapters=ads)
        self.assertEqual(rc, 0)
        self.assertIn("valid: meta.adset.budget on 'Prospecting Keyboards' would be accepted (nothing changed)", out.getvalue())
        self.assertEqual(fake.posts[-1]["execution_options"], '["validate_only"]')
        self.assertEqual(fake.objs["AS1"]["daily_budget"], "1200000")
        self.assertEqual(run("--config", os.path.join(d, "harness.json"), "validate", "amazon_ads.campaign.budget", "C1", "900")[0], 1)
