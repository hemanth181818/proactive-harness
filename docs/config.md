# Configuration reference

An install is a folder with `harness.json` and the files it names. It serves one person (`"solo": true`) or a team. Every relative path in `harness.json` is relative to the folder `harness.json` is in. Keys that start with `_` (such as `_note` or `_read_me`) are comments: `actions.json` and `thresholds.json` ignore them, and `harness.json` never reads them.

## harness.json

### Files and paths

| Key | Default | Meaning |
|---|---|---|
| `db` | `ledger.db` | the SQLite ledger (WAL mode). Created if missing. |
| `team` | `team.json` | the team file: a JSON object, or a Markdown file with a fenced `json team` block |
| `team_md` | | older name for `team`, read when `team` is not set |
| `thresholds` | `thresholds.json` | the lines each watcher uses |
| `actions` | `actions.json` | what the gateway may change. Optional: no file means no actions. |
| `secrets` | `secrets.env` | `KEY=value` lines, read by name only |
| `state_dir` | `state` | where Python and command watchers keep their baseline (one JSON file per kind) |
| `ads_env` | | an extra `KEY=value` file with Meta and Google Ads credentials (read only when writes are on) |
| `amazon_ads_secrets` | | a JSON file with Amazon Ads credentials (read only when writes are on) |

### Chat

```json
"chat": {"platform": "discord", "token_env": "DISCORD_BOT_TOKEN"}
```

| Key | Default | Meaning |
|---|---|---|
| `chat.platform` | `discord` | `discord`, `slack`, `telegram` or `whatsapp` |
| `chat.token_env` | `DISCORD_BOT_TOKEN` | the name of the bot token for every agent that does not set its own |
| `chat.phone_number_id` | | WhatsApp only: the sending number's id (required) |
| `chat.template` | | WhatsApp only: an approved template name, used outside the 24-hour window |
| `chat.template_lang` | `en` | WhatsApp only: the template's language code |
| `chat.verify_token_env` | `WHATSAPP_VERIFY_TOKEN` | WhatsApp only: the name of the webhook verify token |
| `chat.app_secret_env` | `WHATSAPP_APP_SECRET` | WhatsApp only: the name of the app secret used to check webhook signatures |
| `chat.webhook_agent` | the first agent | WhatsApp only: which agent's adapter stores incoming webhook messages |

`init` uses these token names: `DISCORD_BOT_TOKEN`, `SLACK_BOT_TOKEN`, `TELEGRAM_BOT_TOKEN`, `WHATSAPP_ACCESS_TOKEN`.

### Agents

```json
"agents": {
  "marketing": {"ref_prefix": "M", "delivery": "dm", "digest_at": "10:00", "display": "Marketing"}
}
```

Each agent is one identity that sends messages, usually one bot. The name is used in `team.json` kinds rows and in commands such as `tick --agent marketing`.

| Key | Default | Meaning |
|---|---|---|
| `token_env` | `chat.token_env` | this agent's own bot token name |
| `env_file` | | a `KEY=value` file to read this agent's token from (for example an agent profile's `.env`) |
| `profile_home` | | a folder whose `.env` is used as `env_file` |
| `ref_prefix` | first letter of the name | one letter for this agent's internal refs (`M101`). Refs never appear in messages. |
| `delivery` | `dm`, or `channel` when `ping_channel_id` is set | `dm`: every message is a DM to the person. `channel`: pings go to `ping_channel_id`, each in its own thread. |
| `ping_channel_id` | | the channel for `delivery: channel` |
| `digest_at` | working start + 30 minutes | when each person's daily summary goes out, in that person's local time. A person's own `digest_at` in the team file wins; with neither set, it is their working start plus 30 minutes (`10:00-19:00` gives 10:30). |
| `display` | the agent name | how the agent names itself in intros ("Marketing here.") |
| `classifier` | top-level `classifier` | this agent's model hook for replies (below) |

A missing `delivery` means `dm`, unless the agent has a `ping_channel_id`, then `channel`.

