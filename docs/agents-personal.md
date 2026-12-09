# A personal assistant

This page is for one person with their own assistant bot: an Instinct-style assistant on WhatsApp or Telegram, a Grok or ChatGPT bot, or a Claude or Hermes agent. The harness makes that assistant proactive. It watches your data on a schedule, messages you in three short lines when something needs you, follows up, and understands your replies in plain words.

Nothing about the assistant has to change for this to work. The harness runs on its own (`proactive-harness serve`). Connecting the assistant is optional and lets it add things it notices, set up watches you ask for in chat, and read replies with its own model.

## 1. A one-person install

```
proactive-harness init ./me --solo --yes --chat telegram \
  --owner "Sam" --owner-id <your chat user id> --agent assistant \
  --tz America/New_York --currency '$'
```

`--solo` writes a one-person install, and `harness.json` gets `"solo": true`. Solo is also the default when `init` is given only one person and no `--team`. In solo mode:

- you own every kind of finding; there is no manager and no escalation (leave `manager` out of `team.json`);
- an unanswered item gets the same timing a team uses: reminder 1 five working hours after the message (`remind_after_hours`), reminder 2 at the start of your next working day, reminder 3 five working hours after that (urgent items: every 2 hours on the clock); then, where a team would loop in a manager, one nudge to you ("Still waiting on this: ... Shall I keep it in your daily summary?"; after 1 reminder when urgent); then one line a day in your daily summary, and it closes 3 days after the message without an answer ([how-it-works.md](how-it-works.md));
- the intro and messages say "I'll message you when ...", with no "owner" wording;
- your own working hours and quiet hours still apply, so nothing pings you at night unless you allow urgent ones (`red_in_quiet_hours`).

Shadow mode works the same: `shadow_to` is your own chat id, so the only difference is the test label on each message. Writes are off ([gateway.md](gateway.md)). No personal adapter exists (calendar, bank, shop, mail), so a yes hands you the exact steps instead of making a change.

## 2. The chat: WhatsApp and Telegram first

For one person, the chat is usually the one on their phone. WhatsApp and Telegram are first-class here: a DM is the whole interface, replies are plain words, and follow-ups are replies to the first message.

### WhatsApp

- **The 24-hour window.** WhatsApp delivers free-form messages only within 24 hours of your last message to the number. Outside it, the harness sends your approved template with line 1 as its one parameter, and holds the full message until you write back. Set `chat.template` or messages outside the window fail ([chat-whatsapp.md](chat-whatsapp.md)).
- **The webhook.** Your replies reach the harness through its `/whatsapp/webhook` route, and the harness also uses what it receives there to know whether the window is open. Meta sends a number's incoming messages to one webhook URL per app. So either:
  - give the harness its own number (simplest), or
  - if your assistant already owns the number's webhook, have it forward each incoming POST to the harness's `/whatsapp/webhook` unchanged, body and `X-Hub-Signature-256` header as received. The harness checks that signature against `WHATSAPP_APP_SECRET`, so both must use the same app.
- `chat_id` in `team.json` is your number in international format without `+`.

### Telegram

- **One reader per bot token.** Telegram has no message history API. The harness pulls new messages with `getUpdates`, and only one program may do that for a token at a time; a second gets HTTP 409. If your assistant already reads its bot's messages, give the harness its own bot ([chat-telegram.md](chat-telegram.md)).
- Press Start on the harness's bot once, or it cannot message you.

Discord and Slack work the same way for one person; see their setup pages.

## 3. Whose bot sends the messages

| | Own bot token for the harness | The assistant's token, by name |
|---|---|---|
| How | a second bot; its token in `secrets.env` | `"agents": {"assistant": {"token_env": "TELEGRAM_BOT_TOKEN", "env_file": "/path/to/assistant/.env"}}`; nothing is copied |
| Messages come from | a separate chat | the assistant's own chat |
| Replies | each program reads its own chat | both see the same chat: the assistant must follow the silence rule (step 5), or relay replies |
| Telegram | required: one `getUpdates` reader per token | does not work: the harness reads replies with `getUpdates` too, even when relaying |
| WhatsApp | a second number | the same number, with the webhook forwarded (step 2) |

With `"read_replies": "agent"` the harness does not read your DM. Your assistant calls `dm_reply` with your name whenever you reply and sends back exactly the `say` it returns; a null `say` means answer normally. The harness still reads the reply text through the chat adapter: `getUpdates` on Telegram, its webhook on WhatsApp, the chat history on Discord and Slack. In shadow mode the harness reads the shadow DM itself, whatever `read_replies` says.

## 4. Connect the assistant: MCP or HTTP

**MCP.** If the assistant's host speaks MCP (a Claude agent, Hermes, or any MCP client), register the server:

```json
{"mcpServers": {"proactive-harness": {"command": "proactive-harness",
  "args": ["--config", "/path/to/me/harness.json", "mcp", "--agent", "assistant"]}}}
```

For Hermes, `proactive-harness connect hermes --profile assistant` does this, installs the skill and points the harness at the profile's token by name ([agents-hermes.md](agents-hermes.md)).

