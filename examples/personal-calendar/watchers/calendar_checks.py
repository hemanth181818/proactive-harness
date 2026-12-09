"""Personal calendar: three checks on one person's calendar export.

- calendar.clash: two timed events overlap in the next days_ahead days. The newer booking is the one to move, to the
  first free slot of the same length later that day.
- calendar.flight_buffer: a flight leaves less than buffer_minutes after the last thing in the calendar, or nothing
  is booked to get to the airport.
- calendar.no_link: a meeting with other people starts within soon_minutes and has no link anywhere in the invite.

"Now" is the source's "as_of" in harness.json when it is set (the sample data is fixed in time, so the example
gives the same answer every day). Remove "as_of" in a real install and the watcher uses the run's own time.
These findings carry no gateway action: no calendar adapter exists, so a yes hands over the steps.
"""
import re
from datetime import datetime, timedelta

from proactive_harness.sdk import Finding, day, short, unconfirmed, watcher, why
from proactive_harness.timeutil import tz_of

SOURCE = "calendar"
RIDE = re.compile(r"\b(ride|taxi|cab|car to|train to|drive to|airport transfer|shuttle)\b", re.I)


def clock(t):
    """15:00 -> '3 pm', 15:15 -> '3:15 pm'."""
    h = t.hour % 12 or 12
    return f"{h}{':%02d' % t.minute if t.minute else ''} {'am' if t.hour < 12 else 'pm'}"


def on_day(d, today):
    if d == today:
        return "today"
    if d == today + timedelta(days=1):
        return "tomorrow"
    return f"on {day(d, today)}"


def ago(t, today):
    if t is None:
        return "earlier"
    d = t.date()
    if d == today:
        return "today"
    if d == today - timedelta(days=1):
        return "yesterday"
    return f"on {day(d, today)}"


def plain(ev):
    """'Call with Asha' -> 'call with Asha'; a title that starts with a person's name keeps its capital."""
    s = short(ev["summary"] or "event", 40)
    names = {p["name"] for p in ev["attendees"] + ([ev["organizer"]] if ev["organizer"] else [])}
    first = s.split()[0]
    if first in names or not first[:1].isupper() or (len(first) > 1 and not first[1:].islower()):
        return s
    return s[0].lower() + s[1:]


def _load(ctx):
    src = ctx.cfg.raw["sources"][SOURCE]
    tz = tz_of(ctx.cfg.raw.get("tz"))
    events = ctx.source(SOURCE, ctx.cfg._p(src["path"]), tz)
    now = datetime.fromisoformat(src["as_of"]) if src.get("as_of") else ctx.now
    return [e for e in events if not e["all_day"]], now.astimezone(tz), tz, src


def _overlaps(a, b):
    return a["start"] < b["end"] and b["start"] < a["end"]


def free_slot(ev, others, after, day_ends):
    """The first start, from `after` in 30-minute steps, where ev's length fits before day_ends without overlap."""
    length = ev["end"] - ev["start"]
    t = after
    while t + length <= day_ends:
        trial = {"start": t, "end": t + length}
        if not any(_overlaps(trial, o) for o in others if o is not ev):
            return t
        t += timedelta(minutes=30)
    return None


@watcher("calendar.clash", agent="assistant", every="0 7-21 * * *")
def clashes(ctx):
    events, now, tz, _ = _load(ctx)
    horizon = now + timedelta(days=ctx.T("days_ahead", 7))
    today = now.date()
    out = []
    for i, a in enumerate(events):
        for b in events[i + 1:]:
            if b["start"] >= a["end"]:
                break
            if a["start"] < now or a["start"] > horizon or not _overlaps(a, b):
                continue
            newer, kept = (b, a) if (b["created"] or now) >= (a["created"] or now) else (a, b)
            d = a["start"].astimezone(tz).date()
            day_ends = datetime.combine(d, datetime.min.time(), tz) + timedelta(hours=20)
            slot = free_slot(newer, [e for e in events if e["start"].astimezone(tz).date() == d], kept["end"], day_ends)
            move = f"Move the {plain(newer)} to {clock(slot.astimezone(tz))}" if slot else \
                f"Move the {plain(newer)} to another day"
            when = on_day(d, today)
            what = (f"Calendar: your {clock(a['start'].astimezone(tz))} {plain(a)} clashes with your {plain(b)} "
                    f"at {clock(b['start'].astimezone(tz))} {when}.")
            date_words = day(d, today)
            out.append(Finding(
                kind="calendar.clash", entity=f"clash:{a.get('uid')}|{b.get('uid')}",
                severity="red" if d == today else "amber",
                band="today" if d == today else "coming_up", band_rank=2 if d == today else 1,
                summary=f"{a['summary']} and {b['summary']} overlap on {date_words}",
                what=what,
                why=f"Both are on {date_words}; the {plain(newer)} was added {ago(newer['created'], today)}.",
                do=move,
                evidence=f"{a['summary']}: {clock(a['start'].astimezone(tz))} to {clock(a['end'].astimezone(tz))}.\n"
                         f"{b['summary']}: {clock(b['start'].astimezone(tz))} to {clock(b['end'].astimezone(tz))}.\n"
                         f"Added: {ago(newer['created'], today)} ({newer['summary']}).",
                steps=f"Open your calendar on {date_words}.\n{move}.\n"
                      f"If it is booked with someone else, tell them the new time.",
                line=f"Calendar: {a['summary']} and {b['summary']} clash {when}. {move}.",
                deadline=True,
                remind=f"Calendar: the {plain(a)} and the {plain(b)} still clash {when}. {move}?",
                closed=f"Closed: calendar clash on {date_words} is gone.",
            ))
    return out


