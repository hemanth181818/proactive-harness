"""Personal inbox: an email from someone on your VIP list has waited vip_hours or more for your reply.

A thread counts when its newest message is from a VIP (not from you) and nothing from you follows it. The wait is
measured from the first of their messages you have not answered. It is urgent past red_hours.

The VIP list and your own address are on the source in harness.json. "Now" is the source's "as_of" when it is set,
so the sample gives the same answer every day. Remove "as_of" in a real install. These findings carry no gateway
action: the harness never sends email for you, so a yes hands over the steps.
"""
import re
from datetime import datetime, timedelta

from proactive_harness.sdk import Finding, day, short, unconfirmed, watcher, why
from proactive_harness.timeutil import tz_of

SOURCE = "inbox"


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


def waited(hours):
    return f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"


def _rows(ctx, src):
    fmt = src.get("format", "json")
    if fmt == "imap":  # credentials by NAME only, from secrets.env or the environment; never printed
        return ctx.source(SOURCE, fmt="imap", me=src.get("me", ""), host=src["host"],
                          user=ctx.secret(src.get("user_env", "IMAP_USER")),
                          password=ctx.secret(src.get("password_env", "IMAP_PASSWORD")),
                          folders=tuple(src.get("folders") or ("INBOX", "Sent")))
    return ctx.source(SOURCE, ctx.cfg._p(src["path"]), fmt=fmt, me=src.get("me", ""))


@watcher("inbox.vip_waiting", agent="assistant", every="0 8-20 * * *")
def vip_waiting(ctx):
    src = ctx.cfg.raw["sources"][SOURCE]
    tz = tz_of(ctx.cfg.raw.get("tz"))
    now = (datetime.fromisoformat(src["as_of"]) if src.get("as_of") else ctx.now).astimezone(tz)
    me = (src.get("me") or "").lower()
    vips = {v.lower() for v in src.get("vips") or []}
    limit, red_after = ctx.T("vip_hours", 4), ctx.T("red_hours", 24)
    guess = unconfirmed(ctx.cfg, "inbox.vip_waiting", "vip_hours")
    threads = {}
    for r in _rows(ctx, src):
        threads.setdefault(r["thread"], []).append(r)
    out = []
    for tid, msgs in threads.items():
        msgs.sort(key=lambda r: r["at"])
        last = msgs[-1]
        if last["folder"] == "sent" or last["from"] == me or last["from"] not in vips:
            continue
        mine = [i for i, m in enumerate(msgs) if m["folder"] == "sent" or m["from"] == me]
        theirs = msgs[(mine[-1] + 1) if mine else 0:]
        first = theirs[0]
        hours = (now - first["at"].astimezone(tz)).total_seconds() / 3600
        if hours < limit:
            continue
        name = short(last["from_name"], 30)
        subject = short(re.sub(r"^(re|fwd?):\s*", "", first["subject"], flags=re.I), 50)
        red = hours >= red_after
        times = "once" if len(theirs) == 1 else "twice" if len(theirs) == 2 else f"{len(theirs)} times"
        out.append(Finding(
            kind="inbox.vip_waiting", entity=f"thread:{tid}",
            severity="red" if red else "amber", band="long_wait" if red else "waiting", band_rank=2 if red else 1,
            summary=f"{name}: \"{subject}\" unanswered for {waited(hours)}",
            what=f"Email from {name}: \"{subject}\" has waited {waited(hours)} for your reply.",
            why=why(f"{name} wrote {times} in this thread, last {when(last['at'].astimezone(tz), now)}, "
                    f"and is on your VIP list", guess),
            do=f"Reply to {name} today, even with a one-line holding answer",
            metric="hours_unanswered", value=round(hours, 1), direction="up_bad",
            evidence="\n".join(f"{when(m['at'].astimezone(tz), now)}: {short(m['from_name'], 20)}, {short(m['subject'], 50)}."
                               for m in msgs[-4:]),
            steps=f"Open the thread \"{subject}\" in your mail.\nReply to {name}, or say when you will.",
            line=f"Email from {name}: \"{subject}\" waiting {waited(hours)}. Reply today.",
            deadline=True,
            remind=f"Email from {name}, \"{subject}\", is still waiting, now {waited(hours)}. Reply today?",
            closed=f"Closed: email from {name}, you replied about \"{subject}\".",
            tv={"vip_hours": round(hours, 1)},
        ))
    out.sort(key=lambda f: -f.value)
    return out
