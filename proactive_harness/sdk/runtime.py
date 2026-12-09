"""Watchers: how they're declared, what they get, how they run.

Python watcher (a file listed in harness.json "watchers"):

    from proactive_harness.sdk import watcher, Finding

    @watcher("stock.low_cover", agent="supply", every="0 */2 * * *")
    def low_cover(ctx):
        rows = ctx.sql("shop", "SELECT sku, name, units, sold_7d FROM stock")
        return [Finding(...) for r in rows if ...]

Any-language watcher ("run" instead of "file"): a command that reads one JSON object on stdin
({"agent", "kind", "now", "owner", "thresholds"}) and prints {"findings": [{...Finding fields...}]} on stdout.

harness.json:
    "watchers": [
      {"file": "watchers/stock.py"},
      {"agent": "marketing", "kind": "ads.no_orders", "run": "node watchers/ads.js", "every": "0 * * * *", "type_prefix": "Ad"}
    ],
    "sources": {
      "shop": {"type": "sqlite", "path": "data/shop.db"},           read-only SQLite
      "warehouse": {"type": "python", "call": "mydata:query"},       fn(query) -> rows (bring your own driver)
      "orders": {"type": "http", "url": "https://...", "token_env": "ORDERS_API_TOKEN"}
    }
"""
from __future__ import annotations

import importlib.util
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import threading
import urllib.request
from dataclasses import fields
from datetime import datetime

from .findings import Finding, Stale, emit, skip
from .judge import judge

_REGISTRY: list = []


def watcher(kind: str, *, agent: str | None = None, every: str = "0 * * * *", first_n: int = 3, per_run_n: int = 3,
            ping_n: int = 1, type_prefix=None):
    """Declare a watcher. every: a cron expression (5 fields) or "15m" / "2h" / "daily 10:00". type_prefix: what
    its things are ("Ad", or a list of allowed openings); every line a person reads opens with it (the team file's
    kinds row "type" wins)."""
    def deco(fn):
        fn._watcher = {"kind": kind, "agent": agent, "every": every, "first_n": first_n, "per_run_n": per_run_n, "ping_n": ping_n,
                       "type_prefix": type_prefix}
        _REGISTRY.append(fn)
        return fn
    return deco


class Context:
    """What a watcher gets: the config, the time, its owner's lines (thresholds), and read-only data access."""

    def __init__(self, cfg, agent: str, kind: str, now: datetime, state_dir: str):
        self.cfg, self.agent, self.kind, self.now, self.state_dir = cfg, agent, kind, now, state_dir

    def T(self, key: str, default=None, kind: str | None = None) -> float:
        from .. import learn as L
        return L.value(self.cfg, kind or self.kind, key, default=default)

    def secret(self, name: str) -> str:
        """A secret by NAME (secrets.env, then the environment). Never print it."""
        return self.cfg.secrets().get(name) or os.environ.get(name, "")

    def http(self, url: str, *, headers: dict | None = None, token_env: str | None = None, method: str = "GET", body=None):
        h = {"User-Agent": "proactive-harness", **(headers or {})}
        if token_env:
            h["Authorization"] = f"Bearer {self.secret(token_env)}"
        data = json.dumps(body).encode() if body is not None else None
        if data:
            h["Content-Type"] = "application/json"
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else None

    def sql(self, source: str, query: str, params=()) -> list[dict]:
        """Rows from a read-only source in harness.json "sources"."""
        src = (self.cfg.raw.get("sources") or {}).get(source)
        if not src:
            raise KeyError(f"no source {source!r} in harness.json")
        if src.get("type") == "sqlite":
            path = self.cfg._p(src["path"])
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            try:
                return [dict(r) for r in db.execute(query, params)]
            finally:
                db.close()
        if src.get("type") == "python":
            return _call(self.cfg, src["call"])(query, *([params] if params else []))
        if src.get("type") == "http":
            return self.http(src["url"], token_env=src.get("token_env"), method="POST", body={"query": query})
        raise ValueError(f"source {source!r}: unknown type {src.get('type')!r}")

    def source(self, name: str, *args, **kw):
        """Call a python source with your own arguments: "sources": {"inventory": {"type": "python", "call": "m:f"}}."""
        src = (self.cfg.raw.get("sources") or {}).get(name)
        if not src or src.get("type") != "python":
            raise KeyError(f"no python source {name!r} in harness.json")
        return _call(self.cfg, src["call"])(*args, **kw)


def _call(cfg, spec: str):
    mod, fn = spec.split(":", 1)
    if cfg.base not in sys.path:
        sys.path.insert(0, cfg.base)
    return getattr(__import__(mod, fromlist=[fn]), fn)


def _load_file(cfg, path: str) -> list:
    full = cfg._p(path)
    for p in (os.path.dirname(full), cfg.base):
        if p not in sys.path:
            sys.path.insert(0, p)
    before = len(_REGISTRY)
    name = "ph_watchers_" + os.path.splitext(os.path.basename(full))[0]
    spec = importlib.util.spec_from_file_location(name, full)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    found = _REGISTRY[before:] or [f for f in vars(mod).values() if callable(f) and hasattr(f, "_watcher")]
    return found