@watcher("calendar.flight_buffer", agent="assistant", every="0 7-21 * * *")
def flight_buffer(ctx):
    events, now, tz, _ = _load(ctx)
    buffer_min = ctx.T("buffer_minutes", 150)
    guess = unconfirmed(ctx.cfg, "calendar.flight_buffer", "buffer_minutes")
    today = now.date()
    out = []
    for f in events:
        is_flight = "FLIGHT" in f["categories"] or f["summary"].lower().startswith("flight")
        if not is_flight or f["start"] < now or f["start"] > now + timedelta(days=7):
            continue
        dep = f["start"].astimezone(tz)
        leave_by = dep - timedelta(minutes=buffer_min)
        before = [e for e in events if e is not f and e["start"] < dep and e["end"] > leave_by - timedelta(hours=2)]
        ride = [e for e in before if RIDE.search(e["summary"])]
        busy = [e for e in before if e not in ride and e["end"] > leave_by]
        if ride and not busy:
            continue
        where = short(f["summary"], 40)
        where = where[0].lower() + where[1:]
        when = on_day(dep.date(), today)
        no_ride = "and no ride to the airport is booked" if not ride else "and a ride is booked"
        if busy:
            last = max(busy, key=lambda e: e["end"])
            gap = int((dep - last["end"].astimezone(tz)).total_seconds() // 60)
            what = f"Calendar: your {clock(dep)} {where} {when} leaves {gap} minutes after the end of {plain(last)}."
            do = f"Move {plain(last)} to end by {clock(leave_by)}"
        else:
            what = f"Calendar: your {clock(dep)} {where} {when} has nothing booked to get you to the airport."
            do = f"Book a ride to the airport for {clock(leave_by)}"
        red = dep - now <= timedelta(hours=24)
        out.append(Finding(
            kind="calendar.flight_buffer", entity=f"flight:{f.get('uid')}",
            severity="red" if red else "amber", band="busy_before" if busy else "no_ride", band_rank=2 if busy else 1,
            summary=f"{f['summary']} at {clock(dep)} {when}; leave by {clock(leave_by)}",
            what=what,
            why=why(f"You need {buffer_min:g} minutes to reach the airport and board, {no_ride}", guess),
            do=do,
            evidence=f"Flight: {f['summary']}, {clock(dep)} {when}.\nLeave by: {clock(leave_by)}.\n"
                     + "".join(f"Before it: {e['summary']} until {clock(e['end'].astimezone(tz))}.\n" for e in busy)
                     + ("Ride: none booked." if not ride else f"Ride: {ride[0]['summary']}."),
            steps=f"{do}.\nBook a ride to the airport for {clock(leave_by)} and add it to your calendar.",
            line=f"Calendar: {f['summary']} {when}, leave by {clock(leave_by)}. {do}.",
            deadline=True,
            remind=f"Calendar: your {where} is {when} at {clock(dep)}. {do}?",
            closed=f"Closed: calendar has time to get to the airport for the {clock(dep)} flight.",
            tv={"buffer_minutes": buffer_min},
        ))
    return out


@watcher("calendar.no_link", agent="assistant", every="*/15 7-21 * * *")
def no_link(ctx):
    events, now, tz, src = _load(ctx)
    me = (src.get("me") or "").lower()
    soon = ctx.T("soon_minutes", 120)
    import calendar_export as X  # the example's source module (the install folder is on the import path)
    out = []
    for e in events:
        mins = (e["start"] - now).total_seconds() / 60
        others = [p for p in e["attendees"] + ([e["organizer"]] if e["organizer"] else []) if p["email"] != me]
        if not (0 < mins <= soon) or not others or X.has_link(e):
            continue
        if e["location"] and not re.search(r"video|online|call|virtual", e["location"], re.I):
            continue  # an in-person meeting needs no link
        org = e["organizer"]
        mine = org is None or org["email"] == me
        sent = "you sent the invite" if mine else f"{org['name']} sent the invite"
        do = "Add a video link to the invite" if mine else f"Ask {org['name']} to add the video link"
        start = e["start"].astimezone(tz)
        out.append(Finding(
            kind="calendar.no_link", entity=f"link:{e.get('uid')}",
            severity="red" if mins <= 30 else "amber", band="starting" if mins <= 30 else "soon",
            band_rank=2 if mins <= 30 else 1,
            summary=f"{e['summary']} at {clock(start)} has no link",
            what=f"Calendar: your {clock(start)} {plain(e)} starts in {mins:.0f} minutes and has no video link.",
            why=f"The invite says {short(e['location'] or 'nothing about where', 30)}, with no link in it; {sent}.",
            do=do,
            evidence=f"Meeting: {e['summary']} at {clock(start)}.\nWhere: {e['location'] or 'not set'}.\n"
                     f"People: {', '.join(p['name'] for p in others)}.",
            steps=f"{do}.\nCheck the link opens before {clock(start)}.",
            line=f"Calendar: {e['summary']} at {clock(start)} has no video link. {do}.",
            deadline=True,
            remind=f"Calendar: {e['summary']} at {clock(start)} still has no link. {do}?",
            closed=f"Closed: calendar {e['summary']} has a link now.",
        ))
    return out
