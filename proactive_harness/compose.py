"""The 3-line composer and its hard checks .

A ping is exactly:
    <@owner> <what moved, with the number>
    Why: <one line of evidence>
    Do: <one concrete change>.

Refs (K142) are internal: they live in the ledger and logs, never in visible text. A reply is matched by its
thread, by Discord's reply-to, or by the only open ping in a DM. Good news and FYIs may be one line.
Nothing reaches Discord that fails check().
"""
from __future__ import annotations

import re

MAX_LINE = 160
MAX_LINES = 3

BANNED_STARTS = (
    "i hope", "great news", "here's", "here is", "just a heads", "quick update", "hey team", "hi team",
    "good morning", "as requested", "i noticed", "i wanted", "please note", "update:", "summary:", "fyi:",
)
BANNED_ANYWHERE = (
    "let me know if", "feel free to", "hope this helps", "in conclusion", "it's worth noting",
    "it is worth noting", "delve", "comprehensive", "furthermore", "additionally",
    "before i ping you", "i want these lines to be yours", "just wanted", "happy to help", "no worries",
    "hope you're", "hope you are", "thanks for", "great question", "rest assured",
)
_MARKDOWN = re.compile(r"(^\s*#|^\s*[-*•]\s|^\s*\d+\.\s|\*\*|__|^\s*---|^\s*>|```)")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
_NUMBER = re.compile(r"\d")
_MENTION = re.compile(r"<@!?\d+>")
_REF = re.compile(r"^[A-Z]\d{1,6}$")
_VISIBLE_REF = re.compile(r"\b[A-Z]\d{3,6}\b")  # an internal ref leaking into visible text (narrowed by configure)
_FIGURE = re.compile(r"(?:[₹$€£]|rs\.?\s?)?\d[\d,]*(?:\.\d+)?(?:%|x|k|l|cr)?", re.I)
_DASHES = re.compile("[–—]")
# internal labels never name a thing the team reads ("keep it clear so they don't assume something wrong");
# say what happened in plain words with the numbers. Add your own with configure(labels=[...]). ROAS, DRR and DOH are the team's own
# words (their sheets use them), so they stay as they are.
_LABELS = re.compile(r"\b(winners?|bleeders?|band|kinds?|digests?|ladder|spend cap|low cover)\b", re.I)


CUR = "₹"  # the currency symbol in every amount the harness writes; harness.json "currency" sets it
TZ = "UTC"  # the default time zone for action windows; harness.json "tz" sets it


def configure(ref_letters: str | None = None, labels: list[str] | None = None, currency: str | None = None,
              tz: str | None = None) -> None:
    """Narrow the visible-ref check to the install's own ref prefixes (so a product code like "X100" isn't mistaken
    for a ref), add install-specific internal labels the team should never see, and set the currency symbol."""
    global _VISIBLE_REF, _LABELS, CUR, TZ
    if currency:
        CUR = currency
    if tz:
        TZ = tz
    if ref_letters:
        _VISIBLE_REF = re.compile(rf"\b[{re.escape(ref_letters)}]\d{{3,6}}\b")
    if labels:
        _LABELS = re.compile(_LABELS.pattern[:-3] + "|" + "|".join(re.escape(x) for x in labels) + r")\b", re.I)


class ComposeError(ValueError):
    """Why a message was refused, in words the agent can act on."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def render(*, owner_id: str | None, what: str, why: str | None, do: str | None, ref: str,
           replies: str = "") -> str:
    """Build the message from its parts. owner_id None = no tag (digest lines, thread follow-ups).
    ref is the ledger's internal id: validated, never shown."""
    if not _REF.match(ref):
        raise ComposeError([f"ref {ref!r} must look like K142"])
    tag = f"<@{owner_id}> " if owner_id else ""
    lines = [f"{tag}{_clean(what)}"]
    if why:
        lines.append(f"Why: {_clean(why)}")
    if do:
        d = _clean(do).rstrip(".")
        end = "" if d.endswith("?") else "."  # "Do: Move the dentist to 5 pm?" stays a question
        lines.append(f"Do: {d}{end} {replies}".rstrip())
    text = "\n".join(lines)
    check(text, ref=ref)
    return text


def fit(text: str, limit: int) -> str:
    """Shorten by dropping whole trailing clauses (after '; ' or ', '), never by cutting words or adding '...'.
    Returns '' if even the first clause is too long."""
    t = _clean(text).rstrip()
    if len(t) <= limit:
        return t if t.endswith((".", "?", "!")) else t + "."
    t = t.rstrip(".")
    while len(t) + 1 > limit:
        cut = max(t.rfind("; "), t.rfind(", "))
        if cut <= 0:
            return ""
        t = t[:cut]
    return t + "."


def _clean(s: str) -> str:
    s = " ".join(str(s).split())
    s = _DASHES.sub(",", s)
    for prefix in ("Why:", "Do:", "why:", "do:"):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
    return s


