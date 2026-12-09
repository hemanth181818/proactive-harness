# Slack

The Slack adapter uses the Web API with a bot token. It sends DMs, posts follow-ups as thread replies (`thread_ts`), adds image and link blocks, and reads a DM's latest messages, including replies inside threads.

## Setup

1. Create a Slack app for your workspace.
2. Under OAuth and Permissions, add these bot token scopes: `chat:write`, `im:write`, `im:history`, `users:read`.
3. Under App Home, turn on the Messages tab, so people can DM the app and read its DMs. With it off, Slack refuses DMs (`messages_tab_disabled`).
4. Install the app to the workspace and copy the Bot User OAuth Token (`xoxb-...`).
5. Paste it into `secrets.env`:

```
SLACK_BOT_TOKEN=xoxb-...
```

6. In `team.json`, each person's `chat_id` is their Slack member id (`U...`, from their profile: More, Copy member ID).

```json
"chat": {"platform": "slack", "token_env": "SLACK_BOT_TOKEN"}
```

## Behaviour

- Mentions use Slack's own `<@U123>` form, so the 3-line message is sent unchanged. In a DM only its members are notified.
- Replies are read by polling (`conversations.history` and `conversations.replies`) on every tick, once a minute. Socket Mode and the Events API are not used.
- A reply inside a thread counts as a reply to the thread's first message.
- Link unfurls are off.

## Limits

- These Slack errors are treated as "can't DM this person" and go to `dm_fallback_to`: `cannot_dm_bot`, `user_not_found`, `user_disabled`, `channel_not_found`, `not_in_channel`, `is_archived`, `messages_tab_disabled`, `restricted_action`.
- Slack rate-limits `conversations.history`. Many people across many agents means many calls a minute; keep the number of agents small.
