"""Shared watcher plumbing (no model, no Discord): findings -> Proactive Harness events, with bands, a first-run baseline,
dedupe against the ledger, resolve-on-clear and readings.

A watcher computes the FULL list of things that are currently out of line for a kind (a Finding each), ranked
most important first, and hands it to emit(). emit() decides what becomes an event:

  * entities that already have an open event are re-sent every run (same band = nothing; band change = the ledger
    sends it back to the judge, same ref, same thread);
  * first run for a kind (no state file): only the top `first_n` become events; everything else is baselined;
  * later runs: only entities that are new to the list, or whose band got worse, up to `per_run_n` a run;
  * at most `ping_n` of the new events a run ask for a ping, the rest ask for a digest line (red always pings);
  * anything no longer in the list is resolved (resolve_missing), and dropped from the baseline, so a return is news.

The 3 lines are written here, deterministically, from the facts (what / why / do), and stored on the event in
numbers["compose"]; the judge (sdk/judge.py) passes them to submit(), whose checks have the last word.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime

STATE_DIR = os.environ.get("PROACTIVE_HARNESS_WATCH_STATE", os.path.join(os.getcwd(), "state"))  # emit(state_dir=) wins
OPEN = ("pending", "queued", "posted", "snoozed", "approved", "digest", "digest_sent")


@dataclass
class Finding:
    kind: str
    entity: str
    severity: str            # red | amber | green | info
    band: str                # coarse bucket; a drift inside it is not news
    band_rank: int           # higher = worse (for "band got worse")
    summary: str             # one line of facts with numbers
    what: str                # line 1 (without the tag)
    why: str = ""            # line 2 evidence
    do: str = ""             # line 3 change
    decision: str = "ping"   # what the watcher would like: ping | digest
    metric: str | None = None
    value: float | None = None
    direction: str | None = None   # down_bad | up_bad
    evidence: str = ""
    steps: str = ""
    extra: dict = field(default_factory=dict)
    attach: dict | None = None     # the thing itself: {"image_url", "link", "title", "description"}
    line: str = ""                 # the digest form: short fact, then the agent's call
    deadline: bool = False         # a stock-out date, ETA, month-end or running spend: never expires unanswered
    remind: str = ""               # "Still open: <this>" (current numbers, the call as a question)
    esc: str = ""                  # what the backup is told when it's passed on
    closed: str = ""               # the one line sent if it clears on its own
    tv: dict = field(default_factory=dict)  # threshold key -> the measured value it was compared with (learning)
    action: dict | None = None     # the change a yes would run through the gateway (steps while writes are off)

    def numbers(self, decision: str) -> dict:
        return dict(self.extra, tv=self.tv, compose={"decision": decision, "what": self.what, "why": self.why, "do": self.do,
                                                     "evidence": self.evidence, "steps": self.steps, "attach": self.attach,
                                                     "line": self.line, "deadline": self.deadline, "remind": self.remind,
                                                     "esc": self.esc, "closed": self.closed, "action": self.action})


def _state_path(kind: str, state_dir: str | None) -> str:
    return os.path.join(state_dir or STATE_DIR, re.sub(r"[^a-z0-9_.-]", "_", kind.lower()) + ".json")


def load_state(kind: str, state_dir: str | None = None) -> dict:
    p = _state_path(kind, state_dir)
    if not os.path.exists(p):
        return {"init": False, "seen": {}}
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_state(kind: str, st: dict, state_dir: str | None = None) -> None:
    p = _state_path(kind, state_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=0)
    os.replace(tmp, p)


def open_entities(store, kind: str) -> set[str]:
    q = f"SELECT entity FROM events WHERE kind=? AND status IN ({','.join('?' * len(OPEN))})"
    return {r["entity"] for r in store.db.execute(q, (kind, *OPEN))}


def emit(cfg, agent: str, kind: str, findings: list[Finding], *, first_n: int = 3, per_run_n: int = 3,
         ping_n: int = 1, state_dir: str | None = None, now: datetime | None = None, dry: bool = False) -> dict:
    """Turn one kind's full finding list into events. Returns counts and the refs touched."""
    s = cfg.store
    st = load_state(kind, state_dir)
    seen: dict = st.get("seen", {})
    already = open_entities(s, kind)
    out = {"kind": kind, "found": len(findings), "new": [], "changed": [], "same": 0, "resolved": [], "baseline": 0}

    fresh = [f for f in findings if f.entity not in already]
    if not st.get("init"):
        chosen = fresh[:first_n]
        out["baseline"] = len(fresh) - len(chosen)
    else:
        chosen = [f for f in fresh if f.entity not in seen or f.band_rank > int(seen[f.entity])][:per_run_n]
    chosen_ids = {f.entity for f in chosen}

    pings = 0
    for f in findings:
        if f.entity not in already and f.entity not in chosen_ids:
            continue
        if f.entity in already:
            decision = f.decision  # a re-send: the judge only sees it again if the band changed
        elif f.severity == "red":
            decision = "ping"
        elif f.decision == "ping" and pings < ping_n:
            decision, pings = "ping", pings + 1
        else:
            decision = "digest"
        if dry:
            out["new" if f.entity not in already else "changed"].append({"entity": f.entity, "decision": decision, "what": f.what, "why": f.why, "do": f.do})
            continue
        r = s.add_event(cfg.team, seen_by=agent, kind=kind, entity=f.entity, severity=f.severity, band=f.band,
                        summary=f.summary, metric=f.metric, value=f.value, direction=f.direction,
                        numbers=f.numbers(decision), now=now)
        if f.metric and f.value is not None:
            s.reading(f.entity, f.metric, f.value, now=now)
        if f.extra.get("owner") and f.extra["owner"] in cfg.team.people:  # the owner follows the finding (e.g. by channel)
            s.db.execute("UPDATE events SET owner=? WHERE ref=?", (f.extra["owner"], r["ref"]))
        if r["result"] == "new":
            out["new"].append(r["ref"])
        elif r["result"] == "changed":
            out["changed"].append(r["ref"])
        else:
            out["same"] += 1

    if not dry:
        out["resolved"] = s.resolve_missing(agent_seen=agent, kinds=[kind], still_open={(kind, f.entity) for f in findings}, now=now)
        if out["resolved"]:
            from proactive_harness.ops import close_resolved
            out["closed"] = close_resolved(cfg, agent, out["resolved"], now)
        save_state(kind, {"init": True, "seen": {f.entity: f.band_rank for f in findings}}, state_dir)
    return out


