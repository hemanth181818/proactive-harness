# How it works

Proactive Harness does two jobs, on two clocks, for one person with a personal assistant or for a team.

- **Watching never stops.** Every watcher runs on its own schedule around the clock, nights, weekends and holidays included. Every reading is recorded, so night readings feed the baselines, the pace curves and the history.
- **Messaging respects people.** A finding made at night is recorded and queued. It reaches a person in their working hours, unless it is urgent.

## The loop

```
watcher -> finding -> owner -> 3 lines -> reply -> action -> follow-up -> outcome -> learning
```

1. **Watcher.** A function or a script runs on its schedule (`every`) and returns findings: the fact, how bad it is (`severity`, `band`), the call ("Do: ..."), and optionally a change a yes would run (`action`). See [watchers.md](watchers.md).
2. **Finding.** The harness records it in the ledger as an event, keyed by kind and entity. The same thing seen again is not news. A thing that got worse is news. A thing that cleared is closed.
3. **Owner.** In a one-person install (`"solo": true`), that is you, for every kind. In a team, the team file maps the kind to one owner, with a backup. Only someone who can act gets it. Technical faults go to the tech owner.
4. **3 lines.** The composer writes what moved, `Why:` and `Do:`. Its checks refuse filler, emoji, internal labels, visible refs and cut-off lines. Daily caps, mutes and two dismissals can turn a ping into one line in the daily summary.
5. **Reply.** People answer in their own words, for example "yes", "later", "why", "haan kar do" or "yes but 10%". When the harness isn't sure, it asks back once. See [replies.md](replies.md).
6. **Action.** A yes on an item with an action goes through the gateway. The gateway checks limits, approvers and hours, previews the change, runs it once, reads it back, writes an audit row, and supports undo. See [gateway.md](gateway.md).
7. **Follow-up.** One day and seven days after an action, the harness reports whether the number got better, stayed the same or got worse. If it got worse, it offers an undo.
8. **Outcome.** Every outcome is stored with the person and the kind.
9. **Lines, in conversation.** Nobody gets a list of thresholds. The defaults apply quietly. Shortly after a ping of a kind, the person may get one plain question about one of its lines ("Is $2,500 with no orders the right point for me to flag an ad, or would you rather I wait longer?"). It's at most one question a day, and never about a kind that hasn't come up. A number or a yes updates the line from the next check.
10. **Learning.** Patterns become proposals, never silent changes. Examples: "you stopped 3 of these under ₹1,900", "you approved 15% each time", "you didn't answer 3 of these in 2 weeks". Each one applies only after the person's yes, and "my rules" or "forget" undoes it.

## The follow-up sequence

### Just you (solo)

In a one-person install there is no backup and no escalation. An unanswered item goes:

1. a reminder: 5 working hours after the message (`remind_after_hours`), or after 2 hours when it is urgent (`unanswered_red_hours`);
2. a nudge: 5 working hours after the reminder, or after 4 hours when it is urgent ("Still waiting on this: ... Shall I keep it in your daily summary?");
3. one line a day in your daily summary;
4. it closes after 3 days without an answer.

Every item gets this sequence in solo mode, with or without a deadline, urgent ones included.

Your own working hours, working days and quiet hours still apply. This is Sam, with working hours 08:00 to 20:00 every day:

```
Thu 08:30  watcher    the dentist booking overlaps the 3 pm call with Asha
Thu 08:30  -> Sam     Your 3 pm call with Asha clashes with your dentist appointment at 3:15 pm today.
                      Why: Both are on Thu 10 Dec; the dentist appointment was added yesterday.
                      Do: Move the dentist appointment to 5 pm.
           (no reply; it is today, so it is urgent)
Thu 10:30  -> Sam     the reminder, as a reply to the first message (2 hours later)
Thu 12:30  -> Sam     Still waiting on this: ... Shall I keep it in your daily summary?
Fri, Sat   summary    one line a day in Sam's daily summary
Sun        closed     3 days without an answer: the item closes
```

If Sam answers at any point ("done", "later", "why", "no"), the sequence stops and the answer is handled as usual. If the clash clears on its own first, the item closes with one line.

The intro and messages talk to you directly: "I'll message you when ...", with no "owner" wording.

### A team

This is a deadline item, an example of stock running out. The owner is Asha, the backup is Owen, and their working hours are 10:00 to 19:00, Monday to Saturday.

