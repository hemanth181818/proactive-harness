# WhatsApp (Cloud API)

The WhatsApp adapter sends messages to a person's WhatsApp number through Meta's Cloud API, replies to a message (`context.message_id`), sends an image with a caption, handles the 24-hour window, and receives replies through a webhook.

## Setup

1. In Meta's developer dashboard, add WhatsApp to an app and register a phone number. Note its phone number id.
2. Create a permanent access token (a system user token) with WhatsApp messaging permission.
3. Create and get approved one message template with a single body parameter, for example: `New item for you: {{1}}`.
4. Put the names in `secrets.env`:

```
WHATSAPP_ACCESS_TOKEN=...
WHATSAPP_VERIFY_TOKEN=any-long-random-string
WHATSAPP_APP_SECRET=...
PROACTIVE_HARNESS_HTTP_TOKEN=...
```

5. Configure `harness.json`:

```json
"chat": {"platform": "whatsapp", "token_env": "WHATSAPP_ACCESS_TOKEN",
         "phone_number_id": "123456789012345", "template": "new_item", "template_lang": "en"}
```

6. In `team.json`, each person's `chat_id` is their WhatsApp number in international format without `+` (for example `15555550123`).
7. Run the HTTP server with the service, and make it reachable over public HTTPS:

```
proactive-harness serve --http 8787
```

The server binds to 127.0.0.1. Put a reverse proxy or a tunnel in front of it, and set the webhook in Meta's dashboard to `https://<your host>/whatsapp/webhook` with your verify token. Subscribe to the `messages` field.

## The 24-hour window

WhatsApp only delivers free-form messages within 24 hours of the person's last message to you. Outside it, only an approved template is delivered.

- Inside the window (with 5 minutes of margin), the harness sends the full message.
- Outside it, the harness sends your template with line 1 of the message as its one parameter, and holds the full message. The held message is sent the moment the person writes back, which opens the window.
- With no template configured, a message outside the window fails as "can't DM <name>" and goes to `dm_fallback_to`.

## Webhook

- `GET /whatsapp/webhook` answers Meta's verify handshake when `hub.verify_token` matches `WHATSAPP_VERIFY_TOKEN`.
- `POST /whatsapp/webhook` checks the `X-Hub-Signature-256` header against `WHATSAPP_APP_SECRET`. A bad signature gets 403. Good messages are stored in the inbox and anything held for that sender is sent.
- These two routes do not need the bearer token. Every other HTTP route does.
- Incoming messages go to the adapter of `chat.webhook_agent`, or the first agent.

## Behaviour

- No `<@id>` mentions: a tag is shown as `@Name`.
- No threads: follow-ups are replies to the first message.
- A link in `attach` is added to the end of the text or caption.
