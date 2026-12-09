"""Slack adapter (Web API): DMs via conversations.open, replies as thread replies (thread_ts), image + link blocks,
reading a DM's latest messages including replies inside threads. Setup: docs/chat-slack.md.

Bot token scopes: chat:write, im:write, im:history, users:read. Mentions use Slack's own <@U123> syntax, so the
3-line message is sent unchanged; in a DM only its members are notified.
"""
from __future__ import annotations

from .base import ChatError, http_json

API = "https://slack.com/api/"
_NO_DM = {"cannot_dm_bot", "user_not_found", "user_disabled", "channel_not_found", "not_in_channel", "is_archived",
          "messages_tab_disabled", "restricted_action"}


class SlackError(ChatError):
    pass


class Slack:
    def __init__(self, token: str, opener=None, **_):
        if not token:
            raise SlackError("no Slack bot token")
        self.token, self.opener = token, opener

    def _call(self, method: str, body: dict | None = None, get: bool = False) -> dict:
        if get:
            q = "&".join(f"{k}={v}" for k, v in (body or {}).items())
            _, j = http_json(self.opener, "GET", f"{API}{method}?{q}", headers={"Authorization": f"Bearer {self.token}"}, err=SlackError)
        else:
            _, j = http_json(self.opener, "POST", API + method, headers={"Authorization": f"Bearer {self.token}"},
                             body=body or {}, ctype="application/json; charset=utf-8", err=SlackError)
        if not j or not j.get("ok"):
            err = (j or {}).get("error", "unknown_error")
            raise SlackError(f"{method}: {err}", 403 if err in _NO_DM else 400, err)
        return j

    def open_dm(self, user_id: str) -> str:
        return self._call("conversations.open", {"users": str(user_id)})["channel"]["id"]

    def dm(self, user_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> tuple[str, str]:
        ch = self.open_dm(user_id)
        return ch, self.post(ch, text, mentions=mentions, attach=attach, reply_to=reply_to)

    @staticmethod
    def _blocks(text: str, attach) -> list:
        blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
        for a in (attach if isinstance(attach, list) else [attach]):  # a summary of several items: each one's image
            blocks += Slack._item_blocks(a)
        return blocks

    @staticmethod
    def _item_blocks(attach: dict) -> list:
        blocks = []
        if attach.get("image_url"):
            blocks.append({"type": "image", "image_url": attach["image_url"], "alt_text": (attach.get("title") or "item")[:200]})
        if attach.get("link"):
            blocks.append({"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": (attach.get("title") or "Open")[:75]},
                                                              "url": attach["link"]}]})
        if attach.get("description"):
            blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": attach["description"][:300]}]})
        return blocks

    def post(self, channel_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> str:
        ch, thread = (channel_id.split(":", 1) + [None])[:2] if ":" in str(channel_id) else (channel_id, None)
        body = {"channel": ch, "text": text, "unfurl_links": False, "unfurl_media": False}
        if reply_to or thread:
            body["thread_ts"] = str(reply_to or thread)
        if attach:
            body["blocks"] = self._blocks(text, attach)
        return self._call("chat.postMessage", body)["ts"]

    def start_thread(self, channel_id: str, message_id: str, name: str) -> str:
        return f"{channel_id}:{message_id}"  # a Slack thread is (channel, parent ts)

    def post_in_thread(self, thread_id: str, text: str, attach: dict | None = None) -> str:
        return self.post(thread_id, text, attach=attach)

    @staticmethod
    def _row(m: dict) -> dict:
        parent = m.get("thread_ts")
        return {"id": m["ts"], "author_id": m.get("user") or m.get("bot_id") or "", "bot": bool(m.get("bot_id") or m.get("subtype") == "bot_message"),
                "content": m.get("text", ""), "timestamp": m["ts"], "reply_to": parent if parent and parent != m["ts"] else None}

    def latest(self, channel_or_thread_id: str, limit: int = 15) -> list[dict]:
        if ":" in str(channel_or_thread_id):
            ch, ts = channel_or_thread_id.split(":", 1)
            msgs = self._call("conversations.replies", {"channel": ch, "ts": ts, "limit": limit}, get=True).get("messages", [])
            return sorted((self._row(m) for m in msgs), key=lambda r: float(r["id"]), reverse=True)[:limit]
        top = self._call("conversations.history", {"channel": channel_or_thread_id, "limit": limit}, get=True).get("messages", [])
        rows = [self._row(m) for m in top]
        # replies inside threads aren't in history: read the threads of the recent parents too
        for m in top[:10]:
            if m.get("reply_count"):
                for r in self._call("conversations.replies", {"channel": channel_or_thread_id, "ts": m["ts"], "limit": 20}, get=True).get("messages", [])[1:]:
                    rows.append(self._row(r))
        seen, out = set(), []
        for r in sorted(rows, key=lambda r: float(r["id"]), reverse=True):
            if r["id"] not in seen:
                seen.add(r["id"])
                out.append(r)
        return out[:limit]
