"""The service: one process that runs watchers on their schedules and ticks every agent every minute.

    proactive-harness serve [--once] [--http 8787]

A tick, per agent: judge pending events (deterministic composer), read replies (the shadow DM in test mode;
otherwise each person's DM with that agent's bot, unless harness.json says "read_replies": "agent" because your
agent relays them through MCP/HTTP), queue calibration DMs once, learn once a day, then follow-ups, daily summaries
and sending. It prints nothing; logs go to <config dir>/logs/harness.log (no secrets).
"""
from __future__ import annotations

import json
import os
import threading
import time
import traceback
from datetime import datetime, timedelta

from . import learn as L
from .ops import Config, digest_tick, dm_reply, due_tick, post_tick, process_threads, shadow_replies
from .sdk.judge import judge
from .sdk.runtime import run_watchers
from .timeutil import iso, utcnow


def log(cfg: Config, rec: dict) -> None:
    d = cfg._p("logs")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "harness.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(rec, at=datetime.now().isoformat(timespec="seconds")), ensure_ascii=False, default=str) + "\n")


def _people_in_dm(cfg: Config, agent: str, now: datetime) -> list[str]:
    """People this agent has messaged in the last 8 days (their DMs are where replies arrive)."""
    since = iso(now - timedelta(days=8))
    rows = cfg.store.db.execute("SELECT DISTINCT person FROM sent WHERE agent=? AND at>=?", (agent, since)).fetchall()
    return [r["person"] for r in rows if r["person"] in cfg.team.people]


def tick(cfg: Config, agent: str, chat=None, now: datetime | None = None, adapters: dict | None = None) -> dict:
    now = now or utcnow()
    L.ensure(cfg.store)
    chat = chat if chat is not None else cfg.chat(agent)
    if adapters is None:
        adapters = cfg.adapters()
    out = {"agent": agent, "judge": judge(cfg, agent, now)}
    if cfg.shadow_to:
        out["replies"] = shadow_replies(cfg, agent, chat, adapters, now)
    elif (cfg.agents.get(agent, {}).get("delivery") or ("channel" if cfg.agents.get(agent, {}).get("ping_channel_id") else "dm")) == "dm":
        if cfg.raw.get("read_replies", "harness") == "harness":
            from .ops import read_dms
            out["replies"] = read_dms(cfg, agent, chat, adapters, now)
    else:
        out["replies"] = process_threads(cfg, agent, chat, adapters, now)
    if cfg.raw.get("intros", True):
        from .ops import queue_intros
        out["intros"] = queue_intros(cfg, agent, now)
    if cfg.raw.get("calibrate"):  # off by default: lines come up one natural question at a time instead
        out["calibrations"] = L.queue_calibrations(cfg, agent, now)
    if cfg.raw.get("ask_watch", True):
        from .ops import served
        for person in served(cfg, agent):
            L.maybe_ask_watch(cfg, agent, person, now)
    L.daily(cfg, agent, now)
    out["due"] = due_tick(cfg, agent, now)
    out["summaries"] = digest_tick(cfg, agent, now)
    out["sent"] = post_tick(cfg, agent, chat, now)
    return out


def start_http(cfg_path: str, port: int, host: str = "127.0.0.1"):
    from .agents.http_api import make_server
    srv = make_server(cfg_path, host, port)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def serve(cfg_path: str, *, once: bool = False, http_port: int | None = None, opener=None, now_fn=utcnow,
          sleep=time.sleep) -> list[dict]:
    """Run until stopped (or one pass with once=True; the results are returned for tests)."""
    cfg = Config(cfg_path)
    if http_port:
        start_http(cfg_path, http_port, cfg.raw.get("http_host", "127.0.0.1"))
    results = []
    while True:
        now = now_fn()
        try:
            from .health import beat
            results.append({"heartbeat": beat(cfg, now, opener=opener)})
        except Exception as e:
            log(cfg, {"run": "heartbeat", "error": f"{type(e).__name__}: {str(e)[:200]}"})
        try:
            w = run_watchers(cfg, now=now, due_only=not once)
            if w:
                log(cfg, {"run": "watchers", "results": w})
            results.append({"watchers": w})
        except Exception as e:
            log(cfg, {"run": "watchers", "error": f"{type(e).__name__}: {str(e)[:300]}", "trace": traceback.format_exc()[-1500:]})
        for agent in cfg.agents:
            try:
                r = tick(cfg, agent, chat=cfg.chat(agent, opener=opener), now=now)
                results.append(r)
                if r.get("sent") or r.get("replies"):
                    log(cfg, {"run": "tick", **r})
            except Exception as e:
                log(cfg, {"run": "tick", "agent": agent, "error": f"{type(e).__name__}: {str(e)[:300]}"})
        if once:
            return results
        nxt = (now.replace(second=0, microsecond=0) + timedelta(minutes=1) - utcnow()).total_seconds()
        sleep(max(1.0, nxt))
