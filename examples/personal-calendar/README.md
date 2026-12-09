# Example: a personal calendar

One person, one calendar. The assistant tells Sam about a clash, a flight with no time to get to the airport, and a meeting about to start with no video link.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/personal-calendar/harness.json watch --dry
```

The sample calendar finds three things, for example:

```
Calendar: your 3 pm call with Asha clashes with your dentist appointment at 3:15 pm today.
Why: Both are on Thu 10 Dec; the dentist appointment was added yesterday.
Do: Move the dentist appointment to 5 pm.
```

```
Calendar: your 10 am weekly sync with Mina starts in 90 minutes and has no video link.
Why: The invite says Video call, with no link in it; Mina sent the invite.
Do: Ask Mina to add the video link.
```

## How it works

- `data/calendar.ics` is a sample calendar export. `calendar_export.py` is a read-only `python` source that reads it (`SUMMARY`, `DTSTART`/`DTEND` with `TZID`, `LOCATION`, `DESCRIPTION`, `ORGANIZER`, `ATTENDEE`, `CATEGORIES`, `CREATED`). All-day events are skipped.
- `watchers/calendar_checks.py` has three watchers:
  - `calendar.clash`: two timed events overlap in the next `days_ahead` days (7). The newer booking is the one to move, to the first free slot of the same length later that day, before 20:00. A clash today is urgent.
  - `calendar.flight_buffer`: a flight (category `FLIGHT`, or a title starting "Flight") in the next 7 days has something in the calendar inside `buffer_minutes` (150) before it, or nothing booked to get to the airport (a title with ride, taxi, cab, train to, shuttle and similar).
  - `calendar.no_link`: a meeting with other people starts within `soon_minutes` (120), says it is a video call or has no place, and has no link in its place, description or URL.
- The lines are in `thresholds.json`, marked "proposed". Sam confirms or changes them in plain words after going live ("make the buffer 120").
- "Now" is fixed by `as_of` on the `calendar` source in `harness.json`, so the sample gives the same answer every day. Remove `as_of` in a real install and the watcher uses the time of each run.

## Just you

`harness.json` has `"solo": true` and `team.json` has one person, Sam, with no manager and no `escalate_to`. Nothing is ever passed to anyone else. An unanswered item gets 3 reminders (the first 5 working hours after the message (`remind_after_hours`), the second at the start of the next working day, the third 5 working hours after that; when urgent, every 2 hours on the clock), then one nudge in place of a manager (after 1 reminder when urgent), one line a day in the daily summary, and closes after 3 days without an answer. Sam's own working hours and quiet hours apply.

## A yes hands over steps

There is no calendar adapter, so the findings carry no gateway action. A yes gets Sam the steps ("Open your calendar on Thu 10 Dec. Move the dentist appointment to 5 pm. ..."), and Sam makes the change. `actions.json` has one row, `calendar.event.move`, at `via: steps`, and the `writes` switch is off.

## Use your own calendar

- Most calendar apps can publish a private `.ics` address. Download it on a schedule into `data/` and point `path` at it, or replace `call` with your own reader of a calendar API that uses a read-only scope.
- Pass any token by name: `ctx.secret("CALENDAR_TOKEN")`, with the value in `secrets.env`. Never put a value in `harness.json`.
- Set `me` on the source to your own address, so the assistant knows which invites you sent.

The chat is Telegram here and the install is in shadow mode. See [docs/agents-personal.md](../../docs/agents-personal.md) for plugging in your own assistant.
