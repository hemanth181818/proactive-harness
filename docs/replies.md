# Replies

People answer in their own words. The harness works out which message a reply is about, what it means, and acts only when it is sure. Code decides; a model can only help read.

## Which message a reply is about

No message ever teaches reply syntax. Replies are read by meaning:

1. The items a reply can be about: the message it replies to (the platform's reply or thread), if any; for a digest, every line in it. Otherwise, every open item in that DM.
2. An acknowledgement ("sure, will check and take care", "on it", "haan dono dekh leta hoon") covers every item in the message. The reminders stop, the watching goes on, each item gets one closing line when it clears, and one still open two days later is raised once more. A stale-data item answers "Thanks. I'll tell you when it's updating again."; anything else "Thanks. I'll keep watching and tell you when it clears." (`stale_kinds` in `harness.json` adds kinds to the first group).
3. A reply aimed at one item is matched by its words: "both", "all", "dono" mean all of them; "the first one", "the last one" pick by position; "the PO one later" picks the item whose name has words no other item has, and the rest of the reply ("later") is the request. If the words don't settle it and a `classifier` is set, the agent's model gets one bounded call with the item names (below).
4. Only if it is still unclear is the person asked back once, naming the items: "The Marketplace B sales one, the Marketplace B POs one, or both?" Their answer ("both", "the sales one") applies the earlier request. A yes is never guessed between several.
5. A message the harness can't place is left for the agent to answer as a normal message; the harness never replies with a lesson in how to reply.

"Did you do it?" (also "kar diya?", "ho gaya kya?") is answered from the action ledger: what ran for that item and when, or "No, I haven't changed anything; I only change things after your yes."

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
Pause the ad for today?
Snooze this till Tue 10:00?
```

Questions end with "?" only; they never spell out the possible answers.

A clear yes then runs exactly what was asked. A no answers "Ok, leaving it." Anything else does nothing.

## What the harness answers

| Reply | Answer |
|---|---|
| yes, no action attached | "Over to you, Mina:" and the steps |
| yes, with an action | the gateway runs it or hands over steps ([gateway.md](gateway.md)) |
| why | the evidence lines, plus up to two notes from other agents |
| no | "Ok, dropped." The first time for an item it also asks "What should I watch instead, or what was off?" and records the answer. |
| no, with a reason ("no, too small") | "Ok, dropped. Noted why." The reason is kept for learning. |
| stop these | "Ok, no more ... pings for you. Tell me any time if you want them back." |
| an acknowledgement | "Thanks. I'll keep watching and tell you when it clears." (for stale data: "... when it's updating again.") |
| done | "Noted. I'll check the result tomorrow and in a week." |
| later | "Ok, back on this Tue 10:00." A red item snoozed twice goes to the owner's manager: "This one is red and Asha has snoozed it twice. Can you take it or nudge Asha?" |
| undo | puts the last change back, if it can |

Two "no" answers on a kind within 14 days turn that person's later pings of the kind into digest lines.

## Answers to a line question

There is no calibration DM. A line comes up one plain question at a time (see [how-it-works.md](how-it-works.md)), for example:

```
Should I flag a losing campaign once it has spent $1,000 in a week, or would you rather I wait longer?
```

The answer can be:
- a number ("make it 1500", "2k"): it becomes the line from the next check, and the harness says "Saved: ...";
- a yes ("that's fine"): the line is kept and never asked again;
- a no with no number: it asks once what would suit better.

Anything else goes through the normal reply handling. Lines can still be changed any time in plain words ("make the spend alert 50k"), with the same out-of-scope and confirm-back rules as before.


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

`intent` is `approve`, `approve_with_change`, `snooze`, `question`, `decline`, `done`, `undo` or `other`. `change` is null or `{"pct"}`, `{"to"}` or `{"qty"}`. For calibration replies the same command gets a list of the person's lines and answers `{"line", "value", "request", "confidence"}`. To tell which item a reply means, it gets the numbered item names and answers `{"items": ["2"] | "all" | null, "confidence"}`; under 0.7 the person is asked back instead.

Rules that hold whatever the model says:

- a failure, a timeout or anything that is not that JSON means "not understood", and nothing happens;
- a model's yes or undo is always asked back once;
- a model's reading of a calibration reply is always asked back once;
- a model only says which item a reply means; what the reply asks for is still read by the phrase layer;
- the text people receive is always written by the composer, never by the model.
