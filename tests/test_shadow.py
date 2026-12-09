"""Shadow (test) mode: every outbound message goes only to the shadow user's DM, labelled with who it was for.

Run: python -m unittest discover -s tests   (from the repo root)
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "d2c-brand"))

from proactive_harness import cli  # noqa: E402
from proactive_harness.chat.base import ChatError, ShadowGuard  # noqa: E402
from proactive_harness.ops import Config, digest_tick, due_tick, post_tick, shadow_replies, submit  # noqa: E402

from test_core import ACTIONS, A_ID, H_ID, TEAM, at  # noqa: E402

SHADOW_DM = "DM" + H_ID


class RecordingDiscord:
    """A fake Discord that records every send with its mentions setting."""

    def __init__(self):
        self.n = 5000
        self.messages = {}
        self.sent = []  # (channel, text, mentions)
        self.threads = []

    def _id(self):
        self.n += 1
        return str(self.n)

    def post(self, channel, text, mentions=True):
        mid = self._id()
        self.messages.setdefault(channel, []).append({"id": mid, "author_id": "bot", "bot": True, "content": text})
        self.sent.append((channel, text, mentions))
        return mid

    def open_dm(self, user_id):
        return "DM" + str(user_id)

    def dm(self, user_id, text, mentions=True):
        ch = self.open_dm(user_id)
        return ch, self.post(ch, text, mentions)

    def start_thread(self, channel, mid, name):
        self.threads.append((channel, name))
        return "T" + mid

    def post_in_thread(self, tid, text):
        return self.post(tid, text)

    def say(self, ch, author, text):
        self.messages.setdefault(ch, []).append({"id": self._id(), "author_id": author, "bot": False, "content": text})

    def latest(self, ch, limit=15):
        return list(reversed(self.messages.get(ch, [])))[:limit]


def make_cfg(shadow=True, **extra):
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "team.md"), "w") as f:
        f.write("# Team\n\n```json team\n" + json.dumps(TEAM) + "\n```\n")
    with open(os.path.join(d, "actions.json"), "w") as f:
        json.dump(ACTIONS, f)
    conf = {"db": "ops.db", "team_md": "team.md", "actions": "actions.json",
            "agents": {"marketing": {"ping_channel_id": "C1", "digest_at": "09:30"},
                       "finance": {"delivery": "dm", "digest_at": "10:30"}}}
    if shadow:
        conf["shadow_to"] = H_ID
    conf.update(extra)
    path = os.path.join(d, "proactive-harness.json")
    with open(path, "w") as f:
        json.dump(conf, f)
    return Config(path), path


WHAT = "ROAS on Ad set B fell to 1.9 from 3.1 since the tech agent."
WHY = "CPM up 40% on the same 3 creatives."
DO = "Cut Ad set B budget 20%"


class Shadow(unittest.TestCase):
    def setUp(self):
        self.cfg, self.path = make_cfg()
        self.raw = RecordingDiscord()
        self.d = ShadowGuard(self.raw, H_ID)

    def ping(self, now, kind="meta.roas_drop", agent="marketing", entity="adset:B", sev="amber"):
        s = self.cfg.store
        ref = s.add_event(self.cfg.team, seen_by=agent, kind=kind, entity=entity, severity=sev, band="1.5-2",
                          summary="ROAS 1.9", metric="roas", value=1.9, direction="down_bad", now=now)["ref"]
        r = submit(self.cfg, ref=ref, decision="ping", what=WHAT, why=WHY, do=DO, steps="Ads Manager > Ad set B > budget.", now=now)
        self.assertTrue(r["ok"], r)
        return ref, r["text"]

    def test_channel_ping_goes_to_shadow_dm_with_label(self):
        n = at(7, 11)
        ref, text = self.ping(n)
        post_tick(self.cfg, "marketing", self.d, n)
        self.assertEqual(len(self.raw.sent), 1)
        ch, body, mentions = self.raw.sent[0]
        self.assertEqual(ch, SHADOW_DM)
        self.assertFalse(mentions)  # the owner's tag is shown, never notified
        self.assertEqual(self.raw.threads, [])  # no thread, no channel post
        first, rest = body.split("\n", 1)
        self.assertEqual(first, "[test → would go to Asha in <#C1>]")
        self.assertEqual(rest, text)  # the real 3-line message, unchanged
        self.assertTrue(rest.startswith(f"<@{A_ID}> "))
        self.assertEqual(len(rest.split("\n")), 3)
        p = self.cfg.store.ping(ref)
        self.assertEqual(p["channel_id"], SHADOW_DM)
        self.assertEqual(self.cfg.store.event(ref)["status"], "posted")

    def test_dm_agent_label_says_dm(self):
        n = at(7, 11)
        s = self.cfg.store
        ref = s.add_event(self.cfg.team, seen_by="finance", kind="finance.payout_gap", entity="fk:2511", severity="amber",
                          band="x", summary="short", now=n)["ref"]
        self.assertTrue(submit(self.cfg, ref=ref, decision="ping", what="Marketplace B payout for 25 Nov is ₹38,200 short.",
                               why="14 returned orders have no return scan.", do="Raise a claim", now=n)["ok"])
        post_tick(self.cfg, "finance", self.d, n)
        self.assertEqual(self.raw.sent[0][0], SHADOW_DM)
        self.assertTrue(self.raw.sent[0][1].startswith("[test → would DM Tara]\n"))

    def test_reply_in_shadow_dm_snoozes_and_reping_comes_back_labelled(self):
        n = at(7, 11)
        ref, _ = self.ping(n)
        self.assertEqual(shadow_replies(self.cfg, "marketing", self.d, {}, n), 0)  # first call only marks the start
        post_tick(self.cfg, "marketing", self.d, n)
        self.raw.say(SHADOW_DM, H_ID, "later 2h")
        self.assertEqual(shadow_replies(self.cfg, "marketing", self.d, {}, n + timedelta(minutes=1)), 1)
        self.assertTrue(self.raw.sent[-1][1].startswith("[test reply]\nOk, back on this"))
        self.assertEqual(self.cfg.store.event(ref)["status"], "snoozed")
        # the re-ping after the snooze goes to the same DM, labelled with the thread it would have gone to
        later = n + timedelta(hours=2, minutes=5)
        self.assertEqual(due_tick(self.cfg, "marketing", later), 1)
        post_tick(self.cfg, "marketing", self.d, later)
        ch, body, mentions = self.raw.sent[-1]
        self.assertEqual(ch, SHADOW_DM)
        self.assertTrue(body.startswith("[test → would go to Asha in its thread in <#C1>]\n"))
        self.assertNotIn(ref, body)
        self.assertFalse(mentions)

    def test_old_dm_history_is_never_replayed(self):
        n = at(7, 11)
        self.raw.say(SHADOW_DM, H_ID, "go")  # sent before shadow mode started
        self.ping(n)
        post_tick(self.cfg, "marketing", self.d, n)
        shadow_replies(self.cfg, "marketing", self.d, {}, n)
        self.assertEqual(shadow_replies(self.cfg, "marketing", self.d, {}, n), 0)
        self.assertFalse(any(t.startswith("[test reply]") for _, t, _ in self.raw.sent))

    def test_digest_goes_to_shadow(self):
        s = self.cfg.store
        n = at(7, 8)
        ref = s.add_event(self.cfg.team, seen_by="marketing", kind="meta.ctr", entity="ad:9", severity="info", band="x",
                          summary="CTR 1.2%", now=n)["ref"]
        self.assertTrue(submit(self.cfg, ref=ref, decision="digest", what="CTR on ad 9 is 1.2%", now=n)["ok"])
        digest_tick(self.cfg, "marketing", at(7, 9, 31))
        post_tick(self.cfg, "marketing", self.d, at(7, 9, 31))
        self.assertEqual(self.raw.sent[0][0], SHADOW_DM)
        self.assertTrue(self.raw.sent[0][1].startswith("[test → would go to Asha in <#C1>]\n"))

    def test_guard_blocks_everyone_else(self):
        with self.assertRaises(ChatError):
            self.d.dm(A_ID, "hi")
        with self.assertRaises(ChatError):
            self.d.post("C1", "hi")
        with self.assertRaises(ChatError):
            self.d.start_thread("C1", "1", "x")
        with self.assertRaises(ChatError):
            self.d.open_dm(A_ID)
        self.assertEqual(self.raw.sent, [])

    def test_config_discord_is_guarded_and_interviews_off(self):
        self.assertIsInstance(self.cfg.chat("marketing", token="t"), ShadowGuard)
        self.assertFalse(self.cfg.interviews_on)
        self.assertEqual(cli.main(["--config", self.path, "interview", "--agent", "marketing", "--person", "Asha"]), 3)

    def test_no_shadow_means_normal_routing(self):
        cfg, _ = make_cfg(shadow=False)
        self.assertIsNone(cfg.shadow_to)
        self.assertTrue(cfg.interviews_on)
        self.assertNotIsInstance(cfg.chat("marketing", token="t"), ShadowGuard)
        cfg2, path2 = make_cfg(shadow=False, interviews=False)
        self.assertFalse(cfg2.interviews_on)


if __name__ == "__main__":
    unittest.main()