```
Tue 15:10  watcher    Tripod Y: 9 days of stock left, the next order lands in 21 days.
Tue 15:10  -> Asha    <@Asha> Tripod Y runs out in 9 days; the next order lands in 21.
                      Why: selling 46 a day, 414 in stock, no order placed since 2 Nov.
                      Do: Order 1,300 units today.
           (no reply)
Wed 11:10  -> Asha    Still open: Tripod Y, now 8 days of stock (was 9). Order 1,300 today?
                      (a reply to the original message, leading with what changed; 5 working hours after the
                      ping: 3h50 on Tue before 19:00, then 1h10 on Wed)
           (no reply)
Wed 16:10  -> Owen    Asha hasn't picked this up: Tripod Y, 8 days of stock left. Can you take it?
           -> Asha    Passed to Owen as well.
                      (the backup: 5 working hours after the reminder, or at once if it turns red)
Thu ...    summaries  one line a day in each person's summary until someone answers or it clears
Mon 11:20  Asha       done
           -> Asha    Noted. I'll check the result tomorrow and in a week.
Tue        watcher    the order shows up in the incoming list: the item resolves, with one closing line if it was still open
```

In a team, items without a deadline are handled differently:

- If unanswered, they get one line in the next summary.
- They expire after 3 days.
- An expiry teaches nothing until 3 happen in 14 days, and then only through a proposal the person says yes to.

Urgent (red) items in a team:

- They are reminded after 2 hours (the team file's `unanswered_red_hours`).
- The backup is tagged after 4 hours.

## Nights, weekends and holidays

| Finding made | Non-urgent | Urgent (red) |
|---|---|---|
| In working hours | sent now | sent now |
| Outside working hours, not quiet | sent now | sent now |
| In quiet hours (night) | queued for the person's next working start | sent now if the person has `red_in_quiet_hours: true` or the watcher marked it `through_quiet` |
| Weekend or holiday | queued for the next working day | as above |

- **Collapse.** If a queued item clears before it is sent, for example spend that settles by 06:00, nothing is sent.
- **Urgent at night runs on the clock.** An urgent item sent at night is reminded on clock hours (2 hours), and in a team passed to the backup on clock hours (4 hours), not working hours. Night-time working hours would otherwise push it to the next afternoon.
- **The ladder only advances in working time.** For non-urgent items, the 5 working hours (`remind_after_hours`) to the reminder and again to the backup count only working time: they skip nights, days off and holidays, and never land in quiet hours.
- **Holidays.** List them as `"holidays": ["2026-12-25", ...]` in the team file or `harness.json` for everyone. A person's own `"holidays"` list adds days for that person. A holiday has no working time. Watchers still run.
- **Writes stay inside their hours.** Every action row has its own hours, for example `07:00-23:30`. An urgent item at 02:00 can ask for approval. Even after a yes, nothing runs until the window opens, and the person gets the steps instead.

### Example night

| Time | What happens |
|---|---|
| 02:00 | Spend is past the urgent line. The owner gets a ping now, with a reminder at 04:00 and the backup at 06:00 if nobody answers. |
| 02:00 | A minor pace drift. It is queued and goes out at 10:00 with the working day. |
| 02:00 | Another drift, back to normal by 06:00. Nothing is sent. |

## Around the clock, and when things break

- **Self-health.** If a watcher fails, times out, or raises `Stale` (its data source went quiet) N times in a row (`health_fail_after`, default 3), the tech owner gets one message (in a one-person install, list yourself in `tech_owners`): "Shop stock check has failed 3 times since 14:00: <error>." When it works again they get one line. If it recovers before that message went out, neither is sent.
- **Heartbeat.** `serve` records a heartbeat every minute. `proactive-harness status` shows the last tick, the last run, failures and last error of each watcher, the outbox queue, and recent errors.
  - Set `heartbeat_url` to have each tick ping a dead-man service (healthchecks.io style). You can also set `heartbeat_url_env` to the name of a secret that holds the URL. Then someone hears when the whole machine is down.
- **Catch-up after downtime.**
  - A watcher whose scheduled time passed while the service was down runs once, right away.
  - Snoozes and follow-ups that came due while it was down go out once, in order. Each person gets them as one numbered message ("While I was offline, these came due: 1. ... 2. ..."). Each number answers like a summary line.
  - Escalations follow the ladder above.
- **Never a flood.** At most 2 messages per person per tick (`max_per_person_per_tick`). The rest wait their turn, in order. Urgent reminders are exempt from this pacing.
