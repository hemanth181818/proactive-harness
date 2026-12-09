# Proactive Harness

Proactive Harness is a harness for AI agents that makes them proactive, for you or your team. It watches your data 24/7, tells the one right person what changed in three clear lines, follows up until it's handled, and, where an adapter exists, makes approved changes safely, with limits and undo. Everywhere else a yes hands you the exact steps. It works with the agent you already use (Hermes, Claude, Grok, Instinct or anything that speaks MCP) and the chat you already live in (WhatsApp, Telegram, Slack, Discord).

A personal assistant, for one person:

```
Your 3 pm call with Asha clashes with your dentist appointment at 3:15 pm today.
Why: Both are on Thu 10 Dec; the dentist appointment was added yesterday.
Do: Move the dentist appointment to 5 pm.
```

A team, where each kind of finding has one owner:

```
@Mina The Meta ad Gift Guide Video 2 spent $214 today with 0 orders.
Why: It got 388 clicks; your line is $50 spent with no order.
Do: Pause the ad for today.
```

**Setting this up with an AI agent?** Point it at [AGENTS.md](AGENTS.md).

**Start here: [how it works](docs/how-it-works.md)**, the full loop from a watcher to a follow-up, what runs around the clock, and what waits for people.

It is a standard-library Python package (3.9+, no dependencies). The CLI is `proactive-harness`, with the short alias `ph`.

**Status: not published.** Nothing is on npm or PyPI yet, and no license has been chosen (see `LICENSE.TODO`). Today the only working install is from a local clone. The `npx`, `uvx` and `pipx` commands below are how it will install once it is published.

## Quickstart

```
pip install -e .                       # from a clone of this repo (see docs/install.md for the other paths)
proactive-harness init                 # writes ./proactive-harness/ with shadow mode on (--solo for just you, --team for a team)
# paste your bot token into proactive-harness/secrets.env, after the = on its line
proactive-harness selftest --send      # one test line to your own DM, nothing else
proactive-harness serve                # runs watchers on schedule and ticks every minute
```

Shadow mode is on from the start: every message goes to you only, labelled with who it was meant for. More in [docs/quickstart.md](docs/quickstart.md).

## What a message looks like

Every ping is three lines: what moved, with the number; one line of evidence; one concrete change (the two messages at the top of this page).

The person replies in their own words: "yes", "later", "why", "no", "done", "yes but 10%", "tomorrow", "kal dekhte hain".

The composer refuses anything that breaks the rules: more than 3 lines, a line over 160 characters, no number on line 1, headers, bullets, bold, emoji, long dashes, filler phrases, the same figure twice, internal ids like `K142`, or more than one person tagged.

## Features

### Watchers
A watcher checks one thing and returns findings. Write it in Python with the `@watcher` decorator, or in any language as a command that reads JSON on stdin and prints `{"findings": [...]}`. Watchers read data through read-only sources declared in `harness.json` (SQLite, your own Python function, or HTTP). A finding about a dated record (a request, a due date, an ETA) carries `dated`, and only records from the last 72 hours (`lookback_hours`), or since `watch_from`, are alerted; older ones still feed baselines. See [docs/watchers.md](docs/watchers.md).

### Just you, or a team
`init --solo` writes a one-person install (`"solo": true`): you own everything, with no manager and no escalation. For a team, `team.json` (or a `team.md` with a JSON block) maps each kind of finding to one owner and an agent, each person can name a `manager`, and technical faults go only to the people in `tech_owners`, so nobody else is asked to fix tech. Either way, a deterministic composer writes the message from the facts.

### Follow-ups
Unanswered pings follow a sequence, in the owner's working hours. An item with a deadline (a stock-out date, spend that keeps running) gets reminder 1 five working hours after the ping, reminder 2 at the next working-day start, and reminder 3 five working hours after that (at most two touches a working day, never two within an hour, never in quiet hours). Still unanswered and still open, the owner's manager is looped in ("Owen, Asha hasn't picked this up after 3 reminders: ... Can you take it or nudge Asha?"), the owner hears "I've looped in Owen.", and it gets one line a day in both daily summaries until it closes. A person with no manager keeps it in their own summary. A kinds row can loop the manager in sooner (`escalate_after_reminders`) or tell others too in one team-channel post (`escalate_also`). An urgent item gets a reminder every 2 hours on the clock and the manager after 1 reminder. For one person, every item follows the same timing with one nudge in place of the manager, then summary lines, and it closes after 3 days. In a team, an item without a deadline gets one digest line and expires after 3 days. Quiet hours, working days and a daily cap are per person. An item that clears on its own gets one closing line.

### Daily digest
Items that do not need a ping collect in one numbered message a day per person, opening with the day ("Wed 10 Dec, 3 small things:"), at their `digest_at` (else working start plus 30 minutes). No message teaches reply syntax: replies are read by meaning. An acknowledgement ("will check and take care", "haan dono dekh leta hoon") covers every item in the message; the reminders stop and each item gets one closing line when it clears. A reply aimed at one item ("the PO one later", "why the first one") is matched to it by its words, or by your agent's model if the words don't settle it. Only if it is still unclear is the person asked back once, naming the items: "The Marketplace B sales one, the Marketplace B POs one, or both?"

### What every message carries
Outbound messages are written by the agent's own model from the item's facts, as short as a teammate's message, ending with an offer ("Want me to pause it?") only when the gateway can run that change. A code check runs before sending (every number must come from the facts; no item codes, emojis or stacked labels like "From this afternoon (12:22 pm):" or "Wed 9 Dec, 3 small things:"); if it fails, a clean template is sent. A message about an ad or product carries its image, a summary of several carries each one's, and a close due at the same moment rides inside the other message. Messages to one person are spaced at least 25 minutes apart (`min_gap_minutes`), except urgent ones and direct answers; line questions wait for a quiet moment.

