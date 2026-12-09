"""Discord adapter (REST v10): DMs, replies (message_reference), threads, image embeds, reading a DM or thread's latest
messages (to see who really said "go"). Each agent posts with its own bot token. Setup: docs/chat-discord.md.

Docs: discord.com/developers/docs/resources/message, /resources/channel (start thread from message).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid

from .._names import HOMEPAGE, VERSION
from .base import ChatError, ShadowGuard  # noqa: F401  (ShadowGuard re-exported for older imports)

API = "https://discord.com/api/v10"
UA = f"DiscordBot ({HOMEPAGE}, {VERSION})"


class DiscordError(ChatError):
    """.code is Discord's JSON error code, e.g. 50007 cannot send messages to this user."""


class Discord:
    def __init__(self, token: str, opener=None, **_):
        if not token:
            raise DiscordError("no bot token")
        self.token = token
        self.opener = opener or urllib.request.urlopen

    def _call(self, method: str, path: str, body: dict | None = None, files: list | None = None):
        ctype = "application/json"
        data = json.dumps(body).encode() if body is not None else None
        if files:  # multipart: payload_json + files[n]
            boundary = uuid.uuid4().hex
            parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n".encode()
                     + json.dumps(body).encode() + b"\r\n"]
            for i, (name, blob, mime) in enumerate(files):
                parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[{i}]\"; filename=\"{name}\"\r\nContent-Type: {mime}\r\n\r\n".encode()
                             + blob + b"\r\n")
            data = b"".join(parts) + f"--{boundary}--\r\n".encode()
            ctype = f"multipart/form-data; boundary={boundary}"
        for attempt in range(3):
            req = urllib.request.Request(API + path, data=data, method=method, headers={
                "Authorization": f"Bot {self.token}", "User-Agent": UA, "Content-Type": ctype})
            try:
                with self.opener(req, timeout=20) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 2:
                    try:
                        wait = float(json.loads(e.read()).get("retry_after", 2))
                    except Exception:
                        wait = 2.0
                    time.sleep(min(wait, 10))
                    continue
                code = None
                try:
                    code = json.loads(e.read() or b"{}").get("code")
                except Exception:
                    pass
                raise DiscordError(f"{method} {path.split('?')[0]}: HTTP {e.code}" + (f" code {code}" if code else ""), e.code, code) from None
        raise DiscordError(f"{method} {path}: rate limited")

    @staticmethod
    def _mentions(text: str) -> dict:
        # Only the people tagged in the text may be pinged; never @everyone or roles.
        import re
        users = re.findall(r"<@!?(\d+)>", text)
        return {"parse": [], "users": users[:5]}

    @staticmethod
    def fetch_image(url: str, opener=None, limit: int = 8_000_000) -> tuple[bytes, str] | None:
        """Download a public image (an ad's CDN thumbnail, a product photo) to attach it. No auth is ever sent.
        None if it isn't a reachable image under the size limit."""
        if not url or not url.startswith("https://"):
            return None
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 proactive-harness"})
            with (opener or urllib.request.urlopen)(req, timeout=15) as r:
                mime = (r.headers.get("Content-Type") or "").split(";")[0].strip()
                blob = r.read(limit + 1)
            if not mime.startswith("image/") or len(blob) > limit:
                return None
            return blob, mime
        except Exception:
            return None

    def _embed(self, attach: dict) -> tuple[dict, list]:
        """{"image_url", "link", "title", "description"} -> (embed, files). The image is uploaded as a file so it
        doesn't depend on a signed CDN link staying valid; if it can't be fetched, the embed keeps the link."""
        e = {"title": (attach.get("title") or "Open")[:250]}
        if attach.get("link"):
            e["url"] = attach["link"]
        if attach.get("description"):
            e["description"] = attach["description"][:1000]
        files = []
        img = self.fetch_image(attach.get("image_url") or "")
        if img:
            ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}.get(img[1], "jpg")
            files.append((f"item.{ext}", img[0], img[1]))
            e["image"] = {"url": f"attachment://item.{ext}"}
        return e, files

    def post(self, channel_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> str:
        allowed = self._mentions(text) if mentions else {"parse": [], "users": []}
        body = {"content": text, "allowed_mentions": allowed}
        if reply_to:  # a follow-up shows as a reply to the original ping
            body["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}
        files = None
        if attach:  # one item, or several (a summary of 2-3 ads): one embed each, each with its own image
            embeds, files = [], []
            for i, a in enumerate((attach if isinstance(attach, list) else [attach])[:10]):
                e, fs = self._embed(a)
                for name, blob, mime in fs:
                    name = name.replace("item.", f"item{i}.")
                    e["image"] = {"url": f"attachment://{name}"}
                    files.append((name, blob, mime))
                embeds.append(e)
            body["embeds"] = embeds
            if files:
                body["attachments"] = [{"id": i, "filename": f[0]} for i, f in enumerate(files)]
        msg = self._call("POST", f"/channels/{channel_id}/messages", body, files=files or None)
        return msg["id"]

    def start_thread(self, channel_id: str, message_id: str, name: str) -> str:
        th = self._call("POST", f"/channels/{channel_id}/messages/{message_id}/threads",
                        {"name": name[:95], "auto_archive_duration": 10080})
        return th["id"]

    def post_in_thread(self, thread_id: str, text: str, attach: dict | None = None) -> str:
        return self.post(thread_id, text, attach=attach)

    def open_dm(self, user_id: str) -> str:
        return self._call("POST", "/users/@me/channels", {"recipient_id": str(user_id)})["id"]

    def dm(self, user_id: str, text: str, mentions: bool = True, attach: dict | None = None, reply_to: str | None = None) -> tuple[str, str]:
        """Open (or reuse) the DM channel with a user and post. Returns (channel_id, message_id)."""
        ch = self._call("POST", "/users/@me/channels", {"recipient_id": str(user_id)})
        return ch["id"], self.post(ch["id"], text, mentions=mentions, attach=attach, reply_to=reply_to)

    def latest(self, channel_or_thread_id: str, limit: int = 15) -> list[dict]:
        """Newest first: [{id, author_id, bot, content, timestamp}]."""
        rows = self._call("GET", f"/channels/{channel_or_thread_id}/messages?limit={limit}") or []
        return [{"id": m["id"], "author_id": m["author"]["id"], "bot": bool(m["author"].get("bot")),
                 "content": m.get("content", ""), "timestamp": m.get("timestamp"),
                 "reply_to": (m.get("message_reference") or {}).get("message_id")} for m in rows]
