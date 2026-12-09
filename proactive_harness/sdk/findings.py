"""Shared watcher plumbing (no model, no Discord): findings -> Proactive Harness events, with bands, a first-run baseline,
dedupe against the ledger, resolve-on-clear and readings.

A watcher computes the FULL list of things that are currently out of line for a kind (a Finding each), ranked
most important first, and hands it to emit(). emit() decides what becomes an event:

  * entities that already have an open event are re-sent every run (same band = nothing; band change = the ledger
    sends it back to the judge, same ref, same thread);
  * first run for a kind (no state file): only the top `first_n` become events; everything else is baselined;
  * later runs: only entities that are new to the list, or whose band got worse, up to `per_run_n` a run;
  * at most `ping_n` of the new events a run ask for a ping, the rest ask for a digest line (red always pings);
  * anything no longer in the list is resolved (resolve_missing), and dropped from the baseline, so a return is news;
  * a dated (event-style) finding older than watch_from() is never alerted: see Finding.dated and watch_from();
  * every line a person reads opens with what the thing is (the kinds row's "type", else the watcher's
    type_prefix): a line that doesn't gets the type put in front, and the fix is logged in "type_problems";
  * data that isn't live says when it is from: Finding.as_of goes into the Why line (see anchor()).

The 3 lines are written here, deterministically, from the facts (what / why / do), and stored on the event in
numbers["compose"]; the judge (sdk/judge.py) passes them to submit(), whose checks have the last word.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from ..timeutil import tz_of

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
    esc: str = ""                  # what the manager is told when they're looped in ("{owner}" becomes the owner's name)
    closed: str = ""               # the one line sent if it clears on its own
    tv: dict = field(default_factory=dict)  # threshold key -> the measured value it was compared with (learning)
    action: dict | None = None     # the change a yes would run through the gateway (steps while writes are off)
    as_of: str = ""                # data that isn't live: when it is from, in plain words ("stock as of 9:10 am today",
                                   # "ad data up to Mon 7 Dec"); emit adds it to the Why line (see anchor())
    dated: object = None           # event-style findings: when the record that triggers it happened or last changed
                                   # (a request, an approval, a due date, a PO date, an ETA): a date, datetime or ISO
                                   # string. Older than watch_from(): never alerted. History still feeds baselines and
                                   # the why lines. State findings (stock cover, today's spend, freshness) leave it None.

    def numbers(self, decision: str) -> dict:
        d = as_dt(self.dated)
        return dict(self.extra, tv=self.tv, **({"dated": d.isoformat()} if d else {}), compose={"decision": decision, "what": self.what, "why": self.why, "do": self.do,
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


def as_dt(d, end_of_day: bool = False) -> datetime | None:
    """A date, datetime or ISO string as an aware datetime. A bare date (or a naive datetime) is in the install's
    time zone (harness.json "tz", else UTC); end_of_day for due dates."""
    if d is None:
        return None
    if isinstance(d, datetime):
        return d if d.tzinfo else d.replace(tzinfo=tz_of(None))
    if isinstance(d, date):
        return datetime.combine(d, time(23, 59) if end_of_day else time(0, 0), tzinfo=tz_of(None))
    if isinstance(d, str):
        try:
            return as_dt(datetime.fromisoformat(d.replace("Z", "+00:00")), end_of_day)
        except ValueError:
            return None
    return None


def watch_from(cfg, now: datetime | None = None) -> datetime:
    """Dated (event-style) findings are only alerted when dated at or after this. In order: the ledger switch
    "watch_from" (stored at go-live by fresh_start), harness.json "watch_from" (an explicit ISO date), else now minus
    harness.json "lookback_hours" (default 72)."""
    now = now or datetime.now(timezone.utc)
    v = cfg.store.switch("watch_from", "")
    if v and as_dt(v):
        return as_dt(v)
    if cfg.raw.get("watch_from") and as_dt(str(cfg.raw["watch_from"])):
        return as_dt(str(cfg.raw["watch_from"]))
    return now - timedelta(hours=float(cfg.raw.get("lookback_hours", 72)))


def recent(cfg, findings: list[Finding], now: datetime | None = None) -> list[Finding]:
    """The findings that may be alerted: every state finding (no dated), and dated ones at or after watch_from."""
    wf = watch_from(cfg, now)
    return [f for f in findings if f.dated is None or (as_dt(f.dated) or wf) >= wf]


def fresh_start(cfg, now: datetime | None = None, *, state_dir: str | None = None) -> dict:
    """The go-live step for dated items: store watch_from in the ledger (harness.json "watch_from", else now minus
    "lookback_hours"), drop every open event that came from a dated finding (and its unsent messages and timers),
    and clear those kinds' watcher state so they baseline afresh. State items are kept."""
    now = now or datetime.now(timezone.utc)
    s = cfg.store
    wf = as_dt(str(cfg.raw["watch_from"])) if cfg.raw.get("watch_from") else None
    wf = wf or now - timedelta(hours=float(cfg.raw.get("lookback_hours", 72)))
    s.set_switch("watch_from", wf.isoformat(), "go-live")
    q = f"SELECT ref, kind, numbers FROM events WHERE status IN ({','.join('?' * len(OPEN))})"
    dropped, kinds = [], set()
    for r in s.db.execute(q, OPEN).fetchall():
        try:
            dated = json.loads(r["numbers"] or "{}").get("dated")
        except ValueError:
            dated = None
        if not dated:
            continue
        s.db.execute("DELETE FROM outbox WHERE ref=? AND sent_at IS NULL", (r["ref"],))
        s.db.execute("UPDATE timers SET done_at=? WHERE ref=? AND done_at IS NULL", (now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), r["ref"]))
        s.db.execute("UPDATE events SET status='dropped' WHERE ref=?", (r["ref"],))
        dropped.append(r["ref"])
        kinds.add(r["kind"])
    cleared = []
    for k in sorted(kinds):
        p = _state_path(k, state_dir)
        if os.path.exists(p):
            os.remove(p)
            cleared.append(k)
    return {"watch_from": wf.isoformat(), "dropped": len(dropped), "state_cleared": cleared}


