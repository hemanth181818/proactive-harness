# Connect any agent

The harness runs on its own (`proactive-harness serve`). An agent does not have to do anything for watchers, pings, follow-ups and replies to work. Connect an agent when you want it to:

- report things it notices (`add_event`), and write or veto the message for an event (`submit`);
- propose a change someone asked for in chat, for that person's yes (`propose_action`);
- relay replies, if the harness should not read DMs itself (`dm_reply`);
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
| `claim_dm` | `text`; optional `user_id` | call first for every direct message from a teammate: `{"handled": true}` means the harness has answered it and your agent must stay silent and run nothing; `{"handled": false}` means answer normally (one responder per message) |
| `dm_reply` | `person` | the person replied in their DM: returns `{"say": text}` to send back, or `{"say": null}` when the message was not for the harness |
| `recent_pings` | | this agent's 30 most recent pings, with status |
| `team` | | the team file as data |
| `my_rules` | `person` | what the harness learned for that person, numbered |
| `is_harness_message` | `text`, `message_id` | whether a quoted message is one the harness sent (see below) |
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
| `POST /reply` | `{"agent", "person"}` | same as `dm_reply`: `{"say": ...}` |
| `POST /claim` | `{"agent", "text", "user_id"}` | same as `claim_dm`: `{"handled": ...}` |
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

When a person replies to a harness message, the harness answers it. Your agent must not answer the same message too.

- **Default (`read_replies: harness`).** The harness reads each person's DM with the agent's bot and answers replies to its own messages: yes, later, why, calibration answers, "my rules", "stop all". Anything else is left for your agent. If your agent also reads that DM, one responder answers each message. Give it this rule:

  > Before you do anything with a direct message from a teammate (anything that is not an @mention question to you), call `claim_dm` with `text` = their message and `user_id` = their chat id, if you have it. If it returns `handled: true`, the harness has already answered: reply with exactly `[SILENT]` and nothing else. Do not call any other tool, investigate, run commands or ask for approvals for that message. If it returns `handled: false` (or the tool fails), answer normally. A message that is a reply to a message the harness sent (call `is_harness_message` with the quoted text or its message id if unsure) is always the harness's: `[SILENT]`, even if the tool fails.

  `claim_dm` answers the message itself when it is for the harness (a reply to its alert or summary, or one that matches open items), under the same per-DM lock the harness's own DM reading uses, and marks the message so neither answers it twice.

  `[SILENT]` is the convention for agent hosts that always post something; use your host's own way of not replying if it has one.

- **Relay (`read_replies: agent`).** The harness does not read DMs. Your agent calls `dm_reply` (or `POST /reply`) with the person's name whenever they reply, and sends back exactly the `say` it returns. If `say` is null, it answers normally.

A "yes" that arrives through `dm_reply` from MCP or HTTP never runs a write: it hands the person the steps. Live writes run only when the harness reads the reply itself and both write locks are open ([gateway.md](gateway.md)).

`is_harness_message` returns true when the message id is one the harness sent, when the text matches a message it sent in the last 30 days, or when the text has the unmistakable shape of one (a `Why:` and a `Do:` line, a shadow label, an intro, a calibration list).

## Optional model hook

The harness never needs a model. To let your agent's model read replies the phrase layer cannot, set `classifier` in `harness.json` ([config.md](config.md), [replies.md](replies.md)).
