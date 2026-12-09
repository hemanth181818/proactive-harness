# Example: a personal inbox

One person, one mailbox. The assistant tells Sam when someone on Sam's VIP list has waited too long for a reply.

## Run it

From the repo root, with no network and nothing sent:

```
python3 -m proactive_harness.cli --config examples/personal-inbox/harness.json watch --dry
```

The sample export finds two threads, for example:

```
Email from Asha: "Contract for Monday" has waited 17 hours for your reply.
Why: Asha wrote twice in this thread, last yesterday at 7:05 pm, and is on your VIP list (line not yet confirmed by you).
Do: Reply to Asha today, even with a one-line holding answer.
```

## How it works

- `data/inbox.json` is a sample mail export: headers only (from, to, subject, date, thread, folder), from the inbox and the sent folder. No message bodies are read.
- `inbox_export.py` is a read-only `python` source with three readers, picked by `format` on the `inbox` source in `harness.json`:
  - `json`: the sample file.
  - `mbox`: an mbox file, such as the mail export your provider's account download page gives. A Gmail export marks sent mail in the `X-Gmail-Labels` header and keeps its thread id in `X-GM-THRID`; both are used. Other exports are threaded by `References`, then `In-Reply-To`, then `Message-ID`.
  - `imap`: a live mailbox over IMAP with SSL (see below).
- `watchers/vip_waiting.py` has one watcher, `inbox.vip_waiting`. A thread counts when its newest message is from a VIP and nothing from Sam follows it, and the first unanswered VIP message is `vip_hours` (4) old or more. Past `red_hours` (24) it is urgent. The longest wait comes first.
- The VIP list and Sam's own address (`me`) are on the `inbox` source.
- "Now" is fixed by `as_of` on the `inbox` source, so the sample gives the same answer every day. Remove `as_of` in a real install.

## Reading a real mailbox, read-only

IMAP. Copy `_imap_source_example` from `harness.json` over the `inbox` source:

```json
"inbox": {"type": "python", "call": "inbox_export:read", "format": "imap", "host": "imap.example.com",
          "user_env": "IMAP_USER", "password_env": "IMAP_PASSWORD", "folders": ["INBOX", "Sent"],
          "me": "sam@example.com", "vips": ["asha@example.com"]}
```

and put the values in `secrets.env`, next to `harness.json`:

```
IMAP_USER=
IMAP_PASSWORD=
```

- `harness.json` holds only the names `IMAP_USER` and `IMAP_PASSWORD`. The watcher reads them with `ctx.secret`, and nothing prints them. `init` writes `secrets.env` with mode 0600, and the example's `.gitignore` keeps it out of git.
- Use an app password made for this, not your main password, so you can revoke it on its own.
- Each folder is opened with `EXAMINE` (read-only) and only headers are fetched with `BODY.PEEK`, so nothing is marked read, moved, deleted or sent. Only the last 14 days are read.
- The sent folder's name differs by provider ("Sent", "Sent Items", "[Gmail]/Sent Mail"); set `folders` to match.

A mail export. Download your mail as an mbox file, put it in `data/`, and copy `_mbox_source_example` over the `inbox` source. No credentials are needed. Refresh the file as often as you want the check to be current.

A mail API. If your provider has an API with a read-only scope (for Gmail, `gmail.readonly`), replace `call` with your own reader that returns the same rows, and pass its token by name: `ctx.secret("GMAIL_TOKEN")`.

## Just you

`harness.json` has `"solo": true` and `team.json` has one person, Sam, with no manager and no `escalate_to`. An unanswered item gets 3 reminders (the first 5 working hours after the message (`remind_after_hours`), the second at the start of the next working day, the third 5 working hours after that; when urgent, every 2 hours on the clock), then one nudge in place of a manager (after 1 reminder when urgent), one line a day in the daily summary, and closes after 3 days without an answer. A reply from Sam in that thread closes the item, with one closing line if Sam had not answered the message. Sam's working days here are Monday to Friday, so a weekend email waits for Monday unless it is urgent.

## A yes hands over steps

The harness never sends email for you. The findings carry no gateway action, so a yes gets Sam the steps ("Open the thread ... Reply to Asha, or say when you will."). `actions.json` has one row, `inbox.reply.send`, at `via: steps`, and the `writes` switch is off.

The chat is WhatsApp here (`phone_number_id` and `chat_id` are placeholders) and the install is in shadow mode. See [docs/agents-personal.md](../../docs/agents-personal.md).
