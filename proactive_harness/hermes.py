"""`proactive-harness connect hermes --profile NAME`: plug the harness into a Hermes agent profile.

It does three things, and prints each command before running it (--dry-run prints only):
  1. registers the harness's MCP server in that profile:
       hermes -p NAME mcp add proactive-harness --command <python> --args "-m proactive_harness.mcp_server ..."
  2. copies the harness skill (SKILL.md: when to call which tool) into the profile's skills folder;
  3. points harness.json at the profile's .env for the bot token, by NAME (the token is never copied).
Hermes then sees the tools (pending_events, submit, dm_reply, ...) and the harness keeps running on its own
(`proactive-harness serve`). People's @mentions and questions keep going to the agent as before.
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
description: Use the {DISPLAY} tools to turn what you notice into one clear ping for the right person, and to act on their replies.
---

# {DISPLAY}

The harness watches data on its own and sends short pings. Use its tools when:
- you notice something a teammate should act on: `add_event`, then `submit` with three plain lines (what moved, why, the one change);
- a teammate replies to a ping in your DM: call `dm_reply` with their name and send back exactly the `say` it returns (nothing if it is null);
- you want to propose a change for someone's yes: `propose_action` (the gateway checks limits; it never writes without a yes);
- someone asks what the harness learned about them: `my_rules`.

Never paste ids like K142 into a message, never add emoji or filler, and never message anyone the harness didn't route to.

The harness reads and answers replies to its own messages. One responder per message:
- before you do anything with a direct message from a teammate (anything that is not an @mention question to you),
  call `claim_dm` with text=<their message> and user_id=<their chat id, if you have it>;
- if it returns handled: true, the harness has already answered: reply with exactly [SILENT]. Do not call any other
  tool, do not investigate, do not run commands and do not ask for approvals for that message;
- if it returns handled: false (or the tool fails), answer normally;
- a message that starts with [Replying to your previous message: "..."] quoting a harness message (call
  `is_harness_message` with it if unsure) is always the harness's: reply with exactly [SILENT] even if the tool fails.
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
            with open(st["config"], "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=1, ensure_ascii=False)
    out(f"Done. Start the harness with: {NAME} serve --config {os.path.abspath(config_path)}")
    return 0


__all__ = ["connect", "plan", "SKILL", "hermes_home", "CONFIG_FILE"]
