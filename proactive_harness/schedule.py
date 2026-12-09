"""When things run: 5-field cron ("30 10-22 * * *"), or the short forms "15m", "2h", "daily 10:00".

Times are the install's local time: harness.json "tz" ("+05:30" or "Asia/Kolkata"), else the machine's.
"""
from __future__ import annotations

import re
from datetime import datetime

from .timeutil import tz_of


def _field(spec: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = b = int(part)
        if a < lo or b > hi or a > b:
            raise ValueError(f"cron field {spec!r} is outside {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return out


def to_cron(every: str) -> str:
    e = every.strip().lower()
    m = re.fullmatch(r"(\d+)\s*m(in(ute)?s?)?", e)
    if m:
        return f"*/{int(m.group(1))} * * * *"
    m = re.fullmatch(r"(\d+)\s*h(ours?|rs?)?", e)
    if m:
        return f"0 */{int(m.group(1))} * * *"
    m = re.fullmatch(r"daily\s+(\d{1,2}):(\d{2})", e)
    if m:
        return f"{int(m.group(2))} {int(m.group(1))} * * *"
    if e in ("minutely", "every minute"):
        return "* * * * *"
    if len(e.split()) == 5:
        return e
    raise ValueError(f"can't read schedule {every!r}; use cron ('30 10-22 * * *'), '15m', '2h' or 'daily 10:00'")


def parse(every: str):
    mi, h, dom, mon, dow = to_cron(every).split()
    return (_field(mi, 0, 59), _field(h, 0, 23), _field(dom, 1, 31), _field(mon, 1, 12),
            {d % 7 for d in _field(dow, 0, 7)})


def missed(every: str, last: datetime | None, now: datetime, tz: str | None = None, cap_days: int = 8) -> bool:
    """Whether the schedule fired at least once after `last` and before the current minute (the service was down)."""
    from datetime import timedelta
    if last is None:
        return False
    t = max(last, now - timedelta(days=cap_days)).replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = now.replace(second=0, microsecond=0)
    while t < end:
        if due(every, t, tz):
            return True
        t += timedelta(minutes=1)
    return False


def due(every: str, now: datetime, tz: str | None = None) -> bool:
    """Whether this schedule fires in the minute containing `now` (local to tz)."""
    mi, h, dom, mon, dow = parse(every)
    lt = now.astimezone(tz_of(tz)) if tz else now.astimezone()
    cron_dow = (lt.weekday() + 1) % 7  # cron: 0 = Sunday
    return lt.minute in mi and lt.hour in h and lt.day in dom and lt.month in mon and cron_dow in dow
