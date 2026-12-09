# Discord

The Discord adapter uses the REST API (v10). It sends DMs, shows follow-ups as replies to the original message, starts a thread per ping when an agent uses a channel, attaches an image and a link as an embed, and reads a DM or thread to see who replied.

## Setup

1. In the Discord Developer Portal, create an application and add a bot. Copy its token.
2. Invite the bot to a server you (or your team) are in. A bot can only DM someone who shares a server with it.
3. Each person must allow DMs from members of that server (User Settings, Privacy). Otherwise Discord refuses the DM.
4. If an agent posts in a channel (`delivery: channel`), turn on the Message Content intent so the bot can read replies in threads, and give it permission to send messages and create threads there.
5. Paste the token into `secrets.env`:

```
DISCORD_BOT_TOKEN=...
```

6. In `team.json`, each person's `chat_id` is their Discord user id (Developer Mode on, right-click the user, Copy User ID).

```json
"chat": {"platform": "discord", "token_env": "DISCORD_BOT_TOKEN"}
```

One bot per agent is the usual setup: give each agent its own `token_env` (see [config.md](config.md)).

## Behaviour

- Mentions: a ping tags its one owner as `<@id>`. Only the people tagged in the text can be notified; `@everyone` and roles never are. In shadow mode nobody is notified.
- Follow-ups use Discord's reply (`message_reference`), so they show under the original ping.
- `attach` (`image_url`, `link`, `title`, `description`) becomes an embed. The image is downloaded and uploaded as a file, so it does not depend on a signed link staying valid. If it cannot be fetched, the embed keeps the link.
- Rate limits (HTTP 429) are retried up to 3 times, waiting what Discord asks (at most 10 seconds).

## Limits

- A refused DM (HTTP 403, Discord code 50007: no shared server, or DMs from members turned off) is not retried. The harness records "can't DM <name>" and sends the message to `dm_fallback_to` with the reason.
- In `delivery: channel` mode, each ping starts a thread named after its first line.
