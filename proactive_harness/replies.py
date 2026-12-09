"""Reply grammar. Pure code: a model never decides what "later mon" means."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .timeutil import DAYS, Hours

GO = {"go", "yes", "y", "do it", "doit", "approve", "approved", "ok go", "go ahead", "👍", "✅", "ship it"}
STOP = {"stop", "stop these", "not useful", "no", "nope", "drop", "dismiss", "ignore", "👎", "❌"}
WHY = {"why", "why?", "details", "more", "explain"}
DONE = {"done", "did it", "done manually", "fixed"}
UNDO = {"undo", "revert", "put it back", "roll back", "rollback"}

_LATER = re.compile(r"^(?:later|snooze|remind me)(?:\s+(?:in\s+)?(.+))?$")
_DUR = re.compile(r"^(\d+)\s*(m|min|mins|minutes|h|hr|hrs|hour|hours|d|day|days)$")


@dataclass
class Parsed:
    kind: str  # go | later | why | stop | stop_kind | done | undo | text
    until: datetime | None = None
    note: str = ""
    change: dict | None = None   # an approve with a change: {"pct"} | {"to"} | {"qty"}
    confidence: float = 1.0      # strict commands are 1.0; phrases ~0.9; the model says its own
    source: str = "grammar"      # grammar | phrases | model


def parse(text: str, *, now: datetime, hours: Hours, default_later_hours: float = 4.0) -> Parsed:
    t = " ".join(text.strip().lower().split())
    t = re.sub(r"^(<@!?\d+>\s*)+", "", t)  # a reply that tags the bot
    t = re.sub(r"\s*[·.,!]*\s*[ksfdx]\d{1,6}$", "", t).strip(" .!")  # "go K142"
    if t in GO:
        return Parsed("go")
    if t in WHY:
        return Parsed("why")
    if t == "stop these" or t == "stop this kind" or t == "mute":
        return Parsed("stop_kind")
    if t in STOP:
        return Parsed("stop")
    if t in DONE:
        return Parsed("done")
    if t in UNDO:
        return Parsed("undo")
    m = _LATER.match(t)
    if m:
        until = later_until(m.group(1), now=now, hours=hours, default_hours=default_later_hours)
        if until is None:
            return Parsed("text", note=text)
        return Parsed("later", until=until)
    return Parsed("text", note=text)


def later_until(spec: str | None, *, now: datetime, hours: Hours, default_hours: float = 4.0) -> datetime | None:
    """When a snoozed ping comes back.

    later            4 working hours; if that lands in quiet hours, the next working start
    later 2h / 30m   that long in clock time, moved out of quiet hours
    later tomorrow   tomorrow at the person's working start
    later mon        the next Monday at working start
    later 3d         3 days, at working start
    """
    if not spec:
        return hours.add_working(now, timedelta(hours=default_hours))
    s = spec.strip()
    m = _DUR.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        if unit.startswith("d"):
            base = now + timedelta(days=n)
            return hours.next_work_start(base - timedelta(seconds=1)) if not hours.working(base) else base
        delta = timedelta(minutes=n) if unit.startswith("m") else timedelta(hours=n)
        return hours.out_of_quiet(now + delta)
    if s in ("tomorrow", "tmrw", "tmr"):
        lt = hours.local(now)
        tomorrow = datetime.combine((lt + timedelta(days=1)).date(), hours.work_start, tzinfo=hours.tz)
        return tomorrow.astimezone(timezone.utc)
    if s[:3] in DAYS:
        lt = hours.local(now)
        target = DAYS.index(s[:3])
        ahead = (target - lt.weekday()) % 7 or 7
        d = (lt + timedelta(days=ahead)).date()
        return datetime.combine(d, hours.work_start, tzinfo=hours.tz).astimezone(timezone.utc)
    if s in ("next week",):
        return later_until("mon", now=now, hours=hours)
    return None


# ---- natural replies (2026-12-09: "if he replies anything, yes, sure, whatever, not only go") ------------------
# Layer 1: a broad phrase layer, English and Hinglish, with typos and emoji. Layer 2 (optional): the agent's own
# model, one bounded call (see classify_with_model). Writes never run on a guess: the caller asks back once unless
# the intent is a clear approve (confidence >= CONFIRM_AT).
import json as _json
import subprocess as _subprocess

CONFIRM_AT = 0.85

_YES = (r"ok(?:ay|k)?|okie|kk|yes+|yess|yep|yup|yeah|ya|yea|sure|go|go ahead|goahead|do it|doit|fine|sounds good|lgtm|"
        r"approved?|approve it|confirm(?:ed)?|ship it|please do|pls do|plz do|proceed|haan|haa|ha|han|ji|ji haan|kar do|kardo|"
        r"karo|kar dijiye|kar dena|theek hai|thik hai|thik h|theek h|chalega|bilkul|zaroor|done kar do|👍|✅|👌|🙏|💯|✔️|✔")
_APPROVE = re.compile(rf"^(?:{_YES})(?:[ ,]+(?:{_YES}|please|pls|plz|ji|bhai|yaar|bro|now|then|go for it))*[.! ]*$")
_DECLINE = re.compile(r"^(?:no+|nope|nah|na|don'?t|dont|do not|skip|skip it|leave it|leave|drop it|not needed|not required|ignore|"
                      r"cancel|stop|not this one|nahi|nahin|nai|mat karo|mat kar|rehne do|rehnde|chhod do|chod do|chodo|👎|❌|🚫)"
                      r"(?:\s+(?:please|pls|bhai|yaar|ji|for now))*[.! ]*$")
_DONE = re.compile(r"^(?:done|did it|i did it|already did|already done|done already|done manually|fixed|handled|taken care|sorted|"
                   r"ho gaya|hogaya|ho gya|kar diya|kardiya|kar dia|done hai|ho chuka)[.! ]*$")
_WHY = re.compile(r"^(?:why\??|why so\??|how come\??|details?|more|explain|what'?s the data\??|show (?:me )?the data|source\??|"
                  r"kyun\??|kyu\??|kyon\??|kaise\??|kya data hai\??|kaha se\??)[.! ]*$")
_LATER_NAT = re.compile(r"^(?:later|not now|abhi nahi|baad mein|baad me|baadme|after lunch|tomorrow|tmrw|tmr|kal|kal dekhte hain|"
                    r"kal dekhenge|in the evening|evening|next week|on monday|monday|remind me(?: later)?|snooze|hold|wait|"
                    r"give it a day|let me check|let me think|will check|dekhta hoon|dekhti hoon|check karke batata hoon)\b(?P<rest>.*)$")
_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:%|percent|pc)")
_MONEY = re.compile(r"(?:[₹$€£]|rs\.?|inr|usd|eur)\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*(?:rs|rupees|₹|dollars?|euros?)", re.I)
_QTY = re.compile(r"(?:send|ship|order|move|transfer|make it|only|just)?\s*(\d[\d,]*)\s*(?:units?|pcs|pieces)?\b(?:\s*(?:not|instead of)\s*\d[\d,]*)?")


def parse_change(t: str) -> dict | None:
    """'yes but 10%' -> {"pct": 10}; 'cut it to ₹6' -> {"to": 6.0}; 'send 500 not 667' -> {"qty": 500}."""
    m = _PCT.search(t)
    if m:
        return {"pct": float(m.group(1))}
    m = _MONEY.search(t)
    if m:
        return {"to": float((m.group(1) or m.group(2)).replace(",", ""))}
    m = re.search(r"(?:send|ship|order|transfer|make it|only|just|do|cut it to|set it to|raise it to)\s+(\d[\d,]*)", t)
    if m:
        return {"qty": float(m.group(1).replace(",", ""))}
    m = re.search(r"\b(\d[\d,]*)\s*(?:units?|pcs|pieces)?\s*(?:not|instead of)\s*\d", t)
    if m:
        return {"qty": float(m.group(1).replace(",", ""))}
    return None


def _norm(text: str) -> str:
    t = " ".join(text.strip().lower().split())
    t = re.sub(r"^(<@!?\d+>\s*)+", "", t)
    t = re.sub(r"\s*[·.,!]*\s*[ksfdx]\d{1,6}$", "", t).strip()
    t = t.replace("’", "'")
    return t


def _later_until(t: str, *, now, hours, default_hours):
    if "after lunch" in t:
        lt = hours.local(now)
        target = datetime.combine(lt.date(), datetime.strptime("14:30", "%H:%M").time(), tzinfo=hours.tz)
        return (target if target > lt else target + timedelta(days=1)).astimezone(timezone.utc)
    if "evening" in t:
        lt = hours.local(now)
        target = datetime.combine(lt.date(), datetime.strptime("18:00", "%H:%M").time(), tzinfo=hours.tz)
        return (target if target > lt else target + timedelta(days=1)).astimezone(timezone.utc)
    if re.search(r"\b(tomorrow|tmrw|tmr|kal)\b", t):
        return later_until("tomorrow", now=now, hours=hours)
    if re.search(r"\b(next week|monday|on monday)\b", t):
        return later_until("mon", now=now, hours=hours)
    m = re.search(r"(\d+)\s*(m|min|mins|minutes|h|hr|hrs|hour|hours|d|day|days)\b", t)
    if m:
        return later_until(f"{m.group(1)}{m.group(2)}", now=now, hours=hours) or later_until(None, now=now, hours=hours, default_hours=default_hours)
    return later_until(None, now=now, hours=hours, default_hours=default_hours)


def understand(text: str, *, now: datetime, hours: Hours, default_later_hours: float = 4.0, model=None) -> Parsed:
    """A teammate's reply -> Parsed(kind, until, note, change, confidence, source). kind: go | later | why | stop |
    stop_kind | done | undo | text. Strict commands first (parse), then the phrase layer, then the model (if given)."""
    strict = parse(text, now=now, hours=hours, default_later_hours=default_later_hours)
    if strict.kind != "text":
        return strict
    t = _norm(text)
    if not t:
        return strict
    if _APPROVE.match(t):
        return Parsed("go", confidence=0.97, source="phrases")
    if _DECLINE.match(t):
        return Parsed("stop", confidence=0.95, source="phrases")
    if _DONE.match(t):
        return Parsed("done", confidence=0.95, source="phrases")
    if _WHY.match(t):
        return Parsed("why", confidence=0.95, source="phrases")
    m = _LATER_NAT.match(t)
    if m and not re.search(r"\b(no|nahi|don'?t)\b", m.group("rest") or ""):
        return Parsed("later", until=_later_until(t, now=now, hours=hours, default_hours=default_later_hours), confidence=0.9, source="phrases")
    # approve with a change: "yes but 10%", "ok do 15% instead", "haan 500 bhejo", "cut it to ₹6", "send 500 not 667"
    lead = re.match(r"^(?:ok(?:ay)?|yes|yeah|yep|sure|fine|haan|haa|ha|go|go ahead|do it|kar do|theek hai|thik hai)\b[ ,]*(?:but|par|lekin|only|just|with)?\s*(.*)$", t)
    change = parse_change(t)
    if change and (lead or re.match(r"^(?:cut|raise|set|make|send|ship|do|move|transfer|reduce|increase|lower)\b", t)):
        return Parsed("go", change=change, confidence=0.9, source="phrases")
    if change:  # a number with no approve word ("10% maybe?"): likely a change, but ask back before acting
        return Parsed("go", change=change, confidence=0.6, source="phrases")
    if model is not None:
        out = model(text)
        if out:
            kind = {"approve": "go", "approve_with_change": "go", "snooze": "later", "question": "why", "decline": "stop",
                    "done": "done", "undo": "undo"}.get(out.get("intent", ""), "text")
            if kind != "text":
                until = _later_until(t, now=now, hours=hours, default_hours=default_later_hours) if kind == "later" else None
                conf = float(out.get("confidence") or 0.5)
                if kind in ("go", "undo"):  # a model's yes is never enough to run something: it is always asked back once
                    conf = min(conf, CONFIRM_AT - 0.05)
                return Parsed(kind, until=until, change=out.get("change") or None, confidence=conf, source="model")
    return strict


PROMPT = """Classify a team member's reply to a work alert. Reply with ONE line of JSON and nothing else:
{"intent": "approve" | "approve_with_change" | "snooze" | "question" | "decline" | "done" | "undo" | "other",
 "change": null or {"pct": number} or {"to": number} or {"qty": number}, "confidence": 0.0-1.0}
