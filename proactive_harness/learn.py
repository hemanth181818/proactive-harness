"""Thresholds each owner confirms, and the self-learning loop. All of it is rows in the ledger: auditable, reversible.

Thresholds
  thresholds.json (next to proactive-harness.json) lists, per kind, every line a watcher uses: default value, whether it is
  the team's stated rule ("confirmed") or Proactive Harness' own ("proposed"), aliases for replies, and a sentence.
  Per person the ledger keeps the value in use and its source (`thresholds` table). A watcher asks get(); a ping
  built on a still-proposed line ends its Why with "(line not yet confirmed by you)".

Calibration
  One short DM per owner per agent lists that owner's lines. Replies: "ok all", or "<alias> <number>" (several
  may be comma separated), e.g. "bleeder 1500", "red cover 10". The next watcher run uses the new values.

Learning (daily, per person and kind, from `reactions`, `feedback` and `outcomes`)
  * a kind the person lets go (3+ ignored or stopped of the last pings, none acted on) moves to the digest;
  * a "min" line the person keeps stopping below (3+ stops, all under X, nothing acted on under X) is proposed at
    X and confirmed with them in one line before it applies;
  * sizes: the median of what they approved ("go 20%") becomes the suggested size, after 3 approvals;
  * one-tap: approving 9 of 10 is noted (writes stay behind the gateway either way).
  Every rule is listed by "my rules" and undone by "forget <n>". Monday's digest carries up to 3 "learned" lines.
"""
from __future__ import annotations

import json
import os
import re
import statistics
from datetime import datetime, timedelta

from . import compose as C
from .timeutil import from_iso, iso, utcnow

SCHEMA = """
CREATE TABLE IF NOT EXISTS thresholds (
  person TEXT, kind TEXT, key TEXT, value REAL, source TEXT,   -- confirmed | proposed
  note TEXT, updated_at TEXT, PRIMARY KEY (person, kind, key));
CREATE TABLE IF NOT EXISTS calibrations (
  person TEXT, agent TEXT, status TEXT, queued_at TEXT, reply TEXT, replied_at TEXT, PRIMARY KEY (person, agent));
CREATE TABLE IF NOT EXISTS sent (                          -- every message Proactive Harness posted, for reply-to matching
  message_id TEXT PRIMARY KEY, channel_id TEXT, agent TEXT, kind TEXT, ref TEXT, person TEXT, meta TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS feedback (                      -- free-text reasons, answers to "what was off?", sizes
  person TEXT, kind TEXT, ref TEXT, what TEXT, text TEXT, value REAL, at TEXT);
CREATE TABLE IF NOT EXISTS asks (
  agent TEXT, channel_id TEXT, ref TEXT, person TEXT, asked_at TEXT, answered_at TEXT, answer TEXT);
CREATE TABLE IF NOT EXISTS outcomes (
  ref TEXT, kind TEXT, person TEXT, horizon TEXT, verdict TEXT, base REAL, value REAL, at TEXT,
  PRIMARY KEY (ref, horizon));
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY, person TEXT, kind TEXT, type TEXT,   -- digest | threshold | size | one_tap
  key TEXT, value REAL, status TEXT,                           -- active | proposed | forgotten
  reason TEXT, created_at TEXT, updated_at TEXT);
"""

NOT_CONFIRMED = " (line not yet confirmed by you)"


def ensure(store) -> None:
    store.db.executescript(SCHEMA)


# ---- the definitions file ------------------------------------------------------------------------------------
def defs(cfg) -> dict:
    if getattr(cfg, "_threshold_defs", None) is None:
        p = cfg._p(cfg.raw.get("thresholds", "thresholds.json"))
        d = {}
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                d = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
        cfg._threshold_defs = d
    return cfg._threshold_defs


def owner(cfg, kind: str) -> str:
    return cfg.team.owner_of(kind)[1]["name"]


def get(cfg, kind: str, key: str, person: str | None = None, default=None) -> tuple[float, str]:
    """(value, source) for this person's line. Falls back to the definition (or `default`, e.g. a live database
    setting) when the person has none stored yet."""
    ensure(cfg.store)
    person = person or owner(cfg, kind)
    row = cfg.store.db.execute("SELECT value, source FROM thresholds WHERE person=? AND kind=? AND key=?", (person, kind, key)).fetchone()
    if row:
        return row["value"], row["source"]
    d = defs(cfg).get(kind, {}).get("keys", {}).get(key)
    if d is None:
        return default, "proposed"
    return (default if default is not None else d["default"]), d.get("source", "proposed")


def value(cfg, kind, key, person=None, default=None) -> float:
    return get(cfg, kind, key, person, default)[0]


def unconfirmed(cfg, kind: str, keys: list[str], person: str | None = None) -> bool:
    return any(get(cfg, kind, k, person)[1] != "confirmed" for k in keys)


def set_threshold(cfg, person: str, kind: str, key: str, val: float, source: str, note: str = "", now=None) -> None:
    ensure(cfg.store)
    cfg.store.db.execute(
        "INSERT INTO thresholds VALUES(?,?,?,?,?,?,?) ON CONFLICT(person,kind,key) DO UPDATE SET value=excluded.value, "
        "source=excluded.source, note=excluded.note, updated_at=excluded.updated_at",
        (person, kind, key, float(val), source, note, iso(now or utcnow())))
    cfg.store.audit(person, "threshold", None, {"kind": kind, "key": key, "value": val, "source": source, "note": note})


def _fmt(d: dict, v: float) -> str:
    u = d.get("unit", "")
    if u in ("rupees", "money"):
        return f"{C.CUR}{v:,.0f}"
    if u == "x":
        return f"{v:g}x"
    if u == "%":
        return f"{v:g}%"
    if u == "days":
        return f"{v:g} day{'' if v == 1 else 's'}"
    if u == "min":
        return f"{v:g} min"
    if u == "window":
        return d.get("baseline_label", "the fixed baseline") if not v else f"the last {v / 7:g} weeks, sale days left out"
    return f"{v:g}"


# ---- calibration --------------------------------------------------------------------------------------------
def agent_people(cfg, agent: str) -> dict[str, list[str]]:
    """owner -> the kinds in thresholds.json that this agent's watchers ping them about."""
    out: dict[str, list[str]] = {}
    for kind in defs(cfg):
        try:
            a, p = cfg.team.owner_of(kind)
        except Exception:
            continue
        if a == agent:
            out.setdefault(p["name"], []).append(kind)
    return out


MY_GUESS = " (my guess)"


def items(cfg, agent: str, person: str) -> list[tuple[str, str, list[str], str]]:
    """The numbered items of this person's calibration DM: (kind, label, keys, joiner), in a fixed order."""
    return [x[:4] for x in _items_full(cfg, agent, person)]


