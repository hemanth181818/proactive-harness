"""Managers and the lookback: people name a manager (looped in after the reminders, and the fallback approver), a
manager's intro says who they'll hear about, a kinds row can tell others too in one team-channel post, and dated
findings older than watch_from are never alerted."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from proactive_harness import gateway as G  # noqa: E402
from proactive_harness.ops import SIGN_OFFS, due_tick, intro_text, post_tick, served, submit  # noqa: E402
from proactive_harness.sdk.findings import Finding, emit, fresh_start, recent, watch_from  # noqa: E402
from proactive_harness.team import Team, TeamError  # noqa: E402
from test_core import at  # noqa: E402
from test_ladder import Discord  # noqa: E402
from test_learn import ev, filled_cfg  # noqa: E402

NOW = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
CHANNEL = "300000000000000001"


class TeamShape(unittest.TestCase):
    def test_manager_reports_and_rows(self):
        cfg = filled_cfg()
        t = cfg.team
        self.assertEqual(t.manager_of(t.people["Asha"])["name"], "Owen")
        self.assertIsNone(t.manager_of(t.people["Owen"]))                 # nobody above him
        self.assertIsNone(t.manager_of(None))
        self.assertEqual(t.reports_of("Asha"), ["Paul", "Hugo"])
        self.assertEqual(t.row_for("supply.order_now")["owner"], "Asha")   # exact row
        self.assertEqual(t.row_for("dev.creatorhub_sync")["owner"], "Ray")  # the longest family wins over dev.*
        self.assertEqual(t.row_for("nothing.here"), {})

    def test_a_manager_or_escalate_also_outside_people_is_refused(self):
        base = {"people": [{"name": "Asha", "chat_id": "1"}], "kinds": {"x.*": {"agent": "a", "owner": "Asha"}}}
        with self.assertRaisesRegex(TeamError, "manager 'Leo' is not in people"):
            Team(json.loads(json.dumps(base).replace('"chat_id": "1"', '"chat_id": "1", "manager": "Leo"')))
        bad = json.loads(json.dumps(base))
        bad["kinds"]["x.*"]["escalate_also"] = ["Tara"]
        with self.assertRaisesRegex(TeamError, "escalate_also 'Tara' is not in people"):
            Team(bad)


class ManagerIntros(unittest.TestCase):
    def test_a_managers_line_goes_in_one_intro_only(self):
        from proactive_harness.ops import manager_agent
        cfg = filled_cfg()
        self.assertEqual(manager_agent(cfg, "Owen"), "supply")            # most of his reports' areas are on supply
        self.assertEqual(manager_agent(cfg, "Asha"), "finance")           # Paul and Hugo are both on finance
        self.assertIsNone(manager_agent(cfg, "Mina"))                     # nobody reports to her
        t = intro_text(cfg, "supply", "Owen")                             # owns an area there, so "And if"
        self.assertTrue(t.startswith("Hi Owen, Supply here. I'll keep an eye on ops and message you when something there needs you. "
                                     "And if Asha, Cole, Leo, Pia, Ravi or Tara haven't picked something up after a few reminders, "
                                     "I'll let you know. "), t)
        self.assertTrue(t.endswith(SIGN_OFFS))
        self.assertEqual(intro_text(cfg, "finance", "Owen"), "")          # nothing of his on finance: no intro
        self.assertEqual(intro_text(cfg, "marketing", "Owen"), "")
        self.assertIn("And if Hugo or Paul haven't picked something up after a few reminders, I'll let you know.",
                      intro_text(cfg, "finance", "Asha"))
        self.assertNotIn("let you know", intro_text(cfg, "supply", "Asha"))   # the manager line goes in one intro only
        self.assertIn("And if Ray hasn't picked something up", intro_text(cfg, "tech", "Tara"))
        self.assertNotIn("let you know", intro_text(cfg, "marketing", "Mina"))  # not a manager

    def test_a_pure_manager_gets_the_line_without_an_area(self):
        cfg = filled_cfg()
        cfg.team.kinds.pop("ops.carryover")
        t = intro_text(cfg, "supply", "Owen")
        self.assertTrue(t.startswith("Hi Owen, Supply here. If Asha, Cole, Leo, Pia, Ravi or Tara haven't picked something up "
                                     "after a few reminders, I'll let you know. "), t)


class ManagerApproves(unittest.TestCase):
    def test_each_approvers_manager_stands_in_and_nobody_else(self):
        cfg = filled_cfg()
        cfg.store.set_switch("writes", "on", "test")
        table = {"finance.claim.raise": {"system": "finance", "mode": "go", "approvers": ["Paul"], "via": "local"}}
        a = {"type": "finance.claim.raise", "params": {"id": "CL1"}}
        chk = lambda who: G.check(cfg.store, cfg.team, table, ref="F1", action=a, approver_chat=cfg.team.people[who]["chat_id"], now=at(9, 12))
        self.assertEqual(chk("Paul")["via"], "local")
        self.assertEqual(chk("Asha")["via"], "local")                    # Paul's manager
        with self.assertRaisesRegex(G.GatewayError, "needs a go from Paul"):
            chk("Owen")                                                   # may approve claims, but isn't Paul's manager


def finding(entity, dated=None, kind="creators.ship_pending"):
    return Finding(kind=kind, entity=entity, severity="amber", band="late", band_rank=1, summary="s", what=f"{entity} is late.",
                   why="w.", do="Ship it today", dated=dated)


class Lookback(unittest.TestCase):
    def test_old_dated_items_are_never_alerted_and_state_findings_are_untouched(self):
        cfg = filled_cfg()
        old = finding("d:1", NOW - timedelta(days=312))
        new = finding("d:2", NOW - timedelta(hours=70))
        po = finding("po:1", date(2026, 9, 14))
        cover = finding("sku:1")                                          # a state finding: no date
        self.assertEqual(watch_from(cfg, NOW), NOW - timedelta(hours=72))   # default: the last 72 hours
        self.assertEqual([f.entity for f in recent(cfg, [old, new, po, cover], NOW)], ["d:2", "sku:1"])
        cfg.raw["lookback_hours"] = 24
        self.assertEqual([f.entity for f in recent(cfg, [old, new, po, cover], NOW)], ["sku:1"])
        cfg.raw["watch_from"] = "2026-09-01"                              # an explicit date wins over lookback_hours
        self.assertEqual([f.entity for f in recent(cfg, [old, new, po, cover], NOW)], ["d:2", "po:1", "sku:1"])
        cfg.store.set_switch("watch_from", (NOW - timedelta(hours=1)).isoformat(), "test")   # go-live stored it: wins
        self.assertEqual([f.entity for f in recent(cfg, [old, new, po, cover], NOW)], ["sku:1"])

    def test_emit_drops_old_dated_findings_and_records_the_date(self):
        cfg, st = filled_cfg(), tempfile.mkdtemp()
        r = emit(cfg, "supply", "supply.order_now", [finding("a", NOW - timedelta(days=30), "supply.order_now"),
                                                    finding("b", NOW - timedelta(hours=2), "supply.order_now")],
                 state_dir=st, now=NOW)
        self.assertEqual((r["found"], len(r["new"])), (1, 1))
        e = cfg.store.event(r["new"][0])
        self.assertEqual(e["entity"], "b")
        self.assertEqual(json.loads(e["numbers"])["dated"], (NOW - timedelta(hours=2)).isoformat())


class FreshStart(unittest.TestCase):
    def test_dated_items_dropped_state_items_kept_watch_from_stored(self):
        cfg, st = filled_cfg(), tempfile.mkdtemp()
        emit(cfg, "supply", "supply.order_now", [finding("dated", NOW - timedelta(hours=5), "supply.order_now"),
                                                 finding("state", None, "supply.order_now")], state_dir=st, now=NOW)
        refs = {r["entity"]: r["ref"] for r in cfg.store.db.execute("SELECT entity, ref FROM events")}
        cfg.store.db.execute("UPDATE events SET status='posted'")
        self.assertTrue(os.path.exists(os.path.join(st, "supply.order_now.json")))
        cfg.raw["watch_from"] = "2026-12-01T00:00:00+05:30"
        r = fresh_start(cfg, NOW, state_dir=st)
        self.assertEqual((r["dropped"], r["state_cleared"]), (1, ["supply.order_now"]))
        self.assertEqual({k: cfg.store.event(v)["status"] for k, v in refs.items()}, {"dated": "dropped", "state": "posted"})
        self.assertEqual(cfg.store.switch("watch_from", ""), "2026-12-01T00:00:00+05:30")
        cfg.raw.pop("watch_from")
        fresh_start(cfg, NOW, state_dir=st)
        self.assertEqual(cfg.store.switch("watch_from", ""), (NOW - timedelta(hours=72)).isoformat())


class ChannelEscalation(unittest.TestCase):
    """A kinds row with escalate_also: the escalation is one team-channel post tagging the manager and those people."""

    def setUp(self):
        self.cfg = filled_cfg(team_channel_id=CHANNEL, team_channel_name="team")
        self.cfg.team.kinds["creators.ship_pending"] = {"agent": "supply", "owner": "Wes", "area": "creator shipments",
                                                        "escalate_also": ["Ray"], "escalate_after_reminders": 1}

    def ping(self, n):
        ref = ev(self.cfg, "creators.ship_pending", "ship:1", n, agent="supply")
        comp = {"deadline": True, "remind": "Creator A's product, approved 26 hours ago, isn't shipped. Ship it today?",
                "esc": "Creator A's product was approved 26 hours ago and {owner} hasn't shipped it yet."}
        self.cfg.store.db.execute("UPDATE events SET numbers=? WHERE ref=?", (json.dumps({"compose": comp}), ref))
        self.assertTrue(submit(self.cfg, ref=ref, decision="ping", what="Creator A's product was approved 26 hours ago and hasn't shipped yet.",
                               why="It usually ships 2 days after the request.", do="Ship it today", now=n)["ok"])
        return ref

    def test_one_reminder_then_one_channel_post_tagging_the_manager_and_the_others(self):
        d, n = Discord(), at(8, 11)
        self.ping(n)
        post_tick(self.cfg, "supply", d, n)
        sent = lambda when: (due_tick(self.cfg, "supply", when), post_tick(self.cfg, "supply", d, when))[1]
        before = len(d.sent)
        sent(at(8, 16, 5))                                               # one reminder, 5 working hours on
        self.assertEqual([x[1] for x in d.sent[before:]], ["From this morning (11:00 am): Creator A's product, approved 26 hours ago, isn't shipped. Ship it today?"])
        before = len(d.sent)
        sent(at(9, 10, 5))                                               # next touch: Ravi (her manager) and Ray together
        new = d.sent[before:]
        chan = [x for x in new if x[0] == CHANNEL]
        ravi, ray = self.cfg.team.people["Ravi"]["chat_id"], self.cfg.team.people["Ray"]["chat_id"]
        self.assertEqual([x[1] for x in chan], [f"<@{ravi}> <@{ray}> Ravi, Ray: Creator A's product was approved 26 hours ago and Wes hasn't shipped it yet."])
        self.assertTrue(any(x[1] == "I've looped in Ravi and Ray." for x in new))
        self.assertFalse(any(x[0] == "DM" + ravi for x in new))          # no separate DM to the manager

    def test_shadow_labels_it_as_a_channel_post(self):
        self.cfg.shadow_to = self.cfg.team.people["Tara"]["chat_id"]
        d, n = Discord(), at(8, 11)
        self.ping(n)
        for when in (n, at(8, 16, 5), at(9, 10, 5)):
            due_tick(self.cfg, "supply", when)
            post_tick(self.cfg, "supply", d, when)
        self.assertTrue(any(x[1].startswith("[test → would post in #team, tagging Ravi, Ray]\n") for x in d.sent), [x[1] for x in d.sent])


if __name__ == "__main__":
    unittest.main()
