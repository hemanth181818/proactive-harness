"""Is this a Proactive Harness message? For the agents: when someone replies (Discord reply) to a message, Hermes shows the
agent the quoted text ("[Replying to your previous message: "..."]"). If the quoted text is a Proactive Harness message,
Proactive Harness answers the reply itself and the agent stays silent; otherwise the agent answers as usual.

Read-only: it opens the ledger read-only and only compares text. Exposed to the agents as an MCP tool
is_proactive_harness_message(text, message_id).
"""
from __future__ import annotations

import re
import sqlite3

LEDGER = ""  # the install's ledger path (Config.store_path)
_TAG = re.compile(r"<@!?\d+>")
_SHAPES = [
    re.compile(r"^\[test \u2192 would DM ", re.M),
    re.compile(r"^(?:Still open|Checking back|Back on this|Changed|Done|Undone|Saved|Didn't land|Kept|Ok, kept)\b", re.M),
    re.compile(r"confirm the lines I'll ping you on|All fine, or anything to change\?"),
    re.compile(r"\bhere\. I'll DM you about "),
    re.compile(r"Want .{1,40} as your line\?|Want them in your daily summary instead\?"),
    re.compile(r"^Proactive Harness is live\.", re.M),
    re.compile(r"^Still open from September: ", re.M),
]


def _norm(t: str) -> str:
    t = _TAG.sub("", t or "")
    t = re.sub(r"^\[test \u2192 would DM [^\]]*\]\s*", "", t.strip())
    return " ".join(t.split()).lower()


def shape(text: str) -> bool:
    t = text or ""
    if re.search(r"^Why: ", t, re.M) and re.search(r"^Do: ", t, re.M):
        return True
    return any(rx.search(t) for rx in _SHAPES)


def is_proactive_harness_message(text: str = "", message_id: str = "", ledger: str = LEDGER) -> dict:
    """{"proactive_harness": bool, "why": str}. True when the id is one Proactive Harness sent, or the text matches a message it sent
    in the last 30 days (or has the unmistakable shape of one)."""
    try:
        db = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    except sqlite3.Error:
        db = None
    try:
        if db is not None and message_id:
            if db.execute("SELECT 1 FROM sent WHERE message_id=?", (str(message_id).strip(),)).fetchone():
                return {"proactive_harness": True, "why": "Proactive Harness sent that message"}
        n = _norm(text)
        if db is not None and len(n) >= 12:
            for (t,) in db.execute("SELECT text FROM outbox WHERE sent_at >= datetime('now', '-30 days') ORDER BY id DESC LIMIT 3000"):
                m = _norm(t)
                if m == n or (len(n) >= 40 and (m.startswith(n[:120]) or n.startswith(m[:120]))):
                    return {"proactive_harness": True, "why": "matches a message Proactive Harness sent"}
    except sqlite3.Error:
        pass
    finally:
        if db is not None:
            db.close()
    if shape(text):
        return {"proactive_harness": True, "why": "has the shape of a Proactive Harness message"}
    return {"proactive_harness": False, "why": "not a Proactive Harness message: answer it normally"}
