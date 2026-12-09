# Example: a personal price watch

One person, a short list of things to buy. The assistant tells Sam when a price drops under the line Sam set.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/personal-price-watch/harness.json watch --dry
```

The sample checks find two things, for example:

```
The noise-cancelling headphones are $179 now, under your $200 line.
Why: They were $249 on 1 Dec and dropped yesterday at audio.example.com.
Do: Buy the noise-cancelling headphones today if you still want them.
```

```
The rain jacket is $96 now, 20% under the $120 it cost when you started watching.
Why: It dropped yesterday at outdoor.example.com; you set no price line, so a 15% drop counts (line not yet confirmed by you).
Do: Buy the rain jacket today if you still want it.
```

## How it works

- `data/price_checks.json` lists what Sam is watching: item, store, link, an optional `line` (Sam's own price) and the price checks so far. `price_checks.py` is a read-only `python` source that reads it.
- `watchers/price_drop.py` has one watcher, `price.below_line`:
  - an item with a `line` counts when its newest price is under it;
  - an item with no `line` counts when its newest price is at least `drop_pct` (15%) under its first check;
  - only a check from the last 3 days counts, so an old reading never pings.
- Each finding carries the product link in `attach`. The item furthest under its line comes first.
- "Now" is fixed by `as_of` on the `prices` source in `harness.json`, so the sample gives the same answer every day. Remove `as_of` in a real install.

## Just you

`harness.json` has `"solo": true` and `team.json` has one person, Sam, with no backup and no `escalate_to`. A price drop has no deadline and is not urgent, so if Sam does not answer it gets one line in the next daily summary and expires after 3 days. Items with a deadline (the other personal examples) get a reminder, a nudge, a summary line a day, and close after 3 days. When the price goes back over the line, the item closes, with one closing line if Sam had not answered it.

## A yes hands over steps

The harness never buys anything. The findings carry no gateway action, so a yes gets Sam the steps ("Open the product page. Check the price is still $179 and buy it there."). `actions.json` has one row, `price.item.buy`, at `via: steps` and `mode: named_go`, and the `writes` switch is off.

## Use your own list

Something else fills the price file: a small scheduled script that reads each product page or a store's public price feed and appends a check. Keep it separate from the watcher, check a few times a day at most, and stay within each store's terms. Put your own lines in the file, or answer the calibration message to change `drop_pct`.

The chat is Discord here and the install is in shadow mode. See [docs/agents-personal.md](../../docs/agents-personal.md).
