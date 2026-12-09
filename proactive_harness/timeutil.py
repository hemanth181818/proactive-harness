"""Working hours, quiet hours and "later" times, in each person's own time zone.

Standard library only (Python 3.9+ for zoneinfo). On Windows, zoneinfo needs the tzdata package for names
like "Asia/Kolkata"; when it is missing we fall back to a fixed UTC offset written in team.md ("+05:30").
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, time as dtime

try:  # pragma: no cover - depends on the machine
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
HOLIDAYS: set[str] = set()  # "YYYY-MM-DD" for the whole team (team file "holidays"); a person's own "holidays" add to it
_OFFSET = re.compile(r"^([+-])(\d{1,2}):?(\d{2})$")


def tz_of(name: str | None):
    """A tzinfo from "Asia/Kolkata" or "+05:30". Defaults to the install's tz (harness.json "tz"), else UTC."""
    if not name:
        from . import compose as C
        name = C.TZ
    name = (name or "+00:00").strip()
    m = _OFFSET.match(name)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    if name in ("Asia/Kolkata", "Asia/Calcutta", "IST"):
        return timezone(timedelta(hours=5, minutes=30))
    return timezone.utc


def parse_hhmm(s: str) -> dtime:
    h, m = s.strip().split(":")
    return dtime(int(h), int(m))


def in_window(t: dtime, start: dtime, end: dtime) -> bool:
    """Whether t is inside [start, end), where the window may cross midnight (22:00-07:00)."""
    if start <= end:
        return start <= t < end
    return t >= start or t < end


class Hours:
    """A person's hours: working days and times, quiet hours, time zone."""

    def __init__(self, person: dict):
        self.tz = tz_of(person.get("tz"))
        wh = person.get("working_hours") or "10:00-19:00"
        a, b = wh.split("-")
        self.work_start, self.work_end = parse_hhmm(a), parse_hhmm(b)
        qh = person.get("quiet_hours") or "22:00-08:00"
        a, b = qh.split("-")
        self.quiet_start, self.quiet_end = parse_hhmm(a), parse_hhmm(b)
        days = person.get("working_days") or "mon-sat"
        self.work_days = _days(days)
        self.holidays = set(HOLIDAYS) | {str(d) for d in (person.get("holidays") or [])}

    def _workday(self, d) -> bool:
        return DAYS[d.weekday()] in self.work_days and d.isoformat() not in self.holidays

    def local(self, at: datetime) -> datetime:
        return at.astimezone(self.tz)

    def quiet(self, at: datetime) -> bool:
        return in_window(self.local(at).time(), self.quiet_start, self.quiet_end)

    def _window(self, d):
        """The working window that starts on date d (the end may fall on the next day)."""
        start = datetime.combine(d, self.work_start, tzinfo=self.tz)
        end = datetime.combine(d, self.work_end, tzinfo=self.tz)
        if end <= start:
            end += timedelta(days=1)
        return start, end

    def working(self, at: datetime) -> bool:
        lt = self.local(at)
        for back in (0, 1):
            d = (lt - timedelta(days=back)).date()
            s, e = self._window(d)
            if self._workday(d) and s <= lt < e:
                return True
        return False

    def next_work_start(self, at: datetime) -> datetime:
        """The next moment working hours begin (today if before start on a working day)."""
        lt = self.local(at)
        for i in range(0, 40):
            d = (lt + timedelta(days=i)).date()
            start, _ = self._window(d)
            if self._workday(d) and start > lt:
                return start.astimezone(timezone.utc)
        return (lt + timedelta(days=1)).astimezone(timezone.utc)

    def add_working(self, at: datetime, delta: timedelta) -> datetime:
        """at + delta counted in working time only (4 working hours from 17:00 lands next morning)."""
        cur = at if self.working(at) else self.next_work_start(at)
        remaining = delta
        while remaining > timedelta(0):
            lt = self.local(cur)
            end = None
            for back in (0, 1):
                d = (lt - timedelta(days=back)).date()
                s_, e_ = self._window(d)
                if s_ <= lt < e_:
                    end = e_
                    break
            if end is None:
                cur = self.next_work_start(cur)
                continue
            room = end - lt
            if remaining <= room:
                return (lt + remaining).astimezone(timezone.utc)
            remaining -= room
            cur = self.next_work_start(end.astimezone(timezone.utc))
        return cur.astimezone(timezone.utc)

    def out_of_quiet(self, at: datetime) -> datetime:
        """at, or the end of quiet hours if at falls inside them."""
        if not self.quiet(at):
            return at
        lt = self.local(at)
        end = datetime.combine(lt.date(), self.quiet_end, tzinfo=self.tz)
        if end <= lt:
            end += timedelta(days=1)
        return end.astimezone(timezone.utc)


def _days(spec: str) -> set[str]:
    spec = spec.lower().replace(" ", "")
    out: set[str] = set()
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            i, j = DAYS.index(a[:3]), DAYS.index(b[:3])
            k = i
            while True:
                out.add(DAYS[k])
                if k == j:
                    break
                k = (k + 1) % 7
        elif part:
            out.add(DAYS[DAYS.index(part[:3])])
    return out


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


# ---- time in plain words (every message a person reads is anchored in time) --------------------------------
def clock(lt) -> str:
    """A local time in plain words: '4:30 pm', '10:05 am'."""
    h = lt.hour % 12 or 12
    return f"{h}:{lt.minute:02d} {'am' if lt.hour < 12 else 'pm'}"


def day_name(d) -> str:
    """'Mon 8 Dec' (no %-d, so it works on Windows too)."""
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def when_words(h, at, now) -> str:
    """When something happened, relative to the reader's own day (h: their Hours): 'this morning (10:05 am)',
    'this afternoon (2:30 pm)', 'this evening (7:10 pm)', 'yesterday 4:30 pm', 'Tue 8 Dec, 4:30 pm'."""
    la, ln = h.local(at), h.local(now)
    if la.date() == ln.date():
        part = "morning" if la.hour < 12 else "afternoon" if la.hour < 17 else "evening"
        return f"this {part} ({clock(la)})"
    if (ln.date() - la.date()).days == 1:
        return f"yesterday {clock(la)}"
    return f"{day_name(la.date())}, {clock(la)}"


def ago(at, now) -> str:
    """'12 minutes ago', '5 hours ago', '3 days ago'."""
    hrs = (now - at).total_seconds() / 3600
    if hrs < 1:
        return f"{max(1, round(hrs * 60))} minutes ago"
    if hrs < 48:
        return f"{round(hrs)} hours ago"
    return f"{round(hrs / 24)} days ago"