How a token is found, by name, first match wins: the environment variable `PROACTIVE_HARNESS_<AGENT>_<NAME>`, then `env_file`, then `secrets.env` as `<AGENT>_<NAME>`, then `secrets.env` as `<NAME>`, then the environment variable `<NAME>`. `<AGENT>` is the agent name in upper case with `-` turned into `_`.

### Who gets what

| Key | Default | Meaning |
|---|---|---|
| `solo` | `true` when the team file has one person, else `false` | a one-person install: one person owns every kind, with no manager and no escalation. Unanswered items get one reminder 5 working hours after the message (urgent ones: 2 hours on the clock), then one nudge 5 working hours later in place of the manager step, one line a day in the daily summary, and close 3 days after the message. Intros and messages say "I'll message you when ...". `init --solo` sets it, and `init` with one person and no `--team` defaults to it. See [how-it-works.md](how-it-works.md). |
| `shadow_to` | | test mode: every message goes only to this chat id, labelled. Remove it (or set it to `null`) to go live. See [shadow-mode.md](shadow-mode.md). |
| `tech_owners` | `[]` | people who may be asked to fix technical faults. A kind starting `dev.`, a finding with `extra: {"tech": true}`, or a message whose "Do" line names a job, sync, token, API, script and similar goes only to these people. |
| `dm_fallback_to` | `team.json` `escalate_to` | who gets a message that could not be delivered as a DM (HTTP 400, 403 or 404), with a note saying why |
| `stop_all_by` | `[]` | people who can DM "stop all" to turn writes off at once, in any agent's DM |
| `interviews` | `true` | whether `proactive-harness interview` may start onboarding interviews. Always off while `shadow_to` is set. |
| `intros` | `true` | send each person their intro DM before anything else (see `intro` under people) |
| `calibrate` | `false` | the old one-DM list of lines; off by default. Lines come up one natural question at a time instead (`ask_lines`). |
| `ask_lines` | `true` | after a ping, ask the person at most one plain question a day about one line of that kind |
| `ask_watch` | `true` | a few days in, at a quiet moment, ask once what else to keep an eye on |
| `team_channel_id` | | a team channel: a finding that involves several people (`extra.involves` on the Finding) becomes one post there, tagging each of them |
| `team_channel_name` | `team` | the channel's name, for shadow labels |
| `channel_agents` | every agent | the agents that may post in the team channel; others post through `channel_via` |
| `read_replies` | `harness` | `harness` (standalone, no agent): the harness reads each person's DM with the bot and answers replies itself. `agent` (set by `connect hermes`): your agent answers every DM, with the `context`, `update` and `act` tools; the harness only sends its own messages. |
| `later_hours` | `4` | how long a plain "later" snoozes, in working hours |

### Time and money

| Key | Default | Meaning |
|---|---|---|
| `tz` | `UTC` | the install's time zone for watcher schedules, and the default for action hours. `America/New_York` or `-05:00`. |
| `currency` | `₹` | the symbol in every amount the harness writes, for example `$` |

### Watchers and sources

```json
"watchers": [
  {"file": "watchers/stock_cover.py"},
  {"agent": "marketing", "kind": "ads.no_orders", "run": "python3 watchers/ads_no_orders.py", "every": "*/30 8-23 * * *"}
],
"sources": {
  "shop": {"type": "sqlite", "path": "data/shop.db"},
  "warehouse": {"type": "python", "call": "my_module:query"},
  "orders": {"type": "http", "url": "https://example.com/query", "token_env": "ORDERS_API_TOKEN"}
}
```

A `watchers` entry is either:

- `{"file": ...}`: a Python file with `@watcher` functions. Optional `agent` and `every` override what the decorator says.
- `{"run": ...}`: a command in any language. Needs `agent` and `kind`. Optional: `every` (default `0 * * * *`), `id`, `first_n` (3), `per_run_n` (3), `ping_n` (1).

`every` is a 5-field cron expression in the install's `tz`, or `15m`, `2h`, `daily 10:00`. See [watchers.md](watchers.md).

