"""`proactive-harness service install|uninstall|print`: run `serve` at boot and restart it if it stops.

    Linux   systemd user unit   ~/.config/systemd/user/proactive-harness.service   (systemctl --user enable --now)
    macOS   launchd agent       ~/Library/LaunchAgents/dev.proactive-harness.plist (launchctl load -w)
    Windows Task Scheduler      a task named proactive-harness, started at logon (restarts need the task's
                                "Restart if the task fails" setting in Task Scheduler)

`print` shows the file or command without touching anything; `install --dry-run` does the same.
"""
from __future__ import annotations

import os
import subprocess
import sys

from ._names import NAME


def _cmd(config: str, python: str | None = None) -> list[str]:
    """The installed command when there is one (sys.executable can be a temporary interpreter under uvx or npx)."""
    import shutil
    exe = None if python else shutil.which(NAME)
    if exe:
        return [exe, "serve", "--config", os.path.abspath(config)]
    return [python or sys.executable, "-m", "proactive_harness.cli", "serve", "--config", os.path.abspath(config)]


def unit(config: str, platform: str | None = None, python: str | None = None) -> tuple[str, str]:
    """(path, content) for this platform's service definition. On Windows content is the schtasks command line."""
    platform = platform or sys.platform
    cmd = _cmd(config, python)
    if platform.startswith("linux"):
        path = os.path.expanduser(f"~/.config/systemd/user/{NAME}.service")
        return path, (f"[Unit]\nDescription={NAME}\nAfter=network-online.target\n\n[Service]\n"
                      f"ExecStart={' '.join(cmd)}\nRestart=always\nRestartSec=30\n\n[Install]\nWantedBy=default.target\n")
    if platform == "darwin":
        path = os.path.expanduser(f"~/Library/LaunchAgents/dev.{NAME}.plist")
        args = "".join(f"<string>{c}</string>" for c in cmd)
        logs = os.path.join(os.path.dirname(os.path.abspath(config)), "logs")
        return path, ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                      '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
                      f"<key>Label</key><string>dev.{NAME}</string><key>ProgramArguments</key><array>{args}</array>"
                      "<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>"
                      f"<key>StandardErrorPath</key><string>{logs}/service.err</string></dict></plist>\n")
    if platform in ("win32", "cygwin"):
        tr = " ".join(f'\\"{c}\\"' if " " in c else c for c in cmd)
        return NAME, f'schtasks /Create /F /TN {NAME} /SC ONLOGON /RL LIMITED /TR "{tr}"'
    raise SystemExit(f"no service manager support for {platform}; run `{NAME} serve` under your own supervisor")


def install(config: str, *, dry_run: bool = False, platform: str | None = None, run=subprocess.run, out=print) -> int:
    platform = platform or sys.platform
    path, content = unit(config, platform)
    if dry_run:
        out(f"# {path}\n{content}")
        return 0
    if platform in ("win32", "cygwin"):
        return run(content, shell=True).returncode
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(config)), "logs"), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    if platform.startswith("linux"):
        run(["systemctl", "--user", "daemon-reload"])
        return run(["systemctl", "--user", "enable", "--now", f"{NAME}.service"]).returncode
    return run(["launchctl", "load", "-w", path]).returncode


def uninstall(*, platform: str | None = None, run=subprocess.run, out=print) -> int:
    platform = platform or sys.platform
    if platform in ("win32", "cygwin"):
        return run(f"schtasks /Delete /F /TN {NAME}", shell=True).returncode
    path, _ = unit(".", platform)
    if platform.startswith("linux"):
        run(["systemctl", "--user", "disable", "--now", f"{NAME}.service"])
    else:
        run(["launchctl", "unload", "-w", path])
    if os.path.exists(path):
        os.remove(path)
    out(f"removed {path}")
    return 0
