# Going live

Go live after a shadow test you are happy with. Writes stay off when you go live; opening them is a separate step.

## 1. Run the shadow test

Let `serve` run in shadow mode for a few days of real data ([shadow-mode.md](shadow-mode.md)). For each message, check:

- it went to the right person (the label line);
- the three lines are right and the numbers match the source;
- the reply you would expect from that person gets the right answer.

Fix watchers and thresholds until a day's messages look right. `proactive-harness watch --dry` shows what a run would send without recording it.

## 2. Check the people and the platform

- Every `chat_id` in the team file is the real person's id, with the right `tz`, `working_hours`, `quiet_hours`, `daily_cap` and, in a team, `manager` (who is looped in after 3 unanswered reminders; leave it out for the person at the top, whose unanswered items stay in their own daily summary). Add `short` where a manager should hear a person's area in plainer words. In a one-person install (`"solo": true`) there is one person and no manager.
- Every person can be messaged by the bot: on Discord they share a server with it and allow DMs; on Telegram they pressed Start; on Slack the app's Messages tab is on; on WhatsApp the template is approved.
- `tech_owners`, `dm_fallback_to` and `stop_all_by` name the right people.
- `proactive-harness selftest` passes.

## 3. Decide what to keep from the test

Stop `serve` first.

- **Start clean (recommended).** Move `ledger.db` (and `ledger.db-wal`, `ledger.db-shm`) and the `state/` folder aside. The live run starts with an empty ledger: every person gets their intro and calibration DM, and the first watcher run baselines again. Lines you confirmed during the test are not kept.
- **Keep the ledger.** Test history stays. Calibrations answered in the test count as answered for the real people, so they will not get a calibration DM, and open test items carry on. Intros are still sent.

## 4. Start dated items fresh

Watchers that report on dated records (requests, approvals, due dates, POs, ETAs; see [watchers.md](watchers.md#dated-findings-and-the-lookback)) only alert on records from the last 72 hours (`lookback_hours`), or from `watch_from` if you set an explicit date in `harness.json`. Fix that point for the live run:

```
proactive-harness go-live
```

It stores `watch_from` in the ledger (your `watch_from`, else now minus `lookback_hours`), drops open items that came from dated findings, with their unsent messages, and clears those kinds' baselines so they start again. Items about state (stock cover, today's spend, data freshness) are kept. It prints what it did:

```
{"watch_from": "2026-12-06T10:00:00+00:00", "dropped": 4, "state_cleared": ["creators.ship_pending"]}
```

## 5. Remove shadow_to

In `harness.json`, delete the `"shadow_to"` line (or set it to `null`). Set `"interviews": true` if you want each agent to interview its people about personal watches.

## 6. Start

```
proactive-harness serve
```

or restart the service. On the first tick each person gets their intro, before anything else. Each agent that has something of theirs introduces itself; a person's written `intro` in the team file replaces that with one intro, from that agent only:

```
Hi Mina, Marketing here. I'll keep an eye on Meta and Google ad spend and message you when something there needs you. Have a great day.
```

A manager's line about their team goes in one intro only, from the agent that covers most of their people's areas. Someone who only manages there gets just that line:

```
Hi Sam, Marketing here. If Leo or Mina haven't picked something up after a few reminders, I'll let you know. Talk soon.
```

After the intro, messages to one person are spaced at least `min_gap_minutes` (25) apart, except urgent ones and direct answers.

In a one-person install the intro talks to you directly ("I'll message you when ..."), with no "owner" wording, and `shadow_to` was already your own id, so going live only removes the test label.

Then pings as watchers find things. There is no list of lines to confirm: each line comes up as one plain question at a natural moment. The first time several pings are open at once and the person answers without replying to one, they get the tip: "Reply to the one you mean and I'll take it from there."

## 7. Watch the first days

- `proactive-harness status` shows event counts and messages waiting.
- `logs/harness.log` has one line per run or tick with a send or a reply.
- A DM that could not be delivered goes to `dm_fallback_to` with the reason.

## Going back

- Put `shadow_to` back and restart: everything goes to you again.
- `proactive-harness kill all` stops every message and write at once. `kill all --on` turns them back on.

## Later: turning on writes

Only after the live run is steady. One action type at a time: test it with validate-only and `only_ref`, then open both locks ([gateway.md](gateway.md)).
