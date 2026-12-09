"""Around the clock (2026-12-09): watcher self-health, heartbeat and dead-man ping, catch-up after downtime."""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import health as HL  # noqa: E402
from proactive_harness.ops import Config, due_tick, post_tick, submit  # noqa: E402
from proactive_harness.scaffold import write_install  # noqa: E402
from proactive_harness.schedule import missed  # noqa: E402
from proactive_harness.sdk.runtime import run_watchers  # noqa: E402

UTC = timezone.utc
WATCHER = '''
from proactive_harness.sdk import watcher, Finding, Stale
MODE = {"m": "ok"}

@watcher("tech.shop_stock", every="0 * * * *")
def shop_stock(ctx):
    m = open(ctx.cfg._p("mode.txt")).read().strip()
    if m == "boom":
        raise RuntimeError("HTTP 500 from the shop API")
    if m == "stale":
        raise Stale("stock export not updated since 09:00")
    return []
'''


def install(**extra):
    d = tempfile.mkdtemp()
    write_install(d, owner="Sam", owner_id="U1", agents=["ops"], tz="UTC")
    c = json.load(open(os.path.join(d, "harness.json")))
    c["watchers"] = [{"file": "watchers/shop.py", "agent": "ops", "label": "Shop stock check"}]
    c["shadow_to"] = None
    c["ask_lines"] = False
    c.update(extra)
    json.dump(c, open(os.path.join(d, "harness.json"), "w"))
    t = json.load(open(os.path.join(d, "team.json")))
    t["people"][0].update(working_hours="00:00-23:59", working_days="mon-sun", quiet_hours="23:59-00:00")
    json.dump(t, open(os.path.join(d, "team.json"), "w"))
    open(os.path.join(d, "watchers", "shop.py"), "w").write(WATCHER)
    return d, Config(os.path.join(d, "harness.json"))


def mode(d, m):
    open(os.path.join(d, "mode.txt"), "w").write(m)


class Health(unittest.TestCase):
    def test_three_failures_one_ping_then_one_line_on_recovery(self):
        d, cfg = install()
        t0 = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)
        mode(d, "boom")
        for i in range(4):
            run_watchers(cfg, now=t0 + timedelta(hours=i))
        notes = [r["text"] for r in cfg.store.db.execute("SELECT text FROM outbox WHERE kind='notice'")]
        self.assertEqual(notes, ["Shop stock check has failed 3 times since 14:00: RuntimeError: HTTP 500 from the shop API"])
        cfg.store.db.execute("UPDATE outbox SET sent_at='x' WHERE kind='notice'")
        mode(d, "ok")
        run_watchers(cfg, now=t0 + timedelta(hours=5))
        notes = [r["text"] for r in cfg.store.db.execute("SELECT text FROM outbox WHERE kind='notice' ORDER BY id")]
        self.assertEqual(notes[-1], "Shop stock check works again (it failed 4 times in a row).")

    def test_a_quiet_source_counts_and_an_unsent_alert_is_dropped_on_recovery(self):
        d, cfg = install()
        t0 = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)
        mode(d, "stale")
        for i in range(3):
            run_watchers(cfg, now=t0 + timedelta(hours=i))
        row = cfg.store.db.execute("SELECT text FROM outbox WHERE kind='notice'").fetchone()
        self.assertIn("stale: stock export not updated since 09:00", row["text"])
        mode(d, "ok")
        run_watchers(cfg, now=t0 + timedelta(hours=3))  # recovered before the alert went out: nothing goes
        self.assertEqual(cfg.store.db.execute("SELECT COUNT(*) FROM outbox WHERE kind='notice' AND sent_at IS NULL").fetchone()[0], 0)


