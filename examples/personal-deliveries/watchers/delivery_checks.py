"""Personal deliveries: two checks on one person's parcel tracking.

- delivery.stuck: a parcel not yet delivered has had no tracking update for stuck_days or more.
- delivery.late: a parcel not yet delivered is past its promised date (and is still moving, so it is not stuck).

A parcel is reported once: stuck wins over late. "Now" is the source's "as_of" in harness.json when it is set, so
the sample gives the same answer every day. Remove "as_of" in a real install. These findings carry no gateway
action: no carrier or shop adapter exists, so a yes hands over the steps.
"""
from datetime import datetime, timedelta

from proactive_harness.sdk import Finding, day, short, unconfirmed, watcher, why
from proactive_harness.timeutil import tz_of

SOURCE = "tracking"


def clock(t):
    h = t.hour % 12 or 12
    return f"{h}{':%02d' % t.minute if t.minute else ''} {'am' if t.hour < 12 else 'pm'}"


def when(t, now):
    d, today = t.date(), now.date()
    if d == today:
        return f"today at {clock(t)}"
    if d == today - timedelta(days=1):
        return f"yesterday at {clock(t)}"
    return f"on {day(d, today)}"


def _load(ctx):
    src = ctx.cfg.raw["sources"][SOURCE]
    tz = tz_of(ctx.cfg.raw.get("tz"))
    parcels = ctx.source(SOURCE, ctx.cfg._p(src["path"]))
    now = datetime.fromisoformat(src["as_of"]) if src.get("as_of") else ctx.now
    return [p for p in parcels if p["events"] and not _delivered(p)], now.astimezone(tz), tz


def _delivered(p):
    return p["events"][-1]["status"].lower().startswith("delivered")


def _stuck_days(p, now, tz):
    return (now - p["events"][-1]["at"].astimezone(tz)).total_seconds() / 86400


@watcher("delivery.stuck", agent="assistant", every="0 8-20/4 * * *")
def stuck(ctx):
    parcels, now, tz = _load(ctx)
    limit = ctx.T("stuck_days", 3)
    guess = unconfirmed(ctx.cfg, "delivery.stuck", "stuck_days")
    out = []
    for p in parcels:
        idle = _stuck_days(p, now, tz)
        if idle < limit:
            continue
        last = p["events"][-1]
        item = short(p["item"], 40)
        red = idle >= 2 * limit
        promised = f"it is promised for {day(p['promised'], now.date())}" if p["promised"] else "it has no promised date"
        out.append(Finding(
            kind="delivery.stuck", entity=f"parcel:{p['id']}",
            severity="red" if red else "amber", band="lost" if red else "stuck", band_rank=2 if red else 1,
            summary=f"{p['item']}: no update for {idle:.0f} days, last {last['status']} at {last['place']}",
            what=f"Parcel: your {item} parcel has had no tracking update for {idle:.0f} days.",
            why=why(f"The last scan, {when(last['at'].astimezone(tz), now)}, says: {short(last['status'], 40)}, "
                    f"{short(last['place'], 30)}; {promised}", guess),
            do=f"Ask {short(p['seller'], 40)} to open a trace with {short(p['carrier'], 30)}",
            metric="days_without_update", value=round(idle, 1), direction="up_bad",
            evidence="\n".join(f"{day(e['at'].astimezone(tz).date(), now.date())}: {e['status']}, {e['place']}."
                               for e in p["events"][-4:]),
            steps=f"Open your order at {p['seller']} and contact them.\n"
                  f"Give them the tracking number {p['id']} and ask for a trace or a resend.",
            attach={"link": p["link"], "title": p["item"]},
            line=f"Parcel {p['item']}: no tracking update for {idle:.0f} days. Ask the seller for a trace.",
            deadline=True,
            remind=f"Parcel: your {item} still has no tracking update. Ask {p['seller']} for a trace?",
            closed=f"Closed: parcel {item} is moving again.",
            tv={"stuck_days": round(idle, 1)},
        ))
    out.sort(key=lambda f: -f.value)
    return out


@watcher("delivery.late", agent="assistant", every="0 8-20/4 * * *")
def late(ctx):
    parcels, now, tz = _load(ctx)
    limit = ctx.T("stuck_days", 3, kind="delivery.stuck")
    out = []
    for p in parcels:
        if not p["promised"] or now.date() <= p["promised"] or _stuck_days(p, now, tz) >= limit:
            continue
        days_late = (now.date() - p["promised"]).days
        last = p["events"][-1]
        item = short(p["item"], 40)
        attempted = "attempt" in last["status"].lower()
        do = f"Book a redelivery with {short(p['carrier'], 30)}" if attempted else \
            f"Ask {short(p['seller'], 40)} for a new date or a refund"
        late_words = "1 day" if days_late == 1 else f"{days_late} days"
        out.append(Finding(
            kind="delivery.late", entity=f"parcel:{p['id']}",
            severity="red" if days_late >= 5 else "amber", band="very_late" if days_late >= 5 else "late",
            band_rank=2 if days_late >= 5 else 1,
            summary=f"{p['item']}: {late_words} late, last {last['status']}",
            what=f"Parcel: your {item} is {late_words} late; it was promised for {day(p['promised'], now.date())}.",
            why=f"The last update, {when(last['at'].astimezone(tz), now)}, says: {short(last['status'], 60)}.",
            do=do,
            metric="days_late", value=days_late, direction="up_bad",
            evidence="\n".join(f"{day(e['at'].astimezone(tz).date(), now.date())}: {e['status']}, {e['place']}."
                               for e in p["events"][-4:]),
            steps=(f"Open {p['link']}.\nPick a redelivery day, or a pickup point near you." if attempted else
                   f"Open your order at {p['seller']}.\nAsk for a new delivery date, or a refund if it is too late."),
            attach={"link": p["link"], "title": p["item"]},
            line=f"Parcel {p['item']}: {late_words} late. {do}.",
            deadline=True,
            remind=f"Parcel: your {item} is still not here, now {late_words} late. {do}?",
            closed=f"Closed: parcel {item} arrived.",
        ))
    return out
