# Going live

Go live after a shadow test you are happy with. Writes stay off when you go live; opening them is a separate step.

## 1. Run the shadow test

Let `serve` run in shadow mode for a few days of real data ([shadow-mode.md](shadow-mode.md)). For each message, check:

- it went to the right person (the label line);
- the three lines are right and the numbers match the source;
- the reply you would expect from that person gets the right answer.

Fix watchers and thresholds until a day's messages look right. `proactive-harness watch --dry` shows what a run would send without recording it.

## 2. Check the people and the platform

- Every `chat_id` in the team file is the real person's id, with the right `tz`, `working_hours`, `quiet_hours`, `daily_cap` and, in a team, `backup`. In a one-person install (`"solo": true`) there is one person and no backup.
- Every person can be messaged by the bot: on Discord they share a server with it and allow DMs; on Telegram they pressed Start; on Slack the app's Messages tab is on; on WhatsApp the template is approved.
- `tech_owners`, `dm_fallback_to` and `stop_all_by` name the right people.
- `proactive-harness selftest` passes.

## 3. Decide what to keep from the test

Stop `serve` first.

- **Start clean (recommended).** Move `ledger.db` (and `ledger.db-wal`, `ledger.db-shm`) and the `state/` folder aside. The live run starts with an empty ledger: every person gets their intro and calibration DM, and the first watcher run baselines again. Lines you confirmed during the test are not kept.
- **Keep the ledger.** Test history stays. Calibrations answered in the test count as answered for the real people, so they will not get a calibration DM, and open test items carry on. Intros are still sent.

## 4. Remove shadow_to

In `harness.json`, delete the `"shadow_to"` line (or set it to `null`). Set `"interviews": true` if you want each agent to interview its people about personal watches.

## 5. Start

```
proactive-harness serve
```

or restart the service. On the first tick each person gets one intro DM per agent, before anything else:

```
Marketing here. I'll DM you about Meta and Google ad spend when something needs you, in 3 lines.
Have a great day.
```

In a one-person install the intro talks to you directly ("I'll message you when ..."), with no "owner" wording, and `shadow_to` was already your own id, so going live only removes the test label.

Then pings as watchers find things. There is no list of lines to confirm: each line comes up as one plain question at a natural moment. The first time several pings are open at once and the person answers without replying to one, they get the tip: "Reply to the one you mean and I'll take it from there."

## 6. Watch the first days

- `proactive-harness status` shows event counts and messages waiting.
- `logs/harness.log` has one line per run or tick with a send or a reply.
- A DM that could not be delivered goes to `dm_fallback_to` with the reason.

## Going back

- Put `shadow_to` back and restart: everything goes to you again.
- `proactive-harness kill all` stops every message and write at once. `kill all --on` turns them back on.

## Later: turning on writes

Only after the live run is steady. One action type at a time: test it with validate-only and `only_ref`, then open both locks ([gateway.md](gateway.md)).
