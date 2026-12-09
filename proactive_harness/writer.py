"""Outbound text written by the agent's model from an item's facts (2026-12-09: "the message structure should be
cleaner"). The draft is checked in code before it's sent: every number in it must come from the facts, no
item codes, no emojis, no stacked labels, short. If the check fails (or there's no model), a clean simple sentence
built from the facts is used instead. The composer's line checks still run on whatever is sent."""
from __future__ import annotations

import json
import re
import subprocess

STYLE = """You write one short Discord DM from a work assistant to a teammate.
Keep it as short as a teammate's message, usually 1 to 3 short lines. Lead with the point: the thing, the number that matters, and the one thing to do. Add why only if it isn't obvious, in a few words. Cut everything else (extra metrics, caveats, background). No greeting, no sign-off.
End with the action as your offer, not an order: if "what you can do for them" lists a change you can make, ask whether they want you to do it ("Want me to pause it?", "Should I raise bids 20%?"). If you can't make the change, offer the next best thing you can do, or ask what they'd like. Never offer anything that isn't in that list.
Never: emojis, bullet points, markdown, labels like "Why:" or "Do:", item codes (like K106), stacked time stamps, instructions about how to reply.
Say the kind of thing naturally ("The summer sale campaign on Amazon", "Blue mug stock"), not as a label.
At most one time cue, worked in naturally (e.g. "since 12:22 pm today"). Use only facts and numbers given below; never add a number that isn't there.
Reply with the message text only."""

DIGEST = """You write one short Discord DM from a work assistant to a teammate, covering several small things at once.
If the facts say to tell them something else too, put it in the same message. Write it naturally, like a colleague's quick note: one short line per item (a line break between items, no blank lines), each with the number that matters and the one thing to do, nothing else. Items of the same kind can share a line. No numbering, no header like "3 small things", no greeting or sign-off.
Where an item has an action, word it as your offer (see "what you can do for them"), never as an order; never offer what isn't listed.
Never: emojis, bullet symbols, markdown, labels like "Why:" or "Do:", item codes, instructions about how to reply. Use only the facts and numbers given; never add a number.
Reply with the message text only."""

_REF = re.compile(r"\b[A-Z]\d{2,6}\b")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿⬀-⯿️]")
_STACK = re.compile(r"(?im)^(?:from (?:this|yesterday|today)\b|\w{3} \d{1,2} \w{3}, \d+ small things?|why:|do:|\d+\.\s)")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _nums(t: str) -> set:
    out = set()
    for m in _NUM.findall(t or ""):
        v = m.replace(",", "")
        try:
            f = float(v)
        except ValueError:
            continue
        out.add(f"{f:g}")
    return out


def check(draft: str, facts_text: str, *, max_lines: int = 3, max_chars: int = 420) -> list[str]:
    """Problems with a model draft; [] means it can be sent."""
    p = []
    d = (draft or "").strip()
    if not d:
        return ["empty"]
    if len(d) > max_chars:
        p.append("too long")
    if len([x for x in d.splitlines() if x.strip()]) > max_lines:
        p.append("too many lines")
    if _REF.search(d):
        p.append("item code")
    if "<@" in d or "<#" in d:
        p.append("mention")
    if _EMOJI.search(d):
        p.append("emoji")
    if _STACK.search(d):
        p.append("stacked label")
    if re.search(r"(?i)\breply (?:with|by|in)\b|later \d|why \d", d):
        p.append("reply syntax")
    extra = _nums(d) - _nums(facts_text)
    if extra:
        p.append("numbers not in the facts: " + ", ".join(sorted(extra)[:4]))
    return p


def _call(command: list, prompt: str, timeout: float) -> str:
    try:
        r = subprocess.run(command, input=prompt, capture_output=True, text=True, timeout=timeout, encoding="utf-8")
        return (r.stdout or "").strip()
    except Exception:
        return ""


def write(cfg, agent: str, facts: dict, fallback: str, *, digest: bool = False, call=None, max_lines: int | None = None) -> tuple[str, str]:
    """(text, source): source is "model" or "template"."""
    c = (cfg.agents.get(agent) or {}).get("classifier") or cfg.raw.get("classifier")
    if not cfg.raw.get("model_writes", True) or not (c and c.get("command")) and call is None:
        return fallback, "template"
    facts_text = json.dumps(facts, ensure_ascii=False, default=str)
    prompt = (DIGEST if digest else STYLE) + "\n\nFacts:\n" + facts_text
    cmd = [x.replace("{agent}", agent) for x in (c or {}).get("command", [])]
    draft = (call or (lambda pr: _call(cmd, pr, float((c or {}).get("timeout", 30)) * 1.5)))(prompt)
    draft = "\n".join(x.strip() for x in draft.strip().strip('"').strip().splitlines() if x.strip())
    probs = check(draft, facts_text + " " + fallback, max_lines=max_lines or (6 if digest else 3), max_chars=(700 if digest else 420))
    if probs:
        return fallback, "template"
    return draft, "model"