class Stale(Exception):
    """Raise from a watcher when its data source has gone quiet (a table or file not updated, an export missing).
    It counts toward the watcher's health like a failure: after N in a row the tech owner hears about it once."""


def skip(kind: str, reason: str) -> dict:
    """A kind that couldn't be checked this run: nothing is emitted or resolved."""
    return {"kind": kind, "skipped": reason}


# ---- small text helpers ------------------------------------------------------------------------------------
def money(v: float, symbol: str | None = None) -> str:
    """A whole amount with the install's currency symbol (harness.json "currency") and thousands separators:
    money(3190) -> "₹3,190"."""
    from .. import compose as C
    return f"{C.CUR if symbol is None else symbol}{float(v):,.0f}"


def rupees(v: float) -> str:
    return f"\u20b9{float(v):,.0f}"


def short(name: str, n: int = 48) -> str:
    """A display name safe for the composer: no markdown runs, no leading list markers, capped length."""
    t = " ".join(str(name or "?").split())
    t = re.sub(r"\s*/\s*", "/", t)
    t = re.sub(r"^(SP|SB|SD)/", "", t)
    t = t.replace("**", "").replace("__", "_").replace("---", "-").replace("`", "")
    t = re.sub(r"^[-*#>\u2022\s]+", "", t)
    return t if len(t) <= n else t[: n - 1].rstrip() + "\u2026"


def day(d, today=None) -> str:
    """'2026-12-07' or a date -> '7 Dec'; with the year when it isn't this year ('4 Apr 2029')."""
    from datetime import date as _date
    if isinstance(d, str):
        d = datetime.strptime(d[:10], "%Y-%m-%d").date()
    y = (today or _date.today()).year
    return f"{d.day} {d.strftime('%b')}" + (f" {d.year}" if d.year != y else "")


def why(base: str, unconfirmed: bool) -> str:
    """The Why line; a ping built on a line the owner hasn't confirmed says so, and still fits 160 characters."""
    # defaults apply quietly; the person is asked about a line in conversation, never told it's "unconfirmed"
    return base if base.endswith(".") else base + "."
    from proactive_harness.learn import NOT_CONFIRMED  # noqa: F401 (kept for old callers)
    if not unconfirmed:
        return base if base.endswith(".") else base + "."
    room = 160 - len("Why: ") - len(NOT_CONFIRMED)
    b = base.rstrip(".")
    while len(b) > room and ";" in b:
        b = b.rsplit(";", 1)[0]
    if len(b) > room:
        b = b[: room - 1].rstrip() + "\u2026"
    return b + NOT_CONFIRMED + "."


def T(cfg, kind: str, key: str, default=None) -> float:
    from proactive_harness import learn as L
    return L.value(cfg, kind, key, default=default)


def unconfirmed(cfg, kind: str, *keys: str) -> bool:
    from proactive_harness import learn as L
    return L.unconfirmed(cfg, kind, list(keys))
