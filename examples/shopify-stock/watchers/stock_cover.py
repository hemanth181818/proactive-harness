"""Days of stock against the reorder lead time, from a read-only source.

For each SKU: daily sales = units sold in the last 28 days / 28, days of stock = units on hand / daily sales.
A SKU is flagged when its days of stock fall under lead time + buffer_days (and what is already on order does
not cover that). It is red when it will sell out before a new order could arrive (days of stock < lead time).
The suggested order covers the lead time plus target_days of sales, minus stock and what is on order, rounded
up to the next 10.
"""
import math

from proactive_harness.sdk import Finding, unconfirmed, watcher, why

KIND = "stock.reorder"


def plan(row, buffer_days, target_days):
    """One SKU -> None when it is fine, else the numbers the message needs."""
    rate = row["sold_28d"] / 28.0
    if rate <= 0:
        return None
    cover = row["units"] / rate
    with_order = (row["units"] + row["on_order"]) / rate
    lead = row["lead_time_days"]
    if cover >= lead + buffer_days or with_order >= lead + buffer_days:
        return None
    qty = max(0, math.ceil((rate * (lead + target_days) - row["units"] - row["on_order"]) / 10.0) * 10)
    return {"rate": rate, "cover": cover, "lead": lead, "qty": qty, "red": with_order < lead}


@watcher(KIND, agent="supply", every="0 */2 * * *")
def stock_cover(ctx):
    buffer_days = ctx.T("buffer_days", 7)
    target_days = ctx.T("target_days", 30)
    guess = unconfirmed(ctx.cfg, KIND, "buffer_days", "target_days")
    rows = ctx.sql("shop", "SELECT sku, name, units, on_order, sold_28d, lead_time_days FROM stock")
    out = []
    for r in rows:
        p = plan(r, buffer_days, target_days)
        if p is None:
            continue
        name, days, lead, qty = r["name"], round(p["cover"]), p["lead"], p["qty"]
        on_order = f"{r['on_order']} are on order" if r["on_order"] else "none is on order"
        out.append(Finding(
            kind=KIND, entity=r["sku"],
            severity="red" if p["red"] else "amber",
            band="sells_out_first" if p["red"] else "under_buffer",
            band_rank=2 if p["red"] else 1,
            summary=f"{name}: {r['units']} units, {p['rate']:.1f} a day, {days} days of stock, lead time {lead} days",
            what=f"Product {name} has {days} days of stock left; a reorder takes {lead} days.",
            why=why(f"It sells {p['rate']:.0f} a day over the last 28 days and {on_order}", guess),
            do=f"Order {qty} units today",
            metric="days_of_stock", value=round(p["cover"], 1), direction="down_bad",
            evidence=f"On hand: {r['units']} units.\nOn order: {r['on_order']} units.\n"
                     f"Sold in the last 28 days: {r['sold_28d']}.\nLead time: {lead} days.",
            steps=f"Open a purchase order for {qty} units of {name}.\nSend it to the supplier and note the arrival date.",
            line=f"Product {name}: {days} days of stock, a reorder takes {lead}. Order {qty}.",
            deadline=True,
            remind=f"Product {name} is at {days} days of stock. Order {qty} today?",
            esc=f"Product {name} has {days} days of stock and no reorder is placed.",
            closed=f"Closed: product {name} is covered again.",
            action={"type": "supply.order.draft", "label": f"{name} order quantity",
                    "params": {"id": r["sku"], "name": name, "from": 0, "to": qty}},
        ))
    out.sort(key=lambda f: (f.severity != "red", f.value))  # red first, then fewest days
    return out
