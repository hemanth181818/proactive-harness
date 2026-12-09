"""What every chat adapter provides, and what's shared between them.

The interface (all ids are strings):
    open_dm(user_id) -> channel_id
    dm(user_id, text, mentions=True, attach=None, reply_to=None) -> (channel_id, message_id)
    post(channel_id, text, mentions=True, attach=None, reply_to=None) -> message_id
    start_thread(channel_id, message_id, name) -> thread_id      (or a reply chain on platforms without threads)
    post_in_thread(thread_id, text, attach=None) -> message_id
    latest(channel_or_thread_id, limit=15) -> [{"id", "author_id", "bot", "content", "timestamp", "reply_to"}]
                                                                   newest first; ids sort by message order
attach = {"image_url", "link", "title", "description"}: the thing itself, shown with the message.
reply_to = a message id this one answers (Discord reply, Slack thread, Telegram reply, WhatsApp context).

Errors raise ChatError with .http (the HTTP-like status: 403 = can't message this person) and .code (the platform's
own error code), so the core can record "can't DM <name>: <code>" and tell the fallback person.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.error
import urllib.request

from .._names import HOMEPAGE, NAME, VERSION

UA = f"{NAME}/{VERSION} (+{HOMEPAGE})"
_TAG = re.compile(r"<@!?([\w.+-]+)>")


class ChatError(RuntimeError):
    def __init__(self, msg: str, http: int | None = None, code=None):
        super().__init__(msg)
        self.http, self.code = http, code


def http_json(opener, method: str, url: str, *, headers: dict | None = None, body=None, data: bytes | None = None,
              ctype: str = "application/json", retries: int = 3, err=ChatError):
    """One JSON request with 429 back-off. Returns (status, parsed body). Raises err on HTTP errors."""
    payload = data if data is not None else (json.dumps(body).encode() if body is not None else None)
    h = {"User-Agent": UA, **(headers or {})}
    if payload is not None:
        h.setdefault("Content-Type", ctype)
    for attempt in range(retries):
        req = urllib.request.Request(url, data=payload, method=method, headers=h)
        try:
            with (opener or urllib.request.urlopen)(req, timeout=20) as r:
                raw = r.read()
                return getattr(r, "status", 200), (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            raw = b""
            try:
                raw = e.read() or b""
            except Exception:
                pass
            try:
                j = json.loads(raw or b"{}")
            except Exception:
                j = {}
            if e.code == 429 and attempt < retries - 1:
                time.sleep(min(float(j.get("retry_after") or (j.get("parameters") or {}).get("retry_after") or 2), 10))
                continue
            code = None
            if isinstance(j, dict):
                e2 = j.get("error")
                code = j.get("code") or j.get("error_code") or (e2.get("code") if isinstance(e2, dict) else e2)
            raise err(f"{method} {url.split('?')[0].rsplit('/', 2)[-1]}: HTTP {e.code}" + (f" code {code}" if code else ""), e.code, code) from None
    raise err(f"{method} {url}: rate limited", 429)


def fetch_image(url: str, opener=None, limit: int = 8_000_000) -> tuple[bytes, str] | None:
    """Download a public image (an ad's creative, a product photo) to attach it. No auth is ever sent."""
    if not url or not url.startswith("https://"):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with (opener or urllib.request.urlopen)(req, timeout=15) as r:
            mime = (r.headers.get("Content-Type") or "").split(";")[0].strip()
            blob = r.read(limit + 1)
        if not mime.startswith("image/") or len(blob) > limit:
            return None
        return blob, mime
    except Exception:
        return None


def names_for_tags(text: str, names: dict | None) -> str:
    """Platforms without <@id> mentions (Telegram, WhatsApp): show "@Name" instead of the raw tag."""
    if not names:
        return _TAG.sub("", text).lstrip()
    return _TAG.sub(lambda m: f"@{names.get(m.group(1), m.group(1))}", text)


class Inbox:
    """Messages for platforms with no history API (Telegram updates, WhatsApp webhooks), kept in the ledger DB.
    Also remembers the last time each person wrote (WhatsApp's 24-hour window) and messages held for it."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS chat_inbox (
      platform TEXT, chat_id TEXT, msg_id TEXT, seq INTEGER PRIMARY KEY AUTOINCREMENT, author_id TEXT, bot INTEGER,
      content TEXT, reply_to TEXT, at REAL);
    CREATE INDEX IF NOT EXISTS chat_inbox_chat ON chat_inbox(platform, chat_id, seq);
    CREATE TABLE IF NOT EXISTS chat_state (platform TEXT, k TEXT, v TEXT, PRIMARY KEY (platform, k));
    CREATE TABLE IF NOT EXISTS chat_held (id INTEGER PRIMARY KEY, platform TEXT, chat_id TEXT, text TEXT,
      reply_to TEXT, at REAL, sent_at REAL);
    """

    def __init__(self, path: str, platform: str):
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(self.SCHEMA)
        self.platform = platform

    def add(self, chat_id, msg_id, author_id, content, *, bot=False, reply_to=None, at=None) -> None:
        if self.db.execute("SELECT 1 FROM chat_inbox WHERE platform=? AND chat_id=? AND msg_id=?",
                           (self.platform, str(chat_id), str(msg_id))).fetchone():
            return
        self.db.execute("INSERT INTO chat_inbox(platform,chat_id,msg_id,author_id,bot,content,reply_to,at) VALUES(?,?,?,?,?,?,?,?)",
                        (self.platform, str(chat_id), str(msg_id), str(author_id), 1 if bot else 0, content or "",
                         str(reply_to) if reply_to else None, at or time.time()))

    def latest(self, chat_id, limit: int = 15) -> list[dict]:
        rows = self.db.execute("SELECT * FROM chat_inbox WHERE platform=? AND chat_id=? ORDER BY seq DESC LIMIT ?",
                               (self.platform, str(chat_id), int(limit))).fetchall()
        # "id" is the inbox sequence (sorts in arrival order on every platform); reply_to stays the platform's id
        return [{"id": str(r["seq"]), "platform_id": r["msg_id"], "author_id": r["author_id"], "bot": bool(r["bot"]),
                 "content": r["content"], "timestamp": r["at"], "reply_to": r["reply_to"]} for r in rows]

    def last_from(self, chat_id) -> float | None:
        r = self.db.execute("SELECT MAX(at) FROM chat_inbox WHERE platform=? AND chat_id=? AND bot=0",
                            (self.platform, str(chat_id))).fetchone()
        return r[0] if r and r[0] else None

    def get(self, k: str, default=None):
        r = self.db.execute("SELECT v FROM chat_state WHERE platform=? AND k=?", (self.platform, k)).fetchone()
        return r["v"] if r else default

    def put(self, k: str, v) -> None:
        self.db.execute("INSERT INTO chat_state VALUES(?,?,?) ON CONFLICT(platform,k) DO UPDATE SET v=excluded.v",
                        (self.platform, k, str(v)))


class ShadowGuard:
    """Shadow (test) mode: wraps any chat adapter so the only place anything can be sent is one user's DM.

    Every send goes to that DM with no mentions allowed (a tagged owner is shown, never notified). Posting to any
    other channel, starting threads, or messaging anyone else raises, so a routing bug can't reach a real person.
    Reads are passed through (replies in the shadow DM are read and acted on).
    """

    def __init__(self, inner, shadow_user_id: str):
        self.inner = inner
        self.user = str(shadow_user_id)
        self._ch: str | None = None

    def _dm_channel(self) -> str:
        if self._ch is None:
            self._ch = str(self.inner.open_dm(self.user))
        return self._ch

    def open_dm(self, user_id: str) -> str:
        if str(user_id) != self.user:
            raise ChatError("shadow mode: messages to anyone but the shadow user are blocked")
        return self._dm_channel()

    def dm(self, user_id: str, text: str, mentions: bool = False, attach: dict | None = None, reply_to: str | None = None) -> tuple[str, str]:
        if str(user_id) != self.user:
            raise ChatError("shadow mode: messages to anyone but the shadow user are blocked")
        ch = self._dm_channel()
        return ch, self.post(ch, text, attach=attach, reply_to=reply_to)

    def post(self, channel_id: str, text: str, mentions: bool = False, attach: dict | None = None, reply_to: str | None = None) -> str:
        if str(channel_id) != self._dm_channel():
            raise ChatError("shadow mode: posting outside the shadow DM is blocked")
        kw = {k: v for k, v in (("attach", attach), ("reply_to", reply_to)) if v}
        return self.inner.post(channel_id, text, mentions=False, **kw)

    def post_in_thread(self, thread_id: str, text: str, attach: dict | None = None) -> str:
        return self.post(thread_id, text, attach=attach)

    def start_thread(self, channel_id: str, message_id: str, name: str) -> str:
        raise ChatError("shadow mode: threads are not started")

    def latest(self, channel_or_thread_id: str, limit: int = 15) -> list[dict]:
        return self.inner.latest(channel_or_thread_id, limit=limit)
