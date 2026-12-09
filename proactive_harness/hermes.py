"""`proactive-harness connect hermes --profile NAME`: plug the harness into a Hermes agent profile.

It does three things, and prints each command before running it (--dry-run prints only):
  1. registers the harness's MCP server in that profile:
       hermes -p NAME mcp add proactive-harness --command <python> --args "-m proactive_harness.mcp_server ..."
  2. copies the harness skill (SKILL.md: when to call which tool) into the profile's skills folder;
  3. points harness.json at the profile's .env for the bot token, by NAME (the token is never copied).
Hermes then sees the tools (context, update, act, submit, ...) and the harness keeps running on its own
(`proactive-harness serve`). The agent answers every DM; the harness only sends its own alerts, follow-ups and
summaries ("read_replies": "agent" is set in harness.json).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

from ._names import CONFIG_FILE, DISPLAY, NAME

SKILL = f"""---
name: {NAME}
description: What the {DISPLAY} knows about a teammate's alerts and items, and how to record or run what they decide.
---

# {DISPLAY}

The harness is the watcher that sends the team short alerts, follow-ups and daily summaries through you. When someone
writes to you about one of those, or anything near it, you answer: you are the one they talk to.

The tools `context`, `update` and `act` give you what the harness knows about that person (their open items, the
numbers, what was proposed, whether anything was changed and when) and let you record what they decide or run a change
they approve. Changes go through the harness's gateway, which keeps its own limits, approvers and undo. Other tools:
`add_event` and `submit` when you notice something a teammate should act on, `propose_action` when someone asks you to
change a live system, `my_rules` for what the harness learned about them.

House style: as short as a teammate's message, usually 1 to 3 short lines. Lead with the point and leave out anything
they didn't ask for. Plain words; no emojis, no internal ids or item codes, no reply syntax to teach. Use the real
facts; if the data doesn't say, say you don't know. When an item has a change you can run yourself (`act`, writes on),
offer it ("Want me to pause it?"); when you can't, offer the next best thing you can do or ask what they'd like. Never
claim an ability you don't have. Before running a change, make sure the person clearly meant yes. If they say it's a
test, check it with validate_only and don't run it.
"""


def hermes_home() -> str:
    if os.environ.get("HERMES_HOME"):
        return os.environ["HERMES_HOME"]
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "hermes")
    return os.path.expanduser("~/.hermes")


def plan(config_path: str, profile: str, *, home: str | None = None, python: str | None = None) -> list[dict]:
    home = home or hermes_home()
    prof = os.path.join(home, "profiles", profile)
    py = python or sys.executable
    cfg = os.path.abspath(config_path)
    return [
        {"what": f"register the MCP server in Hermes profile {profile}",
         "cmd": ["hermes", "-p", profile, "mcp", "add", NAME, "--command", py,
                 "--args", f"-m proactive_harness.mcp_server --config {cfg} --agent {profile}"]},
        {"what": f"install the skill into {prof}", "skill_to": os.path.join(prof, "skills", NAME, "SKILL.md")},
        {"what": f"read {profile}'s bot token by name from {os.path.join(prof, '.env')}", "env_file": os.path.join(prof, ".env"),
         "config": cfg, "agent": profile},
    ]


def connect(config_path: str, profile: str, *, dry_run: bool = False, home: str | None = None, run=subprocess.run,
            out=print) -> int:
    steps = plan(config_path, profile, home=home)
    for st in steps:
        out(f"- {st['what']}")
        if dry_run:
            if "cmd" in st:
                out("  " + " ".join(f'"{x}"' if " " in x else x for x in st["cmd"]))
            continue
        if "cmd" in st:
            if not shutil.which(st["cmd"][0]):
                out("  hermes is not on PATH; run the command above yourself:")
                out("  " + " ".join(st["cmd"]))
                continue
            r = run(st["cmd"], capture_output=True, text=True)
            if r.returncode != 0:
                out(f"  failed (exit {r.returncode}); nothing else changed in Hermes")
                return r.returncode
        elif "skill_to" in st:
            os.makedirs(os.path.dirname(st["skill_to"]), exist_ok=True)
            with open(st["skill_to"], "w", encoding="utf-8") as f:
                f.write(SKILL)
        elif "env_file" in st:
            with open(st["config"], encoding="utf-8") as f:
                cfg = json.load(f)
            cfg.setdefault("agents", {}).setdefault(st["agent"], {})["env_file"] = st["env_file"]
            cfg["read_replies"] = "agent"  # the agent answers DMs, with the context/update/act tools
            with open(st["config"], "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=1, ensure_ascii=False)
    out(f"Done. Start the harness with: {NAME} serve --config {os.path.abspath(config_path)}")
    return 0


__all__ = ["connect", "plan", "SKILL", "hermes_home", "CONFIG_FILE"]
