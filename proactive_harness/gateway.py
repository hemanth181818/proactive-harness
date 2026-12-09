"""The action gateway: every write goes through here, never ad hoc .

actions.json holds one row per action type:
  {"meta.adset.budget": {"system": "meta", "mode": "go", "max_change_pct": 20, "hours": "07:00-23:00",
                         "undo": true, "via": "local" | "link" | "steps"}}
mode: auto | go | named_go (a named human's go, never auto). Money out is always named_go.

Flow: check(...) -> preview text -> execute(...) once per idempotency key -> read back -> audit.
Writes are OFF until switches 'writes' is set to 'on' (and the action's system switch is not off).
"""
from __future__ import annotations

from . import compose as C

import hashlib
import json
import re
from datetime import datetime

from .timeutil import Hours, in_window, iso, parse_hhmm, utcnow

MONEY_OUT = {"finance.payment", "finance.refund", "finance.payout", "finance.vendor_payment"}


class GatewayError(RuntimeError):
    pass


def idem_key(ref: str, action: dict) -> str:
    body = json.dumps({"ref": ref, "type": action.get("type"), "params": action.get("params", {})}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:24]


def check(store, team, table: dict, *, ref: str, action: dict, approver_chat: str, now: datetime | None = None) -> dict:
    """Whether this approver may run this action now. Returns the row; raises GatewayError with a plain reason."""
    now = now or utcnow()
    t = action.get("type", "")
    row = table.get(t)
    if row is None:
        raise GatewayError(f"{t} is not in the action table, so it can't run; I'll give the steps instead")
    if "<BLANK" in json.dumps(row):
        raise GatewayError(f"{t} isn't filled in yet in actions.json")
    system = row.get("system", t.split(".")[0])
    if store.stopped(f"system:{system}", f"agent:{action.get('agent', '')}"):
        raise GatewayError(f"writes to {system} are switched off")
    if store.switch("writes", "off") != "on":
        raise GatewayError("changes are switched off right now; I'll give the steps instead")
    if row.get("only_ref") and ref != row["only_ref"]:  # a one-off live test: this row runs for that one item only
        raise GatewayError(f"{t} is only switched on for one test change right now")
    mode = "named_go" if t in MONEY_OUT else row.get("mode", "go")
    terms = team.may_approve(approver_chat, t)
    if terms is None:
        raise GatewayError(f"needs a go from someone allowed to approve {t}")
    if mode == "named_go" and not row.get("approvers") and not terms:
        raise GatewayError(f"{t} needs a named approver in team.md")
    # who may approve is its own list; each approver's manager stands in when they can't
    allowed = list(row.get("approvers") or [])
    allowed += [m["name"] for m in (team.manager_of(team.people.get(n)) for n in list(allowed)) if m and m["name"] not in allowed]
    if row.get("approvers") and team.by_chat.get(str(approver_chat), {}).get("name") not in allowed:
        raise GatewayError(f"{t} needs a go from {', '.join(row['approvers'])}")
    p = action.get("params", {})
    pct = row.get("max_change_pct", terms.get("max_change_pct") if terms else None)
    if pct is not None and "from" in p and "to" in p and p["from"]:
        change = abs(float(p["to"]) - float(p["from"])) / float(p["from"]) * 100
        if change > float(pct) + 1e-9:
            raise GatewayError(f"a {change:.0f}% change is over the {pct}% limit")
    cap = row.get("max_amount", terms.get("max_amount") if terms else None)
    if cap is not None and "amount" in p and float(p["amount"]) > float(cap):
        raise GatewayError(f"{C.CUR}{float(p['amount']):,.0f} is over the {C.CUR}{float(cap):,.0f} limit")
    floor = row.get("min_price")
    if floor is not None and "to" in p and float(p["to"]) < float(floor):
        raise GatewayError(f"{C.CUR}{float(p['to']):,.0f} is under the price floor {C.CUR}{float(floor):,.0f}")
    # Standing ads rules from actions.json, as limits: checked on the action's own facts.
    if row.get("via") == "never":
        raise GatewayError(f"agents don't do {t}; a person does it")
    pid = str(p.get("asin") or p.get("id") or "")
    if pid and pid in set(row.get("exclude_ids", [])):
        raise GatewayError(f"{pid} is end of life; excluded")
    label = f"{p.get('name', '')} {action.get('label', '')}".lower()
    for word in row.get("exclude_name_words", []):
        if re.search(rf"\b{re.escape(word.lower())}\b", label):
            raise GatewayError(f"{word} is end of life; excluded")
    # raising a budget or bid, or switching something back on, is scaling
    increasing = ("from" in p and "to" in p and float(p["to"]) > float(p["from"])) or t.endswith((".enable", ".resume"))
    if increasing and pid and pid in set(row.get("never_scale_ids", [])):
        raise GatewayError(f"{pid} is never scaled")
    if increasing and row.get("min_doh_to_scale") is not None:
        if p.get("doh") is None:  # never raise spend blind: the ping must carry the product's stock cover
            raise GatewayError(f"I don't know the stock cover for this one; spend is only raised with {row['min_doh_to_scale']}+ days of stock")
        if float(p["doh"]) < float(row["min_doh_to_scale"]):
            raise GatewayError(f"stock is {p['doh']} days of cover; under {row['min_doh_to_scale']} ad spend is not raised")
    if row.get("min_left_after") is not None and p.get("left_after") is not None and float(p["left_after"]) < float(row["min_left_after"]):
        raise GatewayError(f"it would leave {p['left_after']} units; keep at least {row['min_left_after']} for D2C")
    for flag in row.get("never_scale_flags", []):
        if increasing and p.get(flag):
            raise GatewayError(f"it is marked {flag}; its spend is never raised")
    if row.get("exclude_flags"):
        for flag in row["exclude_flags"]:
            if p.get(flag):
                raise GatewayError(f"excluded: the target is marked {flag}")
    if row.get("min_clicks") is not None and float(p.get("clicks", 0)) < float(row["min_clicks"]):
        raise GatewayError(f"only {p.get('clicks', 0)} clicks; the rule needs {row['min_clicks']} before changing it")
    if row.get("new_bid_range") and p.get("new"):
        lo, hi = row["new_bid_range"]
        if not (float(lo) <= float(p["to"]) <= float(hi)):
            raise GatewayError(f"a new bid must be {C.CUR}{lo}-{C.CUR}{hi}")
    if row.get("max_cpc_catch_all") is not None and p.get("catch_all") and float(p["to"]) > float(row["max_cpc_catch_all"]) and increasing:
        raise GatewayError(f"catch-all CPC is capped at {C.CUR}{row['max_cpc_catch_all']}")
    if row.get("scale_min_roas") is not None and "from" in p and "to" in p and float(p["to"]) > float(p["from"]):
        if float(p.get("roas", 0)) <= float(row["scale_min_roas"]):
            raise GatewayError(f"scaling needs ROAS above {row['scale_min_roas']}x (it's {p.get('roas', 0)}x)")
    hours = row.get("hours")
    if hours:  # writes stay inside their hours; an urgent item at night can ask, but nothing runs until the window opens
        a, b = hours.split("-")
        lt = Hours({"tz": row.get("tz", C.TZ)}).local(now).time()
        if not in_window(lt, parse_hhmm(a), parse_hhmm(b)):
            raise GatewayError(f"{t} only runs {hours}")
    return {**row, "mode": mode, "system": system}


