# AGENTS.md: installing Proactive Harness for a human

You are an AI agent (Claude Code, Codex, Hermes, Cursor or similar) asked to set up Proactive Harness for one person or a team. Follow these steps in order. Everything runs from the command line with flags; nothing needs an interactive prompt.

## 0. Ask the human (one message, all at once)

First ask: **just you, or a team?** Then ask the questions for that branch in one message.

### Just you (solo)

One person with their own assistant. There is no manager and no escalation; everything goes to them.

1. Which chat do they use: WhatsApp, Telegram, Discord or Slack? (For a personal assistant it is usually WhatsApp or Telegram; see docs/agents-personal.md.)
2. Their own user ID on that chat (on WhatsApp, their number without `+`). Shadow mode sends everything to them first.
3. Their time zone, currency, working hours and quiet hours.
4. What should be watched first, e.g. "a clash in my calendar", "a bill due in 3 days", "a parcel that stopped moving", "a price under my line", "an email from Asha I haven't answered". Ask where that data lives (a calendar export, a bank CSV, a mailbox) and how it's accessed. Ask for credential **names**, never values.
5. Whether an assistant they already run should connect (Instinct-style, Grok, ChatGPT, Claude, Hermes), and whether it already uses the bot token or number the harness would use.

### A team

1. Which chat does the team use: Discord, Slack, Telegram or WhatsApp?
2. Their own user ID on that chat. Shadow mode sends everything to them first.
3. Their time zone and currency.
4. The agent names they want, e.g. `marketing`, `supply`, `finance`. The default is `ops`.
5. What should be watched first, e.g. "ad spend with no orders", "products running out of stock", "a table that stops updating". Ask where that data lives (a database, a CSV, an API) and how it's accessed. Ask for credential **names**, never values.
6. The people: name, chat user ID, working hours, who their manager is (looped in after 3 unanswered reminders; nobody for the person at the top), and what each person owns.

## 1. Install

```
git clone <repo-url> proactive-harness && cd proactive-harness
python3 -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e .
proactive-harness version
```

(After publishing, `npx proactive-harness init` replaces the clone.)

## 2. Init in shadow mode

```
proactive-harness init ./ops --yes --chat <discord|slack|telegram|whatsapp> \
  --owner "<Name>" --owner-id <their chat user id> --agent <name> [--agent <name2>] \
  --tz <Area/City> --currency "<symbol>"
```

For just you, add `--solo` and use one agent (for example `--agent assistant`). Solo is also the default when `init` is given only one person and no `--team`, so for a team always pass `--team`. `harness.json` gets `"solo": true` or `false`.

Always pass `--owner-id`. That turns shadow mode on, so nothing reaches anyone else.

## 3. The one human step: the bot token

The human must create the chat bot and its token (it needs their login). Point them to the right page and wait:
- Discord: docs/chat-discord.md · Slack: docs/chat-slack.md · Telegram: docs/chat-telegram.md · WhatsApp: docs/chat-whatsapp.md

They paste the token into `./ops/secrets.env` after the `=` on its line. **Never ask them to paste it in chat, and never print it.**

## 4. People and first watchers

- Solo: `./ops/team.json` has one person with their hours and quiet hours, and `kinds` maps every kind of finding to them. No `manager`, no `escalate_to`.
- Team: fill `./ops/team.json` from step 0: people, hours, each person's `manager`, and `kinds`, which maps each kind of finding to one owner. Technical faults go to `tech_owners` only.
- Write the first watchers from docs/watchers.md. Start from the closest example in `examples/`: `personal-calendar`, `personal-bills`, `personal-deliveries`, `personal-price-watch` or `personal-inbox` for one person; `shopify-stock`, `ads-no-orders` or `stale-data` for a team. Data access is read-only.
- Put each threshold in `./ops/thresholds.json` as "proposed". The person who owns it confirms or changes it in their own words after go-live.

Check without sending anything:
```
proactive-harness --config ./ops/harness.json watch --dry
```
Each finding must read as 3 lines: what changed with a number / why / do. Fix the watcher until it does.

## 5. Self-test, then run

```
proactive-harness --config ./ops/harness.json selftest --send   # one line to the human's DM only
proactive-harness --config ./ops/harness.json serve             # or: service install (runs at boot)
proactive-harness --config ./ops/harness.json status            # last runs, queue, errors
```

To connect an agent: `proactive-harness connect hermes --profile <name>`, or follow docs/agents-any.md (MCP or HTTP). For a personal assistant on WhatsApp or Telegram, follow docs/agents-personal.md (bot token, webhook, who answers).

With an agent connected (`"read_replies": "agent"`, set by `connect hermes`), the agent is the only thing that answers a person's DM: it calls `context` for the facts, `update` to record what they decide and `act` to run an approved change through the gateway. The harness only sends its own alerts, follow-ups, summaries and closes, and never rewrites, blocks or silences the agent's replies.

## 6. Shadow review, then go live (only on the human's yes)

Let it run in shadow mode for a day or two. The human sees every message, labelled with who it was for. When they say go:
- stop `serve`, then run `proactive-harness --config ./ops/harness.json go-live`: it fixes `watch_from` so dated items (requests, approvals, due dates, ETAs) are only alerted from the last 72 hours (`lookback_hours`) or the date they gave you (`watch_from`), and drops older open ones;
- remove `"shadow_to"` from `./ops/harness.json` (docs/going-live.md);
- each person then gets a short intro (a written `intro` in the team file is sent verbatim, from that agent only). A manager's line goes in one intro only: "If Leo or Mina haven't picked something up after a few reminders, I'll let you know." For one person, `shadow_to` was already their own id, so only the test label goes away.

There is no calibration step: never send people a list of thresholds. The defaults apply, and the harness asks each person about a line one plain question at a time, after a related ping. If the agent already knows someone's thresholds from its own notes, seed them first with `learn.seed_from_memory`: lines the person stated are never asked; lines the agent inferred are checked once. Intros are plain and short: hello, who it is, what it watches for them, for a manager who they'll be looped in about, a sign-off.

## 7. Changes (writes), only on the human's yes

Writes are off. To allow an action, both locks must open: `proactive-harness switch writes on`, and that action's row in `actions.json` set to `"via": "local"`. Run `proactive-harness validate <action> <id>` first where the platform supports it. Open one action at a time, after a live test with undo.

## Rules for you, the installing agent

- Never print, log or paste a secret. Read credentials by name only.
- Never turn shadow mode off or switch writes on without the human's explicit yes.
- Never message anyone except the human until they go live.
- Keep messages to the house style: 3 lines, plain words, no emojis, one person tagged, a number on line 1.
- Never teach reply syntax in a message (no instructions to answer with a line number, no list of answer options after a question): replies are read by meaning (docs/replies.md).
