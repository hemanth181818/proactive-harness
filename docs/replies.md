# Replies

People answer in their own words. The harness works out which message a reply is about, what it means, and acts only when it is sure. Code decides; a model can only help read.

## Which message a reply is about

1. The message it replies to (the platform's reply or thread), if any.
2. A number on a digest: "later 2", "why 3", "yes 1" pick that line.
3. Otherwise, the only open item in that DM.
4. With several open and no reply-to: "Which one? Reply to that message." A yes is never guessed between several.

A message that starts by @mentioning the bot is a question for the agent, not a reply.

## What a reply can say

Strict words, always understood:

| Meaning | Words |
|---|---|
| yes | go, yes, y, do it, approve, approved, ok go, go ahead, ship it |
| why | why, details, more, explain |
| no | stop, no, nope, drop, dismiss, ignore, not useful |
| no more of this kind | stop these, stop this kind, mute |
| done | done, did it, done manually, fixed |
| undo | undo, revert, put it back, roll back |
| later | later, later 2h, later 30m, later tomorrow, later mon, later 3d, later next week (also "snooze", "remind me") |

The phrase layer adds plain English and Hinglish, including typos and emoji:

- yes: ok, okay, sure, yep, yeah, fine, sounds good, lgtm, please do, proceed, haan, theek hai, kar do, chalega, a thumbs up;
- no: nah, skip, leave it, not needed, cancel, not this one, nahi, mat karo, rehne do, chhod do;
- done: handled, sorted, taken care, already did, ho gaya, kar diya;
- why: how come, show me the data, source?, kyun, kya data hai;
- later: not now, after lunch (14:30), in the evening (18:00), tomorrow, kal, next week, on monday, let me check, wait, baad mein.

"later" alone snoozes for `later_hours` (default 4) working hours. "tomorrow" and a weekday mean the person's working start. Snoozes never land in quiet hours.

### A yes with a change

"yes but 10%", "ok do 15% instead", "cut it to 6", "send 500 not 667" approve the proposed change with a different size. The gateway checks its limits on the changed action. A number with no yes ("10% maybe?") is treated as a probable change and asked back first.

Amounts are read with or without a symbol: `$`, `€`, `£`, `₹`, `rs`, `inr`, `usd` or `eur` ("cut it to $6", "set it to 2500").

## Asking back when unsure

Every reading has a confidence. Strict words and clear phrases act at once. Anything under 0.85 gets one question before anything happens:

```
Pause the ad for today? yes / no
Snooze this till Tue 10:00? yes / no
```

A clear yes then runs exactly what was asked. A no answers "Ok, leaving it." Anything else does nothing.

## What the harness answers

| Reply | Answer |
|---|---|
| yes, no action attached | "Over to you, Mina:" and the steps |
| yes, with an action | the gateway runs it or hands over steps ([gateway.md](gateway.md)) |
| why | the evidence lines, plus up to two notes from other agents |
| no | "Ok, dropped." The first time for an item it also asks "What should I watch instead, or what was off?" and records the answer. |
| no, with a reason ("no, too small") | "Ok, dropped. Noted why." The reason is kept for learning. |
| stop these | "Ok, no more ... pings for you. Reply undo stop to bring them back." |
| done | "Noted. I'll check the result tomorrow and in a week." |
| later | "Ok, back on this Tue 10:00." A red item snoozed twice is passed to the backup. |
| undo | puts the last change back, if it can |

Two "no" answers on a kind within 14 days turn that person's later pings of the kind into digest lines.

## Calibration replies

With `calibrate` on, each person who owns a kind of finding (in a one-person install, you) gets one DM listing their lines:

```
Mina, confirm the lines I'll ping you on. Ones marked (my guess) are mine; the rest are team rules:
1. Ad spend with 0 orders today: $50+ spent today, 0 orders (my guess) · urgent over $150 (my guess)
All fine, or anything to change?
```

Accepted answers include:

- "ok", "all good", "fine", "looks good", "no changes", "sab theek hai": confirm every line as it is;
- "1 ok": confirm item 1;
- "1 75", "1 red 200", "change 1 to 75": by item number, and by the key's `word` when an item has several lines;
- "spend line 75": by alias;
- plain words: "make the urgent line 200", "fine but warn me at 75". The words in each key's `syn` and `name` point the reply at a line.

When the reading is a guess, it asks back once: "Change the urgent line to $200? yes / no". On a clear yes it saves and answers "Saved: urgent line at $200, from the next check." Otherwise it keeps the line: "Kept the urgent line at $150." The next watcher run uses the new values.

## Requests outside the lines

A reply that asks for something none of the lines covers is never put on the nearest line:

- "also watch returns", "can you track refunds", "what about returns?";
- "send these at 9 am";
- a reply that names a metric none of the person's lines is about ("warn me when returns go above 5%").

The harness asks once: "You want me to also watch returns? I don't track that yet. Should I add it?" On yes it opens an interview for that watch and asks how often to check it. The agent carries the interview on with the interview tools ([agents-any.md](agents-any.md)). A change and a request in the same reply are confirmed together.

## Learned rules

The harness proposes rules from replies, once a day:

- a kind the person lets go (3 or more unanswered or dismissed in 14 days, none acted on): "You didn't answer 3 reorder pings in 2 weeks. Want them in your daily summary instead?";
- a line with `learn: min` that the person keeps dismissing below (3 or more times, nothing acted on under it) is proposed higher: "You stopped 3 no-order spend pings under $80. Want $80 as your line?";
- after 3 approvals with a size ("yes 20%"), the median is noted as the size they usually approve. It is active at once, without a yes: a watcher can read it (`learn.size`) to size its next suggestion, and the person still approves each change. It is listed in "my rules" and "forget" removes it.

A proposal changes nothing until the person says yes to it. Replies:

- "my rules", "what have you learned about me": the numbered list;
- "forget 2", "forget that", "stop doing that": remove one;
- "summary <name>": accept a proposal to move that kind to the digest.

Monday's digest carries up to three "Learned:" lines.

## Stop all

Anyone in `stop_all_by` can DM "stop all" (or "stop everything", "stop all changes") to any agent: "Done: every change is off. Nothing runs until writes are switched back on."

## The optional model

When the phrase layer cannot read a reply and an item is open, the harness can make one bounded call to your agent's model. Set `classifier` in `harness.json`:

```json
"classifier": {"command": ["my-agent", "ask", "--profile", "{agent}"], "timeout": 30}
```

The command gets a short prompt on stdin with the reply (up to 400 characters) and the suggested change, and must print one line of JSON:

```json
{"intent": "approve", "change": null, "confidence": 0.8}
```

`intent` is `approve`, `approve_with_change`, `snooze`, `question`, `decline`, `done`, `undo` or `other`. `change` is null or `{"pct"}`, `{"to"}` or `{"qty"}`. For calibration replies the same command gets a list of the person's lines and answers `{"line", "value", "request", "confidence"}`.

Rules that hold whatever the model says:

- a failure, a timeout or anything that is not that JSON means "not understood", and nothing happens;
- a model's yes or undo is always asked back once;
- a model's reading of a calibration reply is always asked back once;
- the text people receive is always written by the composer, never by the model.