def preview(action: dict) -> str:
    """One line, exactly what will change."""
    p = action.get("params", {})
    label = action.get("label") or action.get("type")
    t = action.get("type", "")
    if "from" in p and "to" in p and t.endswith(("bid", "bids", "bid_cap")) and float(p["from"]):
        f, to = float(p["from"]), float(p["to"])
        verb = "cut" if to < f else "raise"
        return f"Will {verb} bids on {p.get('name') or label} from {C.CUR}{f:,.2f} to {C.CUR}{to:,.2f} ({abs(to - f) / f * 100:.0f}%)."
    if "from" in p and "to" in p:
        return f"Will set {label}: {_fmt(p['from'])} → {_fmt(p['to'])}."
    if "status" in p:
        return f"Will set {label} to {p['status']}."
    if "amount" in p:
        return f"Will pay {_fmt(p['amount'])} to {p.get('to_name', '?')}."
    return f"Will run {label}."


def _fmt(v) -> str:
    try:
        f = float(v)
        return f"{C.CUR}{f:,.0f}" if f >= 100 else f"{f:g}"
    except (TypeError, ValueError):
        return str(v)


def execute(store, adapters: dict, row: dict, *, ref: str, action: dict, approver: str, approver_chat: str) -> dict:
    """Run once per idempotency key, read back, audit. Returns {status, before, after, line}."""
    key = idem_key(ref, action)
    prev = store.db.execute("SELECT * FROM actions WHERE idem=?", (key,)).fetchone()
    if prev and prev["status"] in ("done", "running"):
        return {"status": "already", "line": f"Already done at {prev['at']}; nothing run twice."}
    via = row.get("via", "steps")
    adapter = adapters.get(row["system"]) if via == "local" else None
    store.db.execute("INSERT OR REPLACE INTO actions(idem,ref,system,type,params,approver,approver_chat,approved_at,status,at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (key, ref, row["system"], action["type"], json.dumps(action.get("params", {})), approver, str(approver_chat), iso(utcnow()), "running", iso(utcnow())))
    store.audit(approver, "action go", ref, {"type": action["type"], "params": action.get("params", {}), "via": via})
    if adapter is None:
        store.db.execute("UPDATE actions SET status='handed_over' WHERE idem=?", (key,))
        return {"status": "handed_over", "line": None}
    try:
        before = adapter.read(action)
        req_id = adapter.write(action)
        after = adapter.read(action)
        ok = adapter.landed(action, after)
    except Exception as e:  # the adapter's message never carries a secret
        store.db.execute("UPDATE actions SET status='failed', error=? WHERE idem=?", (str(e)[:300], key))
        store.audit("gateway", "action failed", ref, {"error": str(e)[:300]})
        return {"status": "failed", "line": f"Didn't run: {str(e)[:120]}"}
    store.db.execute("UPDATE actions SET status=?, before=?, after=?, request_id=? WHERE idem=?",
                     ("done" if ok else "not_landed", json.dumps(before), json.dumps(after), str(req_id), key))
    store.audit("gateway", "action done" if ok else "action not landed", ref, {"before": before, "after": after})
    if ok:
        return {"status": "done", "before": before, "after": after, "line": f"Done: {adapter.describe(action, after)}"}
    return {"status": "not_landed", "before": before, "after": after, "line": f"Didn't land: {adapter.describe(action, after)}. Tagging the owner."}


def undo(store, adapters: dict, table: dict, *, ref: str, approver: str) -> dict:
    row = store.db.execute("SELECT * FROM actions WHERE ref=? AND status='done' ORDER BY at DESC LIMIT 1", (ref,)).fetchone()
    if not row:
        return {"status": "nothing", "line": "Nothing I ran here to undo."}
    if not table.get(row["type"], {}).get("undo"):
        return {"status": "no_undo", "line": "That change can't be undone automatically."}
    before = json.loads(row["before"] or "{}")
    params = json.loads(row["params"])
    back = {"type": row["type"], "params": {**params, "from": params.get("to"), "to": params.get("from")}, "restore": before}
    adapter = adapters.get(row["system"])
    if adapter is None:
        return {"status": "handed_over", "line": None}
    adapter.write(back)
    after = adapter.read(back)
    store.db.execute("UPDATE actions SET status='undone' WHERE idem=?", (row["idem"],))
    store.audit(approver, "action undone", ref, {"after": after})
    return {"status": "undone", "line": f"Undone: {adapter.describe(back, after)}"}
