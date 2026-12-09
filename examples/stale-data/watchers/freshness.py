"""Stale data, time-aware: tell the tech owner when a table or file stops updating.

A daily source lands after a set local time (lands_after) and gets grace_hours past that. Until then, yesterday's
load is the newest one anyone should expect, so the source is not stale before then. A rolling source only has
every_hours. The sources are listed in freshness.json next to harness.json.
"""
import json
import os
from datetime import datetime, timedelta, timezone

from proactive_harness.sdk import Finding, day, watcher
from proactive_harness.timeutil import tz_of

KIND = "tech.stale_data"


def due_since(now_local, lands_after, grace_hours):
    """The landing time of the newest load that should be in by now (local time)."""
    h, m = (int(x) for x in lands_after.split(":"))
    slot = now_local.replace(hour=h, minute=m, second=0, microsecond=0)
    if now_local < slot + timedelta(hours=grace_hours):
        slot -= timedelta(days=1)
    return slot


def check(src, last, now_local, default_grace=2):
    """One source -> None when fresh, else {"red", "slot", "due_by"}. last: an aware datetime or None."""
    if src.get("every_hours"):
        every = float(src["every_hours"])
        if last is not None and now_local - last <= timedelta(hours=every):
            return None
        red = last is None or now_local - last > timedelta(hours=2 * every)
        return {"red": red, "slot": None, "due_by": None}
    grace = float(src.get("grace_hours", default_grace))
    slot = due_since(now_local, src.get("lands_after", "00:00"), grace)
    if last is not None and last >= slot:
        return None
    red = last is None or last < slot - timedelta(days=1)  # two loads missed
    return {"red": red, "slot": slot, "due_by": slot + timedelta(hours=grace)}


def _age(now, last):
    hours = (now - last).total_seconds() / 3600
    return f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"


def _last(ctx, src):
    if src.get("how") == "file":
        path = ctx.cfg._p(src["path"])
        if not os.path.exists(path):
            return None
        return datetime.fromtimestamp(os.path.getmtime(path), timezone.utc)
    rows = ctx.sql(src["source"], src["query"])
    v = rows[0].get("last") if rows else None
    if not v:
        return None
    t = datetime.fromisoformat(str(v))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


@watcher(KIND, agent="tech", every="15 * * * *")
def stale_data(ctx):
    with open(ctx.cfg._p("freshness.json"), encoding="utf-8") as f:
        sources = json.load(f)["sources"]
    tz = tz_of(ctx.cfg.raw.get("tz"))
    now = ctx.now.astimezone(tz)
    out = []
    for src in sources:
        name = src["name"]
        last = _last(ctx, src)
        last_local = last.astimezone(tz) if last else None
        late = check(src, last_local, now, ctx.T("grace_hours", 2))
        if late is None:
            continue
        if last_local is None:
            what = f"Data load: the {name} has no load on record, checked at {now:%H:%M}."
        else:
            what = f"Data load: the {name} last loaded {_age(now, last_local)} ago, on {day(last_local.date(), now.date())}."
        if late["slot"] is not None:
            which = "today's" if late["slot"].date() == now.date() else "yesterday's"
            why = f"It lands each day after {src['lands_after']}; {which} load was due by {late['due_by']:%H:%M}."
            line = f"Data load for the {name}: {which} load, due by {late['due_by']:%H:%M}, is missing. Check its job."
        else:
            why = f"It should load at least every {float(src['every_hours']):g} hours."
            line = f"Data load for the {name}: none in {float(src['every_hours']):g}+ hours. Check its job."
        out.append(Finding(
            kind=KIND, entity=f"stale:{name}",
            severity="red" if late["red"] else "amber",
            band="missed_two" if late["red"] else "late",
            band_rank=2 if late["red"] else 1,
            summary=what, what=what, why=why,
            do="Check the job that loads it and rerun it",
            line=line,
            remind=f"Data load: the {name} is still not updated. Rerun its job?",
            esc=f"Data load: the {name} has stopped updating.",
            closed=f"Closed: data load for the {name} is working again.",
            extra={"tech": True},
            action={"type": "tech.load.rerun", "label": f"the {name} load", "params": {"id": name}},
        ))
    return out
