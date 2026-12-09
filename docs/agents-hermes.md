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

2. **Installs the skill** at `<hermes home>/profiles/marketing/skills/proactive-harness/SKILL.md`. The skill is short guidance, not a script: the agent answers people's DMs about the harness's alerts, using `context` for the facts, `update` to record what they decide and `act` to run a change they approve; `add_event` then `submit` for something a teammate should act on; `propose_action` for a change someone asks for; `my_rules`. It also carries the house style (as short as a teammate's message, offer only what `act` can run).

3. **Points the harness at the profile's bot token**, by name, and hands DMs to the agent. It sets `agents.marketing.env_file` in `harness.json` to the profile's `.env` and `"read_replies": "agent"`. The token stays where it is; nothing copies it.

Hermes home is `$HERMES_HOME`, else `%LOCALAPPDATA%\hermes` on Windows, else `~/.hermes`. `--hermes-home` overrides it.

## After connecting

The harness keeps running on its own:

```
proactive-harness serve
```

Every DM goes to the agent, including replies to the harness's alerts and summaries. Hermes sees the harness tools (`context`, `update`, `act`, `submit` and the rest, see [agents-any.md](agents-any.md)).

## Who answers

The agent does. The harness sends its own alerts, follow-ups, summaries and closes and never posts a DM reply, rewrites the agent's answer or asks it to stay quiet. A reply to a harness message reaches the agent like any other message; the agent calls `context` (with the person, or the id of the message it is answering) and answers from the facts. What the person decides goes back through `update` or `act`. `act` runs through the gateway, so limits, approvers, read-back, audit, undo and stop all apply whoever asks.

After changing the agent's SOUL.md or the skill, `hermes -p <profile> sessions refresh-prompts` makes every continuing session pick it up on its next turn.

## Speed

A DM turn is the agent's own turn: model calls plus tools. Things that make it slow, seen on a live install: a months-old DM session (hundreds of messages, ~190k tokens) compacted on the first message after 30 idle minutes (`compression.idle_compact_after_seconds`; 0 turns it off), and MCP tools deferred behind `tool_search` so the agent reaches for the terminal instead (`tools: {tool_search: {enabled: 'off'}}` keeps them eager).

## Using the agent's model for replies

To let the profile's model read replies the phrase layer cannot, add a `classifier` command that runs one bounded, tool-less turn of that profile and prints one line of JSON. `{agent}` is replaced with the agent name:

```json
"classifier": {"command": ["hermes", "-p", "{agent}", "chat", "--query-file", "-", "--oneshot", "-Q", "--max-turns", "1"], "timeout": 30}
```

Check the flags against your Hermes version. See [replies.md](replies.md).

## Not done by `connect`

- It does not create Hermes cron jobs. The harness schedules itself with `serve`. If you would rather drive it from Hermes's scheduler, add a no-agent job per agent that runs `proactive-harness tick --agent <name>` every minute (it prints nothing, so the job stays silent) and one that runs `proactive-harness watch --agent <name>` on your watcher schedule. Do not run both that and `serve`.
- It does not change the Hermes bot itself.