`sources` are read-only data connections for `ctx.sql(name, query)`:

| `type` | Keys | Behaviour |
|---|---|---|
| `sqlite` | `path` | opened read-only (`mode=ro`) |
| `python` | `call` (`module:function`) | `function(query, params)` returns a list of dicts. The install folder is on the import path. Also callable with your own arguments through `ctx.source(name, ...)`. |
| `http` | `url`, `token_env` | `POST {"query": ...}` with `Authorization: Bearer <secret>`; the JSON answer is returned as is |

### Agents' model hook (optional)

```json
"classifier": {"command": ["my-agent", "chat", "--profile", "{agent}", "--one-shot"], "timeout": 30}
```

When the phrase layer cannot read a reply, the harness runs this command once, writes a short prompt to its stdin and reads one line of JSON from its stdout. `{agent}` is replaced with the agent name. Any failure, timeout or non-JSON answer means "not understood", and nothing is done. A model's "yes" is always asked back once. See [replies.md](replies.md).

### HTTP API

| Key | Default | Meaning |
|---|---|---|
| `http_host` | `127.0.0.1` | the address `serve --http` and `http` bind to |
| `http_token_env` | `PROACTIVE_HARNESS_HTTP_TOKEN` | the name of the bearer token |

### Environment variables

| Name | Meaning |
|---|---|
| `PROACTIVE_HARNESS_CONFIG` | the path to `harness.json` when `--config` is not given |
| `PROACTIVE_HARNESS_WATCH_STATE` | the baseline folder for watchers run outside `run_watchers` (calling `emit()` directly) |
| `PROACTIVE_HARNESS_ADS_ENV`, `PROACTIVE_HARNESS_AMAZON_ADS_SECRETS` | defaults for the adapter credential files when the adapters are built from Python directly |
| `META_API_VERSION` (default `v25.0`), `GOOGLE_ADS_API_VERSION` (default `v23`) | the pinned ads API versions |
| `PROACTIVE_HARNESS_PYTHON` | npm launcher only: the Python to use |

## team.json

