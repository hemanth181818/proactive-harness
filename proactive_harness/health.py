"""Self-health: the harness watches its own watchers and its own pulse, around the clock.

* A watcher that fails, times out, or reports stale data (raise sdk.Stale) N times in a row (harness.json
  "health_fail_after", default 3) gets ONE message to the tech owner: "Shop stock check has failed 3 times since
  14:00: <error>." When it works again: one line, "Shop stock check works again." If it recovers before the failure
  message was sent (e.g. overnight), neither is sent.
* Heartbeat: every serve loop records the time (status shows it) and, if harness.json names "heartbeat_url" (or
  "heartbeat_url_env", a secret's NAME), pings that URL, so an outside dead-man service hears when the box dies.
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime

from .timeutil import Hours, from_iso, iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS watcher_runs (
  id TEXT PRIMARY KEY, agent TEXT, kind TEXT, label TEXT, last_run_at TEXT, last_ok_at TEXT, fails INTEGER NOT NULL DEFAULT 0,
  first_fail_at TEXT, last_error TEXT, alerted INTEGER NOT NULL DEFAULT 0, alert_outbox INTEGER);
CREATE TABLE IF NOT EXISTS heartbeat (k TEXT PRIMARY KEY, v TEXT, at TEXT);
"""


def ensure(store) -> None:
    store.db.executescript(SCHEMA)


def tech_owner(cfg) -> dict | None:
    for name in (cfg.raw.get("tech_owners") or []) + [cfg.raw.get("dm_fallback_to"), cfg.team.escalate_to]:
        if name and name in cfg.team.people:
            return cfg.team.people[name]
    return None


def _failed(result: dict) -> str | None:
    r = str(result.get("skipped") or "")
    if not r:
        return None
    if r.startswith(("stale", "timeout", "watcher exited")) or ":" in r.split(" ", 1)[0]:
        return r
    return None  # a deliberate skip ("next check not due") is not a failure


def record(cfg, spec: dict, result: dict, now: datetime) -> str | None:
    """Record one run; returns "alert", "recovered" or None."""
    s = cfg.store
    ensure(s)
    wid, label = spec["id"], spec.get("label") or spec.get("kind")
    row = s.db.execute("SELECT * FROM watcher_runs WHERE id=?", (wid,)).fetchone()
    if row is None:
        s.db.execute("INSERT INTO watcher_runs(id,agent,kind,label) VALUES(?,?,?,?)", (wid, spec["agent"], spec["kind"], label))
        row = s.db.execute("SELECT * FROM watcher_runs WHERE id=?", (wid,)).fetchone()
    err = _failed(result)
    owner = tech_owner(cfg)
    if err is None:
        out = None
        if row["alerted"]:
            ob = s.db.execute("SELECT sent_at FROM outbox WHERE id=?", (row["alert_outbox"],)).fetchone() if row["alert_outbox"] else None
            if ob is not None and ob["sent_at"] is None:  # recovered before anyone was told: tell nobody
                s.db.execute("UPDATE outbox SET sent_at=?, error='recovered before sending' WHERE id=?", (iso(now), row["alert_outbox"]))
            elif owner:
                s.queue(agent=spec["agent"], ref=f"HEALTH:{wid}", kind="notice", owner=owner["name"],
                        text=f"{label} works again (it failed {row['fails']} times in a row).", not_before=Hours(owner).out_of_quiet(now))
                out = "recovered"
        s.db.execute("UPDATE watcher_runs SET last_run_at=?, last_ok_at=?, fails=0, first_fail_at=NULL, last_error=NULL, alerted=0, "
                     "alert_outbox=NULL WHERE id=?", (iso(now), iso(now), wid))
        return out
    fails = row["fails"] + 1
    first = row["first_fail_at"] or iso(now)
    s.db.execute("UPDATE watcher_runs SET last_run_at=?, fails=?, first_fail_at=?, last_error=? WHERE id=?", (iso(now), fails, first, err[:300], wid))
    n = int(cfg.raw.get("health_fail_after", 3))
    if fails >= n and not row["alerted"] and owner:
        h = Hours(owner)
        since = h.local(from_iso(first)).strftime("%H:%M")
        text = f"{label} has failed {fails} times since {since}: {err[:160]}"
        s.queue(agent=spec["agent"], ref=f"HEALTH:{wid}", kind="notice", owner=owner["name"], text=text,
                not_before=h.next_work_start(now) if h.quiet(now) and not h.working(now) else now)
        ob = s.db.execute("SELECT MAX(id) FROM outbox").fetchone()[0]
        s.db.execute("UPDATE watcher_runs SET alerted=1, alert_outbox=? WHERE id=?", (ob, wid))
        s.audit("health", "watcher failing", None, {"watcher": wid, "fails": fails, "error": err[:200]})
        return "alert"
    return None


def last_runs(store) -> dict:
    ensure(store)
    return {r["id"]: dict(r) for r in store.db.execute("SELECT * FROM watcher_runs")}


def beat(cfg, now: datetime, opener=None) -> dict:
    """Record the heartbeat and ping the dead-man URL if one is configured. Never raises."""
    s = cfg.store
    ensure(s)
    s.db.execute("INSERT OR REPLACE INTO heartbeat VALUES('serve', ?, ?)", (json.dumps({"pid": os.getpid()}), iso(now)))
    out = {"at": iso(now)}
    url = cfg.raw.get("heartbeat_url") or (cfg.secrets().get(cfg.raw["heartbeat_url_env"]) if cfg.raw.get("heartbeat_url_env") else "")
    if url:
        try:
            with (opener or urllib.request.urlopen)(urllib.request.Request(url, headers={"User-Agent": "proactive-harness"}), timeout=10) as r:
                out["deadman"] = getattr(r, "status", 200)
        except Exception as e:  # the box is alive; the dead-man service will notice if this keeps failing
            out["deadman"] = f"failed: {type(e).__name__}"
            s.db.execute("INSERT OR REPLACE INTO heartbeat VALUES('deadman_error', ?, ?)", (out["deadman"], iso(now)))
    return out


def last_beat(store) -> str | None:
    ensure(store)
    r = store.db.execute("SELECT at FROM heartbeat WHERE k='serve'").fetchone()
    return r["at"] if r else None