### Natural replies
A phrase layer understands yes, no, later, why, done and undo in plain English and Hinglish, including "yes but 10%". An optional bounded call to your agent's own model reads the rest. When the reading is unsure, the harness asks back once ("Pause the ad now?") and never acts on a guess. That is the standalone mode. When an agent is connected, the agent answers every DM itself, with the harness's `context`, `update` and `act` tools. See [docs/replies.md](docs/replies.md).

### Lines learned in conversation
Nobody gets a list of thresholds to confirm. The defaults apply quietly. Then, at a natural moment, usually shortly after a ping of that kind, the person gets one plain question about one line, for example "Is $2,500 with no orders the right point for me to flag an ad, or would you rather I wait longer?". It's at most one question a day per person, and never about a kind that hasn't come up. Their answer updates the line from the next check. If the answer is unclear, the harness asks back once. A few days in, at a quiet moment, it asks once: "Is there anything else you'd like me to keep an eye on for you?"
Lines can also be seeded from what an agent already knows (`learn.seed_from_memory`). A line backed by the person's own words is never asked again. One the agent only inferred is checked once.

### Learning, after a yes
From replies, the harness proposes rules: move a kind the person ignores to their digest, or raise a line they keep dismissing. These apply only after the person says yes. It also notes the size of change they usually approve, which a watcher can use to size its next suggestion. "my rules" lists every rule and "forget 2" removes one.

### Action gateway
A "yes" to a ping with an action goes through one gateway: an action table, limits, named approvers, working-hours windows, idempotency, read-back, an audit log and undo. Adapters exist for Meta, Google Ads and Amazon Ads. Writes are off by default. See [docs/gateway.md](docs/gateway.md).

### Agents plug in
Any agent can use the harness through its MCP server (`proactive-harness mcp`) or its HTTP API (`proactive-harness http`). `proactive-harness connect hermes` sets it up for a Hermes profile. See [docs/agents-any.md](docs/agents-any.md), and [docs/agents-personal.md](docs/agents-personal.md) for a personal assistant on WhatsApp or Telegram.

### Chat platforms
Discord, Slack, Telegram and the WhatsApp Cloud API, behind one interface. Each has its own setup page in `docs/`.

## Safety model

- **Shadow (test) mode while you set up.** `init` sets `shadow_to` to your own chat id, so every message goes only to you, with a one-line label saying who it is for. Turning shadow mode off removes the label and messages go to the real people. For one person, `shadow_to` is your own id, so the label is the only difference. A send guard blocks any other recipient in code. Interviews are off while shadow mode is on. See [docs/shadow-mode.md](docs/shadow-mode.md).
- **Writes are off by default.** A change runs only when two locks are open: the global `writes` switch (`proactive-harness switch writes on`), and the action's own row in `actions.json` set to `"via": "local"`. Every row starts at `"via": "steps"`, so a yes hands the person exact steps instead.
- **Limits in code.** Per action: maximum change in percent, maximum amount, price floor, allowed hours, named approvers, exclusions. Money out always needs a named person and one explicit confirmation.
- **Stop all.** People listed in `stop_all_by` can DM "stop all" to turn writes off at once. `proactive-harness kill all` stops every ping and write; `kill agent:<name>` and `kill system:<name>` stop one agent or one system.
- **Secrets by name.** Tokens live in `secrets.env` (mode 0600) or the environment and are read by name. Nothing prints them. The HTTP API needs a bearer token and binds to 127.0.0.1. See [docs/security.md](docs/security.md).

## Examples

- [examples/shopify-stock](examples/shopify-stock): days of stock against the reorder lead time, from a read-only SQL source.
- [examples/ads-no-orders](examples/ads-no-orders): an ad or campaign that spent over a line today with 0 orders, as an any-language watcher.
- [examples/stale-data](examples/stale-data): time-aware freshness for tables and files.
- Personal, for one person with a personal assistant: [personal-calendar](examples/personal-calendar) (a clash, a flight with no time to reach the airport, a meeting with no video link), [personal-bills](examples/personal-bills) (a bill due soon, an unusual charge), [personal-deliveries](examples/personal-deliveries) (a parcel stuck or late), [personal-price-watch](examples/personal-price-watch) (a price under your line) and [personal-inbox](examples/personal-inbox) (a VIP email unanswered for hours).
- [examples/d2c-brand](examples/d2c-brand): a full, anonymised install for a direct-to-consumer brand with four agents (marketing, supply, tech, finance), 13 people and many watchers. It is a reference: its paths are relative to the example folder, but it reads data through that install's own databases and API credentials, so it does not run as-is.

Every example except d2c-brand runs offline:

```
python3 -m proactive_harness.cli --config examples/shopify-stock/harness.json watch --dry
```

## Docs

- [Quickstart](docs/quickstart.md) and [Install](docs/install.md)
- [Configuration reference](docs/config.md)
- Chat: [Discord](docs/chat-discord.md), [Slack](docs/chat-slack.md), [Telegram](docs/chat-telegram.md), [WhatsApp](docs/chat-whatsapp.md)
- Agents: [a personal assistant](docs/agents-personal.md), [any agent (MCP, HTTP)](docs/agents-any.md), [Hermes](docs/agents-hermes.md), [a third-party chatbot](docs/example-grok-instinct.md)
- [Watchers](docs/watchers.md), [Gateway](docs/gateway.md), [Replies](docs/replies.md)
- [Shadow mode](docs/shadow-mode.md), [Going live](docs/going-live.md), [Running as a service](docs/service.md), [Security](docs/security.md)

## Tests

```
python3 -m unittest discover -s tests
```
