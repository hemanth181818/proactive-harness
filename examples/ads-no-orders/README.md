# Example: ad spend with 0 orders

Tells the ads owner when an ad or campaign has spent over a line today and has 0 orders, and offers to pause it.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/ads-no-orders/harness.json watch --dry
```

The sample data finds two items, for example:

```
@Mina The Meta ad Gift Guide Video 2 spent $214 today with 0 orders.
Why: It got 388 clicks; your line is $50 spent with no order.
Do: Pause the ad for today.
```

## How it works

This is an any-language watcher. `harness.json` runs it as a command:

```json
{"agent": "marketing", "kind": "ads.no_orders", "run": "python3 watchers/ads_no_orders.py", "every": "*/30 8-23 * * *"}
```

- The harness writes one JSON object to the command's stdin: `agent`, `kind`, `now`, `owner` and `thresholds` (the owner's current lines from `thresholds.json`).
- The command prints `{"findings": [...]}` on stdout. Each finding uses the same fields as the Python `Finding` (see `docs/watchers.md`).
- The script uses only the Python standard library and never imports the harness. A Node or shell script works the same way.
- It reads `data/ads_today.json` (a sample). In a real install, read your ads platform or your export there.
- A finding is red when spend is over `red_spend` (150). Red always pings, even past the first ping of a run.
- Each finding carries an action: `meta.ad.pause` or `google_ads.campaign.pause`, with the ad's id and `status: PAUSED`.

`actions.json` keeps both rows at `via: steps`, and the `writes` switch is off. A "yes" from Mina hands her the steps. To let the harness pause ads itself, see `docs/gateway.md`: it needs the `writes` switch on, the row set to `via: local`, and Meta or Google Ads credentials in `secrets.env`.

The chat is Slack in this example and the install is in shadow mode: every message goes to Sam's DM, labelled with who it was for.
