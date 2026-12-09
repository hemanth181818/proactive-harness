"""The deterministic judge (no model): for each pending event, submit the 3 lines the watcher wrote from the facts.

proactive_harness submit() still applies every check and every person rule (compose.check, mutes, two dismissals -> digest,
daily cap -> digest, quiet hours). If the ping text fails a check, it falls back to a one-line digest item; if that
fails too, the event is dropped and the problems are written to the audit log (never posted).
"""
from __future__ import annotations

from datetime import datetime


def judge(cfg, agent: str, now: datetime | None = None) -> dict:
    from proactive_harness.ops import submit

    s = cfg.store
    out = {"ping": 0, "digest": 0, "dropped": 0, "problems": []}
    for ev in s.pending(agent):
        c = (ev.get("numbers") or {}).get("compose") or {}
        decision = c.get("decision", "digest")
        what = c.get("what") or ev["summary"]
        args = dict(what=what, why=c.get("why", ""), do=c.get("do", ""), evidence=c.get("evidence", ""), steps=c.get("steps", ""))
        act = c.get("action") if c.get("action") and c["action"].get("type") in cfg.actions else None
        r = submit(cfg, ref=ev["ref"], decision=decision, now=now, attach=c.get("attach"), line=c.get("line") or "", action=act, **args)
        if not r.get("ok") and decision == "ping":
            out["problems"].append({"ref": ev["ref"], "problems": r.get("problems")})
            decision = "digest"
            r = submit(cfg, ref=ev["ref"], decision="digest", what=what, why=c.get("why", ""), line=c.get("line") or "", now=now)
        if not r.get("ok") and decision == "digest":  # the digest line failed: fall back to what alone
            r = submit(cfg, ref=ev["ref"], decision="digest", what=what, now=now)
        if not r.get("ok") and decision == "digest":  # then shorten by whole clauses (never cut off)
            from proactive_harness.compose import fit
            short_what = fit(what, 150)
            if short_what:
                r = submit(cfg, ref=ev["ref"], decision="digest", what=short_what, now=now)
        if not r.get("ok"):
            out["problems"].append({"ref": ev["ref"], "problems": r.get("problems")})
            s.audit(agent, "judge refused", ev["ref"], {"problems": r.get("problems")})
            submit(cfg, ref=ev["ref"], decision="drop", now=now)
            out["dropped"] += 1
            continue
        res = r.get("result")
        out["ping" if res == "queued" else "digest" if res == "digest" else "dropped"] += 1
    return out