def plain_fallback(what: str, why: str = "", do: str = "") -> str:
    """A clean simple sentence from the facts (no stacked labels)."""
    parts = [x.strip().rstrip(".") for x in (what, why, do) if x and x.strip()]
    return ". ".join(p[:1].upper() + p[1:] for p in parts) + "." if parts else ""


# ---- outbound: turn a queued message into a clean one -------------------------------------------------------
_HEAD_MENTIONS = re.compile(r"^((?:<@!?\w+>\s*)+)")
_DIGEST_HEAD = re.compile(r"(?i)^(?:[A-Za-z]{3} \d{1,2} [A-Za-z]{3}|today)?,?\s*(?:\d+ small things?|what i learned this week):\s*$")
_CLOCK = r"\d{1,2}(?::\d{2})? ?[ap]m"
_WHEN_HEAD = re.compile(r"(?i)^(?:from (?:this (?:morning|afternoon|evening) \([^)]*\)|yesterday " + _CLOCK + r"|[A-Za-z]{3} \d{1,2} [A-Za-z]{3}, " + _CLOCK + r")"
                        r"(?:, red)?|still open(?:, red)?):\s*")
_NUMBERED = re.compile(r"^\d+\.\s+")
_LABEL = re.compile(r"(?i)^(?:why|do):\s*")
_REPLY_HINT = re.compile(r"(?i)\s*\bgo / later / why\b\.?\s*$")

KIND_WORDS = {
    "ping": "a new alert",
    "remind": "a reminder about something sent earlier that hasn't been answered",
    "remind_red": "an urgent reminder about something sent earlier that hasn't been answered",
    "close": "a short closing note: the thing sorted itself out, nothing to do",
    "digest": "the daily round-up of small open things",
}


def clean(text: str) -> tuple[str, str]:
    """(leading mention, body) with the stacked labels taken out: no 'Wed 9 Dec, 5 small things:' header, no
    numbering, no 'From this afternoon (12:22 pm):' prefix. Used as the fallback when the model's draft fails."""
    t = (text or "").strip()
    m = _HEAD_MENTIONS.match(t)
    mention = m.group(1).strip() if m else ""
    t = t[m.end():] if m else t
    out = []
    for ln in t.splitlines():
        ln = ln.strip()
        if not ln or _DIGEST_HEAD.match(ln):
            continue
        ln = _NUMBERED.sub("", ln)
        ln = _LABEL.sub("", ln)
        ln = _REPLY_HINT.sub("", ln)
        w = _WHEN_HEAD.match(ln)
        if w:
            ln = ln[w.end():]
            ln = ln[:1].upper() + ln[1:]
        out.append(ln)
    return mention, "\n".join(out)


def outbound(cfg, agent: str, kind: str, text: str, *, details: list | None = None, also: list | None = None,
             first_sent: str = "", can_do: list | None = None, call=None) -> tuple[str, str]:
    """The text to send for a queued ping/remind/digest/close: (text, "model"|"template"). `details` are the items'
    own facts (what/why/do), `also` are other messages to the same person folded into this one (a close due at the
    same moment). The mention stays first, unchanged; the model never writes it."""
    mention, body = clean(text)
    extra = []
    for a in also or []:
        _, b = clean(a)
        if b:
            extra.append(b)
    fallback = "\n".join(x for x in [body, *extra] if x)
    # only the queued wording: it is the state when it was queued (a reminder carries the current numbers, the
    # item's first facts would contradict it). `details` is kept for callers but not given to the model.
    facts = {"type of message": KIND_WORDS.get(kind, "a message"), "current wording": body}
    if first_sent:
        facts["first sent"] = first_sent
    if kind != "close":
        facts["what you can do for them"] = list(can_do or []) or [
            "you can't make this change yourself; you can remind them later or keep watching and tell them when it moves"]
    if extra:
        facts["also tell them, in the same message"] = extra
    many = kind == "digest" or bool(extra)
    n_lines = len([x for x in fallback.splitlines() if x.strip()])
    out, src = write(cfg, agent, facts, fallback, digest=many, call=call, max_lines=max(3, n_lines + 1) if many else 3)
    return (f"{mention} {out}" if mention else out), src
