"""The shared ledger: one SQLite file for every agent of the install (WAL mode).

Everything a rule depends on lives here, never in a model's head: events and their facts, pings and their
threads, the outbox, snoozes and follow-ups, reactions, actions and the audit log, kill switches, and metric
readings for follow-ups. Timestamps are UTC ISO strings.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from .timeutil import from_iso, iso, utcnow

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  ref TEXT UNIQUE,
  kind TEXT NOT NULL,
  entity TEXT NOT NULL,
  agent TEXT NOT NULL,            -- owning agent
  owner TEXT NOT NULL,            -- owning person (team.md name)
  severity TEXT NOT NULL,         -- red | amber | green | info
  band TEXT NOT NULL,             -- coarse bucket; a change of band is news, a drift inside it is not
  summary TEXT NOT NULL,          -- one line of facts from the watcher, with numbers
  metric TEXT, value REAL, direction TEXT,  -- the number the ping is about ("roas", 1.9, "down_bad")
  numbers TEXT NOT NULL DEFAULT '{}',
  seen_by TEXT NOT NULL,          -- agents that saw it, comma separated
  status TEXT NOT NULL,           -- pending | queued | posted | snoozed | approved | done | dismissed | resolved | expired | dropped | digest
  first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, last_news TEXT NOT NULL,
  laters INTEGER NOT NULL DEFAULT 0,
  action TEXT,                    -- the typed action the judge proposed (JSON)
  value_at_action REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS events_open ON events(kind, entity) WHERE status NOT IN ('resolved','expired','dropped','done','dismissed');
CREATE TABLE IF NOT EXISTS event_facts (event_id INTEGER, agent TEXT, kind TEXT, text TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS pings (
  ref TEXT PRIMARY KEY, agent TEXT, channel_id TEXT, message_id TEXT, thread_id TEXT, posted_at TEXT,
  last_reply_at TEXT, reminded INTEGER NOT NULL DEFAULT 0, escalated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pings_thread ON pings(thread_id);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY, agent TEXT, ref TEXT, kind TEXT,  -- ping | thread | digest
  owner TEXT, text TEXT, not_before TEXT, sent_at TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS timers (
  id INTEGER PRIMARY KEY, ref TEXT, kind TEXT,              -- snooze | followup_1d | followup_7d
  due TEXT, done_at TEXT
);
CREATE TABLE IF NOT EXISTS reactions (person TEXT, kind TEXT, reaction TEXT, ref TEXT, at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS mutes (person TEXT, kind TEXT, until TEXT, PRIMARY KEY (person, kind));
CREATE TABLE IF NOT EXISTS actions (
  idem TEXT PRIMARY KEY, ref TEXT, system TEXT, type TEXT, params TEXT, approver TEXT, approver_chat TEXT,
  approved_at TEXT, status TEXT, before TEXT, after TEXT, request_id TEXT, error TEXT, at TEXT
);
CREATE TABLE IF NOT EXISTS audit (at TEXT, who TEXT, what TEXT, ref TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS switches (name TEXT PRIMARY KEY, value TEXT, at TEXT, who TEXT);
CREATE TABLE IF NOT EXISTS metrics (entity TEXT, metric TEXT, value REAL, at TEXT);
CREATE INDEX IF NOT EXISTS metrics_lookup ON metrics(entity, metric, at);
CREATE TABLE IF NOT EXISTS seq (agent TEXT PRIMARY KEY, n INTEGER);
CREATE TABLE IF NOT EXISTS watches (
  id INTEGER PRIMARY KEY, person TEXT NOT NULL, agent TEXT NOT NULL, name TEXT NOT NULL,
  what TEXT NOT NULL, cadence TEXT NOT NULL, bad TEXT NOT NULL, good TEXT, then_do TEXT,
  layer TEXT NOT NULL DEFAULT 'personal',   -- default | personal
  active INTEGER NOT NULL DEFAULT 1, created_at TEXT, stopped_at TEXT, last_checked TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS watches_active ON watches(person, agent, name) WHERE active=1;
CREATE TABLE IF NOT EXISTS interviews (
  person TEXT, agent TEXT, step INTEGER NOT NULL DEFAULT 0, draft TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'open', dm_channel TEXT, updated_at TEXT, PRIMARY KEY (person, agent)
);
"""

OPEN = ("pending", "queued", "posted", "snoozed", "approved", "digest", "digest_sent")
PREFIX: dict[str, str] = {}  # agent -> ref letter; set from harness.json (agents.<a>.ref_prefix), else its first letter
COOLDOWN = timedelta(hours=24)


