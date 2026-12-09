# Telegram

The Telegram adapter uses the Bot API. It sends DMs (a person's chat id is their user id), replies to the original message (`reply_parameters`), sends a photo with the message as its caption, and adds a link button.

## Setup

1. Talk to @BotFather, create a bot with `/newbot`, and copy the token.
2. Paste it into `secrets.env`:

```
TELEGRAM_BOT_TOKEN=...
```

3. Each person opens the bot and presses Start. A bot cannot message anyone who has not.
4. In `team.json`, each person's `chat_id` is their numeric Telegram user id.

```json
"chat": {"platform": "telegram", "token_env": "TELEGRAM_BOT_TOKEN"}
```

## Two limits to know

- **One reader per token.** Telegram has no message history API. The harness pulls new messages with `getUpdates` and keeps them in its own inbox (in the ledger). Only one program may call `getUpdates` for a bot token at a time; a second gets HTTP 409. If your agent already reads this bot's messages, give the harness its own bot.
- **Start first.** Until a person presses Start, sending to them fails with HTTP 403. The harness records "can't DM <name>" and tells `dm_fallback_to`.

## Behaviour

- Telegram has no `<@id>` mentions. A tag is shown as `@Name`, using the names in `team.json`.
- There are no threads in a DM. Follow-ups are replies to the first message.
- A photo caption holds at most 1024 characters; a longer message is sent as text without the photo.
- Link previews are off.
