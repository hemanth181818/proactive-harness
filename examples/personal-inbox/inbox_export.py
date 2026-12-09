"""A read-only "python" source for the example: mail headers as a list of rows.

Every reader returns the same rows: {id, thread, folder ("inbox" or "sent"), from, from_name, to, subject, at}.
Only headers are read. Nothing is marked read, moved, deleted or sent.

Three ways in, picked by "format" on the source in harness.json:

- "json": the sample file in data/inbox.json.
- "mbox": an mbox file, for example a mail export from your provider's account download page. Gmail's export
  marks sent mail with the X-Gmail-Labels header and keeps its own thread id in X-GM-THRID; both are used.
- "imap": a live mailbox over IMAP with SSL. Each folder is opened with EXAMINE (read-only) and headers are
  fetched with BODY.PEEK, so the server marks nothing as read. The host is in harness.json; the user name and
  password are read by NAME from secrets.env (an app password, never your main one), and never printed.
"""
import email
import json
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses, parsedate_to_datetime

HEADERS = "FROM TO SUBJECT DATE MESSAGE-ID IN-REPLY-TO REFERENCES X-GM-THRID"


def read(path=None, fmt="json", me="", **imap):
    if fmt == "json":
        return read_json(path)
    if fmt == "mbox":
        return read_mbox(path, me)
    if fmt == "imap":
        return read_imap(me=me, **imap)
    raise ValueError(f"unknown inbox format {fmt!r}")


def read_json(path):
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)["messages"]
    for r in rows:
        r["at"] = datetime.fromisoformat(r["at"])
        r["from"] = r["from"].lower()
    rows.sort(key=lambda r: r["at"])
    return rows


def _row(msg, folder, me):
    """One email.message.Message (headers are enough) -> a row."""
    pairs = getaddresses([msg.get("From", "")])
    name, addr = pairs[0] if pairs else ("", "")
    refs = (msg.get("References") or "").split()
    msg_id = (msg.get("Message-ID") or "").strip()
    thread = (msg.get("X-GM-THRID") or (refs[0] if refs else None) or (msg.get("In-Reply-To") or "").strip()
              or msg_id)
    try:
        at = parsedate_to_datetime(msg.get("Date"))
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    addr = addr.lower()
    if me and addr == me.lower():
        folder = "sent"
    return {"id": msg_id, "thread": thread, "folder": folder, "from": addr, "from_name": name or addr.split("@")[0],
            "to": msg.get("To", ""), "subject": str(msg.get("Subject") or "(no subject)"), "at": at}


def read_mbox(path, me=""):
    import mailbox
    rows = []
    for msg in mailbox.mbox(path, create=False):
        labels = (msg.get("X-Gmail-Labels") or "").lower()
        r = _row(msg, "sent" if "sent" in labels.split(",") else "inbox", me)
        if r:
            rows.append(r)
    rows.sort(key=lambda r: r["at"])
    return rows


def read_imap(host, user, password, me="", folders=("INBOX", "Sent"), since_days=14, port=993):
    import imaplib
    since = (datetime.now(timezone.utc) - timedelta(days=since_days)).strftime("%d-%b-%Y")
    rows = []
    with imaplib.IMAP4_SSL(host, port) as box:
        box.login(user, password)
        for folder in folders:
            typ, _ = box.select(f'"{folder}"', readonly=True)  # EXAMINE: a read-only open
            if typ != "OK":
                continue
            typ, found = box.search(None, "SINCE", since)
            if typ != "OK":
                continue
            for num in found[0].split():
                typ, data = box.fetch(num, f"(BODY.PEEK[HEADER.FIELDS ({HEADERS})])")
                if typ != "OK" or not data or not isinstance(data[0], tuple):
                    continue
                r = _row(email.message_from_bytes(data[0][1]),
                         "sent" if folder.lower().startswith("sent") else "inbox", me)
                if r:
                    rows.append(r)
    rows.sort(key=lambda r: r["at"])
    return rows