The alert suggested: %s
The reply (may be English or Hinglish): %s"""


CAL_PROMPT = """A team member is answering a list of alert lines. Which ONE line do they want changed, and to what?
Reply with ONE line of JSON and nothing else: {"line": "<id from the list>" or null, "value": number or null,
 "request": null, or if they ask for something that is NOT one of these lines, a short plain restatement starting with a verb
 (e.g. "also watch Marketplace B ads", "send these at 9 am"), "confidence": 0.0-1.0}
The lines (id: what it is, now):
%s
The reply (may be English or Hinglish): %s"""


PICK_PROMPT = """A team member replied to a message listing these items. Which item(s) do they mean?
Reply with ONE line of JSON and nothing else: {"items": ["<number>", ...] or "all" or null, "confidence": 0.0-1.0}
Use null when the reply doesn't say which. The items:
%s
The reply (may be English or Hinglish): %s"""


def pick_model(command: list, *, timeout: float = 30):
    """One bounded call: (reply text, [(number, item name)]) -> ["1", ...] | "all" | None. Under 0.7 confidence,
    a failure, a timeout or anything that is not that JSON -> None (the person is asked back instead)."""
    def call(text: str, items: list):
        try:
            p = _subprocess.run(command, input=PICK_PROMPT % ("\n".join(f"{i}: {lab}" for i, lab in items), text[:400]),
                                capture_output=True, text=True, timeout=timeout, encoding="utf-8")
            m = re.search(r"\{.*\}", p.stdout or "", re.S)
            out = _json.loads(m.group(0)) if m else {}
            if not isinstance(out, dict) or float(out.get("confidence") or 0) < 0.7:
                return None
            return out.get("items")
        except Exception:
            return None
    return call


def calibration_model(command: list, *, timeout: float = 30):
    """Same bounded call as classify_with_model, for calibration replies. Returns (text, choices) -> dict|None."""
    def call(text: str, choices: str):
        try:
            p = _subprocess.run(command, input=CAL_PROMPT % (choices, text[:400]), capture_output=True,
                                text=True, timeout=timeout, encoding="utf-8")
            m = re.search(r"\{.*\}", p.stdout or "", re.S)
            out = _json.loads(m.group(0)) if m else None
            return out if isinstance(out, dict) and (out.get("line") or out.get("request")) else None
        except Exception:
            return None
    return call


def classify_with_model(command: list, *, timeout: float = 30, suggestion: str = ""):
    """Layer 2: one bounded call to the agent's own model (e.g. Hermes `chat --query-file - -Q --max-turns 1
    --safe-mode`). Returns a function text -> dict|None. Any failure, timeout or non-JSON answer -> None (the caller
    then treats the reply as plain text; nothing is written on it)."""
    def call(text: str):
        try:
            p = _subprocess.run(command, input=PROMPT % (suggestion or "a change", text[:400]), capture_output=True,
                                text=True, timeout=timeout, encoding="utf-8")
            m = re.search(r"\{.*\}", p.stdout or "", re.S)
            out = _json.loads(m.group(0)) if m else None
            return out if isinstance(out, dict) and out.get("intent") else None
        except Exception:
            return None
    return call