def type_prefix(cfg, kind: str, declared=None) -> tuple:
    """What a kind's things are, as the allowed openings of every line: the team file's kinds row "type" (a string
    or a list, e.g. "Ad" or ["Ad", "Meta", "Google"]), else what the watcher declares (type_prefix=). () when
    neither says, and then nothing is enforced. The first one is the one put in front."""
    team = getattr(cfg, "team", None)
    row = team.row_for(kind) if team is not None else {}
    t = row.get("type") or declared
    if not t:
        return ()
    return (t,) if isinstance(t, str) else tuple(x for x in t if x)


def _join(cfg, kind: str) -> str:
    """A kinds row's optional "type_join": how the type leads into a name ("Container for" -> "Container for Lynx")."""
    team = getattr(cfg, "team", None)
    return (team.row_for(kind) if team is not None else {}).get("type_join") or ""


def typed(types, text: str, join: str = "") -> bool:
    """Whether a line opens with its type ("the "/"The " and "Closed: " in front are fine). True when no type."""
    pre = tuple(types or ()) + ((join,) if join else ())
    t = (text or "").strip()
    for lead in ("Closed: ", "the ", "The "):
        if t.startswith(lead):
            t = t[len(lead):]
    return not pre or any(t.lower().startswith(p.lower()) for p in pre)


_NAME_LED = re.compile(r"^((?:[^:,;.]|\.(?=\S)){1,60}?)(:\s.*)$")  # a name (no sentence break), then ": "


def with_type(types, text: str, join: str = "") -> str:
    """Put the type in front of a line that doesn't open with it:

        "Summer sale ad: 0 orders today."   -> "Ad Summer sale: 0 orders today."   (a name, then a colon)
        "956 tickets open vs 600 usually."  -> "Support: 956 tickets open vs 600 usually."
        "We should order 400 now."          -> "Product: We should order 400 now."
        "Closed: Summer sale has orders."   -> "Closed: Ad: Summer sale has orders."
        with join "Container for": "Lynx: 3 days late." -> "Container for Lynx: 3 days late."
    """
    types = tuple(types or ())
    if not text or not types or typed(types, text, join):
        return text
    if text.startswith("Closed: "):
        return "Closed: " + with_type(types, text[len("Closed: "):], join)
    body = text[4:] if text.startswith(("the ", "The ")) else text
    if join:
        return f"{join} {body}"
    pre = types[0]
    m = _NAME_LED.match(body)
    if m and not re.match(r"^[\d,.]+%? ", body):
        name = m.group(1)
        last = pre.split()[-1]
        if name.lower().endswith(" " + last.lower()):  # "Summer sale ad" with type "Ad": don't say it twice
            name = name[: -len(last) - 1]
        return f"{pre} {name}{m.group(2)}"
    return f"{pre}: {text}"