def _items_full(cfg, agent: str, person: str) -> list[tuple]:
    out = []
    for kind in agent_people(cfg, agent).get(person, []):
        k = defs(cfg)[kind]
        for it in k.get("items") or [{"label": k["label"], "keys": list(k["keys"])}]:
            out.append((kind, it["label"], it["keys"], it.get("join", " \u00b7 "), it.get("note"), it.get("template")))
    return out


def calibration_text(cfg, agent: str, person: str) -> str:
    """Pointers, one numbered item per line, no sentences. Guessed (proposed) values say "(my guess)"."""
    first = person.split()[0]
    if getattr(cfg, "solo", False):
        lines = ["Here's when I'll message you. Ones marked (my guess) are my guesses; change anything:"]
    else:
        lines = [f"{first}, confirm the lines I'll ping you on. Ones marked (my guess) are mine; the rest are team rules:"]
    examples, notes = [], []
    for n, (kind, label, keys, join, note, template) in enumerate(_items_full(cfg, agent, person), 1):
        parts = []
        if note:
            notes.append(f"Item {n}: " + note.format(n=n))
        if template:  # one plain sentence for the item, e.g. ending in a question to the owner
            vals = {}
            for key in keys:
                d = defs(cfg)[kind]["keys"][key]
                v, src = get(cfg, kind, key, person)
                vals[key] = _fmt(d, v) + (MY_GUESS if src != "confirmed" else "")
            if "window" in keys:
                w = get(cfg, kind, "window", person)[0]
                wd = defs(cfg)[kind]["keys"]["window"]
                vals["keep"] = (f"Keep comparing with {wd.get('baseline_short', 'the fixed baseline')}?" if not w
                                else f"Keep comparing with the last {w / 7:g} weeks?")
            lines += (f"{n}. {label}: " + template.format(**vals)).split("\n")
            continue
        for j, key in enumerate(keys):
            d = defs(cfg)[kind]["keys"][key]
            v, src = get(cfg, kind, key, person)
            rule = " (team rule)" if d.get("team_rule") and src == "confirmed" else ""
            parts.append(d.get("pt", d["say"]).format(v=_fmt(d, v)) + (MY_GUESS if src != "confirmed" else rule))
            if src != "confirmed" and len(examples) < 2 and not any(e.startswith(f"{n} ") for e in examples):
                ex = d.get("example", v + 1)
                examples.append(f"{n} {ex:g}" if j == 0 else f"{n} {d.get('word', key)} {ex:g}")
        lines.append(f"{n}. {label}: " + join.join(parts))
    lines += notes
    lines.append("All fine, or anything to change?")  # people answer in their own words; no reply syntax
    return "\n".join(lines)


def check_plain(text: str, max_lines: int = 12) -> list[str]:
    from .compose import ComposeError, check_list
    try:
        check_list(text, max_items=max_lines)
        return []
    except ComposeError as e:
        return e.problems


def queue_calibrations(cfg, agent: str, now=None) -> list[str]:
    """Queue ONE calibration DM per owner for this agent (once). Seeds the person's rows in `thresholds`."""
    ensure(cfg.store)
    s, now = cfg.store, now or utcnow()
    done = []
    for person, kinds in agent_people(cfg, agent).items():
        if s.db.execute("SELECT 1 FROM calibrations WHERE person=? AND agent=?", (person, agent)).fetchone():
            continue
        for kind in kinds:
            for key, d in defs(cfg)[kind]["keys"].items():
                if not s.db.execute("SELECT 1 FROM thresholds WHERE person=? AND kind=? AND key=?", (person, kind, key)).fetchone():
                    v, src = get(cfg, kind, key, person)
                    set_threshold(cfg, person, kind, key, v, src, "seeded at calibration", now)
        text = calibration_text(cfg, agent, person)
        probs = check_plain(text)
        if probs:
            s.audit(agent, "calibration refused", None, {"person": person, "problems": probs})
            continue
        s.queue(agent=agent, ref=f"CAL:{person}", kind="calibration", owner=person, text=text, not_before=now)
        s.db.execute("INSERT INTO calibrations(person,agent,status,queued_at) VALUES(?,?,?,?)", (person, agent, "sent", iso(now)))
        done.append(person)
    return done


_PAIR = re.compile(r"^(?P<alias>[a-z][a-z \-/]*?)\s+(?P<num>[\u20b9$\u20ac\u00a3]?\d[\d,]*(?:\.\d+)?)\s*(?:%|x|days?|d|k)?$")
_NUMBERED = re.compile(r"^(?P<n>\d{1,2})\s+(?:(?P<word>[a-z][a-z \-]*?)\s+)?(?P<num>[\u20b9$\u20ac\u00a3]?\d[\d,]*(?:\.\d+)?)\s*(?:%|x|days?|d|k)?$")


def _val(num: str, seg: str) -> float:
    return float(num.replace("\u20b9", "").replace(",", "")) * (1000 if seg.endswith("k") else 1)


def parse_calibration(cfg, agent: str, text: str, people: list[str], hint: str | None = None) -> dict | None:
    """'ok' / 'ok all', '<n> <value>' or '<n> <word> <value>' (by the numbered item), '<alias> <value>' (by name);
    several comma separated; optionally starting with a person's name ("Sam: ok"). hint = the person when the
    reply answers a known calibration message. Returns {"person", "ok_all", "changes"}, {"needs_person": True}
    when a numbered edit can't be tied to one person, or None when it isn't a calibration reply."""
    t = " ".join(text.strip().lower().split())
    t = re.sub(r"^(<@!?\d+>\s*)+", "", t)
    named = None
    for p in people:
        m = re.match(rf"^{re.escape(p.lower())}\s*[:,-]?\s+(.*)$", t)
        if m:
            named, t = p, m.group(1)
    segs = [x.strip() for x in re.split(r";|,(?=\s*[a-z0-9])(?!\d{3}\b)|\band\b", t) if x.strip()]
    if not segs:
        return None
    person = named or hint or (people[0] if len(people) == 1 else None)
    ok_all, changes = False, []
    by_alias = []
    for p in ([person] if person else people):
        for kind in agent_people(cfg, agent).get(p, []):
            for key, d in defs(cfg)[kind]["keys"].items():
                for a in d.get("aliases", []):
                    by_alias.append((a, p, kind, key, d))
    by_alias.sort(key=lambda x: -len(x[0]))
    for seg in segs:
        if seg in ("ok all", "ok", "all ok", "ok to all", "looks good", "all good"):
            ok_all = True
            continue
        m = re.match(r"^(\d{1,2})\s+(?:ok|okay|yes|fine|keep it)$", seg) or re.match(r"^(\d{1,2})\s+last\s+(\d{1,2})\s+weeks?$", seg)
        if m:
            if person is None:
                return {"needs_person": True}
            its = items(cfg, agent, person)
            n = int(m.group(1))
            if not 1 <= n <= len(its):
                return None
            kind, _label, keys, _j = its[n - 1]
            if m.lastindex == 2:  # "<n> last 4 weeks": a rolling normal instead of the fixed baseline
                if "window" not in keys:
                    return None
                changes.append((kind, "window", float(int(m.group(2)) * 7)))
            else:  # "<n> ok": confirm that item's lines as they are
                changes += [(kind, k, float(get(cfg, kind, k, person)[0])) for k in keys]
            continue
        m = _NUMBERED.match(seg)
        if m:
            if person is None:
                return {"needs_person": True}
            its = items(cfg, agent, person)
            n = int(m.group("n"))
            if not 1 <= n <= len(its):
                return None
            kind, _label, keys, _j = its[n - 1]
            word = (m.group("word") or "").strip()
            key = keys[0]
            if word:
                hits = [k for k in keys if word in (defs(cfg)[kind]["keys"][k].get("word", ""), *defs(cfg)[kind]["keys"][k].get("aliases", []))]
                if not hits:
                    return None
                key = hits[0]
            changes.append((kind, key, _val(m.group("num"), seg)))
            continue
        m = _PAIR.match(seg)
        if not m:
            return None
        hit = next((x for x in by_alias if x[0] == m.group("alias").strip()), None)
        if hit is None or (person and hit[1] != person):
            return None
        person = hit[1]
        changes.append((hit[2], hit[3], _val(m.group("num"), seg)))
    if not ok_all and not changes:
        return None
    return {"person": person, "ok_all": ok_all, "changes": changes}


