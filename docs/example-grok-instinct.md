# A third-party chatbot

This page is for a chatbot you run but did not build the harness into: for example an Instinct-style or Grok-style assistant that already talks to you or your team in WhatsApp, Telegram, Discord or Slack. For one person and their own assistant, start with [agents-personal.md](agents-personal.md). The bot needs no code changes. People's @mentions and questions keep going to the bot.

You need three things.

## 1. A chat identity for the harness

Pick one:

- **Its own bot token (simplest).** Create a second bot for the harness on the same platform, and put its token in `secrets.env`. The harness's pings and the assistant's answers come from different accounts, and the two never read each other's replies. On Telegram this is required in practice: only one program may read a bot's updates.
- **The assistant's token, by name.** Point the agent at the file where the assistant keeps its token, without copying it:

  ```json
  "agents": {"assistant": {"token_env": "DISCORD_BOT_TOKEN", "env_file": "/path/to/assistant/.env", "delivery": "dm"}}
  ```

  Pings then come from the assistant's own account. Both programs read the same DMs, so the assistant must stay silent on replies to harness messages (step 2).

## 2. A way for the assistant to call the harness

- **If it speaks MCP**, register `proactive-harness --config <path> mcp --agent assistant` as an MCP server.
- **If not**, use the HTTP API: `proactive-harness serve --http 8787` and calls such as `POST /events` and `POST /reply` with the bearer token.

Both are in [agents-any.md](agents-any.md). Add the one-responder rule to the assistant's instructions if it shares the token: call `claim_dm` first for every direct message and say nothing (`[SILENT]`) when it returns `handled: true`; on a reply to a harness message (check with `is_harness_message`), always say nothing.

This step is optional. Without it the harness still watches, pings and handles replies; the assistant just cannot add events or propose changes.

## 3. Optionally, the model as a reply reader

The harness can ask a model to read a reply that its phrase layer does not understand. It runs a command you give it, once, with a timeout and no tools:

```json
"classifier": {"command": ["python3", "ask_model.py"], "timeout": 20}
```

`ask_model.py` is yours: read the prompt from stdin, call your model's HTTP API (for a Grok-style bot, its provider's chat endpoint) with the key from your environment, and print the model's one-line JSON answer. The harness ignores anything that is not that JSON, and a model's "yes" is always asked back once before anything runs. See [replies.md](replies.md).

## What stays the same

- The 3-line composer and its checks write every message. A model never writes the text that goes out.
- Writes stay off until you open both locks ([gateway.md](gateway.md)).
- Start in shadow mode ([shadow-mode.md](shadow-mode.md)).
