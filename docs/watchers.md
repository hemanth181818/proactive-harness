# Watchers

A watcher checks one kind of thing and returns the full list of what is out of line right now, most important first. The harness decides what becomes a message, who gets it, and when. A watcher never sends anything itself.

## Python

```python
from proactive_harness.sdk import Finding, watcher, why, unconfirmed

@watcher("stock.reorder", agent="supply", every="0 */2 * * *")
def stock_cover(ctx):
    rows = ctx.sql("shop", "SELECT sku, name, units, sold_28d, lead_time_days FROM stock")
    buffer_days = ctx.T("buffer_days", 7)
    out = []
    for r in rows:
        days = r["units"] / (r["sold_28d"] / 28)
        if days >= r["lead_time_days"] + buffer_days:
            continue
        out.append(Finding(
            kind="stock.reorder", entity=r["sku"], severity="amber", band="under_buffer", band_rank=1,
            summary=f"{r['name']}: {days:.0f} days of stock",
            what=f"{r['name']} has {days:.0f} days of stock left; a reorder takes {r['lead_time_days']} days.",
            why=why("It sells steadily and none is on order", unconfirmed(ctx.cfg, "stock.reorder", "buffer_days")),
            do="Order 400 units today",
        ))
    return out
```

List the file in `harness.json`:

```json
"watchers": [{"file": "watchers/stock_cover.py"}]
```

`@watcher(kind, agent=None, every="0 * * * *", first_n=3, per_run_n=3, ping_n=1, type_prefix=None)`:

- `kind`: what this watcher reports, for example `stock.reorder`. The team file maps it to an owner and an agent.
- `agent`: which agent sends it. The `harness.json` entry's `agent` wins.
- `every`: a 5-field cron expression in the install's `tz`, or `15m`, `2h`, `daily 10:00`. The `harness.json` entry's `every` wins.
- `first_n`, `per_run_n`, `ping_n`: see "What becomes a message" below.
- `type_prefix`: what this watcher's things are (`"Product"`, or a list of allowed openings). Every line a person reads opens with it. The team file's kinds row `type` wins; a `run` or `file` entry in `harness.json` can also carry `"type_prefix"`.

A full example is in `examples/shopify-stock/`. For one person, the `examples/personal-*` folders (calendar, bills, deliveries, price watch, inbox) read an export through a read-only `python` source and call it with `ctx.source(name, path)`.

### What a watcher gets (`ctx`)

| | |
|---|---|
| `ctx.cfg` | the install's config (`ctx.cfg.raw` is `harness.json`) |
| `ctx.agent`, `ctx.kind` | which agent and kind this run is for |
| `ctx.now` | the run's time, UTC, timezone-aware |
| `ctx.T(key, default=None, kind=None)` | the owner's current line for a key in `thresholds.json` |
| `ctx.sql(source, query, params=())` | rows (a list of dicts) from a read-only source in `harness.json` `sources` |
| `ctx.source(name, *args, **kw)` | call a `python` source with your own arguments |
| `ctx.http(url, headers=None, token_env=None, method="GET", body=None)` | a JSON request. `token_env` sends `Authorization: Bearer <secret>`. |
| `ctx.secret(name)` | a secret by name, from `secrets.env` then the environment. Never print it. |

Source types (`sqlite`, `python`, `http`) are in [config.md](config.md).

### Helpers

From `proactive_harness.sdk`:

| | |
|---|---|
| `money(v)` | `$3,190` with the install's currency |
| `short(name, n=48)` | a display name safe for the composer: no markdown, capped length |
| `day(d)` | `Mon 7 Dec`, with the weekday, and the year when it is not this year |
| `as_of_text(at, now)` | a data time in plain words, in the install's `tz`: `as of 9:10 am today`, `as of yesterday 6:00 pm`, `as of Mon 7 Dec, 4:30 pm` |
| `stamp(findings, as_of)` | give every finding without one the same `as_of` (one data pull, one time) |
| `with_type(types, text)`, `typed(types, text)` | put a type in front of a line, or check that it opens with one (emit does this for you) |
| `why(text, unconfirmed)` | the Why line; when the line is still a guess it ends with "(line not yet confirmed by you)" and still fits 160 characters |
| `unconfirmed(cfg, kind, *keys)` | whether any of those lines is not yet confirmed by its owner |
| `T(cfg, kind, key, default)` | the same as `ctx.T` outside a watcher |
| `skip(kind, reason)` | a result meaning "could not check this run" |