def _join(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _saved_phrase(d: dict, kind: str, val: float) -> str:
    name = d.get("name") or kind.split(".")[-1].replace("_", " ")
    if d.get("unit") == "window":
        return "compare with " + _fmt(d, val)
    if d.get("unit") == "min":
        return f"{name} every {_fmt(d, val)}"
    return f"{name} at {_fmt(d, val)}"


# ---- calibration replies in the person's own words ----------------------------------------------------------
_OKALL = re.compile(r"^(?:ok(?:ay)? all|all ok(?:ay)?|ok(?:ay)?|okk|yes|yeah|yep|sure|fine|all (?:good|fine|ok)|yes,? (?:all )?fine|looks good|lgtm|no changes?|"
                    r"nothing to change|all correct|correct|perfect|sab (?:theek|thik|sahi)(?: hai)?|haan(?: sab)? (?:theek|thik)(?: hai)?|"
                    r"theek hai|thik hai|👍|✅)[.! ]*$")
_NUM = re.compile(r"(?:[₹$€£]|rs\.?\s*|usd\s*|eur\s*)?(\d[\d,]*(?:\.\d+)?)\s*(k|l|lakh|lakhs|%|x|mins?|minutes?|days?|d|weeks?)?\b", re.I)


def _value(t: str) -> tuple[float, str] | None:
    m = None
    for m in _NUM.finditer(t):
        pass  # the last number is usually the new value ("change 2 to 1500", "spend alert 50k")
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    suf = (m.group(2) or "").lower()
    if suf == "k":
        v *= 1000
    elif suf in ("l", "lakh", "lakhs"):
        v *= 100000
    elif suf.startswith("week"):
        v *= 7
    return v, suf


def _candidates(cfg, agent: str, person: str) -> list[tuple]:
    out = []
    for n, (kind, label, keys, _j, _note, _t) in enumerate(_items_full(cfg, agent, person), 1):
        for key in keys:
            d = defs(cfg)[kind]["keys"][key]
            out.append((n, kind, key, d, [x.lower() for x in (d.get("syn") or []) + (d.get("aliases") or [])]))
    return out


_ASK_WATCH = [re.compile(r"(?:^|[,;]\s*|\s)(?:and\s+|but\s+|plus\s+)?also\s+(?:please\s+)?(?:watch|track|monitor|keep an eye on|check|cover|add)\s+(?P<x>.+)$"),
              re.compile(r"^(?:please\s+)?(?:can you\s+)?(?:watch|track|monitor|keep an eye on)\s+(?P<x>.+)$"),
              re.compile(r"(?:^|[,;]\s*|\s)(?:and\s+|but\s+)?what about\s+(?P<x>.+)$")]
_ASK_SEND = re.compile(r"(?:^|[,;]\s*|\s)(?:and\s+|but\s+|also\s+)*(?:please\s+)?(?:send|ping|message|dm)\s+(?:me\s+)?"
                       r"(?:this|these|them|it|the list|the summary)?\s*(?P<x>(?:at|by|every|before|after|on)\s+.+)$")


# What each line is about. A change is only put on a line when the reply names no OTHER metric: "returns above 5%"
# is never the surge line, it's a new ask. A reply that names no metric at all ("warn 45k") is asked back.
METRICS: dict[str, str] = {}  # kind (or "prefix.") -> words; thresholds.json "metrics" on each kind overrides this
OTHER_METRICS = ("returns", "return", "refunds", "refund", "rto", "csat", "nps", "reviews", "review", "ratings", "rating",
                 "cancellations", "cancellation", "complaints", "churn", "traffic", "sessions", "margin", "margins", "profit",
                 "gst", "ctr", "cpc", "conversion", "conversions", "aov", "footfall", "tickets", "delivery", "shipping", "price",
                 "prices", "buy box", "listing", "listings", "images", "sales", "stock", "spend", "roas", "orders", "budget",
                 "cpm", "drr", "eta", "clicks", "bids", "recon", "payout")


def _metric_vocab(kind: str, cfg=None) -> set[str]:
    """What a line is about: thresholds.json "metrics" on the kind ("spend roas orders"), else METRICS, else the
    words of its label."""
    d = defs(cfg).get(kind, {}) if cfg is not None else {}
    words = d.get("metrics") or " ".join(v for k, v in METRICS.items() if kind == k or (k.endswith(".") and kind.startswith(k)))
    if not words:
        words = " ".join(re.findall(r"[a-z][a-z-]+", (d.get("label") or kind.split(".")[-1].replace("_", " ")).lower()))
    return set(words.split())


def _foreign_metric(t: str, kinds: set[str], cfg=None) -> str | None:
    """A metric named in the reply that none of this person's lines is about (e.g. "returns" when no line is about returns)."""
    mine = set().union(*(_metric_vocab(k, cfg) for k in kinds)) if kinds else set()
    for w in OTHER_METRICS:
        if w not in mine and re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", t):
            return w
    return None


def _split_request(t: str) -> tuple[str | None, str]:
    """Anything asked for that isn't one of the listed lines ("also watch Marketplace B ads", "send me this at 9 am",
    "what about returns?") -> (a plain restatement, the rest of the reply). Never mapped to the nearest line."""
    for rx in _ASK_WATCH:
        m = rx.search(t)
        if m:
            x = re.sub(r"\s+(?:too|as well)$", "", m.group("x").strip(" .?!"))
            return f"also watch {x}", t[:m.start()].strip(" ,;.")
    m = _ASK_SEND.search(t)
    if m:
        return f"send these {m.group('x').strip(' .?!')}", t[:m.start()].strip(" ,;.")
    return None, t


def _change_phrase(cfg, kind: str, key: str, v: float) -> str:
    d = defs(cfg)[kind]["keys"][key]
    if d.get("unit") == "window":
        return "compare with " + _fmt(d, v)
    name = d.get("name") or key.replace("_", " ")
    return f"change the {name} to {'every ' if d.get('unit') == 'min' else ''}{_fmt(d, v)}"


def _kept_phrase(cfg, kind: str, key: str, person: str) -> str:
    d = defs(cfg)[kind]["keys"][key]
    cur = get(cfg, kind, key, person)[0]
    if d.get("unit") == "window":
        return "comparing with " + _fmt(d, cur)
    return f"the {d.get('name') or key.replace('_', ' ')} at {'every ' if d.get('unit') == 'min' else ''}{_fmt(d, cur)}"


def understand_calibration(cfg, agent: str, text: str, people: list[str], hint: str | None = None, model=None) -> dict | None:
    """A reply to a calibration DM in plain words -> {"person", "ok_all", "changes", "request", "ask", "kept"}.
    "ask" is the one confirm-back line, set when a change is a guess, or the reply asks for something outside the
    listed lines, or mixes the two; "kept" is what to say if the answer to it is still unclear. None: not about the
    calibration (the agent answers it as a normal message)."""
    t = " ".join(text.strip().lower().replace("’", "'").split())
    t = re.sub(r"^(<@!?\d+>\s*)+", "", t)
    req, rest = _split_request(t)
    named0 = next((p for p in people if t.startswith(p.lower())), None)
    who0 = named0 or hint or (people[0] if len(people) == 1 else None)
    if rest and who0 and not req:
        kinds = {c[1] for c in _candidates(cfg, agent, who0)}
        if _foreign_metric(rest, kinds, cfg) and not _OKALL.match(rest):  # about a metric none of the lines covers
            body = rest[len(named0):].lstrip(" :,-") if named0 else rest
            req, rest = f"also watch {body.strip(' .?!')}", ""
    core = _understand_core(cfg, agent, rest, people, hint, model) if rest else None
    if core is None and req is None:
        return None
    if core is not None and core.get("needs_person"):
        return core
    if core is None:
        named = next((p for p in people if t.startswith(p.lower())), None)
        core = {"person": named or hint or (people[0] if len(people) == 1 else None), "ok_all": False, "changes": [], "sure": True}
    if core.get("request") and not req:  # the model read an out-of-scope ask
        req = core["request"]
    out = {k: v for k, v in core.items() if k != "sure"}
    person = out.get("person")
    if req:
        out["request"] = req
    if person is None:
        return {"needs_person": True}
    if not req and core.get("sure", True):
        return out
    parts = [_change_phrase(cfg, k, key, v) for k, key, v in out["changes"]]
    if out["ok_all"] and parts:
        parts.append("keep the rest as they are")
    if parts:
        q = _join(parts)
        q = q[:1].upper() + q[1:]
        if req:
            q += f", and {req} (I don't do that yet, so I'd add it)"
        out["ask"] = q + "? yes / no"
    else:
        what = "track that" if req.startswith("also watch") else "do that"
        out["ask"] = f"You want me to {req}? I don't {what} yet. Should I add it?"
    kept = [_kept_phrase(cfg, k, key, person) for k, key, _v in out["changes"]]
    out["kept"] = ("Kept " + _join(kept) + "." if kept else "Ok, I haven't added it.") + (" I haven't added the new watch." if kept and req else "")
    return out


def _understand_core(cfg, agent: str, text: str, people: list[str], hint: str | None = None, model=None) -> dict | None:
    t = " ".join(text.strip().lower().replace("’", "'").split())
    t = re.sub(r"^(<@!?\d+>\s*)+", "", t)
    named = next((p for p in people if t.startswith(p.lower())), None)
    if named:
        t = t[len(named):].lstrip(" :,-")
    person = named or hint or (people[0] if len(people) == 1 else None)
    if _OKALL.match(t):
        return {"person": person, "ok_all": True, "changes": []}
    if re.match(r"^(?:all (?:good|fine)|fine|ok(?:ay)?|yes)[, ]*(?:but|except|and)?$", t):  # "all fine but" + an ask
        return {"person": person, "ok_all": True, "changes": []}
    # the strict forms still work ("2 1500", "1 red 60000", "ok all"), but are never required
    strict = parse_calibration(cfg, agent, re.sub(r"^change\s+(\d+)\s+to\s+", r"\1 ", t), people, hint)
    if strict and not strict.get("needs_person"):
        return strict
    if person is None:
        return {"needs_person": True} if _value(t) or "keep" in t or "last" in t else None
    ok_too = bool(re.match(r"^(?:all (?:good|fine)|fine|ok(?:ay)?|yes)\b.*\b(?:but|except|just)\b", t))
    cands = _candidates(cfg, agent, person)
    if not cands:
        return None
    # the sales-normal choice in words
    win = next((c for c in cands if c[2] == "window"), None)
    if win and re.search(r"\b(last month|last 4 weeks|last four weeks|rolling|recent weeks)\b", t):
        return {"person": person, "ok_all": ok_too, "changes": [(win[1], "window", 28.0)]}
    base_words = "|".join(re.escape(w) for w in (win[3].get("baseline_words") or ["baseline"])) if win else "baseline"
    if win and re.search(rf"\b(keep|stay with|stick with|continue)\b.*\b({base_words})\b|^({base_words})$", t):
        return {"person": person, "ok_all": ok_too, "changes": [(win[1], "window", 0.0)]}
    best, best_score, tie = None, 0, False
    for c in cands:
        score = max((len(s) for s in c[4] if re.search(rf"(?<![a-z]){re.escape(s)}(?![a-z])", t)), default=0)
        if score > best_score:
            best, best_score, tie = c, score, False
        elif score and score == best_score and c[2] != best[2]:
            tie = True
    val = _value(t)
    if best is not None:  # a metric match is required: no line is chosen for a different metric
        named = {w for w in OTHER_METRICS if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", t)}
        if named and not named & _metric_vocab(best[1], cfg):
            best = None
    if (not best or not val) and model is not None:  # the agent's own model, with the list as context; always asked back
        choices = "\n".join(f"{c[1]}.{c[2]}: {c[3].get('name') or c[2]}, now {_fmt(c[3], get(cfg, c[1], c[2], person)[0])}" for c in cands)
        g = model(text, choices) or {}
        hit = next((c for c in cands if f"{c[1]}.{c[2]}" == g.get("line")), None)
        if hit and isinstance(g.get("value"), (int, float)) and hit[3].get("unit") != "window":
            best, best_score, val = hit, 0, (float(g["value"]), "")
        elif not hit and g.get("request"):  # out of scope: restated and confirmed, never put on the nearest line
            return {"person": person, "ok_all": ok_too, "changes": [], "request": str(g["request"])[:80].rstrip(" .?"), "sure": False}
    if not best or not val:
        return None
    n, kind, key, d, _ = best
    v = val[0]
    if d.get("unit") == "window":
        return None
    return {"person": person, "ok_all": ok_too, "changes": [(kind, key, v)], "sure": best_score >= 6 and not tie}


def accept_proposal(cfg, person: str, rule_id: int | None = None, now=None) -> str | None:
    """A yes to a learned proposal ("Want ₹1,900 as your line?" / "Want them in your daily summary instead?")."""
    q = "SELECT * FROM rules WHERE person=? AND status='proposed' AND type IN ('threshold','digest','size')"
    args = [person]
    if rule_id:
        q += " AND id=?"
        args.append(rule_id)
    r = cfg.store.db.execute(q + " ORDER BY id DESC LIMIT 1", args).fetchone()
    if not r:
        return None
    cfg.store.db.execute("UPDATE rules SET status='active', updated_at=? WHERE id=?", (iso(now or utcnow()), r["id"]))
    cfg.store.audit(person, "rule accepted", None, {"rule": r["id"]})
    if r["type"] == "threshold":
        d = defs(cfg).get(r["kind"], {}).get("keys", {}).get(r["key"], {})
        set_threshold(cfg, person, r["kind"], r["key"], r["value"], "confirmed", "changed by the owner", now)
        return f"Saved: {_saved_phrase(d, r['kind'], r['value'])}, from the next check."
    if r["type"] == "size":
        return f"Done: I'll suggest {r['value']:g}% for {_label(cfg, r['kind'])} changes from now on."
    return f"Done: {_label(cfg, r['kind'])} pings go to your daily summary from now on."


_RULES_Q = re.compile(r"^(?:my rules|rules|show (?:me )?my rules|what (?:have|did) you learn(?:ed|t)?(?: about me)?\??|what do you know about me\??|"
                      r"what rules do you have(?: for me)?\??)$")
_FORGET = re.compile(r"^(?:forget (?:that|it|this|the last one)|stop doing that|undo that|don'?t do that|drop that rule|that'?s wrong|"
                     r"not like that)[.! ]*$")


def apply_calibration(cfg, agent: str, parsed: dict, now=None) -> str:
    person = parsed["person"]
    s = cfg.store
    said = []
    for kind, key, val in parsed["changes"]:
        d = defs(cfg)[kind]["keys"][key]
        set_threshold(cfg, person, kind, key, val, "confirmed", "changed by the owner", now)
        s.db.execute("UPDATE rules SET status='active', updated_at=? WHERE person=? AND kind=? AND type='threshold' AND key=? AND status='proposed'",
                     (iso(now or utcnow()), person, kind, key))
        said.append(_saved_phrase(d, kind, val))
    if parsed["ok_all"]:
        for kind in agent_people(cfg, agent).get(person, []):
            for key in defs(cfg)[kind]["keys"]:
                v, src = get(cfg, kind, key, person)
                if src != "confirmed":
                    set_threshold(cfg, person, kind, key, v, "confirmed", "ok all", now)
    s.db.execute("UPDATE calibrations SET status='answered', reply=?, replied_at=? WHERE person=? AND agent=?",
                 (json.dumps(parsed["changes"]), iso(now or utcnow()), person, agent))
    who = "" if parsed.get("self") else f" for {person}"
    if said and parsed["ok_all"]:
        return f"Saved{who}: {_join(said)}, from the next check. The rest stay as they are."
    if said:
        return f"Saved{who}: {_join(said)}, from the next check."
    return f"Saved{who}: all the lines as they are."


# ---- responses, asks, sizes ----------------------------------------------------------------------------------
_SIZE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_HEAD = re.compile(r"^(stop these|stop|no|nope|done|go|yes)\b[\s,:;\-]+(.+)$", re.I)


def split_reason(text: str) -> tuple[str, str]:
    """'stop, too small' -> ('stop', 'too small'); 'go 20%' -> ('go', '20%'). Other text unchanged."""
    m = _HEAD.match(" ".join(text.strip().split()))
    if not m:
        return text, ""
    return m.group(1), m.group(2).strip()


def record_reason(cfg, person, kind, ref, what, text, now=None):
    ensure(cfg.store)
    size = _SIZE.search(text or "")
    cfg.store.db.execute("INSERT INTO feedback VALUES(?,?,?,?,?,?,?)",
                         (person, kind, ref, what, text, float(size.group(1)) if size and what in ("go", "done") else None, iso(now or utcnow())))


def ask(cfg, agent, channel_id, ref, person, now=None):
    ensure(cfg.store)
    if cfg.store.db.execute("SELECT 1 FROM asks WHERE ref=?", (ref,)).fetchone():
        return False
    cfg.store.db.execute("INSERT INTO asks(agent,channel_id,ref,person,asked_at) VALUES(?,?,?,?,?)", (agent, str(channel_id), ref, person, iso(now or utcnow())))
    return True


def open_ask(cfg, agent, channel_id, now=None):
    ensure(cfg.store)
    since = iso((now or utcnow()) - timedelta(hours=24))
    return cfg.store.db.execute("SELECT rowid, * FROM asks WHERE agent=? AND channel_id=? AND answered_at IS NULL AND asked_at>=? ORDER BY asked_at DESC LIMIT 1",
                                (agent, str(channel_id), since)).fetchone()


def answer_ask(cfg, row, text, now=None) -> str:
    ev = cfg.store.event(row["ref"])
    cfg.store.db.execute("UPDATE asks SET answered_at=?, answer=? WHERE rowid=?", (iso(now or utcnow()), text[:500], row["rowid"]))
    record_reason(cfg, row["person"], ev["kind"] if ev else "", row["ref"], "instead", text, now)
    return "Noted. I'll use it when deciding what to send you."


# ---- outcomes ----------------------------------------------------------------------------------------------
def record_outcome(cfg, ev, horizon: str, base, val, now=None) -> str:
    ensure(cfg.store)
    if base is None or val is None or not ev["direction"]:
        verdict = "unclear"
    else:
        flat = base and abs(val - base) / abs(base) <= 0.05
        better = val > base if ev["direction"] == "down_bad" else val < base
        verdict = "unclear" if flat else ("worked" if better else "didnt")
    cfg.store.db.execute("INSERT OR REPLACE INTO outcomes VALUES(?,?,?,?,?,?,?,?)",
                         (ev["ref"], ev["kind"], ev["owner"], horizon, verdict, base, val, iso(now or utcnow())))
    return verdict


# ---- learned rules -----------------------------------------------------------------------------------------
def rules(cfg, person: str, status=("active", "proposed")) -> list:
    ensure(cfg.store)
    q = f"SELECT * FROM rules WHERE person=? AND status IN ({','.join('?' * len(status))}) ORDER BY id"
    return cfg.store.db.execute(q, (person, *status)).fetchall()


def rule_active(cfg, person: str, kind: str, type_: str):
    ensure(cfg.store)
    return cfg.store.db.execute("SELECT * FROM rules WHERE person=? AND kind=? AND type=? AND status='active' ORDER BY id DESC LIMIT 1",
                                (person, kind, type_)).fetchone()


def _add_rule(cfg, person, kind, type_, key, val, status, reason, now):
    if cfg.store.db.execute("SELECT 1 FROM rules WHERE person=? AND kind=? AND type=? AND COALESCE(key,'')=COALESCE(?,'') AND COALESCE(value,-1)=COALESCE(?,-1) AND status IN ('active','proposed','forgotten')",
                            (person, kind, type_, key, val)).fetchone():
        return None
    cur = cfg.store.db.execute("INSERT INTO rules(person,kind,type,key,value,status,reason,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                               (person, kind, type_, key, val, status, reason, iso(now), iso(now)))
    cfg.store.audit("proactive-harness", f"rule {type_} {status}", None, {"person": person, "kind": kind, "key": key, "value": val, "reason": reason})
    return cur.lastrowid


def size(cfg, person: str, kind: str, default: float) -> tuple[float, bool]:
    """The size to suggest (e.g. a bid cut %): a learned one if there is an active size rule, else the default."""
    r = rule_active(cfg, person, kind, "size")
    return (r["value"], True) if r else (default, False)


def _nice_up(v: float) -> float:
    if v <= 0:
        return v
    step = 10 ** (len(str(int(v))) - 2) if v >= 100 else 1  # two significant figures: 1,801 -> 1,900
    return float(-(-v // step) * step)


def _label(cfg, kind):
    return defs(cfg).get(kind, {}).get("short", kind.split(".", 1)[-1].replace("_", " "))


def learn(cfg, person: str, now=None) -> list[int]:
    """Look at this person's history and add rules. Returns new rule ids. Idempotent (a rule is never re-added)."""
    ensure(cfg.store)
    s, now = cfg.store, now or utcnow()
    new = []
    since = iso(now - timedelta(days=30))
    kinds = [r["kind"] for r in s.db.execute("SELECT DISTINCT kind FROM reactions WHERE person=? AND at>=?", (person, since))]
    for kind in kinds:
        rs = [r["reaction"] for r in s.db.execute("SELECT reaction FROM reactions WHERE person=? AND kind=? AND at>=? AND reaction IN ('go','done','later','why','stop','ignored') ORDER BY at DESC LIMIT 10", (person, kind, since))]
        acted = sum(1 for r in rs if r in ("go", "done", "later", "why"))
        let_go = sum(1 for r in rs if r in ("stop", "ignored"))
        # 1) kinds they don't answer -> propose the digest; it applies only after their yes ("digest <kind>").
        #    One expiry teaches nothing: it takes 3 no-replies (or stops) in 14 days and nothing acted on.
        since14 = iso(now - timedelta(days=14))
        r14 = [r["reaction"] for r in s.db.execute("SELECT reaction FROM reactions WHERE person=? AND kind=? AND at>=?", (person, kind, since14))]
        quiet = sum(1 for r in r14 if r in ("no_reply", "stop"))
        if quiet >= 3 and not any(r in ("go", "done", "later", "why") for r in r14):
            rid = _add_rule(cfg, person, kind, "digest", None, None, "proposed", f"you didn't answer {quiet} {_label(cfg, kind)} pings in 2 weeks", now)
            if rid:
                new.append(rid)
                a = cfg.team.owner_of(kind)[0]
                s.queue(agent=a, ref=f"RULE:{rid}", kind="learn", owner=person, not_before=now,
                        text=f"You didn't answer {quiet} {_label(cfg, kind)} pings in 2 weeks. Want them in your daily summary instead?")
        # 4) one-tap note
        gos = [r for r in rs if r == "go"]
        if len(rs) >= 10 and len(gos) >= 9:
            rid = _add_rule(cfg, person, kind, "one_tap", None, None, "active", f"you approve {_label(cfg, kind)} {len(gos)}/{len(rs)} times", now)
            if rid:
                new.append(rid)
        # 3) sizes they approve
        sizes = [r["value"] for r in s.db.execute("SELECT value FROM feedback WHERE person=? AND kind=? AND value IS NOT NULL ORDER BY at DESC LIMIT 5", (person, kind))]
        if len(sizes) >= 3:
            med = float(statistics.median(sizes))
            cur = rule_active(cfg, person, kind, "size")
            if not cur or cur["value"] != med:
                if cur:
                    s.db.execute("UPDATE rules SET status='forgotten', updated_at=? WHERE id=?", (iso(now), cur["id"]))
                # proposed, like every learned rule: it is only used after the person's yes
                rid = _add_rule(cfg, person, kind, "size", None, med, "proposed", f"you approved {_label(cfg, kind)} changes of {', '.join(f'{x:g}%' for x in sizes)}", now)
                if rid:
                    new.append(rid)
                    a = cfg.team.owner_of(kind)[0]
                    s.queue(agent=a, ref=f"RULE:{rid}", kind="learn", owner=person, not_before=now,
                            text=f"You approved {_label(cfg, kind)} changes of {', '.join(f'{x:g}%' for x in sizes)}. Want me to suggest {med:g}% from now on?")
        # 2) a "min" line they keep stopping below -> propose, confirm with them first
        for key, d in defs(cfg).get(kind, {}).get("keys", {}).items():
            if d.get("learn") != "min":
                continue
            stopped, acted_v = [], []
            for r in s.db.execute("SELECT r.reaction, e.numbers FROM reactions r JOIN events e ON e.ref=r.ref WHERE r.person=? AND r.kind=? AND r.at>=?", (person, kind, since)):
                tv = (json.loads(r["numbers"] or "{}").get("tv") or {}).get(key)
                if tv is None:
                    continue
                (stopped if r["reaction"] in ("stop", "ignored") else acted_v if r["reaction"] in ("go", "done") else []).append(float(tv))
            if len(stopped) >= 3:
                cand = _nice_up(max(stopped) + 1)
                cur_v = value(cfg, kind, key, person)
                if cand > cur_v and not any(v < cand for v in acted_v):
                    rid = _add_rule(cfg, person, kind, "threshold", key, cand, "proposed",
                                    f"you stopped {len(stopped)} {_label(cfg, kind)} pings under {_fmt(d, cand)}", now)
                    if rid:
                        new.append(rid)
                        a = cfg.team.owner_of(kind)[0]
                        text = (f"You stopped {len(stopped)} {_label(cfg, kind)} pings under {_fmt(d, cand)}. "
                                f"Want {_fmt(d, cand)} as your line?")
                        s.queue(agent=a, ref=f"RULE:{rid}", kind="learn", owner=person, text=text, not_before=now)
    return new


def accept_digest(cfg, people: list[str], text: str, now=None) -> str | None:
    """'summary recon' (or 'digest recon') -> turn that person's proposed rule on. None when it isn't such a reply."""
    m = re.match(r"^(?:summary|digest) (.+)$", " ".join(text.strip().lower().split()))
    if not m:
        return None
    for p in people:
        for r in rules(cfg, p, ("proposed",)):
            if r["type"] == "digest" and _label(cfg, r["kind"]).lower() == m.group(1).strip():
                cfg.store.db.execute("UPDATE rules SET status='active', updated_at=? WHERE id=?", (iso(now or utcnow()), r["id"]))
                cfg.store.audit(p, "rule accepted", None, {"rule": r["id"]})
                return f"Done: {_label(cfg, r['kind'])} pings go to {p}'s daily summary. Say my rules to undo it."
    return None


def describe(cfg, r) -> str:
    k = _label(cfg, r["kind"])
    if r["type"] == "digest" and r["status"] == "proposed":
        return f"{k} pings could go to your daily summary ({r['reason']}); waiting for your yes."
    if r["type"] == "digest":
        return f"{k} pings go to your daily summary ({r['reason']})."
    if r["type"] == "size":
        return f"I suggest {r['value']:g}% for {k} changes ({r['reason']})."
    if r["type"] == "one_tap":
        return f"{k}: {r['reason']}, so I'll line them up as one tap once writes are on."
    d = defs(cfg).get(r["kind"], {}).get("keys", {}).get(r["key"], {})
    state = "waiting for your yes" if r["status"] == "proposed" else "in use"
    return f"{k} line at {_fmt(d, r['value'])}, {state} ({r['reason']})."


def my_rules(cfg, person: str) -> str:
    rs = rules(cfg, person)
    changed = cfg.store.db.execute("SELECT * FROM thresholds WHERE person=? AND note='changed by the owner' ORDER BY updated_at DESC LIMIT 3", (person,)).fetchall()
    lines = [f"Rules I've learned for {person}:"] if rs else []
    lines += [f"{i}. {describe(cfg, r)}" for i, r in enumerate(rs[:6], 1)]
    for t in changed:
        d = defs(cfg).get(t["kind"], {}).get("keys", {}).get(t["key"], {})
        lines.append(f"Your line: {_label(cfg, t['kind'])} {d.get('word', t['key'])} {_fmt(d, t['value'])}.")
    if not lines:
        return "No learned rules yet. Your lines are the ones you confirmed."
    return "\n".join(lines[:9] + (["Tell me if any of these is wrong and I'll drop it."] if rs else []))


def forget(cfg, person: str, n: int, now=None) -> str:
    rs = rules(cfg, person)
    if not 1 <= n <= len(rs):
        return f"I have {len(rs)} rule{'s' if len(rs) != 1 else ''} for you; say my rules to see them."
    r = rs[n - 1]
    cfg.store.db.execute("UPDATE rules SET status='forgotten', updated_at=? WHERE id=?", (iso(now or utcnow()), r["id"]))
    cfg.store.audit(person, "rule forgotten", None, {"rule": r["id"]})
    return f"Forgotten: {describe(cfg, r)}"


def weekly_lines(cfg, person: str, now=None) -> list[str]:
    """Up to 3 'what I learned' lines from rules added in the last 7 days (and outcomes), for Monday's digest."""
    from . import compose as C
    now = now or utcnow()
    since = iso(now - timedelta(days=7))
    out = []
    for r in cfg.store.db.execute("SELECT * FROM rules WHERE person=? AND created_at>=? AND status IN ('active','proposed') ORDER BY id", (person, since)):
        out.append(describe(cfg, r))
    worked = cfg.store.db.execute("SELECT COUNT(*) n, SUM(verdict='worked') w FROM outcomes WHERE person=? AND horizon='7d' AND at>=?", (person, since)).fetchone()
    if worked["n"]:
        out.append(f"{worked['w'] or 0} of {worked['n']} changes you made a week ago moved the number the right way.")
    good = []
    for line in out:
        try:
            C.check(line, max_lines=1)
            good.append(line)
        except C.ComposeError:
            continue
    return good[:3]


def daily(cfg, agent: str, now=None) -> int:
    """Once a day per agent: learn() for every owner this agent pings. Returns new rules."""
    ensure(cfg.store)
    now = now or utcnow()
    key = f"learned:{agent}:{now.date().isoformat()}"
    if cfg.store.switch(key, "") == "done":
        return 0
    n = 0
    people = {r["owner"] for r in cfg.store.db.execute("SELECT DISTINCT owner FROM events WHERE agent=?", (agent,))}
    for p in sorted(people):
        n += len(learn(cfg, p, now))
    cfg.store.set_switch(key, "done", "proactive-harness")
    return n


# ---- lines learned in conversation (2026-12-09: "ask them slowly, normally") ----------------------------------
# No list of lines and no "(my guess)": the team defaults apply quietly. At a natural moment, shortly after a ping
# of a kind, the person is asked ONE plain question about one line of that kind; at most one question a day per
# person, never about a kind that hasn't come up. Their answer updates the line (asked back once if unclear).
ASK_SCHEMA = """CREATE TABLE IF NOT EXISTS asked_lines (
  person TEXT, kind TEXT, key TEXT, asked_at TEXT, answered_at TEXT, answer TEXT, PRIMARY KEY (person, kind, key));"""


def _ask_ensure(store):
    store.db.executescript(ASK_SCHEMA)


def question_text(cfg, kind: str, key: str, person: str) -> str:
    d = defs(cfg)[kind]["keys"][key]
    val, src = get(cfg, kind, key, person)
    v = _fmt(d, val)
    if src == "learned" and d.get("ask"):  # from the agent's own notes about this person: checked once, naturally
        return "From what I've picked up so far: " + d["ask"].format(v=v)
    if src == "learned":
        what = d.get("pt", d.get("say", "{v}")).format(v=v)
        return f"From what I've picked up, {what} is when you want me to flag {_label(cfg, kind)}. Is that still right?"
    if d.get("ask"):
        return d["ask"].format(v=v)
    what = d.get("pt", d.get("say", "{v}")).format(v=v)
    return f"Quick question: for {_label(cfg, kind)}, is {what} the right point for me to message you, or should I change it?"


def maybe_ask(cfg, agent: str, person: str, kind: str, now=None) -> bool:
    """After a ping of `kind` to `person`: queue one natural question about one of that kind's lines, if they
    haven't been asked anything in the last 20 hours and there is a line of this kind they haven't been asked about."""
    now = now or utcnow()
    s = cfg.store
    _ask_ensure(s)
    if kind not in defs(cfg) or not cfg.raw.get("ask_lines", True):
        return False
    last = s.db.execute("SELECT MAX(asked_at) FROM asked_lines WHERE person=?", (person,)).fetchone()[0]
    if last and from_iso(last) > now - timedelta(hours=20):
        return False
    for key in defs(cfg)[kind]["keys"]:
        if get(cfg, kind, key, person)[1] == "confirmed":
            continue  # the person's own words, or a team rule: never asked
        if s.db.execute("SELECT 1 FROM asked_lines WHERE person=? AND kind=? AND key=?", (person, kind, key)).fetchone():
            continue
        s.queue(agent=agent, ref=f"ASK:{kind}:{key}", kind="question", owner=person, text=question_text(cfg, kind, key, person),
                not_before=now + timedelta(minutes=15), meta={"kind": kind, "key": key})
        s.db.execute("INSERT OR REPLACE INTO asked_lines(person,kind,key,asked_at) VALUES(?,?,?,?)", (person, kind, key, iso(now)))
        return True
    return False


def answer_question(cfg, agent: str, person: str, kind: str, key: str, text: str, understood, now=None) -> str | None:
    """A reply to a line question. understood: the replies.Parsed for the text. Returns what to say, or None when
    it isn't an answer (the normal handling takes over)."""
    now = now or utcnow()
    _ask_ensure(cfg.store)
    d = defs(cfg)[kind]["keys"][key]
    cur = get(cfg, kind, key, person)[0]
    t = " ".join(text.lower().split())
    val = _value(t)
    if val and not _foreign_metric(t, {kind}):
        v = val[0]
        set_threshold(cfg, person, kind, key, v, "confirmed", "changed by the owner", now)
        cfg.store.db.execute("UPDATE asked_lines SET answered_at=?, answer=? WHERE person=? AND kind=? AND key=?", (iso(now), str(v), person, kind, key))
        return f"Saved: {_saved_phrase(d, kind, v)}, from the next check."
    if understood.kind == "go" and not understood.change:
        set_threshold(cfg, person, kind, key, cur, "confirmed", "kept by the owner", now)
        cfg.store.db.execute("UPDATE asked_lines SET answered_at=?, answer='keep' WHERE person=? AND kind=? AND key=?", (iso(now), person, kind, key))
        return f"Good, I'll keep it at {_fmt(d, cur)}."
    if understood.kind == "stop":
        return "What would suit you better? A number is fine, e.g. " + _fmt(d, d.get("example", cur)) + "."
    return None


def maybe_ask_watch(cfg, agent: str, person: str, now=None, after_days: float = 3) -> bool:
    """A few days in, at a quiet moment (working hours, nothing else sent to them today): one plain question about
    what else to watch. Asked once per person per agent."""
    from .timeutil import Hours
    now = now or utcnow()
    s = cfg.store
    _ask_ensure(s)
    if s.db.execute("SELECT 1 FROM asked_lines WHERE person=? AND kind='_watch' AND key=?", (person, agent)).fetchone():
        return False
    s.db.execute("CREATE TABLE IF NOT EXISTS intros (agent TEXT, person TEXT, shadow INTEGER, queued_at TEXT, PRIMARY KEY (agent, person, shadow))")
    r = s.db.execute("SELECT queued_at FROM intros WHERE agent=? AND person=? AND shadow=?", (agent, person, 1 if cfg.shadow_to else 0)).fetchone()
    p = cfg.team.people.get(person)
    if not r or not p or from_iso(r["queued_at"]) > now - timedelta(days=after_days):
        return False
    if not Hours(p).working(now) or s.pings_today(person, now) > 0:
        return False
    last = s.db.execute("SELECT MAX(asked_at) FROM asked_lines WHERE person=?", (person,)).fetchone()[0]
    if last and from_iso(last) > now - timedelta(hours=20):
        return False
    s.queue(agent=agent, ref="ASK:_watch:" + agent, kind="question", owner=person, not_before=now,
            text="Is there anything else you'd like me to keep an eye on for you?", meta={"kind": "_watch"})
    s.db.execute("INSERT OR REPLACE INTO asked_lines(person,kind,key,asked_at) VALUES(?,?,?,?)", (person, "_watch", agent, iso(now)))
    return True


def seed_from_memory(cfg, items: list[dict], now=None) -> dict:
    """Seed people's lines from what the agents already learned (their memory and skill notes). A line backed by
    the person's own words is stored "confirmed" (never asked); one the agent inferred is "learned" (checked once,
    naturally). The source (file and short quote) is kept in the note; never anything secret.
    Preferences that aren't a number go to the preferences table. Returns counts and conflicts with the defaults."""
    now = now or utcnow()
    s = cfg.store
    s.db.execute("CREATE TABLE IF NOT EXISTS preferences (person TEXT, statement TEXT, quote TEXT, source TEXT, status TEXT, at TEXT)")
    out = {"lines": 0, "preferences": 0, "conflicts": [], "skipped": []}
    for it in items:
        person, kind, key, val = it.get("person"), it.get("kind"), it.get("key"), it.get("value")
        status = "confirmed" if it.get("status") == "confirmed" else "learned"
        src = f"memory: {it.get('source', '')}: {str(it.get('quote', ''))[:120]}"
        if kind and key and val is not None and kind in defs(cfg) and key in defs(cfg)[kind]["keys"]:
            people = [person] if person in cfg.team.people else ([p for p in agent_people_all(cfg, kind)] if person == "team" else [])
            if not people:
                out["skipped"].append(it)
                continue
            dd = defs(cfg)[kind]["keys"][key]
            default = dd.get("default")
            if default is not None and float(default) != float(val):
                kept = status == "learned" and dd.get("source") == "confirmed"  # an inference never overrides a stated team rule
                out["conflicts"].append({"person": person, "line": f"{kind}.{key}", "default": default, "memory": val, "source": src,
                                         "used": default if kept else val})
                if kept:
                    continue
            for p in people:
                set_threshold(cfg, p, kind, key, float(val), status, src, now)
            out["lines"] += 1
        else:
            s.db.execute("INSERT INTO preferences VALUES(?,?,?,?,?,?)", (person, it.get("statement", ""), str(it.get("quote", ""))[:200],
                                                                       it.get("source", ""), status, iso(now)))
            out["preferences"] += 1
    return out


def agent_people_all(cfg, kind: str) -> list[str]:
    try:
        return [cfg.team.owner_of(kind)[1]["name"]]
    except Exception:
        return []
