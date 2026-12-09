# Example: personal deliveries

One person, a few parcels on the way. The assistant tells Sam when a parcel has stopped moving, or is past the date it was promised for.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/personal-deliveries/harness.json watch --dry
```

The sample tracking finds two things, for example:

```
Parcel: your desk lamp is 2 days late; it was promised for Tue 8 Dec.
Why: The last update, yesterday at 6:10 pm, says: Delivery attempted, no access to building.
Do: Book a redelivery with Example Freight.
```

```
Parcel: your winter boots parcel has had no tracking update for 5 days.
Why: The last scan, on Sat 5 Dec, says: Arrived at sorting center, Lakeside hub; it is promised for Fri 11 Dec (line not yet confirmed by you).
Do: Ask shop.example.com to open a trace with Example Post.
```

## How it works

- `data/tracking.json` is a sample of tracking events, one parcel per entry: item, seller, carrier, promised date, link, and events (`at`, `status`, `place`). `tracking_export.py` is a read-only `python` source that reads it.
- `watchers/delivery_checks.py` has two watchers. Delivered parcels are skipped.
  - `delivery.stuck`: no tracking update for `stuck_days` (3) or more. At twice that it is urgent.
  - `delivery.late`: past its promised date and still moving. A failed delivery attempt gets "book a redelivery"; anything else gets "ask the seller for a new date or a refund". 5 or more days late is urgent.
  - A parcel is reported once: stuck wins over late.
- Each finding carries the tracking link in `attach`, shown with the message.
- "Now" is fixed by `as_of` on the `tracking` source in `harness.json`, so the sample gives the same answer every day. Remove `as_of` in a real install.

## Just you

`harness.json` has `"solo": true` and `team.json` has one person, Sam, with no manager and no `escalate_to`. An unanswered item gets 3 reminders (the first 5 working hours after the message (`remind_after_hours`), the second at the start of the next working day, the third 5 working hours after that; when urgent, every 2 hours on the clock), then one nudge in place of a manager (after 1 reminder when urgent), one line a day in the daily summary, and closes after 3 days without an answer. When the parcel arrives or moves again, the item closes, with one closing line if Sam had not answered it.

## A yes hands over steps

There is no carrier or shop adapter, so the findings carry no gateway action. A yes gets Sam the steps ("Open your order at shop.example.com and contact them. Give them the tracking number ..."). `actions.json` has one row, `delivery.trace.request`, at `via: steps`, and the `writes` switch is off.

## Use your own parcels

Fill the tracking file from where your tracking lives: a carrier's tracking API read with a key passed by name (`ctx.secret("CARRIER_API_KEY")`), or the shipping emails in a mail export (see `examples/personal-inbox`). Nothing here signs in anywhere or changes a delivery.

The chat is Telegram here and the install is in shadow mode. See [docs/agents-personal.md](../../docs/agents-personal.md).