## Any language

A watcher can be any command. Declare it with `run` instead of `file`:

```json
"watchers": [
  {"agent": "marketing", "kind": "ads.no_orders", "run": "node watchers/ads.js", "every": "*/30 8-23 * * *"}
]
```

The harness runs the command in the install folder, writes one JSON object to its stdin, and reads its stdout:

```
stdin:  {"agent": "marketing", "kind": "ads.no_orders", "now": "2026-12-09T15:00:00+00:00",
         "owner": "Mina", "thresholds": {"min_spend": 50, "red_spend": 150}}
stdout: {"findings": [{"entity": "meta:123", "severity": "amber", "band": "over_line",
                       "what": "...", "why": "...", "do": "..."}]}
```

- `thresholds` holds the owner's current value for every key of that kind in `thresholds.json`.
- Each finding uses the `Finding` fields below. `kind` defaults to the declared kind, `band_rank` to 1, `summary` to `what`. Unknown fields are ignored.
- A non-zero exit, a timeout (300 seconds) or output that is not JSON skips the kind for that run. Nothing is resolved by mistake.
- On Windows the command runs through the shell; elsewhere it is split like a shell command but not run through one.

A full example is in `examples/ads-no-orders/`.

## Finding

| Field | Meaning |
|---|---|
| `kind` | the kind |
| `entity` | what it is about, unique within the kind (a SKU, an ad id, a table name) |
| `severity` | `red`, `amber`, `green` or `info`. Red always pings and gets the faster follow-up. |
| `band` | a coarse bucket. A change of band is news; a drift inside a band is not. |
| `band_rank` | higher is worse. Used for "the band got worse". |
| `summary` | one line of facts with numbers, kept in the ledger |
| `what` | line 1: what moved, with the number |
| `why` | line 2: one line of evidence |
| `do` | line 3: one concrete change |
| `decision` | `ping` (default) or `digest`: what the watcher would like |
| `metric`, `value`, `direction` | the number this is about, and `down_bad` or `up_bad`. Recorded as a reading for follow-ups ("did it get better after the change?"). |
| `evidence` | what a "why" reply gets: at most 6 short lines, no headers or bullets |
| `steps` | what a "yes" hands over when the change cannot run: at most 4 lines |
| `extra` | any other facts. `{"tech": true}` sends it only to `tech_owners`; `{"blind": true}` marks a "this decision cannot be trusted right now" note, sent as a digest line at most once a day per owner. |
| `attach` | the thing itself: `{"image_url", "link", "title", "description"}`, shown with the ping |
| `line` | the one-line digest form: the fact, then the call |
| `deadline` | `true` for a stock-out date, an ETA, month-end or spend that keeps running: it never expires unanswered |
| `remind` | the reminder text: current numbers, the call as a question |
| `esc` | what the owner's manager is told when they are looped in after the reminders. `{owner}` becomes the owner's name. |
| `dated` | for event-style findings: when the record that triggers it happened or last changed (a request, an approval, a due date, a PO date, an ETA), as a date, a datetime or an ISO string. Older than `watch_from`: never alerted. Leave it out for state findings. See below. |
| `closed` | the one line sent if the item clears on its own |
| `as_of` | for data that isn't live: when it is from, in plain words ("stock as of 9:30 am today", "ad data up to Mon 7 Dec"). Added to the Why line as "(stock as of 9:30 am today)" when that fits 160 characters, else the part before the first `;`; the full text goes to the evidence. |
| `tv` | threshold key to the measured value it was compared with, for the learning loop |
| `action` | the change a yes would run through the gateway: `{"type", "label", "params"}`. Used only when the type is in `actions.json`. See [gateway.md](gateway.md). |

The three lines must pass the composer's checks (see the README). A finding whose ping fails them falls back to a digest line, then to a shorter one; if nothing passes, it is dropped and the problems go to the audit log. Nothing that fails a check is ever sent.

