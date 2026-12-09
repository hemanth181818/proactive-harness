"""Entry points (no model, prints nothing unless asked; a no-agent scheduler delivers stdout, so empty = silent).

  <fast venv python> watchers\\run.py watch <agent> [--dry [--fresh]] [--print]
      run that agent's watchers, then the judge. --dry uses a throwaway copy of the ledger and watcher state and
      prints exactly what would be queued, calibrations included (nothing real is touched, nothing is sent).
      --fresh starts the throwaway ledger empty, as on a first run.
  <fast venv python> watchers\\run.py intraday marketing [--dry]
      the Amazon Ads account all day (every 5 min from cron; it checks on the owner's cadence, default 15 min).
  <any python> watchers\\run.py tick <agent>
      the per-minute job: judge pending events, then proactive_harness tick (replies, timers, digests, post the outbox).

Logs: watchers\\logs\\<agent>.log (one JSON line per run, no secrets).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)                                  # proactive_harness, watchers
sys.path.insert(1, os.path.join(ROOT, "fast", "v2"))      # the install's read-only query helpers
CONFIG = os.environ.get("PROACTIVE_HARNESS_OPS_CONFIG", os.path.join(ROOT, "harness.json"))
LOGS = os.path.join(HERE, "logs")
STATE = os.path.join(HERE, "state")
AGENTS = ("marketing", "supply", "tech", "finance")


def _log(agent: str, rec: dict) -> None:
    os.makedirs(LOGS, exist_ok=True)
    rec = dict(rec, at=datetime.now().isoformat(timespec="seconds"))
    with open(os.path.join(LOGS, f"{agent}.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def _watchers(agent: str):
    from watchers import dev, finance, marketing, supply
    return {"marketing": marketing.run, "supply": supply.run, "tech": dev.run, "finance": finance.run}[agent]


def watch(agent: str, dry: bool = False, show: bool = False, fresh: bool = False) -> int:
    from proactive_harness.ops import Config
    from watchers.judge import judge

    cfg_path, state = CONFIG, STATE
    if dry:  # a throwaway ledger + state, so a preview never changes anything real
        tmp = tempfile.mkdtemp(prefix="acme-dry-")
        raw = json.load(open(CONFIG, encoding="utf-8"))
        base = os.path.dirname(CONFIG)
        db = raw.get("db", "ops.db")
        db = db if os.path.isabs(db) else os.path.join(base, db)
        if os.path.exists(db) and not fresh:
            src = __import__("sqlite3").connect(db)
            dst = __import__("sqlite3").connect(os.path.join(tmp, "ops.db"))
            src.backup(dst)
            src.close(); dst.close()
        for k in ("team_md", "actions", "thresholds"):
            p = raw.get(k)
            if p and not os.path.isabs(p):
                raw[k] = os.path.join(base, p)
        raw["db"] = os.path.join(tmp, "ops.db")
        cfg_path = os.path.join(tmp, "proactive-harness.json")
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        state = os.path.join(tmp, "state")
        if os.path.isdir(STATE) and not fresh:
            shutil.copytree(STATE, state)
    cfg = Config(cfg_path)
    try:
        res = _watchers(agent)(cfg, state_dir=state)
        j = judge(cfg, agent)
        if dry and cfg.raw.get("calibrate"):
            from proactive_harness import learn as L
            L.queue_calibrations(cfg, agent)
    except Exception as e:
        _log(agent, {"run": "watch", "dry": dry, "error": f"{type(e).__name__}: {str(e)[:300]}", "trace": traceback.format_exc()[-1200:]})
        if show or dry:
            raise
        return 0
    queued = [dict(r) for r in cfg.store.db.execute("SELECT ref, kind, owner, text, not_before, meta FROM outbox WHERE agent=? AND sent_at IS NULL AND error IS NULL ORDER BY id", (agent,))]
    digest = [dict(r) for r in cfg.store.db.execute("SELECT ref, kind, owner, summary FROM events WHERE agent=? AND status='digest'", (agent,))]
    rec = {"run": "watch", "dry": dry, "kinds": res, "judge": j, "outbox_waiting": len(queued), "digest_waiting": len(digest)}
    if not dry:
        _log(agent, rec)
    if show or dry:
        print(json.dumps(dict(rec, outbox=queued, digest=digest), ensure_ascii=False, indent=1, default=str))
    return 0


def tick(agent: str) -> int:
    from proactive_harness.cli import main as cli_main
    from proactive_harness.ops import Config
    from watchers.judge import judge

    try:
        j = judge(Config(CONFIG), agent)
        if j["ping"] or j["digest"] or j["dropped"]:
            _log(agent, {"run": "judge", **j})
    except Exception as e:
        _log(agent, {"run": "judge", "error": f"{type(e).__name__}: {str(e)[:300]}"})
    try:
        rc = cli_main(["--config", CONFIG, "tick", "--agent", agent])
        if rc:
            _log(agent, {"run": "tick", "rc": rc})
    except Exception as e:
        _log(agent, {"run": "tick", "error": f"{type(e).__name__}: {str(e)[:300]}"})
    return 0


def intraday(dry: bool = False) -> int:
    from proactive_harness.ops import Config
    from watchers import ads_today, amazon_today
    from watchers.judge import judge
    cfg = Config(CONFIG)
    try:
        res = []
        for name, fn in (("amazon", amazon_today.run), ("meta", ads_today.run_meta), ("google_ads", ads_today.run_google)):
            try:  # one platform failing never stops the others
                res += fn(cfg, state_dir=STATE, dry=dry)
            except Exception as e:
                if dry:
                    raise
                _log("marketing", {"run": "intraday", "platform": name, "error": f"{type(e).__name__}: {str(e)[:300]}"})
        if not dry:
            judge(cfg, "marketing")
            if any(r.get("new") or r.get("changed") for r in res):
                _log("marketing", {"run": "intraday", "kinds": res})
    except Exception as e:
        _log("marketing", {"run": "intraday", "error": f"{type(e).__name__}: {str(e)[:300]}"})
        if dry:
            raise
        return 0
    if dry:
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    return 0


def main(argv=None) -> int:
    a = list(argv if argv is not None else sys.argv[1:])
    if a[:2] == ["intraday", "marketing"]:
        return intraday(dry="--dry" in a)
    if len(a) < 2 or a[0] not in ("watch", "tick") or a[1] not in AGENTS:
        print(__doc__, file=sys.stderr)
        return 2
    if a[0] == "tick":
        return tick(a[1])
    return watch(a[1], dry="--dry" in a, show="--print" in a, fresh="--fresh" in a)


if __name__ == "__main__":
    raise SystemExit(main())
