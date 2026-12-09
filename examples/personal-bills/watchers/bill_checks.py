"""Personal bills: two checks on one person's bank export.

- bills.due: a merchant that charges about once a month, for about the same amount, is due again within due_days.
  Subscriptions get "renews" and a cancel call; other bills get "is due" and a keep-the-money-free call.
- bills.unusual: a charge in the last 7 days is at least unusual_x times the usual amount for that merchant (the
  median of its earlier charges) and at least min_extra more.

"Now" is the source's "as_of" in harness.json when it is set, so the sample gives the same answer every day.
Remove "as_of" in a real install. These findings carry no gateway action: no bank adapter exists, and the harness
never moves money, so a yes hands over the steps.
"""
from datetime import date, datetime, timedelta
from statistics import median

from proactive_harness.sdk import Finding, day, short, unconfirmed, watcher, why
from proactive_harness.timeutil import tz_of

SOURCE = "bank"


def cash(v, cur="$"):
    """45 -> '$45', 17.99 -> '$17.99'."""
    v = abs(v)
    return f"{cur}{v:,.0f}" if abs(v - round(v)) < 0.005 else f"{cur}{v:,.2f}"


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def next_month(d):
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    for dd in (d.day, 30, 29, 28):
        try:
            return date(y, m, dd)
        except ValueError:
            continue


def _load(ctx):
    src = ctx.cfg.raw["sources"][SOURCE]
    rows = ctx.source(SOURCE, ctx.cfg._p(src["path"]))
    now = datetime.fromisoformat(src["as_of"]) if src.get("as_of") else ctx.now
    return rows, now.astimezone(tz_of(ctx.cfg.raw.get("tz"))).date(), ctx.cfg.raw.get("currency") or "$"


def by_merchant(rows):
    out = {}
    for r in rows:
        if r["amount"] < 0:
            out.setdefault(r["merchant"], []).append(r)
    return out


def monthly(charges):
    """Whether these charges look like one monthly bill: 3+ charges, 26 to 35 days apart, amounts within 20%."""
    if len(charges) < 3:
        return False
    gaps = [(b["date"] - a["date"]).days for a, b in zip(charges, charges[1:])]
    amounts = [abs(c["amount"]) for c in charges]
    mid = median(amounts)
    return all(26 <= g <= 35 for g in gaps) and all(abs(a - mid) <= 0.2 * mid for a in amounts)


@watcher("bills.due", agent="assistant", every="daily 08:00")
def bills_due(ctx):
    rows, today, cur = _load(ctx)
    due_days = ctx.T("due_days", 5)
    out = []
    for merchant, charges in by_merchant(rows).items():
        if not monthly(charges):
            continue
        last = charges[-1]
        due = next_month(last["date"])
        left = (due - today).days
        if not 0 <= left <= due_days:
            continue
        name = short(merchant, 40)
        sub = last["category"] == "subscription"
        amount = cash(last["amount"], cur)
        same = len({abs(c["amount"]) for c in charges}) == 1
        in_days = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
        what = (f"Bill: your {name} subscription of {amount} renews {in_days}, on {day(due, today)}." if sub else
                f"Bill: your {name} bill of {'' if same else 'about '}{amount} is due {in_days}, on {day(due, today)}.")
        do = (f"Cancel {name} before {day(due, today)} if you no longer use it" if sub else
              f"Keep {amount} free in your account until {day(due, today)}")
        out.append(Finding(
            kind="bills.due", entity=f"due:{merchant}",
            severity="red" if left <= 1 else "amber", band="due_now" if left <= 1 else "due_soon",
            band_rank=2 if left <= 1 else 1,
            summary=f"{merchant}: {amount} due {day(due, today)}",
            what=what,
            why=f"It charged on the {ordinal(last['date'].day)} in each of the last {len(charges)} months"
                + (", the same amount each time." if same else ", about the same amount each time."),
            do=do,
            metric="days_to_due", value=left, direction="down_bad",
            evidence="\n".join(f"{day(c['date'], today)}: {cash(c['amount'], cur)}." for c in charges[-4:]),
            steps=(f"Open your {name} account settings.\nCancel the plan before {day(due, today)}.\n"
                   f"Keep the cancel confirmation email." if sub else
                   f"Check your balance covers {amount}.\nMove money in before {day(due, today)} if it does not."),
            line=f"Bill {name}: {amount} {'renews' if sub else 'due'} {day(due, today)}.",
            deadline=True,
            remind=f"Bill {name} takes {amount} {in_days}. {do}?",
            closed=f"Closed: bill {name} for {day(due, today)} is settled.",
        ))
    out.sort(key=lambda f: f.value)
    return out


@watcher("bills.unusual", agent="assistant", every="daily 08:00")
def unusual_charge(ctx):
    rows, today, cur = _load(ctx)
    times = ctx.T("unusual_x", 1.5)
    min_extra = ctx.T("min_extra", 10)
    guess = unconfirmed(ctx.cfg, "bills.unusual", "unusual_x")
    out = []
    for merchant, charges in by_merchant(rows).items():
        recent = [c for c in charges if today - c["date"] <= timedelta(days=7)]
        for c in recent:
            before = [abs(x["amount"]) for x in charges if x["date"] < c["date"]]
            if len(before) < 3:
                continue
            usual = median(before)
            amount = abs(c["amount"])
            if amount < usual * times or amount - usual < min_extra:
                continue
            name = short(merchant, 40)
            ratio = amount / usual
            red = ratio >= 2 * times
            out.append(Finding(
                kind="bills.unusual", entity=f"charge:{merchant}:{c['date']}",
                severity="red" if red else "amber", band="far_over" if red else "over", band_rank=2 if red else 1,
                summary=f"{merchant}: {cash(amount, cur)} on {day(c['date'], today)}, usual {cash(usual, cur)}",
                what=f"Card charge: {name} charged {cash(amount, cur)} on {day(c['date'], today)}, "
                     f"{ratio:.1f} times your usual {cash(usual, cur)}.",
                why=why(f"The {len(before)} charges before it were {cash(min(before), cur)} to {cash(max(before), cur)}",
                        guess),
                do=f"Check the {name} statement and dispute the charge if it is wrong",
                metric="charge_vs_usual", value=round(ratio, 2), direction="up_bad",
                evidence="\n".join(f"{day(x['date'], today)}: {cash(x['amount'], cur)}." for x in charges[-5:]),
                steps=f"Open the {name} statement for {day(c['date'], today)}.\n"
                      f"If the amount is wrong, call {name} and ask for a correction.\n"
                      f"If you do not know the charge, call your bank about it.",
                line=f"Card charge: {name} took {cash(amount, cur)}, {ratio:.1f} times your usual. Check it.",
                remind=f"Card charge of {cash(amount, cur)} from {name} is still unchecked. Check it?",
                closed=f"Closed: card charge from {name} is sorted.",
                tv={"unusual_x": round(ratio, 2)},
            ))
    return out
