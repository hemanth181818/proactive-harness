# Shadow mode

Shadow mode is a full test run with real data and one recipient: you. In a one-person install (`"solo": true`) you are also the only real recipient, so shadow mode only adds the test label and keeps any routing mistake from reaching anyone else. `init` turns it on by writing your chat id to `shadow_to` in `harness.json`.

```json
"shadow_to": "100000000000000001"
```

## What happens

- Every message the harness would send (pings, follow-ups, digests, intros, calibration DMs, answers to replies) goes to the `shadow_to` DM only.
- Each message starts with a label line saying who it was for:

  ```
  [test → would DM Mina]
  @Mina The Meta ad Gift Guide Video 2 spent $214 today with 0 orders.
  Why: It got 388 clicks; your line is $50 spent with no order.
  Do: Pause the ad for today.
  ```

  For an agent that posts in a channel, the label says `[test → would go to Mina in <#channel>]`.
- Nobody is notified by a tag, including the person named in it.
- A send guard wraps the chat adapter. Any attempt to message anyone else, post in another channel or start a thread raises an error, so a routing bug cannot reach a real person.
- Interviews are off, whatever `interviews` says.
- `selftest --send` works only in shadow mode.

## Testing replies

Reply in the shadow DM as if you were the person it was for. The harness reads that DM and acts on your replies the same way it would on theirs, and prefixes its answers with `[test reply]`.

- Approvals are checked against you, the shadow user. To test the gateway path, give yourself `approves` in the team file (for example `{"*": {}}`) and add your name to the row's `approvers`.
- Writes stay behind the same two locks ([gateway.md](gateway.md)).
- For calibration DMs meant for several people, reply to the calibration message itself, or start with the person's name: "Mina: fine". "rules Mina" shows Mina's learned rules.
- The first time the harness reads the shadow DM it only marks where to start, so old messages in that DM are never treated as replies.

## What carries over to going live

Shadow mode uses the real ledger, so some test state stays:

- Intros are recorded separately for shadow mode. Going live still introduces each agent to each real person.
- Calibration DMs are recorded once per person and agent, with no shadow flag. A calibration you answered in the test counts as answered, and its values are saved as that person's confirmed lines. The real person will not get their calibration DM after going live.
- Open items from the test stay open, and their follow-ups continue after going live.

If you want the real owners to start clean, start the live run with a fresh ledger. See [going-live.md](going-live.md).
