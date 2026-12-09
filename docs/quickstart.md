# Quickstart

Five commands from nothing to a running install, for just you or for your team. Shadow mode is on the whole time: every message goes to you only.

## 1. Install

```
git clone <this repo> && cd proactive-harness && pip install -e .
```

The package is not published yet. Once it is, `npx proactive-harness init`, `uvx proactive-harness init` or `pipx install proactive-harness` will also work. See [install.md](install.md).

## 2. Init

```
proactive-harness init
```

It asks four things (press Enter for the default):

- the chat platform: `discord`, `slack`, `telegram` or `whatsapp`;
- your name (you get every message while shadow mode is on);
- your user id on that platform (this becomes `shadow_to`);
- the agent names, comma separated (default `ops`).

It writes `./proactive-harness/`:

| File | What it is |
|---|---|
| `harness.json` | chat platform, agents, shadow mode, paths, watchers, sources |
| `team.json` | people (chat id, hours, manager, what they approve) and who owns each kind of finding; one person and no manager with `--solo` |
| `thresholds.json` | the lines watchers ping on, each "proposed" until its owner confirms it |
| `actions.json` | what the gateway may change, every row `via: steps` |
| `secrets.env` | token names with empty values, mode 0600 |
| `watchers/stale_data.py` | a first watcher, with an empty list of sources to fill in |
| `ledger.db` | the SQLite ledger |

Non-interactive, for a team: `proactive-harness init --team --yes --chat slack --owner Sam --owner-id U0000000001 --agent ops --tz America/New_York --currency '$'`. Existing files are kept unless you pass `--force`.

Just you: use `--solo` instead of `--team` (for example `--solo --chat telegram --owner Sam --owner-id 300000001 --agent assistant`). `harness.json` gets `"solo": true`: you own everything, with no manager and no escalation. Solo is also the default when `init` is given only one person and no `--team`. See [agents-personal.md](agents-personal.md) to plug in your own assistant.

Pass `--owner-id`. Without it, `shadow_to` is written as `null`, the install is not in shadow mode, and `init` says so.

## 3. Paste the token

Open `proactive-harness/secrets.env` and paste the bot token after the `=` on its line (for example `DISCORD_BOT_TOKEN=`). The harness reads it by name and never prints it. Platform setup: [Discord](chat-discord.md), [Slack](chat-slack.md), [Telegram](chat-telegram.md), [WhatsApp](chat-whatsapp.md).

## 4. Self-test

```
proactive-harness selftest --send
```

It checks that the composer works, loads and dry-runs every watcher, checks each agent has a chat token, and sends one line to your own DM: "Proactive Harness test: this install can reach you. Nothing else was sent." `--send` only works in shadow mode.

## 5. Serve

```
proactive-harness serve
```

One process: watchers run on their schedules, and every minute each agent ticks (replies, follow-ups, digests, sending). Logs go to `proactive-harness/logs/harness.log`. To run it at boot, see [service.md](service.md).

## Next

- Write your first watcher: [watchers.md](watchers.md). Or start from an example in `examples/`.
- Let your agent use the harness: [agents-any.md](agents-any.md) or [agents-hermes.md](agents-hermes.md).
- When the shadow test looks right: [going-live.md](going-live.md).

## Useful commands

| Command | What it does |
|---|---|
| `proactive-harness watch --dry` | run every watcher now and print what would be sent; nothing is recorded |
| `proactive-harness status` | the writes switch, shadow mode, event counts, messages waiting |
| `proactive-harness serve --once` | one pass of watchers and ticks, then exit |
| `proactive-harness go-live` | at go-live: fix `watch_from` and drop open items about old dated records (see [going-live.md](going-live.md)) |
| `proactive-harness switch writes on` | open the global writes lock (see [gateway.md](gateway.md)) |
| `proactive-harness kill all` | stop every ping and write; `kill all --on` turns them back on |
| `proactive-harness version` | the version |

`ph` is the same command. The config is found from `--config PATH`, else `$PROACTIVE_HARNESS_CONFIG`, else `./proactive-harness/harness.json`, else `./harness.json`, else `~/.proactive-harness/harness.json`.
