"""The onboarding interview: each agent asks each teammate it serves what they want watched, one short question
at a time, confirms back in 3 lines, and saves it as a personal watch on top of the default layer.

Proactive Harness owns the questions, their order, the confirmation's length and the saved record. The agent reads the
person's free-text answers (that needs understanding) and calls answer() with what it heard.
Later changes: "watch X" / "stop watching X" in a DM with the agent → save_watch() / stop_watch().
"""
from __future__ import annotations

import json
import re

from . import compose as C
from .timeutil import iso, utcnow

QUESTIONS = [
    ("what", "Hi {name}, I'm {agent}. Besides the usual checks, what do you want me to keep an eye on for you? A number, a product, a channel, anything."),
    ("cadence", "How often should I check it? Live, hourly, daily or weekly."),
    ("bad", "What counts as bad? For example \"ROAS under 3\" or \"down 20% vs last week\"."),
    ("good", "Any good news worth a ping? Say skip if not."),
    ("then_do", "When it happens, what would you want? I can tell you, or line up the fix for your go."),
]
CADENCES = {"live": "live", "realtime": "live", "hourly": "hourly", "hour": "hourly", "daily": "daily", "day": "daily",
            "weekly": "weekly", "week": "weekly"}


class InterviewError(ValueError):
    pass


def check_plain(text: str, max_lines: int = 3) -> None:
    lines = text.split("\n")
    probs = []
    if len(lines) > max_lines:
        probs.append(f"{len(lines)} lines; the limit is {max_lines}")
    for i, l in enumerate(lines, 1):
        if len(l) > C.MAX_LINE:
            probs.append(f"line {i} is over {C.MAX_LINE} characters")
        if C._MARKDOWN.search(l) or C._DASHES.search(l):
            probs.append(f"line {i} has markdown or a long dash")
    if probs:
        raise C.ComposeError(probs)


def start(store, team, *, agent: str, person: str, chat=None, agent_display: str | None = None) -> str:
    """Open (or reopen) the interview and send the first question as a DM. Returns the text sent."""
    p = team.people[person]
    q = QUESTIONS[0][1].format(name=person, agent=agent_display or agent)
    dm_channel = None
    if chat is not None:
        dm_channel, _ = chat.dm(p["chat_id"], q)
    store.db.execute("INSERT INTO interviews(person,agent,step,draft,status,dm_channel,updated_at) VALUES(?,?,0,'{}','open',?,?) "
                     "ON CONFLICT(person,agent) DO UPDATE SET step=0, draft='{}', status='open', dm_channel=excluded.dm_channel, updated_at=excluded.updated_at",
                     (person, agent, dm_channel, iso(utcnow())))
    store.audit(agent, "interview start", None, {"person": person})
    return q


def state(store, *, agent: str, person: str) -> dict:
    r = store.db.execute("SELECT * FROM interviews WHERE person=? AND agent=?", (person, agent)).fetchone()
    if r is None:
        return {"status": "none"}
    step = r["step"]
    return {"status": r["status"], "step": step, "draft": json.loads(r["draft"]),
            "next_question": QUESTIONS[step][1].format(name=person, agent=agent) if r["status"] == "open" and step < len(QUESTIONS) else None}


def answer(store, *, agent: str, person: str, field: str, value: str) -> dict:
    """Record what the person said for the current question. Returns the next thing to send (a question, or the
    3-line confirmation). The agent sends exactly the returned `say` text."""
    st = state(store, agent=agent, person=person)
    if st["status"] != "open":
        raise InterviewError("no open interview; call start first")
    step = st["step"]
    expected = QUESTIONS[step][0]
    if field != expected:
        raise InterviewError(f"the current question is {expected!r}, not {field!r}")
    v = " ".join(str(value).split()).strip()
    if field == "cadence":
        key = next((c for c in CADENCES if re.search(rf"\b{c}\b", v.lower())), None)
        if key is None:
            return {"say": "Live, hourly, daily or weekly?", "step": step}
        v = CADENCES[key]
    if field == "good" and v.lower() in ("skip", "no", "none", "nothing", "-"):
        v = ""
    if field in ("what", "bad") and len(v) < 3:
        return {"say": QUESTIONS[step][1].split("?")[0] + "?", "step": step}
    draft = st["draft"]
    draft[field] = v[:140]
    step += 1
    status = "open" if step < len(QUESTIONS) else "confirming"
    store.db.execute("UPDATE interviews SET step=?, draft=?, status=?, updated_at=? WHERE person=? AND agent=?",
                     (step, json.dumps(draft, ensure_ascii=False), status, iso(utcnow()), person, agent))
    if status == "open":
        return {"say": QUESTIONS[step][1], "step": step}
    return {"say": confirmation(draft), "step": step, "confirming": True}


def confirmation(d: dict) -> str:
    good = f"; good: {d['good']}" if d.get("good") else ""
    text = (f"Watching: {d['what']}, {d['cadence']}.\n"
            f"Bad: {d['bad']}{good}.\n"
            f"Then: {d.get('then_do') or 'tell you'}. Reply ok, or tell me what to change.")
    lines = text.split("\n")
    lines = [l if len(l) <= C.MAX_LINE else l[:C.MAX_LINE - 1] + "…" for l in lines]
    text = "\n".join(lines)
    check_plain(text)
    return text