def specs(cfg) -> list[dict]:
    """Every watcher this install runs: {"id", "agent", "kind", "every", "fn" | "run", options}."""
    out = []
    for w in cfg.raw.get("watchers") or []:
        if w.get("file"):
            for fn in _load_file(cfg, w["file"]):
                m = dict(fn._watcher)
                m["agent"] = w.get("agent") or m["agent"]
                if w.get("every"):
                    m["every"] = w["every"]
                if w.get("type_prefix"):
                    m["type_prefix"] = w["type_prefix"]
                out.append(dict(m, id=f"{w['file']}:{fn.__name__}", fn=fn, label=w.get("label") or m.get("label")))
        elif w.get("run"):
            out.append({"id": w.get("id") or w["run"], "label": w.get("label"), "agent": w["agent"], "kind": w["kind"], "every": w.get("every", "0 * * * *"),
                        "run": w["run"], "first_n": w.get("first_n", 3), "per_run_n": w.get("per_run_n", 3), "ping_n": w.get("ping_n", 1),
                        "type_prefix": w.get("type_prefix")})
    return out


_FIELDS = {f.name for f in fields(Finding)}


def _to_finding(d, kind: str) -> Finding:
    if isinstance(d, Finding):
        return d
    d = {k: v for k, v in dict(d).items() if k in _FIELDS}
    d.setdefault("kind", kind)
    d.setdefault("band_rank", 1)
    d.setdefault("summary", d.get("what", ""))
    return Finding(**d)


def run_spec(cfg, spec: dict, now: datetime, state_dir: str, dry: bool = False) -> dict:
    agent, kind = spec["agent"], spec["kind"]
    try:
        if "fn" in spec:
            box: dict = {}

            def _go():
                try:
                    box["found"] = spec["fn"](Context(cfg, agent, kind, now, state_dir)) or []
                except Exception as e:  # handed back to the caller's thread
                    box["error"] = e
            t = threading.Thread(target=_go, daemon=True)
            t.start()
            t.join(float(spec.get("timeout", 300)))
            if t.is_alive():
                return skip(kind, f"timeout after {int(float(spec.get('timeout', 300)))}s")
            if "error" in box:
                raise box["error"]
            found = box["found"]
        else:
            from .. import learn as L
            payload = {"agent": agent, "kind": kind, "now": now.isoformat(), "owner": L.owner(cfg, kind),
                       "thresholds": {k: L.value(cfg, kind, k) for k in (L.defs(cfg).get(kind, {}).get("keys") or {})}}
            cmd = spec["run"] if os.name == "nt" else shlex.split(spec["run"])
            p = subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True, timeout=300, cwd=cfg.base,
                               shell=os.name == "nt")
            if p.returncode != 0:
                return skip(kind, f"watcher exited {p.returncode}: {p.stderr.strip()[:200]}")
            found = (json.loads(p.stdout or "{}") or {}).get("findings", [])
        findings = [_to_finding(f, kind) for f in found]
    except Stale as e:
        return skip(kind, f"stale: {str(e)[:200]}")
    except Exception as e:  # a broken watcher never takes the service down
        return skip(kind, f"{type(e).__name__}: {str(e)[:200]}")
    return emit(cfg, agent, kind, findings, first_n=spec.get("first_n", 3), per_run_n=spec.get("per_run_n", 3),
                ping_n=spec.get("ping_n", 1), state_dir=state_dir, now=now, dry=dry, type_prefix=spec.get("type_prefix"))


def run_watchers(cfg, *, agent: str | None = None, now: datetime | None = None, due_only: bool = False,
                 state_dir: str | None = None, dry: bool = False) -> list[dict]:
    """Run this install's watchers (all, or the ones due now), then the deterministic judge per agent."""
    from ..schedule import due
    from ..timeutil import utcnow
    now = now or utcnow()
    state_dir = state_dir or cfg._p(cfg.raw.get("state_dir", "state"))
    tz = cfg.raw.get("tz")
    res, agents = [], set()
    from .. import health as HL
    from ..schedule import missed
    from ..timeutil import from_iso
    runs = HL.last_runs(cfg.store)
    for sp in specs(cfg):
        if agent and sp["agent"] != agent:
            continue
        last = runs.get(sp["id"], {}).get("last_run_at")
        caught_up = False
        if due_only and not due(sp["every"], now, tz):
            if not missed(sp["every"], from_iso(last) if last else None, now, tz):
                continue
            caught_up = True  # its time passed while the service was down: run once now
        r = run_spec(cfg, sp, now, state_dir, dry)
        if not dry:
            h = HL.record(cfg, sp, r, now)
            if h:
                r = dict(r, health=h)
        res.append(dict(r, watcher=sp["id"], **({"caught_up": True} if caught_up else {})))
        agents.add(sp["agent"])
    if not dry:  # a dry run records and submits nothing
        for a in sorted(agents):
            judge(cfg, a, now)
    return res
