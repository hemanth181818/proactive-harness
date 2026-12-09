"""`proactive-harness init`: write a working install folder.

    <dir>/harness.json      chat platform, agents, shadow mode ON, paths
    <dir>/team.json         people (name, chat id, hours, manager) and which kinds of finding each owns
    <dir>/thresholds.json   the lines each watcher pings on (each starts as "proposed" until its owner confirms it)
    <dir>/actions.json      what the gateway may change, with limits (every row "steps" = hand over steps, no writes)
    <dir>/secrets.env       token NAMES with empty values (mode 0600): you paste values in, nothing ever prints them
    <dir>/watchers/stale_data.py   a first watcher: tells the tech owner when a table or file stops updating
    <dir>/ledger.db         the SQLite ledger

Nothing here sends a message. Shadow mode is on: every message goes only to the installer's own chat id, labelled
with who it would have gone to, until you remove "shadow_to".
"""
from __future__ import annotations

import json
import os
import stat

from ._names import CONFIG_FILE, ENV_PREFIX

TOKEN_ENV = {"discord": "DISCORD_BOT_TOKEN", "slack": "SLACK_BOT_TOKEN", "telegram": "TELEGRAM_BOT_TOKEN",
             "whatsapp": "WHATSAPP_ACCESS_TOKEN"}

STALE_WATCHER = '''"""Stale data: tell the tech owner when a table or file stops updating (time-aware: a source that only lands
after a set hour isn't stale before then). Edit SOURCES, or add "sources" to harness.json and use ctx.sql."""
import os
from datetime import datetime, timezone

from proactive_harness.sdk import Finding, watcher

# name -> (path of a file that should keep changing, hours before it counts as stale)
SOURCES = {
    # "orders export": ("data/orders.csv", 26),   <- add your own: a file that should keep changing, and its hours
}


@watcher("tech.stale_data", every="15 * * * *")
def stale_data(ctx):
    out = []
    now = datetime.now(timezone.utc)
    for name, (path, max_hours) in SOURCES.items():
        full = ctx.cfg._p(path)
        if not os.path.exists(full):
            age = None
        else:
            age = (now - datetime.fromtimestamp(os.path.getmtime(full), timezone.utc)).total_seconds() / 3600
        if age is not None and age < max_hours:
            continue
        what = f"The {name} hasn't updated in {age:.0f} hours." if age is not None else f"The {name} file is missing."
        out.append(Finding(kind="tech.stale_data", entity=f"stale:{name}", severity="amber", band="stale", band_rank=1,
                           summary=what, what=what, why=f"It should update at least every {max_hours} hours.",
                           do="Check the job that writes it", line=f"{name}: no update in {max_hours}+ hours. Check its job."))
    return out
'''


def write_install(d: str, *, platform: str = "discord", agents: list[str] | None = None, owner: str = "Owner",
                  owner_id: str = "", tz: str = "UTC", currency: str = "$", force: bool = False, solo: bool = True) -> list[str]:
    """solo=True (the default): one person and their own agent, no manager or escalation. solo=False: a team
    install you add people to (team.json), each with a manager who is looped in when their items go unanswered."""
    """Write the install folder. Returns the files written. Existing files are kept unless force=True."""
    agents = agents or ["ops"]
    os.makedirs(os.path.join(d, "watchers"), exist_ok=True)
    os.makedirs(os.path.join(d, "state"), exist_ok=True)
    token_env = TOKEN_ENV.get(platform, "BOT_TOKEN")
    cfg = {
        "db": "ledger.db", "team": "team.json", "thresholds": "thresholds.json", "actions": "actions.json", "secrets": "secrets.env",
        "chat": {"platform": platform, "token_env": token_env},
        "agents": {a: {"ref_prefix": a[:1].upper(), "delivery": "dm", "digest_at": "09:30"} for a in agents},
        "shadow_to": owner_id or None,
        "_shadow_note": "Shadow mode: every message goes only to shadow_to, labelled with who it was for. Remove it to go live.",
        "solo": solo, "interviews": False, "calibrate": False, "currency": currency, "tz": tz, "tech_owners": [owner], "dm_fallback_to": owner,
        "watchers": [{"file": "watchers/stale_data.py", "agent": agents[0]}],
        "sources": {},
    }
    team = {
        **({} if solo else {"_read_me": f"Add each person with \"manager\": the name of the person looped in after "
                                         f"3 unanswered reminders (e.g. \"{owner}\"). {owner} has no manager, so their "
                                         "unanswered items stay in their own daily summary."}),
        "people": [{"name": owner, "chat_id": owner_id or "REPLACE_WITH_YOUR_CHAT_ID", "tz": tz, "working_hours": "10:00-19:00",
                    "working_days": "mon-fri", "quiet_hours": "21:00-08:00", "daily_cap": 5, "approves": {}}],
        "kinds": ({"*": {"agent": agents[0], "owner": owner, "area": "the things I watch for you"}} if solo else {"tech.*": {"agent": agents[0], "owner": owner}}),
        "escalate_to": owner,
    }
    thresholds = {"tech.stale_data": {"label": "Stale data", "metrics": "data freshness", "keys": {
        "max_hours": {"default": 26, "source": "proposed", "unit": "", "say": "no update in {v} hours", "pt": "no update in {v} hours",
                      "aliases": ["stale", "hours"], "name": "stale-data line"}}}}
    actions = {"_read_me": "One row per change the gateway may run. via=steps hands the owner exact steps; via=local runs it "
                           "through an adapter once the 'writes' switch is on. Limits are enforced in code.",
               "example.budget": {"system": "example", "mode": "go", "max_change_pct": 20, "hours": "07:00-23:00",
                                  "undo": True, "via": "steps", "approvers": [owner]}}
    files = {CONFIG_FILE: cfg, "team.json": team, "thresholds.json": thresholds, "actions.json": actions}
    written = []
    for name, obj in files.items():
        p = os.path.join(d, name)
        if os.path.exists(p) and not force:
            continue
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False)
        written.append(name)
    sec = os.path.join(d, "secrets.env")
    if not os.path.exists(sec) or force:
        names = [token_env] + ([f"{ENV_PREFIX}HTTP_TOKEN"])
        with open(sec, "w", encoding="utf-8") as f:
            f.write("# Paste values after the = sign. This file is read by NAME only; nothing prints it.\n")
            f.write("".join(f"{n}=\n" for n in names))
        try:
            os.chmod(sec, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        written.append("secrets.env")
    w = os.path.join(d, "watchers", "stale_data.py")
    if not os.path.exists(w) or force:
        with open(w, "w", encoding="utf-8") as f:
            f.write(STALE_WATCHER)
        written.append("watchers/stale_data.py")
    return written
