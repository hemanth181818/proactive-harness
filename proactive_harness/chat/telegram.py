"""Telegram adapter (Bot API): DMs (a person's chat id is their user id), replies (reply_parameters), a photo with
the message as its caption, a link button. Setup: docs/chat-telegram.md.

Telegram has no history API, so incoming messages are pulled with getUpdates and kept in the harness's inbox.
Two limits to know: a bot can only DM someone who has pressed Start in it (otherwise HTTP 403), and only ONE
program may call getUpdates per bot token (HTTP 409), so give the harness its own bot, not your agent's.
Telegram has no <@id> mentions: tags are shown as @Name.
"""
from __future__ import annotations

from .base import ChatError, Inbox, http_json, names_for_tags

API = "https://api.telegram.org/bot"


class TelegramError(ChatError):
    pass


class Telegram:
    def __init__(self, token: str, opener=None, inbox: Inbox | None = None, names: dict | None = None, **_):
        if not token:
            raise TelegramError("no Telegram bot token")
        self.token, self.opener, self.inbox, self.names = token, opener, inbox, names or {}

    def _call(self, method: str, body: dict) -> dict:
        _, j = http_json(self.opener, "POST", f"{API}{self.token}/{method}", body=body, err=TelegramError)
        if not j or not j.get("ok"):
            raise TelegramError(f"{method}: {(j or {}).get('description', 'error')}", (j or {}).get("error_code") or 400, (j or {}).get("error_code"))
        return j["result"]

    def open_dm(self, user_id: str) -> str:
        return str(user_id)

    def dm(self, user_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> tuple[str, str]:
        return str(user_id), self.post(str(user_id), text, mentions=mentions, attach=attach, reply_to=reply_to)

    def post(self, channel_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> str:
        ch, thread = (str(channel_id).split(":", 1) + [None])[:2] if ":" in str(channel_id) else (str(channel_id), None)
        text = names_for_tags(text, self.names)
        if isinstance(attach, list):  # one photo per message here: the first item's
            attach = attach[0] if attach else None
        body = {"chat_id": ch}
        if reply_to or thread:
            body["reply_parameters"] = {"message_id": int(reply_to or thread), "allow_sending_without_reply": True}
        if attach and attach.get("link"):
            body["reply_markup"] = {"inline_keyboard": [[{"text": (attach.get("title") or "Open")[:60], "url": attach["link"]}]]}
        if attach and attach.get("image_url") and len(text) <= 1024:
            msg = self._call("sendPhoto", dict(body, photo=attach["image_url"], caption=text))
        else:
            msg = self._call("sendMessage", dict(body, text=text, link_preview_options={"is_disabled": True}))
        if self.inbox:
            self.inbox.add(ch, msg["message_id"], (msg.get("from") or {}).get("id", "bot"), text, bot=True)
        return str(msg["message_id"])

    def start_thread(self, channel_id: str, message_id: str, name: str) -> str:
        return f"{channel_id}:{message_id}"  # no threads in DMs: a reply chain to the first message

    def post_in_thread(self, thread_id: str, text: str, attach: dict | None = None) -> str:
        return self.post(thread_id, text, attach=attach)

    def poll(self) -> int:
        """Pull new updates into the inbox. Returns how many messages arrived."""
        if not self.inbox:
            return 0
        offset = int(self.inbox.get("offset", "0") or 0)
        updates = self._call("getUpdates", {"offset": offset, "timeout": 0, "allowed_updates": ["message"]})
        n = 0
        for u in updates:
            offset = max(offset, int(u["update_id"]) + 1)
            m = u.get("message")
            if not m:
                continue
            rt = (m.get("reply_to_message") or {}).get("message_id")
            self.inbox.add(m["chat"]["id"], m["message_id"], (m.get("from") or {}).get("id"), m.get("text") or m.get("caption") or "",
                           bot=bool((m.get("from") or {}).get("is_bot")), reply_to=rt, at=m.get("date"))
            n += 1
        self.inbox.put("offset", offset)
        return n

    def latest(self, channel_or_thread_id: str, limit: int = 15) -> list[dict]:
        self.poll()
        ch = str(channel_or_thread_id).split(":", 1)[0]
        return self.inbox.latest(ch, limit) if self.inbox else []
