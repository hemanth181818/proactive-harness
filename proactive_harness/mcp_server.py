"""The harness as a local MCP server (stdio, JSON-RPC 2.0), so any MCP-speaking agent calls typed tools.

    proactive-harness mcp --agent marketing [--config path/to/harness.json]

Register it in your agent the way it registers MCP servers (docs/agents-any.md); `proactive-harness connect hermes`
does it for Hermes profiles. Tools: pending_events, event, add_event, submit, propose_action, context, update, act,
recent_pings, team, is_harness_message, my_rules, and the interview tools. Every tool is scoped to the agent this server was started for: an agent
can't submit for another agent's event.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from proactive_harness._names import NAME, VERSION  # noqa: E402
from proactive_harness.ops import Config, propose, submit  # noqa: E402

PROTOCOL = "2025-06-18"


def _args():
    a = sys.argv[1:]
    out = {}
    for i, x in enumerate(a):
        if x in ("--config", "--agent") and i + 1 < len(a):
            out[x[2:]] = a[i + 1]
    return out


TOOLS = [
    {"name": "pending_events", "description": "Events waiting for your judgement (yours only), most urgent first, with the owner's history for that kind.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "event", "description": "One event by ref (e.g. K142): facts, other agents' angles, status.",
     "inputSchema": {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]}},
    {"name": "add_event", "description": "Record something you saw that a watcher did not (a fact, never a message). Owner comes from team.md.",
     "inputSchema": {"type": "object", "properties": {
         "kind": {"type": "string"}, "entity": {"type": "string"}, "severity": {"type": "string", "enum": ["red", "amber", "green", "info"]},
         "band": {"type": "string"}, "summary": {"type": "string"}, "metric": {"type": "string"}, "value": {"type": "number"},
         "direction": {"type": "string", "enum": ["down_bad", "up_bad"]}}, "required": ["kind", "entity", "severity", "band", "summary"]}},
    {"name": "submit", "description": (
        "Your decision on an event. decision=ping|digest|drop. For ping: what (line 1, the number first), why (one line of evidence), "
        "do (one concrete change), action (typed, e.g. {type:'meta.adset.budget', label:'Ad set B budget', params:{id, from, to}}), "
        "evidence (what 'why' replies with, at most 6 short lines), steps (what 'go' hands over if it can't run, at most 4 lines). "
        "If ok=false, fix every problem listed and call again. Never post the message yourself.")
     , "inputSchema": {"type": "object", "properties": {
         "ref": {"type": "string"}, "decision": {"type": "string", "enum": ["ping", "digest", "drop"]},
         "what": {"type": "string"}, "why": {"type": "string"}, "do": {"type": "string"},
         "action": {"type": "object"}, "evidence": {"type": "string"}, "steps": {"type": "string"}}, "required": ["ref", "decision"]}},
    {"name": "propose_action", "description": (
        "Use this whenever someone asks you in chat to change a live system (Amazon Ads bids, budgets, pauses, negatives; Shopify; anything in actions.json). "
        "Never run the change yourself. The harness sends the exact preview to the person who must say yes, checks the limits, "
        "runs it on their yes, reads it back and follows up. action = {type, label, params}; approver = the team name (usually the person who asked); "
        "reason = one line. Tell the person: 'Sent for your yes.' Never show refs to people.")
     , "inputSchema": {"type": "object", "properties": {
         "action": {"type": "object"}, "approver": {"type": "string"}, "reason": {"type": "string"},
         "steps": {"type": "string"}}, "required": ["action", "approver", "reason"]}},
    {"name": "interview_answer", "description": (
        "Onboarding interview (a DM with a teammate). Call with field = the current question's field (what, cadence, bad, good, then_do) and "
        "value = what the person said, in their words, shortened. Send the person exactly the returned `say` text. When confirming=true and they say ok, "
        "call interview_confirm. If they want changes, call interview_answer again for that field after interview_state.")
     , "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}, "field": {"type": "string"}, "value": {"type": "string"}}, "required": ["person", "field", "value"]}},
    {"name": "interview_state", "description": "Where the interview with this person stands: step, draft, next question.",
     "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}}, "required": ["person"]}},
    {"name": "interview_confirm", "description": "The person said ok to the 3-line confirmation: save the watch. Send the returned `say`.",
     "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}}, "required": ["person"]}},
    {"name": "save_watch", "description": "'watch X' later in a DM: save a personal watch directly (what, cadence live|hourly|daily|weekly, bad, good, then_do). Confirm it back in one line.",
     "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}, "what": {"type": "string"}, "cadence": {"type": "string"}, "bad": {"type": "string"}, "good": {"type": "string"}, "then_do": {"type": "string"}}, "required": ["person", "what", "cadence", "bad"]}},
    {"name": "stop_watch", "description": "'stop watching X' in a DM. Send the returned `say`.",
     "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}, "what": {"type": "string"}}, "required": ["person", "what"]}},
    {"name": "watch_checked", "description": "After checking a due personal watch against the data (and calling add_event with kind watch.<id> if its condition held), mark it checked.",
     "inputSchema": {"type": "object", "properties": {"watch_id": {"type": "integer"}}, "required": ["watch_id"]}},
    {"name": "list_watches", "description": "Active watches (default layer + personal) for one person or all; watchers evaluate personal ones and post events with kind watch.<id>.",
     "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}}}},
    {"name": "context", "description": (
        "Everything the harness knows that's relevant to this teammate: what it messaged them lately, and each open item with its "
        "numbers, why it fired, the proposed change, who or what created it, whether anything was changed (with times), the "
        "follow-up state and the alert lines in use. person: their team.md name or chat id; or message_id: the id of the "
        "message you're answering. Use it whenever someone writes to you about an alert, reminder or summary, or anything near it.")
     , "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}, "message_id": {"type": "string"}}, "additionalProperties": False}},
    {"name": "update", "description": (
        "Record what the teammate said or decided about one of their items, in your own words for kind: e.g. acknowledged, "
        "snooze (with until, like '2h' or 'tomorrow 10am'), dismissed, done, line (key and value, to change their alert line), "
        "or anything else as a note. Returns what changed.")
     , "inputSchema": {"type": "object", "properties": {
         "ref": {"type": "string"}, "kind": {"type": "string"}, "person": {"type": "string"}, "message_id": {"type": "string"},
         "until": {"type": "string"}, "value": {"type": "number"}, "key": {"type": "string"}, "note": {"type": "string"}}, "required": ["ref", "kind"]}},
    {"name": "act", "description": (
        "Run (or undo) an item's proposed change after the teammate's clear yes, through the harness's action gateway, which "
        "enforces the limits, approvers, hours, read-back, audit and undo. change: a different size in plain words ('10%', 'to 6'). "
        "validate_only: check whether it would be allowed and show exactly what it would do, without running it.")
     , "inputSchema": {"type": "object", "properties": {
         "ref": {"type": "string"}, "person": {"type": "string"}, "message_id": {"type": "string"}, "change": {"type": "string"},
         "undo": {"type": "boolean"}, "validate_only": {"type": "boolean"}}, "required": ["ref"]}},
    {"name": "recent_pings", "description": "Your 30 most recent pings with status, to find the item someone is talking about.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "team", "description": "The team as data: people, what they own, who approves what.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "is_harness_message", "description": "Is the message someone replied to one the harness sent (an alert, follow-up, summary, intro or list of lines)? Pass the quoted text or its message id. If true, call context to see the item they mean, then answer them.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "message_id": {"type": "string"}}, "additionalProperties": False}},
    {"name": "my_rules", "description": "What the harness has learned for a person (numbered; they reply forget N to undo). Send the returned say.",
     "inputSchema": {"type": "object", "properties": {"person": {"type": "string"}}, "required": ["person"], "additionalProperties": False}},
]


def call(cfg: Config, agent: str, name: str, args: dict):
    s = cfg.store
    if name == "pending_events":
        return s.pending(agent)
    if name == "event":
        ev = s.event(args["ref"].upper())
        return s.view(ev) if ev else {"error": "no such ref"}
    if name == "add_event":
        return s.add_event(cfg.team, seen_by=agent, **{k: args[k] for k in ("kind", "entity", "severity", "band", "summary") },
                           metric=args.get("metric"), value=args.get("value"), direction=args.get("direction"))
    if name == "submit":
        ev = s.event(args["ref"].upper())
        if ev is None or ev["agent"] != agent:
            return {"ok": False, "problems": ["not your event"]}
        return submit(cfg, ref=args["ref"].upper(), decision=args["decision"], what=args.get("what", ""), why=args.get("why", ""),
                      do=args.get("do", ""), action=args.get("action"), evidence=args.get("evidence", ""), steps=args.get("steps", ""))
    if name == "watch_checked":
        from proactive_harness import interview as I
        I.mark_checked(s, int(args["watch_id"]))
        return {"ok": True}
    if name.startswith("interview_") or name in ("save_watch", "stop_watch", "list_watches"):
        from proactive_harness import interview as I
        person = args.get("person")
        if person and person not in cfg.team.people:
            return {"error": f"{person!r} is not in team.md"}
        if name == "interview_answer":
            return I.answer(s, agent=agent, person=person, field=args["field"], value=args["value"])
        if name == "interview_state":
            return I.state(s, agent=agent, person=person)
        if name == "interview_confirm":
            return I.confirm(s, agent=agent, person=person)
        if name == "save_watch":
            wid = I.save_watch(s, agent=agent, person=person, what=args["what"], cadence=args["cadence"], bad=args["bad"], good=args.get("good", ""), then_do=args.get("then_do", ""))
            return {"watch_id": wid, "say": f"Watching {args['what']}, {args['cadence']}."}
        if name == "stop_watch":
            return {"say": I.stop_watch(s, agent=agent, person=person, name_or_text=args["what"])}
        return I.list_watches(s, agent=agent, person=person)
    if name in ("context", "update", "act"):
        from proactive_harness import agent_tools as AT
        chat = None
        try:
            chat = cfg.chat(agent)
        except Exception:
            pass
        p = AT.person_for(cfg, agent, chat, person=str(args.get("person") or ""), message_id=str(args.get("message_id") or ""))
        if p is None:
            return {"error": "couldn't tell who this is: pass person (their team.md name or chat id) or the message_id you're answering"}
        if name == "context":
            return AT.context(cfg, agent, p)
        ref = str(args["ref"]).upper()
        if name == "update":
            return AT.update(cfg, agent, p, ref, args["kind"], until=args.get("until", ""), value=args.get("value"),
                             key=args.get("key", ""), note=args.get("note", ""))
        # the gateway decides what may run (writes switch, approvers, limits, read-back, audit, undo, stop all)
        live = cfg.store.switch("writes", "off") == "on" and not args.get("validate_only")
        return AT.act(cfg, agent, p, ref, change=args.get("change", ""), undo=bool(args.get("undo")),
                      validate_only=bool(args.get("validate_only")), adapters=cfg.adapters() if live else {})
    if name == "propose_action":
        return propose(cfg, agent, args)
    if name == "recent_pings":
        rows = s.db.execute("SELECT e.ref, e.kind, e.entity, e.owner, e.status, e.summary, p.posted_at FROM pings p JOIN events e ON e.ref=p.ref WHERE p.agent=? ORDER BY p.posted_at DESC LIMIT 30", (agent,)).fetchall()
        return [dict(r) for r in rows]
    if name == "team":
        return cfg.team.data
    if name == "is_harness_message":
        from proactive_harness.recognise import is_proactive_harness_message as f
        return f(args.get("text", ""), args.get("message_id", ""), ledger=cfg.store_path)
    if name == "my_rules":
        from proactive_harness import learn as L
        return {"say": L.my_rules(cfg, args["person"])}
    raise ValueError(f"unknown tool {name}")


def main(argv=None, stdin=None, stdout=None):
    if argv is not None:
        sys.argv = [sys.argv[0], *argv]
    a = _args()
    cfg = Config(a["config"])
    agent = a["agent"]
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:
            continue  # notifications (initialized, cancelled)
        try:
            if method == "initialize":
                result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", PROTOCOL),
                          "capabilities": {"tools": {}}, "serverInfo": {"name": NAME, "version": VERSION}}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                p = msg.get("params", {})
                out = call(cfg, agent, p.get("name"), p.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, default=str)}]}
            elif method == "ping":
                result = {}
            else:
                raise ValueError(f"method {method} not supported")
            resp = {"jsonrpc": "2.0", "id": mid, "result": result}
        except Exception as e:
            if method == "tools/call":
                resp = {"jsonrpc": "2.0", "id": mid, "result": {"isError": True, "content": [{"type": "text", "text": str(e)[:500]}]}}
            else:
                resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": str(e)[:300]}}
        stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        stdout.flush()


if __name__ == "__main__":
    main()
