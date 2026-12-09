# Example: personal bills and charges

One person, one bank export. The assistant tells Sam when a monthly bill or subscription is due in a few days, and when a charge is far over the usual amount for that merchant.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/personal-bills/harness.json watch --dry
```

The sample export finds three things, for example:

```
Bill: your Starlight TV subscription of $17.99 renews in 2 days, on Sat 12 Dec.
Why: It charged on the 12th in each of the last 3 months, the same amount each time.
Do: Cancel Starlight TV before Sat 12 Dec if you no longer use it.
```

```
Card charge: Pinecone Power charged $214.60 on Tue 8 Dec, 2.6 times your usual $82.10.
Why: The 3 charges before it were $79.40 to $85.20 (line not yet confirmed by you).
Do: Check the Pinecone Power statement and dispute the charge if it is wrong.
```

## How it works

- `data/bank.csv` is a sample bank export: `date,description,merchant,category,amount`, with money out as a negative amount. `bank_export.py` is a read-only `python` source that reads it. Banks name their columns differently; map them in `COLUMNS`.
- `watchers/bill_checks.py` has two watchers:
  - `bills.due`: a merchant with 3 or more charges, 26 to 35 days apart, each within 20% of the median amount, is due again one month after its last charge. It counts when that date is within `due_days` (5). A subscription (category `subscription`) gets "renews" and a cancel call; any other bill gets "is due" and a call to keep the money free. Due today or tomorrow is urgent.
  - `bills.unusual`: a charge in the last 7 days is at least `unusual_x` (1.5) times the median of that merchant's earlier charges, and at least `min_extra` ($10) more. It needs 3 earlier charges to know what usual is. At twice `unusual_x` it is urgent.
- The lines are in `thresholds.json`, marked "proposed". `unusual_x` has `learn: min`: if Sam keeps dismissing small ones, the harness proposes a higher line, and changes it only after Sam's yes.
- "Now" is fixed by `as_of` on the `bank` source in `harness.json`, so the sample gives the same answer every day. Remove `as_of` in a real install.

## Just you

`harness.json` has `"solo": true` and `team.json` has one person, Sam, with no manager and no `escalate_to`. A bill that is due is a deadline item: unanswered, it gets 3 reminders (the first 5 working hours after the message (`remind_after_hours`), the second at the start of the next working day, the third 5 working hours after that; when urgent, every 2 hours on the clock), then one nudge in place of a manager (after 1 reminder when urgent), one line a day in the daily summary, and closes after 3 days without an answer. An unusual charge has no deadline: unless it is urgent, it gets one line in the next summary and expires after 3 days. Sam's own working hours and quiet hours apply.

## A yes hands over steps

There is no bank adapter, and the harness never moves money. The findings carry no gateway action, so a yes gets Sam the steps ("Open your Starlight TV account settings. Cancel the plan before 12 Dec. ..."). `actions.json` has two rows, `bills.subscription.cancel` and `bills.charge.dispute`, both at `via: steps`, and the `writes` switch is off.

## Use your own bank export

- Download your bank's CSV export into `data/` (by hand each week, or with a scheduled download) and point `path` at it. Nothing here logs in to a bank.
- If your bank has a read-only API, replace `call` with your own reader and pass its token by name with `ctx.secret("BANK_API_TOKEN")`. The value lives in `secrets.env` only.

The chat is WhatsApp here (`phone_number_id` and `chat_id` are placeholders) and the install is in shadow mode. See [docs/agents-personal.md](../../docs/agents-personal.md).
