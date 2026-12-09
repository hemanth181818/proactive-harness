"""A read-only "python" source for the example: an .ics calendar export as a list of event dicts.

It understands the parts of iCalendar the watcher needs: SUMMARY, DTSTART, DTEND (with TZID, a trailing Z for UTC,
or VALUE=DATE for all-day), LOCATION, DESCRIPTION, URL, ORGANIZER, ATTENDEE, CATEGORIES and CREATED. Folded lines
and escaped commas are handled. It never writes to the file.

In a real install, point "path" in harness.json at a calendar export that refreshes on its own (most calendar apps
can publish a private .ics address; save it with a scheduled download), or replace "call" with your own reader of
a calendar API using a read-only scope and a token read by NAME with ctx.secret.
"""
import re
from datetime import datetime, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python 3.8 and older
    ZoneInfo = None

_URL = re.compile(r"https?://\S+")


def _unfold(text):
    out = []
    for raw in text.splitlines():
        if raw[:1] in (" ", "\t") and out:
            out[-1] += raw[1:]
        else:
            out.append(raw)
    return out


def _split(line):
    """'DTSTART;TZID=America/New_York:20261210T150000' -> ('DTSTART', {'TZID': ...}, '20261210T150000')."""
    head, _, value = line.partition(":")
    parts = head.split(";")
    params = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def _unescape(v):
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _when(value, params, default_tz):
    """-> (datetime, all_day). Floating times are read in the install's time zone."""
    if params.get("VALUE") == "DATE" or len(value) == 8:
        return datetime.strptime(value[:8], "%Y%m%d").replace(tzinfo=default_tz), True
    if value.endswith("Z"):
        return datetime.strptime(value[:-1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc), False
    tz = default_tz
    if params.get("TZID") and ZoneInfo is not None:
        try:
            tz = ZoneInfo(params["TZID"])
        except Exception:
            tz = default_tz
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=tz), False


def read(path, default_tz=timezone.utc):
    """Every VEVENT in the file, sorted by start."""
    with open(path, encoding="utf-8") as f:
        lines = _unfold(f.read())
    events, ev = [], None
    for line in lines:
        name, params, value = _split(line)
        if name == "BEGIN" and value.upper() == "VEVENT":
            ev = {"summary": "", "location": "", "description": "", "url": "", "organizer": None,
                  "attendees": [], "categories": [], "created": None, "all_day": False}
        elif name == "END" and value.upper() == "VEVENT" and ev is not None:
            if ev.get("start"):
                ev.setdefault("end", ev["start"])
                events.append(ev)
            ev = None
        elif ev is None:
            continue
        elif name == "UID":
            ev["uid"] = value
        elif name == "SUMMARY":
            ev["summary"] = _unescape(value).strip()
        elif name in ("DTSTART", "DTEND"):
            t, all_day = _when(value, params, default_tz)
            ev["start" if name == "DTSTART" else "end"] = t
            if name == "DTSTART":
                ev["all_day"] = all_day
        elif name == "LOCATION":
            ev["location"] = _unescape(value).strip()
        elif name == "DESCRIPTION":
            ev["description"] = _unescape(value).strip()
        elif name == "URL":
            ev["url"] = value.strip()
        elif name == "CATEGORIES":
            ev["categories"] += [c.strip().upper() for c in value.split(",") if c.strip()]
        elif name == "CREATED":
            ev["created"], _ = _when(value, params, default_tz)
        elif name in ("ORGANIZER", "ATTENDEE"):
            who = {"name": params.get("CN") or value.split(":")[-1].split("@")[0], "email": value.split(":")[-1].lower()}
            if name == "ORGANIZER":
                ev["organizer"] = who
            else:
                ev["attendees"].append(who)
    events.sort(key=lambda e: e["start"])
    return events


def has_link(ev):
    """Whether the event carries a link anywhere a video call link would be."""
    return any(_URL.search(ev.get(k) or "") for k in ("location", "description", "url"))
