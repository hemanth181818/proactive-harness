"""The harness as tools for your agent (2026-12-09). When an agent is connected, the agent is the only thing that
answers a person's DM; the harness gives it the facts and carries out what the person decided. The harness's own
outbound messages (pings, reminders, summaries, closes) are unchanged. Nothing here writes, blocks or overrides the
agent's reply; the only hard limits are the action gateway's (limits, approvers, read-back, audit, undo, stop all).

  context(person)   what the harness told this person lately, and every open item of theirs with its facts: the numbers,
                    why it fired, the proposed change, who or what created it, whether anything ran (action ledger, with
                    times), the follow-up state and the lines (thresholds) in use
  update(...)       record what the person said or decided about an item, in any words: acknowledged, snooze until a
                    time, dismissed, done, a new line value, or a free-form note. Returns what changed
  act(...)          approve, change and run, or undo an item's change through the action gateway (limits, approvers,
                    read-back, audit, undo and "stop all" all apply as before); validate_only checks without running

People are matched by chat id, by name, or by the id of the message the agent is answering.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from . import gateway as G
from . import learn as L
from .replies import understand
from .timeutil import Hours, from_iso, iso, utcnow

OPEN = ("pending", "queued", "posted", "snoozed", "approved", "digest", "digest_sent")


def person_for(cfg, agent: str, chat=None, person: str = "", message_id: str = "") -> dict | None:
    team = cfg.team
    if person:
        if str(person) in team.by_chat:
            return team.by_chat[str(person)]
        for name, p in team.people.items():
            if name.lower() == str(person).strip().lower():
                return p
    if message_id and chat is not None:  # the message being answered: find whose DM it's in
        for r in cfg.store.db.execute("SELECT DISTINCT channel_id, person FROM sent WHERE agent=? ORDER BY at DESC", (agent,)):
            try:
                msgs = chat.latest(r["channel_id"], limit=20)
            except Exception:
                continue
            m = next((x for x in msgs if str(x.get("id")) == str(message_id)), None)
            if m is not None:
                return team.by_chat.get(str(m.get("author_id")))
    return None


def _local(h, t) -> str:
    if not t:
        return ""
    lt = h.local(from_iso(t))
    return f"{lt.strftime('%a')} {lt.day} {lt.strftime('%b')}, {lt.strftime('%H:%M')}"


def _origin(ev, parts: dict) -> str:
    if ev["kind"].startswith("request."):
        return "a request set up by the harness itself (e.g. a go-live approval test); nobody asked for a change"
    return f"the harness's {ev['agent']} watcher, from its data"


def context(cfg, agent: str, p: dict, now: datetime | None = None) -> dict:
    now = now or utcnow()
    s, name = cfg.store, p["name"]
    h = Hours(p)
    said = [{"at": _local(h, r["sent_at"]), "kind": r["kind"], "item": r["ref"], "text": r["text"]}
            for r in s.db.execute("SELECT * FROM outbox WHERE owner=? AND sent_at IS NOT NULL AND error IS NULL ORDER BY sent_at DESC LIMIT 12", (name,))]
    items = []
    for ev in s.db.execute(f"SELECT * FROM events WHERE owner=? AND status IN ({','.join('?' * len(OPEN))}) ORDER BY first_seen DESC LIMIT 25", (name, *OPEN)):
        nums = json.loads(ev["numbers"] or "{}")
        comp = nums.get("compose") or {}
        parts = json.loads(ev["action"] or "{}")
        ping = s.ping(ev["ref"])
        ran = [{"status": a["status"], "type": a["type"], "params": json.loads(a["params"] or "{}"), "approved_by": a["approver"],
                "at": _local(h, a["at"]), "error": a["error"]} for a in s.db.execute("SELECT * FROM actions WHERE ref=? ORDER BY at", (ev["ref"],))]
        lines = {}
        for key in (L.defs(cfg).get(ev["kind"]) or {}).get("keys", {}):
            v, src = L.get(cfg, ev["kind"], key, name)
            lines[key] = {"value": v, "source": src}
        items.append({
            "ref": ev["ref"], "kind": ev["kind"], "status": ev["status"], "severity": ev["severity"],
            "first_seen": _local(h, ev["first_seen"]), "what": parts.get("what") or comp.get("what") or ev["summary"],
            "why": parts.get("why") or comp.get("why"), "do": parts.get("do") or comp.get("do"), "evidence": parts.get("evidence"),
            "numbers": {"metric": ev["metric"], "value": ev["value"], "direction": ev["direction"], "measured": nums.get("tv")},
            "proposed_change": parts.get("action") or comp.get("action"), "created_by": _origin(ev, parts),
            "changes_run": ran or "none: nothing has been changed for this item",
            "follow_up": ({"sent": _local(h, ping["posted_at"]), "reminders": ping["reminded"], "manager_looped_in": bool(ping["escalated"]),
                           "they_replied": _local(h, ping["last_reply_at"]), "acknowledged": bool(s.switch(f"ack:{ev['ref']}", ""))}
                          if ping else None),
            "lines_in_use": lines})
    return {"person": name, "now": _local(h, iso(now)), "writes": s.switch("writes", "off"), "recently_sent": said, "open_items": items,
            "note": "Facts only. If something isn't here, the harness doesn't know it."}


def _own(cfg, p, ref):
    ev = cfg.store.event(ref)
    if ev is None:
        raise ValueError(f"no item {ref}")
    if ev["owner"] != p["name"] and p["name"] not in (cfg.raw.get("stop_all_by") or []):
        raise ValueError(f"{ref} isn't {p['name']}'s")
    return ev


def update(cfg, agent: str, p: dict, ref: str, kind: str, *, until: str = "", value=None, key: str = "", note: str = "",
           now: datetime | None = None) -> dict:
    """Record what the person said or decided. kind is free-form; common ones are acknowledged, snooze, dismissed,
    done, line (with key and value) and note. Anything else is stored as a note on the item."""
    from .ops import acknowledge, handle
    now = now or utcnow()
    s = cfg.store
    ev = _own(cfg, p, ref)
    k = (kind or "note").strip().lower()
    if note:
        s.audit(p["name"], "said", ref, {"note": note[:500], "kind": kind})
    ch = (s.ping(ref) or {"channel_id": ""})["channel_id"] if s.ping(ref) else ""
    m = {"content": "", "author_id": p["chat_id"], "id": "0"}
    if re.match(r"^(ack|acknowledg|seen|will check|on it|owned)", k):
        acknowledge(cfg, [ref], now, Hours(p))
        return {"changed": "acknowledged: reminders stopped, still watching; one line when it clears, raised once more if still stuck in 2 days"}
    if re.match(r"^(snooze|later|remind)", k):
        out = handle(cfg, agent, ch, dict(m, content=f"later {until}".strip()), {}, now, ref=ref)
        return {"changed": out or "snoozed"}
    if re.match(r"^(dismiss|stop|drop|ignore|not needed)", k):
        out = handle(cfg, agent, ch, dict(m, content="stop"), {}, now, ref=ref)
        return {"changed": out or "dismissed"}
    if re.match(r"^(done|fixed|handled|resolved)", k):
        out = handle(cfg, agent, ch, dict(m, content="done"), {}, now, ref=ref)
        return {"changed": out or "marked done"}
    if re.match(r"^(line|threshold)", k) and key and value is not None:
        said = L.apply_calibration(cfg, agent, {"person": p["name"], "changes": [(ev["kind"], key, float(value))], "ok_all": False, "self": True}, now)
        return {"changed": said}
    s.audit(p["name"], "note", ref, {"kind": kind, "note": (note or kind)[:500]})
    return {"changed": f"noted on the item ({kind})"}


def act(cfg, agent: str, p: dict, ref: str, *, change: str = "", undo: bool = False, validate_only: bool = False,
        adapters: dict | None = None, now: datetime | None = None) -> dict:
    """Approve and run (or undo) the item's proposed change through the gateway. change: plain words such as "10%",
    "to 6", "send 500". validate_only: check the limits and approver and return the preview, without running."""
    from .ops import _apply_change, handle
    now = now or utcnow()
    s = cfg.store
    ev = _own(cfg, p, ref)
    parts = json.loads(ev["action"] or "{}")
    typed = parts.get("action")
    if undo:
        res = G.undo(s, adapters or {}, cfg.actions, ref=ref, approver=p["name"])
        return {"result": res.get("status"), "line": res.get("line")}
    if not typed:
        return {"result": "no_action", "line": "This item has no change the harness can run; it's for the person to do."}
    pr = understand(f"yes but {change}".strip() if change else "yes", now=now, hours=Hours(p), default_later_hours=cfg.later_hours)
    act_ = _apply_change(typed, pr.change) if pr.change else typed
    if validate_only:
        try:
            row = G.check(s, cfg.team, cfg.actions, ref=ref, action=act_, approver_chat=p["chat_id"], now=now)
            return {"result": "would_run", "preview": G.preview(act_), "via": row.get("via")}
        except G.GatewayError as e:
            return {"result": "refused", "preview": G.preview(act_), "why": str(e)}
    ch = (s.ping(ref) or {"channel_id": ""})["channel_id"] if s.ping(ref) else ""
    out = handle(cfg, agent, ch, {"content": f"yes but {change}".strip() if change else "yes", "author_id": p["chat_id"], "id": "0"},
                 adapters or {}, now, ref=ref)
    return {"result": "done" if out and out.startswith("Done") else "answered", "line": out}
