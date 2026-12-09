"""Offline tests: composer limits, reply grammar and times, owners and dedupe, the thread flow end to end with a
fake Discord, snooze re-pings, escalation, follow-ups, the gateway's limits and idempotency.

Run: python -m unittest discover -s tests   (from the repo root)
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))

from proactive_harness import compose as C  # noqa: E402
from proactive_harness import gateway as G  # noqa: E402
from proactive_harness.ops import Config, digest_tick, due_tick, post_tick, process_threads, submit  # noqa: E402
from proactive_harness.replies import parse  # noqa: E402
from proactive_harness.timeutil import Hours  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
A_ID, B_ID, H_ID, X_ID = "111111111111111111", "222222222222222222", "333333333333333333", "999999999999999999"

TEAM = {
    "people": [
        {"name": "Asha", "discord_id": A_ID, "tz": "+05:30", "working_hours": "10:00-19:00", "working_days": "mon-sat",
         "quiet_hours": "22:00-08:00", "daily_cap": 3, "manager": "Tara",
         "approves": {"meta.adset.budget": {"max_change_pct": 20}, "meta.ad.pause": {}}},
        {"name": "Bala", "discord_id": B_ID, "tz": "+05:30", "manager": "Tara", "approves": {"supply.po.draft": {}}},
        {"name": "Tara", "discord_id": H_ID, "tz": "+05:30", "approves": {"*": {}, "finance.payment": {"max_amount": 50000}}},
    ],
    "kinds": {
        "meta.roas_drop": {"agent": "marketing", "owner": "Asha"},
        "meta.*": {"agent": "marketing", "owner": "Asha"},
        "stock.out": {"agent": "supply", "owner": "Bala"},
        "meta.spend_on_oos": {"agent": "marketing", "owner": "Asha", "angle_of": "stock.out"},
        "finance.payout_gap": {"agent": "finance", "owner": "Tara"},
    },
    "escalate_to": "Tara",
    "unanswered_red_hours": 2,
}
ACTIONS = {
    "meta.adset.budget": {"system": "meta", "mode": "go", "max_change_pct": 20, "undo": True, "via": "local"},
    "meta.ad.pause": {"system": "meta", "mode": "go", "undo": True, "via": "local"},
    "finance.payment": {"system": "finance", "mode": "named_go", "via": "steps"},
}


def at(day, hh, mm=0):  # 2026-12-07 is a Monday
    return datetime(2026, 12, day, hh, mm, tzinfo=IST).astimezone(timezone.utc)


class FakeDiscord:
    def __init__(self):
        self.n = 1000
        self.messages = {}  # channel/thread -> list of dicts (oldest first)
        self.posted = []

    def _id(self):
        self.n += 1
        return str(self.n)

    def post(self, channel, text):
        mid = self._id()
        self.messages.setdefault(channel, []).append({"id": mid, "author_id": "bot", "bot": True, "content": text})
        self.posted.append((channel, text))
        return mid

    def start_thread(self, channel, mid, name):
        return "T" + mid

    def post_in_thread(self, tid, text):
        return self.post(tid, text)

    def say(self, tid, author, text):
        self.messages.setdefault(tid, []).append({"id": self._id(), "author_id": author, "bot": False, "content": text})

    def dm(self, user_id, text):
        ch = "DM" + str(user_id)
        return ch, self.post(ch, text)

    def latest(self, tid, limit=15):
        return list(reversed(self.messages.get(tid, [])))[:limit]


class FakeMeta:
    def __init__(self):
        self.state = {"AS1": {"name": "Ad set B", "status": "ACTIVE", "daily_budget": 12000.0}}
        self.writes = 0

    def read(self, a):
        return dict(self.state[a["params"]["id"]])

    def write(self, a):
        self.writes += 1
        p = a["params"]
        if a["type"] == "meta.adset.budget":
            self.state[p["id"]]["daily_budget"] = float(p["to"])
        return "req1"

    def landed(self, a, after):
        return abs(after["daily_budget"] - float(a["params"]["to"])) < 1

    def describe(self, a, after):
        return f"Meta shows {after['name']} at ₹{after['daily_budget']:,.0f}/day."


def make_cfg():
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "team.md"), "w") as f:
        f.write("# Team\n\n```json team\n" + json.dumps(TEAM) + "\n```\n")
    json.dump(ACTIONS, open(os.path.join(d, "actions.json"), "w"))
    json.dump({"db": "ops.db", "team_md": "team.md", "actions": "actions.json", "tz": "Asia/Kolkata", "currency": "₹",
               "agents": {"marketing": {"ping_channel_id": "C1", "digest_at": "09:30"}, "supply": {"ping_channel_id": "C2"}}},
              open(os.path.join(d, "proactive-harness.json"), "w"))
    return Config(os.path.join(d, "proactive-harness.json"))


class Composer(unittest.TestCase):
    def setUp(self):
        C.configure(ref_letters="KSFDX")  # this suite's ref letters (another test's install may have narrowed them)

    def test_good_three_lines(self):
        t = C.render(owner_id=A_ID, what="ROAS on Mouse A fell 3.1 → 1.9 since Fri, spend flat.",
                     why="CTR held at 1.4%; add-to-cart rate halved after the price change Thu.",
                     do="Move ₹4,000/day from Mouse A to Keyboard H until the price is fixed", ref="K142")
        self.assertEqual(len(t.split("\n")), 3)
        self.assertTrue(t.endswith("until the price is fixed."))  # line 3 is just the change (2026-12-09)
        self.assertNotIn("K142", t)  # refs are internal (2026-12-08): never in visible text
        with self.assertRaises(C.ComposeError):
            C.check(t + " · K142", ref="K142")

    def test_rejects_slop(self):
        bad = ["## Update\nROAS fell", "**ROAS** fell 3.1 to 1.9 · K1", "I hope you're well, ROAS fell 3.1 · K1",
               "- ROAS fell 3.1 · K1", "a\nb\nc\nd · K1", "ROAS fell a lot · K1", "ROAS fell 3.1 — bad · K1"]
        for b in bad:
            with self.assertRaises(C.ComposeError, msg=b):
                C.check(b, ref="K1")

    def test_header_after_tag(self):
        with self.assertRaises(C.ComposeError):
            C.render(owner_id=A_ID, what="## ROAS fell 3.1 → 1.9", why=None, do=None, ref="K1")

    def test_one_owner_and_no_repeat(self):
        with self.assertRaises(C.ComposeError):
            C.check(f"<@{A_ID}> <@{B_ID}> spend ₹12,000 · K1", ref="K1")
        with self.assertRaises(C.ComposeError):
            C.check(f"<@{A_ID}> spend ₹12,000 today\nWhy: ₹12,000 is high\nDo: cut it. go / later / why · K1", ref="K1")

    def test_digest_ends(self):
        t = C.digest(A_ID, [("Keyboard H ROAS 4.0 this week (usual 2.6)", "K150")])
        self.assertTrue(t.endswith("\n1. Keyboard H ROAS 4.0 this week (usual 2.6)"))  # no footer (2026-12-08)
        self.assertNotIn("That's all", t)


class Replies(unittest.TestCase):
    h = Hours({"tz": "+05:30", "working_hours": "10:00-19:00", "working_days": "mon-sat", "quiet_hours": "22:00-08:00"})

    def test_grammar(self):
        n = at(7, 12)
        self.assertEqual(parse("go", now=n, hours=self.h).kind, "go")
        self.assertEqual(parse("Go K142", now=n, hours=self.h).kind, "go")
        self.assertEqual(parse("👍", now=n, hours=self.h).kind, "go")
        self.assertEqual(parse("why?", now=n, hours=self.h).kind, "why")
        self.assertEqual(parse("stop these", now=n, hours=self.h).kind, "stop_kind")
        self.assertEqual(parse("can you make it 15%", now=n, hours=self.h).kind, "text")

    def test_later_times(self):
        self.assertEqual(parse("later", now=at(7, 12), hours=self.h).until, at(7, 16))
        self.assertEqual(parse("later", now=at(7, 17), hours=self.h).until, at(8, 12))  # 2h today + 2h tomorrow
        self.assertEqual(parse("later 2h", now=at(7, 21), hours=self.h).until, at(8, 8))  # 23:00 is quiet
        self.assertEqual(parse("later tomorrow", now=at(7, 12), hours=self.h).until, at(8, 10))
        self.assertEqual(parse("later mon", now=at(9, 12), hours=self.h).until, at(14, 10))
        self.assertEqual(parse("later", now=at(12, 18), hours=self.h).until, at(14, 13))  # Sat 18:00 → Mon (Sun off)


class Overnight(unittest.TestCase):
    h = Hours({"tz": "+05:30", "working_hours": "10:00-02:00", "working_days": "mon-sat", "quiet_hours": "02:00-10:00"})

    def test_working_past_midnight(self):
        self.assertTrue(self.h.working(at(8, 1, 30)))   # Tue 01:30 is inside Monday's window
        self.assertFalse(self.h.working(at(8, 3)))
        self.assertEqual(self.h.add_working(at(8, 0, 30), timedelta(hours=4)), at(8, 12, 30))  # 1.5h left, then 2.5h from 10:00
        self.assertEqual(parse("later", now=at(7, 23), hours=self.h).until, at(8, 11))  # 3h to 02:00, 1h from 10:00


class Flow(unittest.TestCase):
    def setUp(self):
        self.cfg = make_cfg()
        self.d = FakeDiscord()
        self.meta = FakeMeta()

    def ev(self, now, value=1.9, band="1.5-2", sev="amber"):
        return self.cfg.store.add_event(self.cfg.team, seen_by="marketing", kind="meta.roas_drop", entity="campaign:mousea",
                                        severity=sev, band=band, summary=f"ROAS {value} vs 7d 3.1", metric="roas",
                                        value=value, direction="down_bad", now=now)

    def test_dedupe_and_owner(self):
        r1 = self.ev(at(7, 11))
        r2 = self.ev(at(7, 11, 15), value=1.85)
        self.assertEqual(r1["result"], "new")
        self.assertEqual(r2["result"], "same")
        self.assertEqual(r1["ref"], r2["ref"])
        self.assertEqual(self.cfg.store.pending("marketing")[0]["owner"], "Asha")

    def test_one_ping_two_angles(self):
        s = self.cfg.store
        a = s.add_event(self.cfg.team, seen_by="supply", kind="stock.out", entity="product:mousea", severity="red", band="out", summary="Mouse A out of stock on Shopify")
        b = s.add_event(self.cfg.team, seen_by="marketing", kind="meta.spend_on_oos", entity="product:mousea", severity="red", band="x", summary="ads on this product: ₹6,200/day")
        self.assertEqual(b["result"], "angle")
        self.assertEqual(b["ref"], a["ref"])
        self.assertEqual(s.pending("marketing"), [])
        self.assertIn("ads on this product", s.pending("supply")[0]["other_angles"][0])

    def ping(self, now):
        ref = self.ev(now)["ref"]
        r = submit(self.cfg, ref=ref, decision="ping", what="ROAS on Mouse A fell 3.1 → 1.9 since Fri, spend flat.",
                   why="Add-to-cart rate halved after Thursday's price change.", do="Cut Ad set B budget ₹12,000 → ₹10,000/day",
                   action={"type": "meta.adset.budget", "label": "Ad set B daily budget", "params": {"id": "AS1", "from": 12000, "to": 10000}},
                   evidence="CTR 1.4% both weeks.\nATC rate 6.1% → 3.0% since Thu.\nPrice went ₹2,499 → ₹2,999 on Thu.",
                   steps="Ads Manager > Ad set B > Budget > ₹10,000 > Publish.", now=now)
        self.assertTrue(r["ok"], r)
        post_tick(self.cfg, "marketing", self.d, now)
        return ref, self.cfg.store.ping(ref)["thread_id"]

    def test_go_runs_once_reads_back_and_follows_up(self):
        s = self.cfg.store
        s.set_switch("writes", "on", "test")
        n = at(7, 11)
        ref, tid = self.ping(n)
        self.assertEqual(len(self.d.posted[0][1].split("\n")), 3)
        self.d.say(tid, A_ID, "go")
        process_threads(self.cfg, "marketing", self.d, {"meta": self.meta}, n + timedelta(minutes=5))
        self.assertEqual(self.meta.state["AS1"]["daily_budget"], 10000.0)
        self.assertIn("Meta shows Ad set B at ₹10,000/day", self.d.posted[-1][1])
        self.d.say(tid, A_ID, "go")  # a second go never runs twice
        process_threads(self.cfg, "marketing", self.d, {"meta": self.meta}, n + timedelta(minutes=6))
        self.assertEqual(self.meta.writes, 1)
        self.assertIn("nothing run twice", self.d.posted[-1][1])
        s.reading("campaign:mousea", "roas", 2.6, now=n + timedelta(days=1))
        due_tick(self.cfg, "marketing", n + timedelta(days=1, minutes=10))
        post_tick(self.cfg, "marketing", self.d, n + timedelta(days=1, minutes=10))
        self.assertIn("1 day after this: roas 1.9 → 2.6, better.", self.d.posted[-1][1])

    def test_go_from_wrong_person_and_over_limit(self):
        s = self.cfg.store
        s.set_switch("writes", "on", "test")
        n = at(7, 11)
        ref, tid = self.ping(n)
        self.d.say(tid, X_ID, "go")
        process_threads(self.cfg, "marketing", self.d, {"meta": self.meta}, n + timedelta(minutes=5))
        self.assertIn("Needs a go", self.d.posted[-1][1])
        self.assertEqual(self.meta.writes, 0)
        with self.assertRaises(G.GatewayError):
            G.check(s, self.cfg.team, self.cfg.actions, ref=ref, action={"type": "meta.adset.budget", "params": {"id": "AS1", "from": 12000, "to": 6000}}, approver_chat=A_ID, now=n)

    def test_writes_off_hands_over_steps(self):
        n = at(7, 11)
        ref, tid = self.ping(n)
        self.d.say(tid, A_ID, "go")
        process_threads(self.cfg, "marketing", self.d, {"meta": self.meta}, n + timedelta(minutes=5))
        self.assertIn("Ads Manager > Ad set B", self.d.posted[-1][1])
        self.assertEqual(self.meta.writes, 0)

    def test_snooze_reping_worse_and_escalate(self):
        s = self.cfg.store
        n = at(7, 11)
        ref = self.ev(n, sev="red")["ref"]
        submit(self.cfg, ref=ref, decision="ping", what="ROAS on Mouse A fell 3.1 → 1.9 since Fri.", why="ATC halved after the price change.", do="Cut Ad set B to ₹10,000/day", now=n)
        post_tick(self.cfg, "marketing", self.d, n)
        tid = s.ping(ref)["thread_id"]
        self.d.say(tid, A_ID, "later")
        process_threads(self.cfg, "marketing", self.d, None, n + timedelta(minutes=1))
        self.assertIn("back on this Mon 15:01", self.d.posted[-1][1])
        s.reading("campaign:mousea", "roas", 1.6, now=n + timedelta(hours=3))
        due_tick(self.cfg, "marketing", n + timedelta(hours=4, minutes=2))
        post_tick(self.cfg, "marketing", self.d, n + timedelta(hours=4, minutes=2))
        self.assertTrue(self.d.posted[-1][1].startswith(f"<@{A_ID}> Worse since you snoozed: roas 1.9 → 1.6"))
        self.d.say(tid, A_ID, "later 2h")
        process_threads(self.cfg, "marketing", self.d, None, n + timedelta(hours=4, minutes=5))
        self.assertIn(f"<@{H_ID}>", self.d.posted[-1][1])  # second later on red → manager
        self.assertEqual(self.d.posted[-1][1], f"<@{H_ID}> This one is red and Asha has snoozed it twice. Can you take it or nudge Asha?")

    def test_quiet_hours_and_cap_and_mute(self):
        s = self.cfg.store
        night = at(7, 23)
        ref = self.ev(night)["ref"]
        r = submit(self.cfg, ref=ref, decision="ping", what="ROAS on Mouse A fell 3.1 → 1.9 since Fri.", why="ATC halved.", do="Cut Ad set B", now=night)
        self.assertEqual(r["posts_at"], "2026-12-08T04:30:00Z")  # found in quiet hours: at the working start, 10:00 IST
        s.mute("Asha", "meta.roas_drop", None)
        ref2 = s.add_event(self.cfg.team, seen_by="marketing", kind="meta.roas_drop", entity="campaign:keyboardh", severity="amber", band="x", summary="s")["ref"]
        self.assertEqual(submit(self.cfg, ref=ref2, decision="ping", what="Keyboard ROAS 2.0 → 1.5", now=night)["result"], "muted by owner")

    def test_digest_once_a_day(self):
        s = self.cfg.store
        n = at(7, 9)
        ref = s.add_event(self.cfg.team, seen_by="marketing", kind="meta.winner", entity="adset:keyboardh", severity="green", band="x", summary="Keyboard H ROAS 4.1")["ref"]
        self.assertEqual(submit(self.cfg, ref=ref, decision="digest", what="Keyboard H ROAS 4.1 this week (usual 2.6)", now=n)["result"], "digest")
        self.assertEqual(digest_tick(self.cfg, "marketing", n), 0)  # before 09:30
        self.assertEqual(digest_tick(self.cfg, "marketing", at(7, 9, 31)), 1)
        self.assertEqual(digest_tick(self.cfg, "marketing", at(7, 10)), 0)
        post_tick(self.cfg, "marketing", self.d, at(7, 10))
        self.assertTrue(self.d.posted[-1][1].endswith("\n1. Keyboard H ROAS 4.1 this week (usual 2.6)"))

    def test_money_out_needs_exact_named_go(self):
        s = self.cfg.store
        s.set_switch("writes", "on", "test")
        n = at(7, 11)
        ref = s.add_event(self.cfg.team, seen_by="finance", kind="finance.payout_gap", entity="vendor:x", severity="amber", band="x", summary="₹42,000 due to vendor X since 30 Nov")["ref"]
        r = submit(self.cfg, ref=ref, decision="ping", what="Vendor X ₹42,000 overdue 8 days.", why="Invoice INV-77 approved 30 Nov.", do="Pay ₹42,000 to Vendor X",
               action={"type": "finance.payment", "params": {"amount": 42000, "to_name": "Vendor X"}}, steps="Bank portal > Payees > Vendor X > ₹42,000.", now=n)
        self.assertTrue(r["ok"], r)
        self.cfg.agents["finance"] = {"ping_channel_id": "C3"}
        post_tick(self.cfg, "finance", self.d, n)
        tid = s.ping(ref)["thread_id"]
        self.d.say(tid, H_ID, "yes")  # money out: any clear yes, then one explicit check
        process_threads(self.cfg, "finance", self.d, None, n + timedelta(minutes=1))
        self.assertEqual("Money out: pay ₹42,000 to Vendor X. Shall I go ahead?", self.d.posted[-1][1])
        self.d.say(tid, H_ID, "haan")
        process_threads(self.cfg, "finance", self.d, None, n + timedelta(minutes=2))
        self.assertIn("Bank portal", self.d.posted[-1][1])  # via steps: handed over, never paid by code

    def test_amazon_ads_rules(self):
        s = self.cfg.store
        s.set_switch("writes", "on", "t")
        self.cfg.actions["amazon_ads.keyword.bid"] = {"system": "amazon_ads", "mode": "go", "max_change_pct": 40, "min_clicks": 100,
                                                      "new_bid_range": [3, 4], "max_cpc_catch_all": 2, "scale_min_roas": 15,
                                                      "exclude_flags": ["eol"], "via": "local"}
        self.cfg.team.people["Asha"]["approves"]["amazon_ads.*"] = {}
        ok = lambda p: G.check(s, self.cfg.team, self.cfg.actions, ref="K1", action={"type": "amazon_ads.keyword.bid", "params": p}, approver_chat=A_ID, now=at(7, 12))
        ok({"id": "kw1", "from": 10, "to": 7, "clicks": 140})  # a 30% cut after 140 clicks
        for bad in ({"id": "kw1", "from": 10, "to": 7, "clicks": 40},            # too few clicks
                    {"id": "kw1", "from": 10, "to": 12, "clicks": 300, "roas": 9},  # scale under 15x
                    {"id": "kw1", "from": 0.1, "to": 5, "new": True, "clicks": 0, "min_clicks_waived": True},
                    {"id": "kw1", "from": 2, "to": 2.5, "catch_all": True, "clicks": 200},
                    {"id": "kw1", "from": 10, "to": 9, "clicks": 300, "eol": True}):
            with self.assertRaises(G.GatewayError, msg=str(bad)):
                ok(bad)

    def test_chat_request_goes_through_gateway(self):
        from proactive_harness.ops import propose
        s = self.cfg.store
        s.set_switch("writes", "on", "t")
        n = at(7, 12)
        r = propose(self.cfg, "marketing", {"action": {"type": "meta.adset.budget", "label": "Ad set B daily budget", "params": {"id": "AS1", "from": 12000, "to": 10000}},
                                          "approver": "Asha", "reason": "Asha asked in chat to cut Ad set B after the price change."}, now=n)
        self.assertTrue(r["ok"], r)
        post_tick(self.cfg, "marketing", self.d, n)
        self.assertIn("You asked: set Ad set B daily budget: ₹12,000 → ₹10,000.", self.d.posted[-1][1])
        tid = s.ping(r["ref"])["thread_id"]
        self.d.say(tid, A_ID, "go")
        process_threads(self.cfg, "marketing", self.d, {"meta": self.meta}, n + timedelta(minutes=1))
        self.assertEqual(self.meta.state["AS1"]["daily_budget"], 10000.0)

    def test_interview_one_question_at_a_time_and_personal_watch(self):
        from proactive_harness import interview as I
        s = self.cfg.store
        first = I.start(s, self.cfg.team, agent="marketing", person="Asha", chat=self.d, agent_display="the ads DB")
        self.assertEqual(self.d.posted[-1][0], "DM" + A_ID)
        self.assertTrue(first.startswith("Hi Asha, I'm the ads DB."))
        self.assertEqual(I.answer(s, agent="marketing", person="Asha", field="what", value="Keyboard J ROAS on Amazon")["say"], I.QUESTIONS[1][1])
        with self.assertRaises(I.InterviewError):  # one question at a time, in order
            I.answer(s, agent="marketing", person="Asha", field="bad", value="under 3")
        self.assertEqual(I.answer(s, agent="marketing", person="Asha", field="cadence", value="every few hours i guess")["say"], "Live, hourly, daily or weekly?")
        I.answer(s, agent="marketing", person="Asha", field="cadence", value="hourly please")
        I.answer(s, agent="marketing", person="Asha", field="bad", value="ROAS under 3x for 2 hours")
        I.answer(s, agent="marketing", person="Asha", field="good", value="skip")
        r = I.answer(s, agent="marketing", person="Asha", field="then_do", value="line up a 20% bid cut for my go")
        self.assertTrue(r["confirming"])
        self.assertEqual(r["say"], "Watching: Keyboard J ROAS on Amazon, hourly.\nBad: ROAS under 3x for 2 hours.\nThen: line up a 20% bid cut for my go. Reply ok, or tell me what to change.")
        I.check_plain(r["say"])
        wid = I.confirm(s, agent="marketing", person="Asha")["watch_id"]
        w = I.list_watches(s, agent="marketing", person="Asha")
        self.assertEqual((len(w), w[0]["cadence"], w[0]["layer"]), (1, "hourly", "personal"))
        # a watcher posts an event for this personal watch: owned by Asha, whatever the kinds table says
        ev = s.add_event(self.cfg.team, seen_by="marketing", kind=f"watch.{wid}", entity="asin:keyboardj", severity="amber", band="2-3", summary="Keyboard J ROAS 2.6 for 2h")
        self.assertEqual(s.event(ev["ref"])["owner"], "Asha")
        self.assertEqual([w["id"] for w in I.due_watches(s, agent="marketing")], [wid])
        I.mark_checked(s, wid)
        self.assertEqual(I.due_watches(s, agent="marketing"), [])
        self.assertEqual(I.stop_watch(s, agent="marketing", person="Asha", name_or_text="keyboard j"), "Stopped watching Keyboard J ROAS on Amazon.")
        self.assertEqual(I.list_watches(s, agent="marketing", person="Asha"), [])

    def test_acme_rules_from_memory(self):
        s = self.cfg.store
        s.set_switch("writes", "on", "t")
        self.cfg.actions["amazon_ads.campaign.budget"] = {"system": "amazon_ads", "mode": "go", "max_change_pct": 20, "min_doh_to_scale": 30,
                                                          "never_scale_ids": ["B0TEST0002"], "exclude_ids": ["B0TEST0001"],
                                                          "exclude_name_words": ["Mouse H", "Old Model 1"], "via": "local"}
        self.cfg.actions["supply.transfer"] = {"system": "supply", "mode": "go", "min_left_after": 20, "via": "steps"}
        self.cfg.actions["shopify.product.price"] = {"system": "shopify", "mode": "named_go", "via": "never"}
        self.cfg.team.people["Asha"]["approves"].update({"amazon_ads.*": {}, "supply.*": {}, "shopify.*": {}})
        chk = lambda t, p, label="": G.check(s, self.cfg.team, self.cfg.actions, ref="K1", action={"type": t, "label": label, "params": p}, approver_chat=A_ID, now=at(7, 12))
        chk("amazon_ads.campaign.budget", {"id": "c1", "asin": "B0XX", "from": 1000, "to": 1100, "doh": 45})
        for t, p, label in (("amazon_ads.campaign.budget", {"id": "c1", "from": 1000, "to": 1100, "doh": 21}, ""),
                            ("amazon_ads.campaign.budget", {"id": "c1", "asin": "B0TEST0002", "from": 1000, "to": 1100, "doh": 60}, ""),
                            ("amazon_ads.campaign.budget", {"id": "c1", "asin": "B0TEST0001", "from": 1000, "to": 900}, ""),
                            ("amazon_ads.campaign.budget", {"id": "c1", "from": 1000, "to": 900}, "Mouse H mouse SP"),
                            ("supply.transfer", {"id": "sku1", "qty": 50, "left_after": 12}, ""),
                            ("shopify.product.price", {"id": "p1", "from": 2999, "to": 2499}, "")):
            with self.assertRaises(G.GatewayError, msg=f"{t} {p} {label}"):
                chk(t, p, label)
        chk("amazon_ads.campaign.budget", {"id": "c1", "from": 1000, "to": 900, "doh": 21})  # a cut is fine at low cover

    def test_dm_delivery_and_relay(self):
        from proactive_harness.ops import dm_reply
        s = self.cfg.store
        self.cfg.agents["finance"] = {"delivery": "dm"}
        n = at(7, 11)
        ref = s.add_event(self.cfg.team, seen_by="finance", kind="finance.payout_gap", entity="marketplace-b:2511", severity="amber", band="x", summary="Marketplace B 25 Nov short ₹38,200")["ref"]
        r = submit(self.cfg, ref=ref, decision="ping", what="Marketplace B payout for 25 Nov is ₹38,200 short.", why="14 returned orders have no return scan.",
                   do="Raise a claim for the 14 orders", steps="Seller Hub > Claims > upload list.", now=n)
        self.assertTrue(r["ok"], r)
        self.d.open_dm = lambda uid: "DM" + str(uid)
        post_tick(self.cfg, "finance", self.d, n)
        self.assertEqual(self.d.posted[-1][0], "DM" + H_ID)
        self.d.say("DM" + H_ID, H_ID, "later tomorrow")
        out = dm_reply(self.cfg, "finance", "Tara", self.d, {}, n + timedelta(minutes=1))
        self.assertEqual(out["say"], "Ok, back on this Tue 10:00.")
        self.d.say("DM" + H_ID, H_ID, "what does settlement mean here?")
        self.assertIsNone(dm_reply(self.cfg, "finance", "Tara", self.d, {}, n + timedelta(minutes=2))["say"])
        self.assertEqual(process_threads(self.cfg, "finance", self.d, None, n + timedelta(minutes=3)), 0)  # tick leaves DMs to the agent

    def test_kill_switch(self):
        s = self.cfg.store
        s.set_switch("writes", "on", "t")
        s.set_switch("system:meta", "off", "t")
        with self.assertRaises(G.GatewayError):
            G.check(s, self.cfg.team, self.cfg.actions, ref="K1", action={"type": "meta.ad.pause", "params": {"id": "A"}}, approver_chat=A_ID)


if __name__ == "__main__":
    unittest.main()
