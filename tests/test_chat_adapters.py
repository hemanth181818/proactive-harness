"""Chat adapter contract: every platform sends a DM, answers in reply to a message, reads replies back, and turns
HTTP errors into ChatError with the status, all against fake HTTP (no network)."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proactive_harness.chat.base import ChatError, Inbox, ShadowGuard  # noqa: E402


class Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Fake:
    """Routes by URL substring; records (method, url, body)."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, req, timeout=None):
        body = req.data
        try:
            body = json.loads(body) if body else None
        except ValueError:
            body = body
        self.calls.append((req.get_method(), req.full_url, body))
        for key, val in self.routes.items():
            if key in req.full_url:
                if isinstance(val, int):
                    raise urllib.error.HTTPError(req.full_url, val, "err", {}, io.BytesIO(b'{"code": 50007}'))
                return Resp(json.dumps(val(body) if callable(val) else val).encode())
        raise AssertionError(f"unexpected {req.full_url}")


class Discord(unittest.TestCase):
    def test_dm_reply_to_and_read(self):
        from proactive_harness.chat.discord import Discord as D
        f = Fake({"/users/@me/channels": {"id": "C1"}, "/channels/C1/messages?": [
            {"id": "9", "author": {"id": "U1", "bot": False}, "content": "yes", "message_reference": {"message_id": "8"}}],
            "/channels/C1/messages": {"id": "8"}})
        d = D("t", opener=f)
        ch, mid = d.dm("U1", "Line one.\nWhy: two.\nDo: three.", reply_to="7")
        self.assertEqual((ch, mid), ("C1", "8"))
        sent = [c for c in f.calls if c[0] == "POST" and c[1].endswith("/channels/C1/messages")][0][2]
        self.assertEqual(sent["message_reference"]["message_id"], "7")
        m = d.latest("C1")[0]
        self.assertEqual((m["id"], m["author_id"], m["content"], m["reply_to"], m["bot"]), ("9", "U1", "yes", "8", False))

    def test_refused_dm_is_a_chat_error_with_the_code(self):
        from proactive_harness.chat.discord import Discord as D
        d = D("t", opener=Fake({"/users/@me/channels": {"id": "C1"}, "/channels/C1/messages": 403}))
        with self.assertRaises(ChatError) as e:
            d.dm("U1", "hello")
        self.assertEqual(e.exception.http, 403)


class Slack(unittest.TestCase):
    def test_dm_thread_reply_and_read(self):
        from proactive_harness.chat.slack import Slack as S
        f = Fake({"conversations.open": {"ok": True, "channel": {"id": "D1"}}, "chat.postMessage": {"ok": True, "ts": "1712.0002"},
                  "conversations.history": {"ok": True, "messages": [{"ts": "1712.0003", "user": "U1", "text": "later", "thread_ts": "1712.0002"}]},
                  "conversations.replies": {"ok": True, "messages": [{"ts": "1712.0003", "user": "U1", "text": "later", "thread_ts": "1712.0002"}]}})
        s = S("xoxb", opener=f)
        ch, ts = s.dm("U1", "hello", reply_to="1712.0001")
        self.assertEqual((ch, ts), ("D1", "1712.0002"))
        self.assertEqual([c for c in f.calls if "chat.postMessage" in c[1]][0][2].get("thread_ts"), "1712.0001")
        self.assertEqual(s.latest("D1")[0]["content"], "later")


class Telegram(unittest.TestCase):
    def test_dm_reply_and_poll_into_the_inbox(self):
        from proactive_harness.chat.telegram import Telegram as T
        db = os.path.join(tempfile.mkdtemp(), "l.db")
        f = Fake({"/sendMessage": {"ok": True, "result": {"message_id": 5, "chat": {"id": 42}}},
                  "/getUpdates": {"ok": True, "result": [{"update_id": 1, "message": {"message_id": 6, "chat": {"id": 42}, "from": {"id": 42, "is_bot": False},
                                                                                       "text": "why", "reply_to_message": {"message_id": 5}}}]}})
        t = T("tok", opener=f, inbox=Inbox(db, "telegram"))
        ch, mid = t.dm("42", "hello", reply_to="4")
        self.assertEqual(str(mid), "5")
        t.poll()
        m = [x for x in t.latest("42") if not x["bot"]][0]
        self.assertEqual((m["content"], str(m["reply_to"]), str(m["author_id"])), ("why", "5", "42"))


class WhatsApp(unittest.TestCase):
    def test_outside_the_window_sends_the_template_and_holds_the_message(self):
        from proactive_harness.chat.whatsapp import WhatsApp as W
        db = os.path.join(tempfile.mkdtemp(), "l.db")
        f = Fake({"/messages": {"messages": [{"id": "wamid.1"}]}})
        w = W("tok", opener=f, inbox=Inbox(db, "whatsapp"), phone_number_id="P1", template="ping_v1")
        w.dm("919999000000", "Line one.\nWhy: two.\nDo: three.")
        self.assertEqual(f.calls[-1][2]["type"], "template")
        w.receive({"entry": [{"changes": [{"value": {"messages": [{"from": "919999000000", "id": "wamid.9", "type": "text",
                                                                    "text": {"body": "yes"}, "timestamp": "1"}]}}]}]})
        types = [c[2]["type"] for c in f.calls if c[2]]
        self.assertIn("text", types[1:])  # the held message goes out once the person writes
        self.assertEqual([x for x in w.latest("919999000000") if not x["bot"]][0]["content"], "yes")

    def test_webhook_signature(self):
        from proactive_harness.chat.whatsapp import WhatsApp as W
        import hashlib
        import hmac
        raw = b'{"x":1}'
        sig = "sha256=" + hmac.new(b"secret", raw, hashlib.sha256).hexdigest()
        self.assertTrue(W.signed(raw, sig, "secret"))
        self.assertFalse(W.signed(raw, sig, "other"))


class Shadow(unittest.TestCase):
    def test_guard_blocks_anyone_but_the_shadow_user(self):
        class Inner:
            def open_dm(self, u):
                return "DM" + u

            def post(self, ch, text, mentions=False, attach=None, reply_to=None):
                return "m1"
        g = ShadowGuard(Inner(), "100")
        self.assertEqual(g.dm("100", "hi"), ("DM100", "m1"))
        with self.assertRaises(ChatError):
            g.dm("200", "hi")
        with self.assertRaises(ChatError):
            g.post("C-public", "hi")


if __name__ == "__main__":
    unittest.main()
