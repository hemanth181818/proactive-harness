# Example: time-aware stale data

Tells the tech owner when a table or file stops updating. A source that only lands after a set hour is not stale before then.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/stale-data/harness.json watch --dry
```

The sample load log stops on 1 Dec, so all three sources are late, for example:

```
@Tara Data load: the orders table last loaded 8 days ago, on Tue 1 Dec.
Why: It lands each day after 06:00; yesterday's load was due by 09:00.
Do: Check the job that loads it and rerun it.
```

## How it works

- `freshness.json` lists the sources. Each is one of:
  - a daily source: `lands_after` (local time, harness.json `tz`) and `grace_hours`. Until `lands_after + grace_hours`, yesterday's load is the newest one expected, so the source is fresh. After that, it needs today's load.
  - a rolling source: `every_hours`. It is late when the newest load is older than that.
- `how: sql` reads the newest load time with a query on a `harness.json` source. Here that is `warehouse_source.py`, which serves `data/load_log.csv` as a SQLite table.
- `how: file` reads a file's modification time (path relative to `harness.json`). See `_example_file_source` in `freshness.json`.
- A source is red when it has missed two loads in a row (or twice its `every_hours`), amber when it has missed one.
- `grace_hours` in `thresholds.json` is the default grace for a daily source that does not set its own.

The owner is Tara, who is listed in `tech_owners`. The harness only sends technical faults (jobs, syncs, credentials) to tech owners. A business owner is never asked to fix tech.

`actions.json` has one row, `tech.load.rerun`, at `via: steps`. The chat is Telegram in this example and the install is in shadow mode.

`tests/test_examples_sdk.py` checks the time rule itself: a load is fresh just before its grace runs out and late just after.
