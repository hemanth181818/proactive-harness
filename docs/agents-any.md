# Connect any agent

The harness runs on its own (`proactive-harness serve`). An agent does not have to do anything for watchers, pings, follow-ups and replies to work. Connect an agent when you want it to:

- report things it notices (`add_event`), and write or veto the message for an event (`submit`);
- propose a change someone asked for in chat, for that person's yes (`propose_action`);
- answer people's DMs about the harness's alerts and summaries, with the harness's facts (`context`), recording what they decide (`update`) and running the changes they approve through the gateway (`act`);
- answer "what have you learned about me" (`my_rules`).

Every tool is scoped to one agent: an agent cannot submit for another agent's event.

## MCP

```
proactive-harness --config /path/to/harness.json mcp --agent marketing
```

It speaks MCP over stdio (JSON-RPC 2.0, protocol `2025-06-18`). A typical client entry:

```json
{
  "mcpServers": {
    "proactive-harness": {
      "command": "proactive-harness",
      "args": ["--config", "/path/to/harness.json", "mcp", "--agent", "marketing"]
    }
  }
}
```

`python3 -m proactive_harness.mcp_server --config /path/to/harness.json --agent marketing` is the same server.

### Tools

| Tool | Arguments | What it does |
|---|---|---|
| `pending_events` | | events waiting for a decision, this agent's only |
| `event` | `ref` | one event: facts, other agents' notes, status |
| `add_event` | `kind`, `entity`, `severity` (`red`, `amber`, `green`, `info`), `band`, `summary`; optional `metric`, `value`, `direction` (`down_bad`, `up_bad`) | record a fact the agent saw. The owner comes from the team file. |
| `submit` | `ref`, `decision` (`ping`, `digest`, `drop`); optional `what`, `why`, `do`, `action`, `evidence`, `steps` | the decision on an event. The composer checks it; `{"ok": false, "problems": [...]}` means fix each problem and call again. |
| `propose_action` | `action` (`{type, label, params}`), `approver`, `reason`; optional `steps` | a change someone asked for. The harness sends the preview to the approver, checks the limits, and runs it only on their yes. The type must be in `actions.json`. |
| `context` | `person` (team name or chat id) or `message_id` | what the harness sent this person lately and each open item of theirs: numbers, why it fired, the proposed change, who or what created it, whether anything ran (with times), follow-up state, the lines in use |
| `update` | `ref`, `kind`; optional `person`/`message_id`, `until`, `key`, `value`, `note` | record what the person said or decided, in any words: acknowledged, snooze (with `until`), dismissed, done, a new line (`key`, `value`), or anything else as a note |
| `act` | `ref`; optional `person`/`message_id`, `change` ("10%", "to 6"), `undo`, `validate_only` | run, check (`validate_only`) or undo the item's change through the gateway, which keeps its limits, approvers, read-back, audit, undo and stop all |
| `recent_pings` | | this agent's 30 most recent pings, with status |
| `team` | | the team file as data |
| `my_rules` | `person` | what the harness learned for that person, numbered |
| `is_harness_message` | `text`, `message_id` | whether a quoted message is one the harness sent; if so, call `context` to see the item |
| `interview_answer` | `person`, `field`, `value` | onboarding interview: record an answer, returns the next `say` |
| `interview_state` | `person` | where an interview stands |
| `interview_confirm` | `person` | save the interviewed watch |
| `save_watch` | `person`, `what`, `cadence`, `bad`; optional `good`, `then_do` | save a personal watch ("watch X") |
| `stop_watch` | `person`, `what` | stop one |
| `list_watches` | optional `person` | active watches |
| `watch_checked` | `watch_id` | mark a personal watch as checked |

Personal watches are checked by the agent: when one is due, the agent looks at the data, calls `add_event` with kind `watch.<id>` if the condition holds, then `watch_checked`. `proactive-harness precheck --agent A` prints `{"wakeAgent": true, "context": {...}}` only when there are pending events or due watches, so a scheduler can wake the agent only when needed.

## HTTP

For agents without MCP:

```
proactive-harness --config /path/to/harness.json http --port 8787
```