The same object can live in `team.md` inside a fenced block that starts with ` ```json team `, so the prose around it is for people and the block is for code.

```json
{
  "people": [
    {"name": "Mina", "chat_id": "U0000000002", "tz": "America/New_York", "working_hours": "09:00-19:00",
     "working_days": "mon-sat", "quiet_hours": "22:00-08:00", "daily_cap": 4, "manager": "Sam",
     "digest_at": "09:15", "approves": {"meta.*": {}, "google_ads.*": {"max_change_pct": 20}}}
  ],
  "kinds": {
    "ads.*": {"agent": "marketing", "owner": "Mina", "area": "Meta and Google ad spend", "type": ["Ad", "Meta", "Google"], "readers": ["Ravi"]},
    "ads.creator_ship_pending": {"agent": "marketing", "owner": "Mina", "area": "creator shipments",
                                 "type": "Creator shipment", "escalate_after_reminders": 1, "escalate_also": ["Ravi"]}
  },
  "escalate_to": "Sam",
  "unanswered_red_hours": 2
}
```

### people

| Key | Default | Meaning |
|---|---|---|
| `name` | required | unique; used everywhere else |
| `chat_id` | required | the person's user id on the chat platform (no spaces). `discord_id` is the older name and still read. |
| `tz` | the install's `tz` | the person's time zone. |
| `working_hours` | `10:00-19:00` | reminders and snoozes land inside these hours |
| `working_days` | `mon-sat` | for example `mon-fri` |
| `quiet_hours` | `22:00-08:00` | pings wait until these end (unless red and `red_in_quiet_hours`) |
| `daily_cap` | `3` | pings a day; past it, non-red items go to the digest |
| `manager` | none | the person looped in when this person's item is still unanswered (and still open) after the reminders. Must be a name in `people`. None: escalation stops at this person; their unanswered items stay in their own daily summary, one line a day, until they close. A manager is also served by the agents of their reports' kinds (one intro each), and may approve in place of an action row's approver they manage. Not used in a one-person install. |
| `digest_at` | the agent's `digest_at`, else working start + 30 minutes | `"HH:MM"`: when this person's daily summary goes out, in their own time |
| `approves` | `{}` | action types this person may approve, with optional terms: `{"meta.*": {}, "*": {}}`. Terms may carry `max_change_pct` and `max_amount`, used when the action row does not set them. |
| `red_in_quiet_hours` | `false` | red pings go out during quiet hours |
| `intro` | | `{"<agent>": "text"}`: this person's one intro, sent verbatim and only from that agent. Every other agent sends them no intro. Without it, each agent that has something of theirs builds one from the kinds rows' `area` words; an agent with nothing of theirs sends none. A manager's line ("If Asha, Leo or Mina haven't picked something up after a few reminders, I'll let you know.", or "And if ..." after their own areas) goes in ONE agent's intro only: the agent covering most of their reports' areas. |

### kinds

Maps a finding's kind to its agent and owner. A kind not listed falls to the longest matching wildcard (`ads.*`), else it is an error.

| Key | Meaning |
|---|---|
| `agent` | required: which agent sends it |
| `owner` | required: the one person it goes to |
| `escalate_after_reminders` | how many unanswered reminders before the owner's manager is looped in, for this kind (overrides the `harness.json` value, default 3). For example `1` for something that can't wait two days. |
| `escalate_also` | `["Name", ...]`: people to tell as well when it reaches the manager step. With `team_channel_id` set in `harness.json`, the manager step becomes ONE post in the team channel tagging the manager and these people, and the owner gets "I've looped in A and B." Each name must be in `people`. |
| `area` | plain words for intros ("Meta and Google ad spend") |
| `type` | what this kind's things are, as a string or a list of allowed openings (`"Product"`, `["Ad", "Meta", "Google"]`). Every line a person reads (line 1, the digest line, reminders, the manager's line, the closing line) must open with it; one that doesn't gets the first type put in front ("Product: We should order 400 now.", "Ad Summer sale: 0 orders today.") and the fix is logged in the run's `type_problems`. Without it, the watcher's `type_prefix` is used; with neither, nothing is enforced. |
| `type_join` | optional: how the type leads into a name in the short follow-up lines (`"Container for"` turns "Lynx: 3 days late." into "Container for Lynx: 3 days late.") |
| `readers` | people who get new items of this kind in their digest, "for your information" |

`escalate_to` gets a message that could not be delivered when `dm_fallback_to` is not set, and hears about broken watchers when neither `tech_owners` nor `dm_fallback_to` names someone; it plays no part in the reminder ladder. `unanswered_red_hours` (default 2) is the clock gap between reminders on an urgent (red) item; its manager is looped in after 1 unanswered reminder.

A team member's ladder, in their working hours: reminder 1 at `remind_after_hours` (5) working hours after the ping; reminder 2 at the next working-day start (or 5 working hours after reminder 1 if that was the day's first touch); reminder 3 five working hours after that; then the manager. Never two touches within an hour, never in quiet hours. See [how-it-works.md](how-it-works.md#the-follow-up-sequence).

For a one-person install (`"solo": true` in `harness.json`), the file has one person, every kinds row names them as `owner`, and there is no `manager` or `escalate_to`:

```json
{
  "people": [{"name": "Sam", "chat_id": "300000001", "tz": "America/New_York", "working_hours": "08:00-20:00",
              "working_days": "mon-sun", "quiet_hours": "22:00-07:00", "daily_cap": 5, "approves": {"*": {}}}],
  "kinds": {"calendar.*": {"agent": "assistant", "owner": "Sam", "area": "your calendar", "type": "Calendar"}}
}
```

The team file is validated on load: every `chat_id` present, every owner, `manager`, `escalate_also` name and `escalate_to` a known person, every kinds row with an agent.

## thresholds.json

The lines each watcher compares against, per kind. The harness keeps each person's current value in the ledger. The file gives the defaults and how to talk about them.

```json
{
  "stock.reorder": {
    "label": "Reorder alerts",
    "short": "reorder",
    "metrics": "stock reorder cover days",
    "keys": {
      "buffer_days": {
        "default": 7, "source": "proposed", "unit": "days",
        "say": "ping when stock covers less than the lead time plus {v}",
        "pt": "lead time + {v} of stock",
        "aliases": ["buffer", "safety"], "syn": ["buffer", "safety stock", "spare days"],
        "name": "safety buffer", "word": "buffer", "example": 10
      }
    },
    "items": [{"label": "Reorder alerts", "keys": ["buffer_days"]}]
  }
}
```

### Per kind

| Key | Meaning |
|---|---|
| `label` | the item's name in the calibration DM |
| `short` | the name in learned-rule lines ("reorder pings go to your daily summary") |
| `metrics` | words that say what the lines are about. A calibration reply that names a different metric ("returns") is treated as a request for a new watch, never put on the nearest line. Without it, the label's words are used. |
| `keys` | the lines, by key (below) |
| `items` | how the keys are grouped into numbered items in the calibration DM: `[{"label", "keys", "join", "note", "template"}]`. Default: one item with every key. `join` separates the parts (default ` · `). `note` adds a line after the list (`{n}` is the item number). `template` writes the item as one sentence with `{key}` placeholders. |

### Per key

| Key | Meaning |
|---|---|
| `default` | the value until the owner sets one |
| `source` | `confirmed` (a rule you or your team already stated) or `proposed` (a guess). A proposed line is marked "(my guess)" in the calibration DM, and `why(..., unconfirmed=True)` ends the Why line with "(line not yet confirmed by you)". |
| `unit` | how values are written: `money` or `rupees` (with the currency symbol), `x`, `%`, `days`, `min`, `window`, or empty for a plain number |
| `pt` | the calibration DM's text for this line, with `{v}` for the value |
| `say` | used when `pt` is missing |
| `name` | how replies and confirmations name the line ("Saved: safety buffer at 10 days") |
| `word` | the short word for a numbered edit ("1 buffer 10") and for "my rules" |
| `aliases` | exact names accepted in strict replies ("buffer 10") |
| `syn` | words that point a plain-language reply at this line ("make the safety stock 10 days") |
| `example` | the example value shown in hints |
| `team_rule` | `true`: a confirmed line is marked "(team rule)" |
| `learn` | `min`: the learning loop may propose a higher line when the owner keeps dismissing pings under it (needs the watcher to fill `tv`) |
| `baseline_label`, `baseline_short`, `baseline_words` | for a `window` line (compare with a fixed baseline, or the last N weeks): how to name the fixed baseline, and words that mean "keep the baseline" |

Watchers read a line with `ctx.T("buffer_days", 7)`. The second argument is used only when the key is not in the file.

## actions.json

One row per action type the gateway may run. See [gateway.md](gateway.md).

```json
{
  "meta.ad.pause": {"system": "meta", "mode": "go", "via": "steps", "undo": true,
                    "hours": "06:00-23:30", "approvers": ["Mina", "Sam"]}
}
```

| Key | Meaning |
|---|---|
| `system` | the adapter that runs it (`meta`, `google_ads`, `amazon_ads`) and the name of its kill switch. Default: the type's first part. |
| `mode` | `go` (an approver's yes) or `named_go` (a named approver's yes). `auto` is accepted but nothing runs without a yes today: it behaves like `go`. Money-out types (`finance.payment`, `finance.refund`, `finance.payout`, `finance.vendor_payment`) are always `named_go` and always asked back once. |
| `via` | `steps` (default): hand over steps, write nothing. `local`: run it through the adapter, only when the `writes` switch is on. `never`: refuse; a person does it. |
| `approvers` | names allowed to approve it; the approver must also have the type in their `approves` |
| `undo` | `true`: "undo" puts the read-back "before" value back |
| `hours` | `HH:MM-HH:MM` window, in the row's `tz`, else the install's `tz`, else UTC. Nothing runs outside it, urgent or not. |
| `tz` | the window's time zone |
| `only_ref` | run this row only for one item (a one-off live test) |
| `max_change_pct` | the largest change from `params.from` to `params.to`, in percent |
| `max_amount` | the largest `params.amount` |
| `min_price` | the lowest `params.to` |
| `exclude_ids`, `exclude_name_words`, `exclude_flags` | refuse these targets |
| `never_scale_ids`, `never_scale_flags` | never raise spend or switch these back on |
| `min_doh_to_scale` | raise spend only with this many days of stock (`params.doh`) |
| `min_left_after` | refuse when `params.left_after` is under this |
| `min_clicks` | change a bid only after this many clicks (`params.clicks`) |
| `new_bid_range` | `[low, high]` for a new bid (`params.new`) |
| `max_cpc_catch_all` | the highest bid on a catch-all target (`params.catch_all`) |
| `scale_min_roas` | raise only when `params.roas` is above this |

A row containing the text `<BLANK` is refused until it is filled in.

## secrets.env

```
# Paste values after the = sign. This file is read by NAME only; nothing prints it.
DISCORD_BOT_TOKEN=
PROACTIVE_HARNESS_HTTP_TOKEN=
```

`init` writes it with mode 0600. Lines are `KEY=value`; `export KEY=value`, quotes and `#` comments are accepted. See [security.md](security.md).