class Heartbeat(unittest.TestCase):
    def test_beat_records_and_pings_the_dead_man_url(self):
        d, cfg = install(heartbeat_url="https://hc.example/ping/abc")
        seen = []

        class R(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        out = HL.beat(cfg, datetime(2026, 12, 9, 3, 0, tzinfo=UTC), opener=lambda req, timeout=None: seen.append(req.full_url) or R(b""))
        self.assertEqual((out["deadman"], seen), (200, ["https://hc.example/ping/abc"]))
        self.assertEqual(HL.last_beat(cfg.store), "2026-12-09T03:00:00Z")
        bad = HL.beat(cfg, datetime(2026, 12, 9, 3, 1, tzinfo=UTC), opener=lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
        self.assertTrue(bad["deadman"].startswith("failed"))  # never raises

    def test_status_shows_last_tick_watchers_queue_and_errors(self):
        import contextlib
        from proactive_harness import cli
        d, cfg = install()
        mode(d, "boom")
        run_watchers(cfg, now=datetime(2026, 12, 9, 14, 0, tzinfo=UTC))
        HL.beat(cfg, datetime(2026, 12, 9, 14, 0, tzinfo=UTC))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["--config", os.path.join(d, "harness.json"), "status"])
        st = json.loads(out.getvalue())
        self.assertEqual(st["last_tick"], "2026-12-09T14:00:00Z")
        w = st["watchers"]["watchers/shop.py:shop_stock"]
        self.assertEqual(w["fails"], 1)
        self.assertIn("outbox_waiting", st)


class CatchUp(unittest.TestCase):
    def test_missed_schedule_runs_once_on_restart(self):
        d, cfg = install()
        mode(d, "ok")
        t0 = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
        run_watchers(cfg, now=t0, due_only=True)  # 10:00 on time
        self.assertEqual(run_watchers(cfg, now=t0 + timedelta(minutes=1), due_only=True), [])
        back = t0 + timedelta(hours=3, minutes=7)  # down from 10:01 to 13:07: 11:00, 12:00 and 13:00 were missed
        r = run_watchers(cfg, now=back, due_only=True)
        self.assertEqual([x.get("caught_up") for x in r], [True])
        self.assertEqual(run_watchers(cfg, now=back + timedelta(minutes=1), due_only=True), [])
        self.assertFalse(missed("0 * * * *", None, back))

    def test_reminders_that_came_due_while_down_go_as_one_message(self):
        d, cfg = install(min_gap_minutes=0)  # the per-tick pace on its own; spacing is in test_spacing.py
        s = cfg.store
        t0 = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
        refs = []
        for i in range(3):
            ref = s.add_event(cfg.team, seen_by="ops", kind="tech.stale_data", entity=f"e{i}", severity="amber", band="x", summary=f"item {i}", now=t0)["ref"]
            submit(cfg, ref=ref, decision="ping", what=f"Export {i} hasn't updated since 06:00.", why="It runs hourly.", do="Check its job", now=t0)
            s.db.execute("INSERT INTO timers(ref,kind,due) VALUES(?,?,?)", (ref, "snooze", (t0 + timedelta(hours=1, minutes=i)).isoformat().replace("+00:00", "Z")))
            refs.append(ref)

        class Chat:
            sent = []

            def open_dm(self, u):
                return "DM" + u

            def dm(self, u, text, mentions=True, attach=None, reply_to=None):
                self.sent.append(text)
                return "DM" + u, str(len(self.sent))
        c = Chat()
        post_tick(cfg, "ops", c, t0)
        self.assertEqual(len(c.sent), 2)  # never a flood: two per person per tick, the third waits its turn
        post_tick(cfg, "ops", c, t0 + timedelta(minutes=1))
        c.sent.clear()
        due_tick(cfg, "ops", t0 + timedelta(hours=5))  # the service was down from 10:00 to 14:00
        post_tick(cfg, "ops", c, t0 + timedelta(hours=5))
        self.assertEqual(len(c.sent), 1, c.sent)
        self.assertTrue(c.sent[0].endswith("While I was offline, these came due:\n1. Still open: Export 0 hasn't updated since 06:00.\n"
                                           "2. Still open: Export 1 hasn't updated since 06:00.\n3. Still open: Export 2 hasn't updated since 06:00."), c.sent[0])


if __name__ == "__main__":
    unittest.main()