or together with the service: `proactive-harness serve --http 8787`. It binds to `127.0.0.1` (`http_host` changes that). Every route except `/health` and the WhatsApp webhook needs `Authorization: Bearer <token>`, where the token is the secret named by `http_token_env` (default `PROACTIVE_HARNESS_HTTP_TOKEN`). With no token set, every call gets 401.

| Method and path | Body or query | Returns |
|---|---|---|
| `GET /health` | | `{"ok": true, "name", "version"}` |
| `GET /pending?agent=A` | | the agent's pending events |
| `POST /events` | `{"agent", "kind", "entity", "severity", "band", "summary", ...}` | same as `add_event` |
| `POST /submit` | `{"agent", "ref", "decision", "what", "why", "do", ...}` | same as `submit` |
| `POST /context` | `{"agent", "person"}` or `{"agent", "message_id"}` | same as `context` |
| `POST /update` | `{"agent", "ref", "kind", ...}` | same as `update` |
| `POST /act` | `{"agent", "ref", "change", "validate_only", "undo"}` | same as `act` |
| `POST /call/<tool>` | `{"agent", ...arguments}` | any MCP tool by name |
| `GET`, `POST /whatsapp/webhook` | | see [chat-whatsapp.md](chat-whatsapp.md) |

Errors: 400 for a bad body or an unknown agent, 401 without a valid token, 404 for an unknown path.

```
curl -s -H "Authorization: Bearer $PROACTIVE_HARNESS_HTTP_TOKEN" \
  -d '{"agent": "marketing", "kind": "ads.no_orders", "entity": "meta:123", "severity": "amber", "band": "over_line", "summary": "Ad X spent $80 today with 0 orders"}' \
  http://127.0.0.1:8787/events
```

## CLI

Also for agents without MCP, or for scripts:

| Command | What it does |
|---|---|
| `proactive-harness event --agent A --json '{...}'` | add an event (same fields as `add_event`) |
| `proactive-harness reading ENTITY METRIC VALUE` | record a metric reading, used by follow-ups |
| `proactive-harness resolve --agent A --kinds k1,k2 --open-json '[["k1","entity"]]'` | resolve every open event of those kinds not in the list |
| `proactive-harness tick --agent A` | one tick for one agent, for an outside scheduler. Prints nothing. |
| `proactive-harness precheck --agent A` | whether the agent needs waking |
| `proactive-harness watches --agent A` | the agent's watches as JSON |

## Who answers replies

- **With an agent connected (`read_replies: agent`, what `connect hermes` sets).** Your agent is the only thing that answers a person's DM. The harness keeps sending its own alerts, follow-ups, summaries and closes, and never posts a reply, rewrites the agent's answer or tells it to stay quiet. When someone writes about an alert or anything near it, the agent calls `context` for the facts, answers in its own words, records what they decided with `update`, and runs an approved change with `act`. Kinds and notes are free-form: the tools are capabilities, not a script. Give the agent short guidance rather than rules, for example:

  > The harness sends the team short alerts, follow-ups and daily summaries through you. When someone writes to you about one of those, or anything near it, you answer: use `context` for the facts, `update` to record what they decide, `act` to run a change they approve (`validate_only` if they say it's a test). Keep it as short as a teammate's message. Offer a change only when `act` can run it; never claim an ability you don't have.

  The only hard limits are the gateway's: the `writes` switch, `via: local` rows, approvers, limits, read-back, audit, undo and stop all ([gateway.md](gateway.md)). `act` checks every one of them, whoever calls it.

- **Standalone (`read_replies: harness`, the default without an agent).** Nobody else reads the DM, so the harness reads each person's DM with the bot and answers replies to its own messages itself: yes, later, why, calibration answers, "my rules", "stop all". Don't use this mode when an agent shares the bot; use `agent`.

`is_harness_message` returns true when the message id is one the harness sent, when the text matches a message it sent in the last 30 days, or when the text has the unmistakable shape of one (a shadow label, an intro, a calibration list).

## Optional model hook

The harness never needs a model. To let your agent's model read replies the phrase layer cannot, set `classifier` in `harness.json` ([config.md](config.md), [replies.md](replies.md)).