def stamp(findings: list, as_of: str) -> list:
    """Give every finding without one the same as_of (one data pull, one time)."""
    for f in findings:
        f.as_of = f.as_of or as_of
    return findings


def as_of_text(at, now=None) -> str:
    """A data timestamp in plain words for the Why line, in the install's time zone (harness.json "tz"):
    'as of 9:10 am today', 'as of yesterday 6:00 pm', 'as of Mon 7 Dec, 4:30 pm'."""
    from ..timeutil import clock, day_name
    a = as_dt(at)
    if a is None:
        return ""
    tz = tz_of(None)
    a = a.astimezone(tz)
    n = (now or datetime.now(timezone.utc)).astimezone(tz)
    if a.date() == n.date():
        return f"as of {clock(a)} today"
    if (n.date() - a.date()).days == 1:
        return f"as of yesterday {clock(a)}"
    return f"as of {day_name(a.date())}, {clock(a)}"


def anchor(cfg, kind: str, findings: list, declared_type=None) -> list[str]:
    """Run by emit before anything is stored. Two things every line a person reads must carry:

    * what the thing is: what/line/remind/esc/closed that don't open with the kind's type get it put in front
      (with_type; the row's "type_join" is used for the short follow-up lines only, since line 1 is a full
      sentence); each fix is returned, and emit logs them in "type_problems";
    * when the data is from: a finding's as_of joins the Why line ("3 days of cover (stock as of 9:30 am today).")
      when that fits 160 characters; else the short form before any ";", and the full text goes to the evidence
      (the "why" reply)."""
    problems = []
    types, join = type_prefix(cfg, kind, declared_type), _join(cfg, kind)
    for f in findings:
        if not types:
            break
        if f.what and not typed(types, f.what, join):
            problems.append(f"{f.entity}: line 1 doesn't start with {types[0]!r}")
            f.what = with_type(types, f.what)  # line 1 is a full sentence: "Type: ..." (or "Type Name: ..."), never the join
        for fld in ("line", "remind", "esc", "closed"):  # the follow-ups open with the type too
            v = getattr(f, fld, "")
            if v and not typed(types, v, join):
                problems.append(f"{f.entity}: {fld} doesn't start with {types[0]!r}")
                setattr(f, fld, with_type(types, v, join))
    for f in findings:
        if f.as_of and f.as_of not in f.why:
            longer = (f.why.rstrip(". ") + f" ({f.as_of}).") if f.why else f"{f.as_of[:1].upper()}{f.as_of[1:]}."
            if len(longer) <= 160:
                f.why = longer
            else:  # too long for the Why line: the short form goes in, the detail goes to the "why" reply
                alt = f.why.rstrip(". ") + f" ({f.as_of.split(';')[0]})."
                f.why = alt if len(alt) <= 160 else f.why
                f.evidence = (f.evidence + " " if f.evidence else "") + f"Data: {f.as_of}."
    return problems


def emit(cfg, agent: str, kind: str, findings: list[Finding], *, first_n: int = 3, per_run_n: int = 3,
         ping_n: int = 1, state_dir: str | None = None, now: datetime | None = None, dry: bool = False,
         type_prefix=None) -> dict:
    """Turn one kind's full finding list into events. Returns counts and the refs touched. type_prefix: what this
    watcher's things are ("Ad"), used when the kinds row has no "type"."""
    s = cfg.store
    findings = recent(cfg, findings, now)  # old dated items are never alerted; state findings carry no date
    problems = anchor(cfg, kind, findings, type_prefix)
    st = load_state(kind, state_dir)
    seen: dict = st.get("seen", {})
    already = open_entities(s, kind)
    out = {"kind": kind, "found": len(findings), "new": [], "changed": [], "same": 0, "resolved": [], "baseline": 0}
    if problems:
        out["type_problems"] = problems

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
    """'2026-12-07' or a date -> 'Mon 7 Dec' (with the weekday); with the year when it isn't this year
    ('Wed 4 Apr 2029')."""
    from datetime import date as _date
    if isinstance(d, str):
        d = datetime.strptime(d[:10], "%Y-%m-%d").date()
    y = (today or _date.today()).year
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}" + (f" {d.year}" if d.year != y else "")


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