def confirm(store, *, agent: str, person: str) -> dict:
    """The person said ok: save the watch. Returns the line to send."""
    r = store.db.execute("SELECT * FROM interviews WHERE person=? AND agent=?", (person, agent)).fetchone()
    if r is None or r["status"] != "confirming":
        raise InterviewError("nothing to confirm")
    d = json.loads(r["draft"])
    wid = save_watch(store, agent=agent, person=person, **{k: d.get(k, "") for k in ("what", "cadence", "bad", "good", "then_do")})
    store.db.execute("UPDATE interviews SET status='done', updated_at=? WHERE person=? AND agent=?", (iso(utcnow()), person, agent))
    return {"say": "Saved. Anything else to watch? Tell me, or say done.", "watch_id": wid}


def request(store, *, agent: str, person: str, what: str) -> str:
    """A watch asked for outside the interview (e.g. in a calibration reply, after the person's yes): open the
    interview with "what" filled in and return the next question (how often). The agent carries on as usual."""
    draft = json.dumps({"what": " ".join(what.split())[:140]}, ensure_ascii=False)
    store.db.execute("INSERT INTO interviews(person,agent,step,draft,status,updated_at) VALUES(?,?,1,?,'open',?) "
                     "ON CONFLICT(person,agent) DO UPDATE SET step=1, draft=excluded.draft, status='open', updated_at=excluded.updated_at",
                     (person, agent, draft, iso(utcnow())))
    store.audit(agent, "watch requested", None, {"person": person, "what": what[:140]})
    return QUESTIONS[1][1]


def _name(what: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", what.lower()).strip("-")[:40] or "watch"


def save_watch(store, *, agent: str, person: str, what: str, cadence: str, bad: str, good: str = "", then_do: str = "", layer: str = "personal") -> int:
    if cadence not in set(CADENCES.values()):
        raise InterviewError("cadence must be live, hourly, daily or weekly")
    name = _name(what)
    store.db.execute("UPDATE watches SET active=0, stopped_at=? WHERE person=? AND agent=? AND name=? AND active=1", (iso(utcnow()), person, agent, name))
    cur = store.db.execute("INSERT INTO watches(person,agent,name,what,cadence,bad,good,then_do,layer,active,created_at) VALUES(?,?,?,?,?,?,?,?,?,1,?)",
                           (person, agent, name, what, cadence, bad, good or None, then_do or None, layer, iso(utcnow())))
    store.audit(agent, "watch saved", None, {"person": person, "name": name, "layer": layer})
    return cur.lastrowid


def stop_watch(store, *, agent: str, person: str, name_or_text: str) -> str:
    """'stop watching X': matches by name or by words in what. Returns the line to send."""
    rows = store.db.execute("SELECT * FROM watches WHERE person=? AND agent=? AND active=1 AND layer='personal'", (person, agent)).fetchall()
    key = _name(name_or_text)
    hits = [r for r in rows if r["name"] == key or key in r["name"] or name_or_text.lower() in r["what"].lower()]
    if not hits:
        return "I'm not watching that for you. Say \"my watches\" to see the list."
    if len(hits) > 1:
        return "Which one? " + "; ".join(r["what"] for r in hits[:4])
    store.db.execute("UPDATE watches SET active=0, stopped_at=? WHERE id=?", (iso(utcnow()), hits[0]["id"]))
    store.audit(agent, "watch stopped", None, {"person": person, "name": hits[0]["name"]})
    return f"Stopped watching {hits[0]['what']}."


def list_watches(store, *, agent: str, person: str | None = None) -> list[dict]:
    q = "SELECT id, person, name, what, cadence, bad, good, then_do, layer FROM watches WHERE agent=? AND active=1"
    args = [agent]
    if person:
        q += " AND person=?"
        args.append(person)
    return [dict(r) for r in store.db.execute(q + " ORDER BY person, id", args)]


EVERY = {"live": 15, "hourly": 60, "daily": 24 * 60, "weekly": 7 * 24 * 60}  # minutes; "live" = every 15 min


def due_watches(store, *, agent: str, now=None) -> list[dict]:
    """Personal watches whose cadence has come round. The judge job checks each against the data and calls
    add_event(kind="watch.<id>") when the person's bad (or good) condition holds; then mark_checked()."""
    from datetime import timedelta
    from .timeutil import from_iso
    now = now or utcnow()
    out = []
    for r in store.db.execute("SELECT * FROM watches WHERE agent=? AND active=1 AND layer='personal'", (agent,)):
        last = from_iso(r["last_checked"]) if r["last_checked"] else None
        if last is None or now - last >= timedelta(minutes=EVERY.get(r["cadence"], 60)):
            out.append({k: r[k] for k in ("id", "person", "what", "cadence", "bad", "good", "then_do")})
    return out


def mark_checked(store, watch_id: int, now=None) -> None:
    store.db.execute("UPDATE watches SET last_checked=? WHERE id=?", (iso(now or utcnow()), watch_id))