class Store:
    def __init__(self, path: str, prefixes: dict | None = None):
        self.prefixes = dict(prefixes or {})
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript(SCHEMA)
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(outbox)")}
        if "meta" not in cols:  # refs of a digest, its line map, attachments (JSON); added 2026-12-08
            self.db.execute("ALTER TABLE outbox ADD COLUMN meta TEXT")
        pcols = {r["name"] for r in self.db.execute("PRAGMA table_info(pings)")}
        for col, typ in (("reminded_at", "TEXT"), ("escalated_at", "TEXT"), ("sev_at_post", "TEXT"), ("in_digest", "INTEGER NOT NULL DEFAULT 0"), ("prev_touch_at", "TEXT")):
            if col not in pcols:  # the follow-up ladder
                self.db.execute(f"ALTER TABLE pings ADD COLUMN {col} {typ}")

    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    # ---- refs and audit -------------------------------------------------------------------------------
    def next_ref(self, agent: str) -> str:
        p = self.prefixes.get(agent) or PREFIX.get(agent) or (agent[:1].upper() if agent[:1].isalpha() else "X")
        row = self.db.execute("SELECT n FROM seq WHERE agent=?", (agent,)).fetchone()
        n = (row["n"] if row else 100) + 1
        self.db.execute("INSERT INTO seq(agent,n) VALUES(?,?) ON CONFLICT(agent) DO UPDATE SET n=excluded.n", (agent, n))
        return f"{p}{n}"

    def audit(self, who: str, what: str, ref: str | None = None, detail: dict | None = None, now: datetime | None = None):
        self.db.execute("INSERT INTO audit VALUES(?,?,?,?,?)", (iso(now or utcnow()), who, what, ref, json.dumps(detail or {}, ensure_ascii=False)))

    # ---- switches -----------------------------------------------------------------------------------
    def switch(self, name: str, default: str = "on") -> str:
        row = self.db.execute("SELECT value FROM switches WHERE name=?", (name,)).fetchone()
        return row["value"] if row else default

    def set_switch(self, name: str, value: str, who: str):
        self.db.execute("INSERT INTO switches VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value, at=excluded.at, who=excluded.who", (name, value, iso(utcnow()), who))
        self.audit(who, f"switch {name}={value}")

    def stopped(self, *names: str) -> bool:
        """The kill switches: 'all', then each named one ('agent:marketing', 'system:meta')."""
        return any(self.switch(n, "on") == "off" for n in ("all", *names))

    # ---- metrics (for follow-ups and re-pings) -------------------------------------------------------
    def reading(self, entity: str, metric: str, value: float, now: datetime | None = None):
        self.db.execute("INSERT INTO metrics VALUES(?,?,?,?)", (entity, metric, float(value), iso(now or utcnow())))

    def latest(self, entity: str, metric: str) -> tuple[float, datetime] | None:
        row = self.db.execute("SELECT value, at FROM metrics WHERE entity=? AND metric=? ORDER BY at DESC LIMIT 1", (entity, metric)).fetchone()
        return (row["value"], from_iso(row["at"])) if row else None

    # ---- events ------------------------------------------------------------------------------------
    def add_event(self, team, *, seen_by: str, kind: str, entity: str, severity: str, band: str, summary: str,
                  metric: str | None = None, value: float | None = None, direction: str | None = None,
                  numbers: dict | None = None, now: datetime | None = None) -> dict:
        """Record what a watcher saw. Returns {"result": new|changed|same|angle, "ref": ...}.

        One owner per event: the kind's owner in team.md. A kind marked "angle_of" in team.md attaches to an open
        event of that kind on the same entity as a fact (one ping, both angles) instead of pinging on its own.
        """
        now = now or utcnow()
        if kind.startswith("watch."):  # a personal watch: the person who asked for it owns it
            w = self.db.execute("SELECT * FROM watches WHERE id=? AND active=1", (int(kind.split(".", 1)[1]),)).fetchone()
            if w is None:
                return {"result": "no such watch"}
            agent, person, row_kind = w["agent"], team.people[w["person"]], {}
        else:
            agent, person = team.owner_of(kind)
            row_kind = team.kinds.get(kind) or {}
        with self.tx():
            angle_of = row_kind.get("angle_of")
            if angle_of:
                host = self.db.execute(
                    f"SELECT * FROM events WHERE kind=? AND entity=? AND status IN ({','.join('?' * len(OPEN))})",
                    (angle_of, entity, *OPEN)).fetchone()
                if host:
                    self.db.execute("INSERT INTO event_facts VALUES(?,?,?,?,?)", (host["id"], seen_by, kind, summary, iso(now)))
                    self._seen(host, seen_by)
                    return {"result": "angle", "ref": host["ref"]}
            cur = self.db.execute(
                f"SELECT * FROM events WHERE kind=? AND entity=? AND status IN ({','.join('?' * len(OPEN))})",
                (kind, entity, *OPEN)).fetchone()
            if cur is None:
                ref = self.next_ref(agent)
                self.db.execute(
                    "INSERT INTO events(ref,kind,entity,agent,owner,severity,band,summary,metric,value,direction,numbers,seen_by,status,first_seen,last_seen,last_news)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,?)",
                    (ref, kind, entity, agent, person["name"], severity, band, summary, metric, value, direction,
                     json.dumps(numbers or {}, ensure_ascii=False), seen_by, iso(now), iso(now), iso(now)))
                self.audit(seen_by, "event new", ref, {"kind": kind, "entity": entity, "band": band})
                return {"result": "new", "ref": ref}
            changed = cur["band"] != band or _worse(cur["severity"], severity)
            self.db.execute("UPDATE events SET summary=?, value=?, numbers=?, last_seen=?, band=?, severity=? WHERE id=?",
                            (summary, value, json.dumps(numbers or {}, ensure_ascii=False), iso(now), band, severity, cur["id"]))
            self._seen(cur, seen_by)
            if changed and cur["status"] in ("posted", "digest", "digest_sent", "approved"):
                # material change on something already told: back to the judge, same ref, same thread
                self.db.execute("UPDATE events SET status='pending', last_news=? WHERE id=?", (iso(now), cur["id"]))
                return {"result": "changed", "ref": cur["ref"]}
            return {"result": "same", "ref": cur["ref"]}

    def reassign(self, kind: str, new_owner: str, who: str = "proactive-harness") -> list[str]:
        """Move this kind's open events to a new owner (an ownership change in team.md). Nothing is re-sent: the
        status and any posted ping are left as they are; only the owner and the audit log change."""
        rows = self.db.execute(f"SELECT ref, owner FROM events WHERE kind=? AND owner!=? AND status IN ({','.join('?' * len(OPEN))})",
                               (kind, new_owner, *OPEN)).fetchall()
        for r in rows:
            self.db.execute("UPDATE events SET owner=? WHERE ref=?", (new_owner, r["ref"]))
            self.audit(who, "reassigned", r["ref"], {"kind": kind, "from": r["owner"], "to": new_owner})
        return [r["ref"] for r in rows]

    def add_request(self, *, agent: str, owner: str, action_type: str, entity: str, summary: str, now: datetime | None = None) -> str:
        """A change someone asked for in chat: a one-off event owned by the person who must say go."""
        now = now or utcnow()
        with self.tx():
            ref = self.next_ref(agent)
            self.db.execute(
                "INSERT INTO events(ref,kind,entity,agent,owner,severity,band,summary,seen_by,status,first_seen,last_seen,last_news)"
                " VALUES(?,?,?,?,?,'amber',?,?,?,'pending',?,?,?)",
                (ref, f"request.{action_type}", entity, agent, owner, ref, summary, agent, iso(now), iso(now), iso(now)))
            self.audit(agent, "request", ref, {"type": action_type, "entity": entity, "owner": owner})
        return ref

    def _seen(self, row, agent: str):
        seen = set(filter(None, (row["seen_by"] or "").split(",")))
        if agent not in seen:
            seen.add(agent)
            self.db.execute("UPDATE events SET seen_by=? WHERE id=?", (",".join(sorted(seen)), row["id"]))

    def resolve_missing(self, *, agent_seen: str, kinds: list[str], still_open: set[tuple[str, str]], now: datetime | None = None) -> list[str]:
        """After a full watcher pass: open events of these kinds that the watcher no longer sees are resolved."""
        now = now or utcnow()
        out = []
        rows = self.db.execute(
            f"SELECT * FROM events WHERE kind IN ({','.join('?' * len(kinds))}) AND status IN ({','.join('?' * len(OPEN))})",
            (*kinds, *OPEN)).fetchall()
        for r in rows:
            if (r["kind"], r["entity"]) not in still_open:
                self.db.execute("UPDATE events SET status='resolved', last_seen=? WHERE id=?", (iso(now), r["id"]))
                self.audit(agent_seen, "event resolved", r["ref"])
                out.append(r["ref"])
        return out

    def event(self, ref: str):
        return self.db.execute("SELECT * FROM events WHERE ref=?", (ref,)).fetchone()

    def facts(self, event_id: int) -> list[str]:
        return [f"{r['agent']}: {r['text']}" for r in self.db.execute("SELECT * FROM event_facts WHERE event_id=? ORDER BY at", (event_id,))]

    def pending(self, agent: str) -> list[dict]:
        rows = self.db.execute("SELECT * FROM events WHERE agent=? AND status='pending' ORDER BY CASE severity WHEN 'red' THEN 0 WHEN 'amber' THEN 1 WHEN 'green' THEN 2 ELSE 3 END, first_seen", (agent,)).fetchall()
        return [self.view(r) for r in rows]

    def view(self, r) -> dict:
        reactions = self.db.execute("SELECT reaction, COUNT(*) n FROM reactions WHERE person=? AND kind=? GROUP BY reaction", (r["owner"], r["kind"])).fetchall()
        return {
            "ref": r["ref"], "kind": r["kind"], "entity": r["entity"], "owner": r["owner"], "severity": r["severity"],
            "summary": r["summary"], "numbers": json.loads(r["numbers"] or "{}"), "seen_by": r["seen_by"],
            "other_angles": self.facts(r["id"]), "status": r["status"], "first_seen": r["first_seen"],
            "already_told": r["status"] != "pending" or self.db.execute("SELECT 1 FROM pings WHERE ref=?", (r["ref"],)).fetchone() is not None,
            "owner_history_with_this_kind": {x["reaction"]: x["n"] for x in reactions},
            "muted_for_owner": self.muted(r["owner"], r["kind"]),
        }

    # ---- reactions and mutes ------------------------------------------------------------------------------
    def react(self, person: str, kind: str, reaction: str, ref: str, note: str = "", now: datetime | None = None):
        self.db.execute("INSERT INTO reactions VALUES(?,?,?,?,?,?)", (person, kind, reaction, ref, iso(now or utcnow()), note))

    def mute(self, person: str, kind: str, until: datetime | None):
        self.db.execute("INSERT INTO mutes VALUES(?,?,?) ON CONFLICT(person,kind) DO UPDATE SET until=excluded.until",
                        (person, kind, iso(until) if until else "9999-12-31T00:00:00Z"))

    def muted(self, person: str, kind: str, now: datetime | None = None) -> bool:
        row = self.db.execute("SELECT until FROM mutes WHERE person=? AND kind=?", (person, kind)).fetchone()
        return bool(row) and row["until"] > iso(now or utcnow())

    def recent_dismissals(self, person: str, kind: str, days: int = 14, now: datetime | None = None) -> int:
        since = iso((now or utcnow()) - timedelta(days=days))
        return self.db.execute("SELECT COUNT(*) FROM reactions WHERE person=? AND kind=? AND reaction IN ('stop','ignored') AND at>=?", (person, kind, since)).fetchone()[0]

    def pings_today(self, person: str, now: datetime | None = None) -> int:
        since = iso((now or utcnow()) - timedelta(hours=24))
        # reminders count toward the cap; red ones (remind_red) don't
        return self.db.execute("SELECT COUNT(*) FROM outbox WHERE owner=? AND kind IN ('ping','remind') AND (sent_at>=? OR (sent_at IS NULL AND error IS NULL))", (person, since)).fetchone()[0]

    def acted_on_rate(self, person: str, kind: str) -> float | None:
        rows = self.db.execute("SELECT reaction FROM reactions WHERE person=? AND kind=?", (person, kind)).fetchall()
        if len(rows) < 5:
            return None
        acted = sum(1 for r in rows if r["reaction"] in ("go", "done", "later", "why"))
        return acted / len(rows)

    # ---- outbox, pings, timers -------------------------------------------------------------------------
    def queue(self, *, agent: str, ref: str, kind: str, owner: str, text: str, not_before: datetime, meta: dict | None = None):
        self.db.execute("INSERT INTO outbox(agent,ref,kind,owner,text,not_before,meta) VALUES(?,?,?,?,?,?,?)",
                        (agent, ref, kind, owner, text, iso(not_before), json.dumps(meta, ensure_ascii=False) if meta else None))

    def due_outbox(self, agent: str, now: datetime | None = None):
        return self.db.execute("SELECT * FROM outbox WHERE agent=? AND sent_at IS NULL AND error IS NULL AND not_before<=? ORDER BY id", (agent, iso(now or utcnow()))).fetchall()

    def ping_of_thread(self, thread_id: str):
        return self.db.execute("SELECT * FROM pings WHERE thread_id=?", (str(thread_id),)).fetchone()

    def ping(self, ref: str):
        return self.db.execute("SELECT * FROM pings WHERE ref=?", (ref,)).fetchone()

    def timer(self, ref: str, kind: str, due: datetime):
        self.db.execute("INSERT INTO timers(ref,kind,due) VALUES(?,?,?)", (ref, kind, iso(due)))

    def due_timers(self, now: datetime | None = None):
        return self.db.execute("SELECT * FROM timers WHERE done_at IS NULL AND due<=? ORDER BY due", (iso(now or utcnow()),)).fetchall()

    def clear_timers(self, ref: str, kind_prefix: str = ""):
        self.db.execute("UPDATE timers SET done_at=? WHERE ref=? AND done_at IS NULL AND kind LIKE ?", (iso(utcnow()), ref, kind_prefix + "%"))


_RANK = {"info": 0, "green": 1, "amber": 2, "red": 3}


def _worse(old: str, new: str) -> bool:
    return _RANK.get(new, 0) > _RANK.get(old, 0)
