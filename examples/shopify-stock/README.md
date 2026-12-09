# Example: stock cover vs lead time

Tells the stock owner when a product will sell out before a reorder could arrive, and how many units to order.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/shopify-stock/harness.json watch --dry
```

The sample data finds four products. Three become messages on the first run (the rest are baselined), for example:

```
@Ravi Product Black Tee M has 6 days of stock left; a reorder takes 30 days.
Why: It sells 8 a day over the last 28 days and none is on order (line not yet confirmed by you).
Do: Order 440 units today.
```

## How it works

- `data/stock.csv` is a sample export: SKU, name, units on hand, units on order, units sold in 28 days, lead time in days.
- `shop_source.py` is a read-only "python" source. It loads the CSV into an in-memory SQLite table, so the watcher runs plain SQL with `ctx.sql("shop", ...)`.
- `watchers/stock_cover.py` works out daily sales (28-day sales / 28) and days of stock (units / daily sales).
  - A product is flagged when days of stock are under lead time + `buffer_days`, and what is on order does not cover that.
  - It is red when stock plus what is on order runs out before the lead time.
  - The order size covers the lead time plus `target_days` of sales, minus stock and what is on order, rounded up to 10.
- `thresholds.json` holds `buffer_days` (7) and `target_days` (30), both "proposed". Until Ravi confirms them in his calibration DM, every Why line ends with "(line not yet confirmed by you)".
- `actions.json` has one row, `supply.order.draft`, with `via: steps`. A "yes" hands Ravi the steps. Nothing is written.

## Use your own data

Point the "shop" source in `harness.json` at your store data:

- a SQLite file: `{"type": "sqlite", "path": "data/shop.db"}` (opened read-only);
- your own function: `{"type": "python", "call": "my_module:query"}`, where `query(sql, params)` returns a list of dicts;
- an HTTP endpoint that takes `{"query": ...}`: `{"type": "http", "url": "https://...", "token_env": "SHOP_API_TOKEN"}`.

The query must return `sku, name, units, on_order, sold_28d, lead_time_days`. The watcher does not change.

The install is in shadow mode: every message goes to Sam's DM, labelled with who it was for. See `docs/shadow-mode.md`.
