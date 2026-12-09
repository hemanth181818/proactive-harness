# Proactive Harness

Proactive Harness is a harness for AI agents that makes them proactive. It watches your business data 24/7, tells the one right person what changed in three clear lines, follows up until it's handled, and makes approved changes to your ads and systems safely, with limits and undo. It works with the agent you already use (Hermes, Claude, Grok, Instinct or anything that speaks MCP) and the chat your team already lives in (Slack, Discord, Telegram, WhatsApp).

**Setting this up with an AI agent?** Point it at [AGENTS.md](AGENTS.md).

**Start here: [how it works](docs/how-it-works.md)**, the full loop from a watcher to a follow-up, what runs around the clock, and what waits for people.

It is a standard-library Python package (3.9+, no dependencies). The CLI is `proactive-harness`, with the short alias `ph`.

**Status: not published.** Nothing is on npm or PyPI yet, and no license has been chosen (see `LICENSE.TODO`). Today the only working install is from a local clone. The `npx`, `uvx` and `pipx` commands below are how it will install once it is published.

## Quickstart

```
pip install -e .                       # from a clone of this repo (see docs/install.md for the other paths)
proactive-harness init                 # writes ./proactive-harness/ with shadow mode on
# paste your bot token into proactive-harness/secrets.env, after the = on its line
proactive-harness selftest --send      # one test line to your own DM, nothing else
proactive-harness serve                # runs watchers on schedule and ticks every minute
```

Shadow mode is on from the start: every message goes to you only, labelled with who it was meant for. More in [docs/quickstart.md](docs/quickstart.md).

## What a message looks like

Every ping is three lines: what moved, with the number; one line of evidence; one concrete change.

```
@Mina The Meta ad Gift Guide Video 2 spent $214 today with 0 orders.
Why: It got 388 clicks; your line is $50 spent with no order.
Do: Pause the ad for today.
```

Mina replies in her own words: "yes", "later", "why", "no", "done", "yes but 10%", "tomorrow", "kal dekhte hain".

The composer refuses anything that breaks the rules: more than 3 lines, a line over 160 characters, no number on line 1, headers, bullets, bold, emoji, long dashes, filler phrases, the same figure twice, internal ids like `K142`, or more than one person tagged.

## Features

### Watchers
A watcher checks one thing and returns findings. Write it in Python with the `@watcher` decorator, or in any language as a command that reads JSON on stdin and prints `{"findings": [...]}`. Watchers read data through read-only sources declared in `harness.json` (SQLite, your own Python function, or HTTP). See [docs/watchers.md](docs/watchers.md).

### One owner, three lines
`team.json` (or a `team.md` with a JSON block) maps each kind of finding to one owner, a backup and an agent. A deterministic composer writes the message from the facts. A business owner is never asked to fix tech: technical faults go to the people in `tech_owners`.

### Follow-ups
Unanswered pings follow a ladder. An item with a deadline (a stock-out date, spend that keeps running) gets a reminder the next working morning, goes to the backup two working days later, and then gets one line a day in the digest until someone answers or it clears. A red item gets a reminder after 2 working hours and goes to the backup after 4. Anything else gets one digest line and expires after 3 days. Quiet hours, working days and a daily cap are per person. An item that clears on its own gets one closing line.

### Daily digest
Items that do not need a ping collect in one numbered message a day per person (`digest_at`). People reply by number: "later 2", "why 3".

### Natural replies
A phrase layer understands yes, no, later, why, done and undo in plain English and Hinglish, including "yes but 10%". An optional bounded call to your agent's own model reads the rest. When the reading is unsure, the harness asks back once ("Pause the ad now? yes / no") and never acts on a guess. See [docs/replies.md](docs/replies.md).

### Calibration with owners
Each owner gets one DM listing the lines they will be pinged on, with the guesses marked "(my guess)". They answer in their own words ("fine", "make the buffer 10 days") and the next check uses the new values.

### Learning, after a yes
From replies, the harness proposes rules: move a kind the person ignores to their digest, or raise a line they keep dismissing. These apply only after the person says yes. It also notes the size of change they usually approve, which a watcher can use to size its next suggestion. "my rules" lists every rule and "forget 2" removes one.

### Action gateway
A "yes" to a ping with an action goes through one gateway: an action table, limits, named approvers, working-hours windows, idempotency, read-back, an audit log and undo. Adapters exist for Meta, Google Ads and Amazon Ads. Writes are off by default. See [docs/gateway.md](docs/gateway.md).

### Agents plug in
Any agent can use the harness through its MCP server (`proactive-harness mcp`) or its HTTP API (`proactive-harness http`). `proactive-harness connect hermes` sets it up for a Hermes profile. See [docs/agents-any.md](docs/agents-any.md).

### Chat platforms
Discord, Slack, Telegram and the WhatsApp Cloud API, behind one interface. Each has its own setup page in `docs/`.

## Safety model

- **Shadow (test) mode while you set up.** `init` sets `shadow_to` to your own chat id, so every message goes only to you, with a one-line label saying who it is for. Turning shadow mode off removes the label and messages go to the real owners. A send guard blocks any other recipient in code. Interviews are off while shadow mode is on. See [docs/shadow-mode.md](docs/shadow-mode.md).
- **Writes are off by default.** A change runs only when two locks are open: the global `writes` switch (`proactive-harness switch writes on`), and the action's own row in `actions.json` set to `"via": "local"`. Every row starts at `"via": "steps"`, so a yes hands the owner exact steps instead.
- **Limits in code.** Per action: maximum change in percent, maximum amount, price floor, allowed hours, named approvers, exclusions. Money out always needs a named person and one explicit confirmation.
- **Stop all.** People listed in `stop_all_by` can DM "stop all" to turn writes off at once. `proactive-harness kill all` stops every ping and write; `kill agent:<name>` and `kill system:<name>` stop one agent or one system.
- **Secrets by name.** Tokens live in `secrets.env` (mode 0600) or the environment and are read by name. Nothing prints them. The HTTP API needs a bearer token and binds to 127.0.0.1. See [docs/security.md](docs/security.md).

## Examples

- [examples/shopify-stock](examples/shopify-stock): days of stock against the reorder lead time, from a read-only SQL source.
- [examples/ads-no-orders](examples/ads-no-orders): an ad or campaign that spent over a line today with 0 orders, as an any-language watcher.
- [examples/stale-data](examples/stale-data): time-aware freshness for tables and files.
- [examples/d2c-brand](examples/d2c-brand): a full, anonymised install for a direct-to-consumer brand with four agents (marketing, supply, tech, finance), 13 people and many watchers. It is a reference: its paths are relative to the example folder, but it reads data through that install's own databases and API credentials, so it does not run as-is.

Each of the first three runs offline:

```
python3 -m proactive_harness.cli --config examples/shopify-stock/harness.json watch --dry
```

## Docs

- [Quickstart](docs/quickstart.md) and [Install](docs/install.md)
- [Configuration reference](docs/config.md)
- Chat: [Discord](docs/chat-discord.md), [Slack](docs/chat-slack.md), [Telegram](docs/chat-telegram.md), [WhatsApp](docs/chat-whatsapp.md)
- Agents: [any agent (MCP, HTTP)](docs/agents-any.md), [Hermes](docs/agents-hermes.md), [a third-party chatbot](docs/example-grok-instinct.md)
- [Watchers](docs/watchers.md), [Gateway](docs/gateway.md), [Replies](docs/replies.md)
- [Shadow mode](docs/shadow-mode.md), [Going live](docs/going-live.md), [Running as a service](docs/service.md), [Security](docs/security.md)

## Tests

```
python3 -m unittest discover -s tests
```
