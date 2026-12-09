# Connect a Hermes agent

```
proactive-harness connect hermes --profile marketing
```

Run it once per Hermes profile. The profile name is also the harness agent name, so `harness.json` should have an agent with the same name (`agents.marketing`). `--dry-run` prints every step without doing it.

## What it does

It prints each step before running it.

1. **Registers the MCP server** in that profile:

   ```
   hermes -p marketing mcp add proactive-harness --command <python> --args "-m proactive_harness.mcp_server --config <harness.json> --agent marketing"
   ```

   `<python>` is the Python running the command. If `hermes` is not on your PATH, it prints the command for you to run and carries on.

2. **Installs the skill** at `<hermes home>/profiles/marketing/skills/proactive-harness/SKILL.md`. The skill tells the agent when to call which tool: `add_event` then `submit` for something a teammate should act on, `claim_dm` first for every direct message from a teammate (silent when it is handled), `dm_reply` in relay mode, `propose_action` for a change someone asks for, `my_rules`. It also carries the silence rule below.

3. **Points the harness at the profile's bot token**, by name. It sets `agents.marketing.env_file` in `harness.json` to the profile's `.env`. The token stays where it is; nothing copies it.

Hermes home is `$HERMES_HOME`, else `%LOCALAPPDATA%\hermes` on Windows, else `~/.hermes`. `--hermes-home` overrides it.

## After connecting

The harness keeps running on its own:

```
proactive-harness serve
```

People's @mentions and questions keep going to the agent as before. Hermes sees the harness tools (`pending_events`, `submit`, `dm_reply` and the rest, see [agents-any.md](agents-any.md)).

## The silence rule

The harness and the agent share one bot, so both could answer the same reply. One responder per message: the skill tells the agent to call `claim_dm` first for every direct message from a teammate (not an @mention question). If it returns `handled: true`, the harness has already answered, and the agent replies with exactly `[SILENT]` and runs nothing else for that message: no other tools, no investigation, no commands. If it returns `handled: false` (or the tool fails), the agent answers normally. A message that starts with `[Replying to your previous message: "..."]` quoting a harness message (call `is_harness_message` with it if unsure) is always the harness's: `[SILENT]` even if the tool fails.

`claim_dm` and the harness's own DM reading share a 60-second lock per DM and mark each message with who answered it, so whichever gets there first answers and the other stays out.

If you prefer the agent to relay replies instead, set `"read_replies": "agent"` in `harness.json`. The agent then calls `dm_reply` and sends back what it returns.

## Using the agent's model for replies

To let the profile's model read replies the phrase layer cannot, add a `classifier` command that runs one bounded, tool-less turn of that profile and prints one line of JSON. `{agent}` is replaced with the agent name:

```json
"classifier": {"command": ["hermes", "-p", "{agent}", "chat", "--query-file", "-", "--oneshot", "-Q", "--max-turns", "1"], "timeout": 30}
```

Check the flags against your Hermes version. See [replies.md](replies.md).

## Not done by `connect`

- It does not create Hermes cron jobs. The harness schedules itself with `serve`. If you would rather drive it from Hermes's scheduler, add a no-agent job per agent that runs `proactive-harness tick --agent <name>` every minute (it prints nothing, so the job stays silent) and one that runs `proactive-harness watch --agent <name>` on your watcher schedule. Do not run both that and `serve`.
- It does not change the Hermes bot itself.
