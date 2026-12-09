"""Personal price watch: the price of something you are watching dropped below your line.

Each watched item has its own line (your price). An item with no line counts when its newest price is at least
drop_pct under its first check. Only a check from the last 3 days counts, so an old reading never pings.

"Now" is the source's "as_of" in harness.json when it is set, so the sample gives the same answer every day.
Remove "as_of" in a real install. These findings carry no gateway action: the harness never buys anything, so a
yes hands over the steps.
"""
from datetime import datetime, timedelta

from proactive_harness.sdk import Finding, day, short, unconfirmed, watcher, why
from proactive_harness.timeutil import tz_of

SOURCE = "prices"


def cash(v, cur="$"):
    return f"{cur}{v:,.0f}" if abs(v - round(v)) < 0.005 else f"{cur}{v:,.2f}"


def when(t, now):
    d, today = t.date(), now.date()
    return "today" if d == today else "yesterday" if d == today - timedelta(days=1) else f"on {day(d, today)}"


@watcher("price.below_line", agent="assistant", every="0 9,13,18 * * *")
def price_below_line(ctx):
    src = ctx.cfg.raw["sources"][SOURCE]
    tz = tz_of(ctx.cfg.raw.get("tz"))
    now = (datetime.fromisoformat(src["as_of"]) if src.get("as_of") else ctx.now).astimezone(tz)
    cur = ctx.cfg.raw.get("currency") or "$"
    drop_pct = ctx.T("drop_pct", 15)
    out = []
    for it in ctx.source(SOURCE, ctx.cfg._p(src["path"])):
        if len(it["checks"]) < 2:
            continue
        first, last = it["checks"][0], it["checks"][-1]
        if now - last["at"] > timedelta(days=3):
            continue
        price, line = last["price"], it.get("line")
        item = short(it["item"], 40)
        plural = item.endswith("s")  # "headphones are", "jacket is": good enough for the sample's names
        it_word, is_word, cap = ("them", "are", "They") if plural else ("it", "is", "It")
        before = max((c for c in it["checks"][:-1]), key=lambda c: c["at"])
        dropped = f"dropped {when(last['at'].astimezone(tz), now)} at {short(it['store'], 40)}"
        if line is not None:
            if price >= line:
                continue
            what = f"Price drop: the {item} {is_word} {cash(price, cur)} now, under your {cash(line, cur)} line."
            why_line = why(f"{cap} {'were' if plural else 'was'} {cash(first['price'], cur)} on {day(first['at'].astimezone(tz).date(), now.date())} "
                           f"and {dropped}", False)
            under = (line - price) / line * 100
        else:
            pct = (first["price"] - price) / first["price"] * 100
            if pct < drop_pct:
                continue
            what = f"Price drop: the {item} {is_word} {cash(price, cur)} now, {pct:.0f}% under the {cash(first['price'], cur)} " \
                   f"{it_word} cost when you started watching."
            why_line = why(f"{cap} {dropped}; you set no price line, so a {drop_pct:g}% drop counts",
                           unconfirmed(ctx.cfg, "price.below_line", "drop_pct"))
            under = pct
        out.append(Finding(
            kind="price.below_line", entity=f"price:{it['id']}",
            severity="amber", band="under_line", band_rank=1,
            summary=f"{it['item']}: {cash(price, cur)} at {it['store']}",
            what=what, why=why_line,
            do=f"Buy the {item} today if you still want {it_word}",
            metric="price", value=price, direction="down_bad",
            evidence="\n".join(f"{day(c['at'].astimezone(tz).date(), now.date())}: {cash(c['price'], cur)}."
                               for c in it["checks"][-4:]) + f"\nPrevious check: {cash(before['price'], cur)}.",
            steps=f"Open {it['url']}.\nCheck the price is still {cash(price, cur)} and buy it there.",
            attach={"link": it["url"], "title": it["item"]},
            line=f"Price drop {it['item']}: {cash(price, cur)} at {it['store']}. Buy {it_word} if you still want {it_word}.",
            remind=f"Price drop: the {item} {is_word} still {cash(price, cur)}. Buy {it_word} today?",
            closed=f"Closed: price drop over, the {item} {is_word} back over your line.",
            extra={"under_pct": round(under, 1)},
        ))
    out.sort(key=lambda f: -f.extra["under_pct"])
    return out
