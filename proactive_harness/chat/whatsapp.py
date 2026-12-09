"""WhatsApp Cloud API adapter: messages to a person's WhatsApp number, replies (context.message_id), image with
caption, the 24-hour customer-service window, and incoming messages from the webhook. Setup: docs/chat-whatsapp.md.

How WhatsApp differs, and what this adapter does about it:
* Free-form messages are only allowed within 24 hours of the person's last message to you. Outside it, Meta only
  delivers an approved TEMPLATE. So outside the window the adapter sends your template (one {{1}} body
  parameter = line 1 of the ping, newlines removed, as Meta requires) and holds the full 3-line message; it is sent
  the moment the person replies (which opens the window). No template configured = a clear ChatError (403), and
  the core records "can't DM <name>" and tells the fallback person.
* Incoming messages only arrive by webhook, so `serve` exposes /whatsapp/webhook (verify token + X-Hub-Signature-256
  check with the app secret). It must be reachable over public HTTPS (a reverse proxy or tunnel).
* No <@id> mentions: tags are shown as @Name.
"""
from __future__ import annotations

import hashlib
import hmac
import time

from .base import ChatError, Inbox, http_json, names_for_tags

GRAPH = "https://graph.facebook.com/v21.0/"
WINDOW = 24 * 3600


class WhatsAppError(ChatError):
    pass


class WhatsApp:
    def __init__(self, token: str, opener=None, inbox: Inbox | None = None, names: dict | None = None,
                 phone_number_id: str = "", template: str = "", template_lang: str = "en", now=time.time, **_):
        if not token:
            raise WhatsAppError("no WhatsApp access token")
        if not phone_number_id:
            raise WhatsAppError("chat.phone_number_id is not set")
        self.token, self.opener, self.inbox, self.names = token, opener, inbox, names or {}
        self.pnid, self.template, self.lang, self.now = phone_number_id, template, template_lang, now

    def _send(self, body: dict) -> str:
        _, j = http_json(self.opener, "POST", f"{GRAPH}{self.pnid}/messages", headers={"Authorization": f"Bearer {self.token}"},
                         body=dict(messaging_product="whatsapp", **body), err=WhatsAppError)
        return (j or {}).get("messages", [{}])[0].get("id", "")

    def open_dm(self, user_id: str) -> str:
        return str(user_id)

    def dm(self, user_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> tuple[str, str]:
        return str(user_id), self.post(str(user_id), text, mentions=mentions, attach=attach, reply_to=reply_to)

    def in_window(self, to: str) -> bool:
        last = self.inbox.last_from(to) if self.inbox else None
        return bool(last) and self.now() - float(last) < WINDOW - 300

    def post(self, channel_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> str:
        to, thread = (str(channel_id).split(":", 1) + [None])[:2] if ":" in str(channel_id) else (str(channel_id), None)
        text = names_for_tags(text, self.names)
        if isinstance(attach, list):  # one image per message here: the first item's
            attach = attach[0] if attach else None
        if self.inbox and not self.in_window(to):
            return self._template_and_hold(to, text, reply_to or thread)
        return self._free(to, text, attach, reply_to or thread)

    def _free(self, to, text, attach, reply_to) -> str:
        if attach and attach.get("image_url") and len(text) <= 1024:
            cap = text + (f"\n{attach['link']}" if attach.get("link") else "")
            body = {"to": to, "type": "image", "image": {"link": attach["image_url"], "caption": cap[:1024]}}
        else:
            if attach and attach.get("link"):
                text = f"{text}\n{attach['link']}"
            body = {"to": to, "type": "text", "text": {"body": text[:4096], "preview_url": False}}
        if reply_to:
            body["context"] = {"message_id": str(reply_to)}
        mid = self._send(body)
        if self.inbox:
            self.inbox.add(to, mid, "bot", text, bot=True)
        return mid

    def _template_and_hold(self, to, text, reply_to) -> str:
        if not self.template:
            raise WhatsAppError("outside the 24-hour window and no approved template is configured (chat.template)", 403, "no_template")
        first = " ".join(text.split("\n")[0].split())[:1000]
        mid = self._send({"to": to, "type": "template", "template": {"name": self.template, "language": {"code": self.lang},
                          "components": [{"type": "body", "parameters": [{"type": "text", "text": first}]}]}})
        self.inbox.db.execute("INSERT INTO chat_held(platform,chat_id,text,reply_to,at) VALUES(?,?,?,?,?)",
                              (self.inbox.platform, to, text, reply_to, self.now()))
        self.inbox.add(to, mid, "bot", first, bot=True)
        return mid

    def flush_held(self, to: str) -> int:
        """The person wrote, so the window is open: send what was held for them."""
        rows = self.inbox.db.execute("SELECT * FROM chat_held WHERE platform=? AND chat_id=? AND sent_at IS NULL ORDER BY id",
                                     (self.inbox.platform, str(to))).fetchall()
        for r in rows:
            self._free(r["chat_id"], r["text"], None, r["reply_to"])
            self.inbox.db.execute("UPDATE chat_held SET sent_at=? WHERE id=?", (self.now(), r["id"]))
        return len(rows)

    def start_thread(self, channel_id: str, message_id: str, name: str) -> str:
        return f"{channel_id}:{message_id}"

    def post_in_thread(self, thread_id: str, text: str, attach: dict | None = None) -> str:
        return self.post(thread_id, text, attach=attach)

    def latest(self, channel_or_thread_id: str, limit: int = 15) -> list[dict]:
        ch = str(channel_or_thread_id).split(":", 1)[0]
        return self.inbox.latest(ch, limit) if self.inbox else []

    # ---- webhook (called by the HTTP server) ------------------------------------------------------------------
    @staticmethod
    def verify(params: dict, verify_token: str) -> str | None:
        """GET hub.challenge handshake. Returns the challenge to echo, or None."""
        if params.get("hub.mode") == "subscribe" and verify_token and hmac.compare_digest(params.get("hub.verify_token", ""), verify_token):
            return params.get("hub.challenge", "")
        return None

    @staticmethod
    def signed(raw: bytes, header: str, app_secret: str) -> bool:
        if not app_secret or not header.startswith("sha256="):
            return False
        mac = hmac.new(app_secret.encode(), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(mac, header[7:])

    def receive(self, payload: dict) -> int:
        """Store incoming messages from a webhook POST and flush anything held for their senders."""
        n = 0
        for entry in payload.get("entry", []):
            for ch in entry.get("changes", []):
                for m in (ch.get("value") or {}).get("messages", []) or []:
                    text = (m.get("text") or {}).get("body") or (m.get("button") or {}).get("text") or ""
                    self.inbox.add(m["from"], m["id"], m["from"], text, reply_to=(m.get("context") or {}).get("id"),
                                   at=float(m.get("timestamp") or self.now()))
                    self.flush_held(m["from"])
                    n += 1
        return n