## What becomes a message

Each run, the watcher returns its full list. The harness then:

- re-sends entities that already have an open event; a change of band reaches the owner as "Changed: ..." in the same conversation, the same band is silent;
- on the first run of a kind, makes events of only the top `first_n` (default 3) and baselines the rest;
- on later runs, makes events of entities that are new to the list or whose band got worse, at most `per_run_n` (3) a run;
- lets at most `ping_n` (1) of the new events a run ping; the rest go to the digest. Red always pings;
- resolves anything no longer in the list, and sends its `closed` line if it was unanswered. A return later is news again;
- before any of that, puts the kind's type in front of any line that doesn't open with it (logged in the run's `type_problems`) and adds `as_of` to the Why line.

The baseline is one JSON file per kind in `state_dir`.

## Dated findings and the lookback

Some watchers report on state: stock cover now, today's spend, how fresh a table is. Others report on dated records: a creator's video that was due on a date, an approval request, a product approved but not shipped, a PO, an ETA. On the first run, an event-style watcher can find months of old records that nobody needs to hear about now.

Set `dated` on those findings to when the record happened or last changed. `emit()` then drops every dated finding older than `watch_from`, before anything else:

- `watch_from` is, first match wins: the value `proactive-harness go-live` stored in the ledger; `watch_from` in `harness.json` (an explicit ISO date); now minus `lookback_hours` (default 72).
- A finding without `dated` is never filtered. State findings leave it out.
- The lookback only limits what gets alerted. The watcher can still use older history for its baselines and its `Why:` lines.
- A record that changes later (a request put on hold yesterday) is news again: give it the date of that change.
- A bare date counts from midnight in the install's `tz`.

```python
from proactive_harness.sdk import watcher, Finding, short, day

@watcher(kind="creators.ship_pending", agent="marketing", every="1h")
def unshipped(ctx):
    out = []
    for r in ctx.sql("crm", "SELECT id, name, approved_at FROM creators WHERE approved_at IS NOT NULL AND shipped_at IS NULL"):
        out.append(Finding(kind=ctx.kind, entity=f"ship:{r['id']}", severity="amber", band="unshipped", band_rank=1,
                           summary=f"{r['name']} approved, not shipped",
                           what=f"{short(r['name'])}'s product was approved on {day(r['approved_at'])} and hasn't shipped yet.",
                           why="It usually ships 2 days after approval.", do="Ship it today",
                           deadline=True, esc=f"{short(r['name'])}'s product is still unshipped and {{owner}} hasn't picked it up.",
                           dated=r["approved_at"]))   # older than watch_from: never alerted
    return out
```

At go-live, `proactive-harness go-live` stores `watch_from` and drops open events that came from dated findings, so the live run starts from recent items only ([going-live.md](going-live.md)). From Python: `fresh_start(cfg)` in `proactive_harness.sdk`; `watch_from(cfg)` and `recent(cfg, findings)` give the cutoff and the filtered list.

## Try it without sending anything

```
proactive-harness watch --dry
proactive-harness watch --agent marketing --dry
```

`--dry` runs every watcher now and prints what would become events, with the three lines. No new events are recorded and the baseline is not saved.

A watcher whose answer depends on the time uses `ctx.now`. To make sample data give the same answer every day, the personal examples put a fixed `as_of` on their source in `harness.json` and use it instead of `ctx.now` when it is set; a real install leaves it out.

## When the data goes quiet

Raise `Stale` when your source has stopped updating (an export not refreshed, a table with no rows today):

```python
from proactive_harness.sdk import watcher, Stale

@watcher("stock.low_cover", every="0 * * * *")
def low_cover(ctx):
    rows = ctx.sql("shop", "SELECT MAX(updated_at) AS at FROM stock")
    if rows[0]["at"] < "2026-12-09":
        raise Stale("the stock table hasn't updated today")
    ...
```

A `Stale`, an error or a timeout counts toward the watcher's health: after `health_fail_after` in a row the tech owner gets one message, and one line when it works again ([how-it-works.md](how-it-works.md)).
