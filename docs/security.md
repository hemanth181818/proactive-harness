# Security

## Secrets

- Secrets are referred to by name everywhere: `token_env`, `http_token_env`, `ctx.secret("NAME")`, `chat.verify_token_env`. Config files hold names, never values.
- Values live in `secrets.env` (or the environment, or an agent's own `env_file`). `init` writes `secrets.env` with mode 0600, readable only by you. Keep it that way, and keep it out of version control.
- An agent's token can stay in that agent's own env file. `connect hermes` points the harness at the file; it never copies the token.
- Nothing prints a secret. `selftest` says only whether each agent's token was found, and its name. Logs and the audit table hold no secrets.
- Gateway adapters turn platform errors into plain reasons with no token, URL or response body.
- Image attachments are downloaded only from public `https://` links, with no credentials sent.

## The HTTP API

- Every route except `/health` and the WhatsApp webhook needs `Authorization: Bearer <token>`. The token is the secret named by `http_token_env` (default `PROACTIVE_HARNESS_HTTP_TOKEN`) and is compared in constant time.
- With no token set, every protected route answers 401. There is no open mode.
- It binds to `127.0.0.1` by default. Change `http_host` only if something outside the machine must reach it, and then put it behind TLS.
- The WhatsApp webhook checks Meta's `X-Hub-Signature-256` signature with your app secret and refuses anything unsigned. Its verify handshake needs your verify token.
- Request lines are not logged.

## What agents can do

- The MCP server and the HTTP API are scoped to one agent per call. An agent cannot submit for another agent's event.
- An agent never sends messages through the harness directly. It submits parts, and the composer checks them.
- A change an agent runs with `act` (MCP or HTTP) goes through the same gateway as everything else: it runs only when the `writes` switch is on, the action's row is `via: local`, the person is an approver within the limits, and it is read back, audited and undoable. `validate_only` checks without running.
- `propose_action` only queues a preview for a named approver.

## Data access

- `sqlite` sources are opened read-only. For `python` and `http` sources, read-only access is up to you: give them a read-only database user or token.
- The optional `classifier` command receives the reply text (at most 400 characters) and the suggested change. It goes to whatever model that command calls.

## What the ledger holds

`ledger.db` holds every message the harness sent, the people's replies it read, the chat ids in the team file, events, actions and the audit log. Treat the install folder as private: same machine, same user, backed up like any of your private data.

## Changes

- Writes are off by default, behind two locks, with limits, approvers, idempotency, read-back and undo ([gateway.md](gateway.md)).
- Every switch change, approval, action and refusal is written to the `audit` table with who did it.
- "stop all" and `kill all` stop changes at once.