**HTTP.** For a bot that cannot run an MCP server (many Grok or ChatGPT bots), run `proactive-harness serve --http 8787` and call `POST /events`, `POST /submit`, `POST /reply` or `POST /call/<tool>` with `Authorization: Bearer <token>`. The token is the secret named by `http_token_env` (default `PROACTIVE_HARNESS_HTTP_TOKEN`). The server binds to `127.0.0.1`; a bot hosted elsewhere reaches it only through a tunnel or reverse proxy you run.

The tools a personal assistant uses most ([agents-any.md](agents-any.md) has the full list):

| Tool | When |
|---|---|
| `save_watch`, `list_watches`, `stop_watch` | you say "watch the price of the rain jacket" or "stop watching it" in chat |
| `watch_checked` | after the assistant checks a due watch (and called `add_event` with kind `watch.<id>` if it held) |
| `add_event`, then `submit` | the assistant noticed something itself; its model writes the three lines, and the composer checks them |
| `claim_dm` | first, for every message you send the assistant directly: `handled: true` means the harness answered and the assistant stays silent |
| `dm_reply` | relay mode: you replied in your DM |
| `is_harness_message` | to tell whether a message you replied to came from the harness |
| `my_rules` | "what have you learned about me" |

`proactive-harness precheck --agent assistant` prints `{"wakeAgent": true, ...}` only when there are pending events or due watches, so a scheduler can wake the assistant only when needed.

## 5. The silence rule

When you reply to a harness message, the harness answers it. If the assistant also reads that chat, it must not answer the same message: one responder per message. Give it this rule:

> Before you do anything with a direct message from a teammate (anything that is not an @mention question to you), call `claim_dm` with `text` = their message and `user_id` = their chat id, if you have it. If it returns `handled: true`, the harness has already answered: reply with exactly `[SILENT]` and nothing else. Do not call any other tool, investigate, run commands or ask for approvals for that message. If it returns `handled: false` (or the tool fails), answer normally. A message that is a reply to a message the harness sent (call `is_harness_message` with the quoted text or its message id if unsure) is always the harness's: `[SILENT]`, even if the tool fails.

`[SILENT]` is for hosts that always post something; use your host's own way of not replying if it has one. With its own bot token for the harness, the two never see each other's replies and the rule is not needed.

## 6. Its own model: reading replies and writing the why

**Reading replies.** The phrase layer understands yes, no, later, why, done and undo in plain words. For anything else, the harness can make one bounded call to your assistant's model. Set `classifier` in `harness.json` ([config.md](config.md), [replies.md](replies.md)):

```json
"classifier": {"command": ["python3", "ask_model.py"], "timeout": 20}
```

`ask_model.py` is yours: read the prompt from stdin, call your model (a Grok, ChatGPT or Claude model through its provider's API, with the key read by name from your environment), and print one line of JSON such as `{"intent": "snooze", "change": null, "confidence": 0.9}`. For Hermes, the command runs one tool-less turn of the profile ([agents-hermes.md](agents-hermes.md)). A failure, a timeout or anything that is not that JSON means "not understood", and a model's yes is always asked back once before anything runs.

**Writing the why.** A watcher writes its own three lines. For an event the assistant adds itself, its model writes `what`, `why` and `do` and calls `submit`. The composer refuses anything that breaks the rules (more than 3 lines, a line over 160 characters, no number on line 1, filler, emoji and the rest), and `{"ok": false, "problems": [...]}` means fix each problem and call again. The classifier never writes text that goes out.

## Recipes

- **An Instinct-style assistant on WhatsApp.** Give the harness its own number, or forward the webhook (step 2). Point `token_env` and `env_file` at the assistant's token if it shares the number. Add the silence rule. Use the HTTP API if the assistant has no MCP. See [example-grok-instinct.md](example-grok-instinct.md).
- **A Grok or ChatGPT bot on Telegram.** Give the harness its own bot (one `getUpdates` reader per token). Call the HTTP API for `add_event` and `save_watch`. Put the model call in `ask_model.py` for `classifier`.
- **A Claude agent.** Register the MCP server in the agent's MCP config, add the silence rule to its instructions if it shares a chat, and let it handle "watch X" with `save_watch`.
- **A Hermes agent.** `proactive-harness connect hermes --profile assistant` ([agents-hermes.md](agents-hermes.md)).

## Personal examples

Each runs offline from the repo root with `python3 -m proactive_harness.cli --config examples/<name>/harness.json watch --dry`:

- [personal-calendar](../examples/personal-calendar): a meeting clash, a flight with no time or ride to the airport, a meeting about to start with no video link.
- [personal-bills](../examples/personal-bills): a bill or subscription due in a few days, a charge far over the usual for that merchant.
- [personal-deliveries](../examples/personal-deliveries): a parcel with no tracking update for days, or past its promised date.
- [personal-price-watch](../examples/personal-price-watch): a price under your line on something you are watching.
- [personal-inbox](../examples/personal-inbox): an email from someone on your VIP list unanswered for hours, with read-only IMAP and mail-export readers.
