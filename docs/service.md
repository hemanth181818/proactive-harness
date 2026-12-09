# Running as a service

`serve` is one process: it runs watchers when they are due, and every minute it ticks each agent (replies, follow-ups, digests, sending). Run exactly one `serve` per install.

```
proactive-harness serve                 # until stopped
proactive-harness serve --once          # one pass, then exit
proactive-harness serve --http 8787     # also the HTTP API on 127.0.0.1:8787
```

It prints nothing. Logs go to `logs/harness.log` next to `harness.json`: one JSON line for each watcher run and each tick that sent or read something, and errors with a short trace. No secrets are logged. One broken watcher or one failed tick never stops the others.

## Start at boot

```
proactive-harness service install       # write the service file and start it
proactive-harness service print         # show what it would write, change nothing
proactive-harness service install --dry-run   # the same as print
proactive-harness service uninstall
```

| OS | What it writes |
|---|---|
| Linux | a systemd user unit, `~/.config/systemd/user/proactive-harness.service` (`Restart=always`, 30 seconds apart), then `systemctl --user enable --now` |
| macOS | a launchd agent, `~/Library/LaunchAgents/dev.proactive-harness.plist` (`RunAtLoad`, `KeepAlive`), then `launchctl load -w`. Errors go to `logs/service.err`. |
| Windows | a Task Scheduler task named `proactive-harness`, run at logon with limited rights |

The service runs `<python> -m proactive_harness.cli serve --config <absolute path to harness.json>`, where `<python>` is the Python running the install command. Install the service from a stable install (a clone with `pip install -e .`, pipx, or a venv), not from a temporary `uvx` or `npx` environment, or the service may point at a Python that is later removed.

On Linux, a user unit stops when you log out unless lingering is on: `loginctl enable-linger $USER`.

The service command does not include `--http`. To run the HTTP API with it, run `proactive-harness http` as a second service, or edit the unit.

The Windows task is created without restart settings. If you need it restarted when it stops, set that in Task Scheduler.

## Using another scheduler

If you would rather not run `serve`, an outside scheduler can drive the same work:

- every minute, per agent: `proactive-harness tick --agent <name>` (prints nothing);
- on your watcher schedule: `proactive-harness watch --agent <name>`.

`watch` runs all of that agent's watchers each time it is called, whatever their `every` says. Do not combine this with `serve`.