## Around the clock

| Key | Default | What it does |
|---|---|---|
| `holidays` | `[]` | `"YYYY-MM-DD"` days with no working time for everyone (also allowed in the team file; a person's own `holidays` add to it). Watchers still run. |
| `health_fail_after` | `3` | failures, timeouts or `Stale` results in a row before the tech owner hears about a watcher once |
| `heartbeat_url` | | a dead-man URL pinged every serve tick (healthchecks.io style) |
| `heartbeat_url_env` | | the NAME of a secret that holds that URL, if you'd rather not put it in the config |
| `remind_after_hours` | `5` | working hours from an unanswered ping to reminder 1, and between touches made on different days; a touch made the same day as the one before it waits for the next working-day start. Past the end of a working day it carries to the next working start, never into quiet hours. Urgent items run on the clock every `unanswered_red_hours` (2) instead. |
| `escalate_after_reminders` | `3` | unanswered reminders before the owner's manager is looped in. A kinds row can set its own. Urgent items: 1. A one-person install always uses 1 before its nudge. |
| `team_channel_id` | | the team channel for posts that involve several people, including an `escalate_also` escalation; `team_channel_name` is how shadow labels name it |
| `lookback_hours` | `72` | dated findings (a request, an approval, a due date, a PO date, an ETA) older than this are never alerted; see [watchers.md](watchers.md#dated-findings-and-the-lookback) |
| `watch_from` | | an explicit ISO date or datetime (`"2026-12-01"`, `"2026-12-01T00:00:00+05:30"`) to use instead of `lookback_hours`. At go-live, `proactive-harness go-live` stores it (or now minus `lookback_hours`) in the ledger, and that stored value wins from then on. |
| `max_per_person_per_tick` | `2` | at most this many messages to one person per tick; the rest wait their turn, in order (urgent reminders are exempt) |
| `min_gap_minutes` | `25` | live mode: at least this long between any two messages to one person. Urgent items (red) and direct answers to what they just said are exempt. The most important go first, then the oldest; the intro goes on its own. Line questions wait for a quiet moment: not within 2 hours of a daily summary, and not within 1 hour of a ping unless the person just replied. `0` turns spacing off. Not used in shadow mode. |
| `shadow_batch_note` | `true` | shadow mode: put "[test: in live use these would arrive spread across the day]" at the top of a batch of 2 or more messages, at most once every 30 minutes |

A watcher entry can also carry `"label"` (how health messages name it, e.g. "Shop stock check") and `"timeout"` in seconds (default 300). See [how-it-works.md](how-it-works.md).