def check(text: str, *, ref: str | None = None, max_lines: int = MAX_LINES) -> None:
    """Raise ComposeError listing every rule the text breaks."""
    problems: list[str] = []
    lines = text.split("\n")
    if len(lines) > max_lines:
        problems.append(f"{len(lines)} lines; the limit is {max_lines}")
    if any(not l.strip() for l in lines):
        problems.append("blank line")
    for i, l in enumerate(lines, 1):
        if len(l) > MAX_LINE:
            problems.append(f"line {i} is {len(l)} characters; the limit is {MAX_LINE}")
        if _MARKDOWN.search(l) or _MARKDOWN.search(_MENTION.sub("", l).strip()):
            problems.append(f"line {i} has a header, bullet, bold or divider")
        if _EMOJI.search(l):
            problems.append(f"line {i} has an emoji or symbol; plain words only")
        if _DASHES.search(l):
            problems.append(f"line {i} has a long dash")
        if l.rstrip().endswith(("\u2026", "...")):
            problems.append(f"line {i} is cut off; shorten it by clauses instead")
    first = _MENTION.sub("", lines[0]).lower().strip()
    if any(first.startswith(b) for b in BANNED_STARTS):
        problems.append("line 1 starts with a preamble; start with what moved")
    low = text.lower()
    for b in BANNED_ANYWHERE:
        if b in low:
            problems.append(f"filler phrase: {b!r}")
    if not _NUMBER.search(_MENTION.sub("", lines[0]).replace(ref or "", "")):
        problems.append("line 1 has no number; say what moved and by how much")
    if len(_MENTION.findall(text)) > 1:
        problems.append("more than one person tagged; one owner per ping")
    # the same figure on line 1 and in Why: is the data said twice; the Do: line may name an amount again
    said = "\n".join(l for l in lines if not l.startswith("Do:"))
    figures = [f.lower().replace(",", "") for f in _FIGURE.findall(_MENTION.sub("", said).replace(ref or "", ""))]
    big = [f for f in figures if len(re.sub(r"\D", "", f)) >= 3]
    dup = sorted({f for f in big if big.count(f) > 1})
    if dup:
        problems.append(f"the same figure twice: {', '.join(dup)}")
    if _VISIBLE_REF.search(_MENTION.sub("", text)):
        problems.append("an internal ref (like K142) is in the visible text; refs stay in the ledger")
    m = _LABELS.search(_MENTION.sub("", text))
    if m:
        problems.append(f"internal label {m.group(0)!r}; say what happened in plain words")
    if problems:
        raise ComposeError(problems)


_NUM_ITEM = re.compile(r"^(\d{1,2})\. (\S.*)$")


def check_list(text: str, *, max_items: int = 9) -> None:
    """A message that asks about or lists several things: a lead line, then pointers "1. ...", "2. ...", then plain
    lines. Each line short; no headers, bullets, bold, refs, long dashes, or any emoji or symbol used as a marker."""
    problems: list[str] = []
    lines = text.split("\n")
    nums = []
    for i, l in enumerate(lines, 1):
        if len(l) > MAX_LINE:
            problems.append(f"line {i} is {len(l)} characters; the limit is {MAX_LINE}")
        if not l.strip():
            problems.append("blank line")
        m = _NUM_ITEM.match(l)
        body = m.group(2) if m else _MENTION.sub("", l).strip()
        if m:
            nums.append(int(m.group(1)))
        if _MARKDOWN.search(body):
            problems.append(f"line {i} has a header, bullet, bold or divider")
        if _EMOJI.search(l):
            problems.append(f"line {i} has an emoji or symbol marker; say it in words")
        if _DASHES.search(l):
            problems.append(f"line {i} has a long dash")
        if _VISIBLE_REF.search(_MENTION.sub("", l)):
            problems.append(f"line {i} shows an internal ref")
        if l.rstrip().endswith(("\u2026", "...")):
            problems.append(f"line {i} is cut off")
        m = _LABELS.search(_MENTION.sub("", l))
        if m:
            problems.append(f"line {i} has the internal label {m.group(0)!r}; say it in plain words")
    if nums != list(range(1, len(nums) + 1)):
        problems.append("pointers must be numbered 1, 2, 3 in order")
    if len(nums) > max_items:
        problems.append(f"{len(nums)} pointers; the limit is {max_items}")
    if problems:
        raise ComposeError(problems)


def digest(owner_id: str, items: list[tuple[str, str]], *, max_items: int = 5, extra: list[str] | None = None,
           day_label: str | None = None) -> str:
    """One digest per person a day: a tag line and up to 5 numbered pointers, each ending in the agent's call. No
    footer. The refs are not shown:
    the caller stores the line map (1 -> ref) so "later 2" or "why 3" resolve. extra: up to 3 "what I learned"
    lines (Mondays), each starting "Learned:". day_label ("Wed 10 Dec") opens the message, so it is anchored in
    time: "Wed 10 Dec, 3 small things:"; without it, "Today"."""
    items = items[:max_items]
    when = day_label or "Today"
    head = f"{when}, {len(items)} small {'thing' if len(items) == 1 else 'things'}:" if items else f"{when}: what I learned this week:"
    lines = [f"<@{owner_id}> {head}"]
    for i, (text, _ref) in enumerate(items, 1):
        lines.append(f"{i}. {_clean(text)}")
    for e in (extra or [])[:3]:
        lines.append(f"Learned: {_clean(e)}" if items else f"{len(lines)}. {_clean(e)}")
    # no footer: replies work by number or reply-to; that is explained once, in the first message
    out = "\n".join(lines)
    try:
        check_list(out, max_items=max_items if items else 3)
    except ComposeError as e:
        raise ComposeError([f"digest: {p}" for p in e.problems])
    return out
