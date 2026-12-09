"""Proactive Harness flows: submit (judge's decision → composer → outbox), post, reply, due timers, digests.

Everything posted to Discord is built here from checked parts. The agents decide and explain; this file
decides nothing a model could get wrong (lengths, owners, times, who said go).
"""
from __future__ import annotations

import json
import time
import os
import re
from datetime import datetime, timedelta

from . import compose as C
from . import gateway as G
from . import learn as L
from .replies import CONFIRM_AT, Parsed, classify_with_model, parse, parse_change, understand
from ._names import ENV_PREFIX
from .store import Store
from .team import Team, load as load_team
from .timeutil import Hours, from_iso, iso, utcnow

REF_IN_TEXT = re.compile(r"\b([A-Z]\d{1,6})\b", re.I)


def _key(x) -> float:
    """Order of chat message ids across platforms: Discord snowflakes, Telegram ints, Slack ts (\"1712.0001\")."""
    s = str(x)
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return 0


# ---- config ---------------------------------------------------------------------------------------------
class Config:
    """One install: harness.json plus the team, thresholds and actions files next to it.

    harness.json (all paths relative to it):
      db, team (team.json or a team.md with a ```json team block), actions, thresholds, secrets
      chat: {"platform": "discord" | "slack" | "telegram" | "whatsapp", ...platform options}
      agents: {"<name>": {"token_env": "...", "env_file": "...", "ref_prefix": "K", "delivery": "dm",
                          "digest_at": "09:30", "ping_channel_id": null}}
      shadow_to (test mode: everything goes to this one chat id), interviews, calibrate, tech_owners,
      dm_fallback_to, later_hours
    """

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.raw = json.load(f)
        self.path = path
        self.base = os.path.dirname(os.path.abspath(path))
        self.agents = self.raw.get("agents", {})
        prefixes = {a: (c.get("ref_prefix") or a[:1]).upper()[:1] for a, c in self.agents.items()}
        self.store_path = self._p(self.raw.get("db", "ledger.db"))
        self.store = Store(self.store_path, prefixes)
        C.configure(ref_letters="".join(sorted(set(prefixes.values()))) or None,
                    currency=self.raw.get("currency"), tz=self.raw.get("tz"))
        team_path = self._p(self.raw.get("team") or self.raw.get("team_md") or "team.json")
        with open(team_path, encoding="utf-8") as f:
            self.team: Team = load_team(f.read())
        from . import timeutil as _T  # holidays: the config's and the team file's, for everyone
        _T.HOLIDAYS = {str(d) for d in (self.raw.get("holidays") or [])} | {str(d) for d in (self.team.data.get("holidays") or [])}
        ap = self._p(self.raw.get("actions", "actions.json"))
        self.actions = {}
        if os.path.exists(ap):
            with open(ap, encoding="utf-8") as f:
                self.actions = json.load(f)
        self.actions = {k: v for k, v in self.actions.items() if not k.startswith("_")}
        self.later_hours = float(self.raw.get("later_hours", 4))
        self.platform = (self.raw.get("chat") or {}).get("platform", "discord")
        # Shadow (test) mode: every outbound message goes to this one chat id, labelled with who it was for.
        self.shadow_to = str(self.raw.get("shadow_to") or "").strip() or None
        # Interviews message real people, so they are off in shadow mode whatever this says.
        self.interviews_on = bool(self.raw.get("interviews", True)) and not self.shadow_to
        # solo: one person with their own agent; no manager, no escalation, no "owner" wording
        self.solo = bool(self.raw.get("solo", len(self.team.people) == 1))

    def chat(self, agent: str, token: str | None = None, opener=None):
        """The agent's chat client for the configured platform; in shadow mode wrapped so it can only reach the
        shadow user. opener: an injected HTTP opener (tests, or a proxy)."""
        from .chat import make
        from .chat.base import ShadowGuard
        c = make(self, agent, token if token is not None else self.bot_token(agent), opener=opener)
        return ShadowGuard(c, self.shadow_to) if self.shadow_to else c

    discord = chat  # older name, kept for callers written against v0

    def adapters(self, validate_only: bool = False) -> dict:
        """The gateway's live adapters (only when the 'writes' switch is on). Credentials by name: secrets.env, the
        file named by "ads_env" (Meta/Google), and the JSON file named by "amazon_ads_secrets"."""
        from . import adapters as A
        if self.store.switch("writes", "off") != "on" and not validate_only:  # validate-only changes nothing
            return {}
        return A.build(self.secrets(), ads_env=self._p(self.raw["ads_env"]) if self.raw.get("ads_env") else None,
                       amazon_secrets=self._p(self.raw["amazon_ads_secrets"]) if self.raw.get("amazon_ads_secrets") else None,
                       validate_only=validate_only)

    def _p(self, p: str) -> str:
        return p if os.path.isabs(p) else os.path.join(self.base, p)

    def secrets(self) -> dict:
        """The harness's own secrets file (KEY=value lines, mode 0600). Values are read here, never printed."""
        return read_env(self._p(self.raw.get("secrets", "secrets.env")))

    def bot_token(self, agent: str) -> str:
        """The agent's chat token, by NAME: env PROACTIVE_HARNESS_<AGENT>_<NAME>, then the agent's own env file
        (e.g. a Hermes profile's .env), then secrets.env (<AGENT>_<NAME> or <NAME>), then the environment."""
        a = self.agents.get(agent, {})
        name = a.get("token_env") or (self.raw.get("chat") or {}).get("token_env") or "DISCORD_BOT_TOKEN"
        env_file = a.get("env_file") or (os.path.join(a["profile_home"], ".env") if a.get("profile_home") else "")
        env = read_env(self._p(env_file)) if env_file else {}
        sec = self.secrets()
        key = agent.upper().replace("-", "_")
        return (os.environ.get(f"{ENV_PREFIX}{key}_{name}") or env.get(name) or sec.get(f"{key}_{name}")
                or sec.get(name) or os.environ.get(name, ""))


def read_env(path: str) -> dict:
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8", errors="ignore"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip().removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    return out


# ---- who can act on it ---------------------------------------------------------------------------------------
TECH_WORDS = re.compile(r"\b(sync|syncs|credentials?|tokens?|cron|jobs?|api|sp-api|proxy|proxies|logs?|deploy|restart|pipelines?|scripts?|oauth)\b", re.I)
NOTHING_TO_DO = re.compile(r"(?:^|[.;:]\s+|\s)(?:nothing to do|no action needed|nothing needed)\b", re.I)


def not_actionable(cfg: Config, ev, do: str, line: str, now: datetime) -> str | None:
    """A ping or digest line goes only to someone who can act on it. Technical faults (syncs, credentials, jobs,
    APIs) go to the tech owners (config "tech_owners"; with none set this rule only blocks tech asks). A business
    owner never gets asked to fix tech, and gets at most one "blind" line a day (numbers.blind: a decision of
    theirs can't be trusted right now and what to do instead), as a digest line. Returns why it's refused."""
    if ev["kind"].startswith("request."):
        return None
    if cfg.solo:
        return None  # one person: everything is theirs to act on
    tech_owners = cfg.raw.get("tech_owners", [])
    if ev["owner"] in tech_owners:
        return None
    nums = json.loads(ev["numbers"] or "{}")
    if ev["kind"].startswith("dev.") or nums.get("tech"):
        return "a technical fault goes to the tech owner, not a business owner"
    if TECH_WORDS.search(f"{do} {line}"):
        return "it asks a business owner to fix tech"
    if NOTHING_TO_DO.search(f" {do} {line}"):  # every line someone gets carries an action or a decision
        return "nothing for them to do (kept as context for a why reply)"
    if nums.get("blind"):
        since = iso(now - timedelta(hours=20))
        other = cfg.store.db.execute(
            "SELECT COUNT(*) FROM events WHERE owner=? AND ref!=? AND status IN ('digest','digest_sent') AND last_news>=? AND numbers LIKE '%\"blind\": true%'",
            (ev["owner"], ev["ref"], since)).fetchone()[0]
        if other:
            return "one blind-data line a day per business owner"
    return None


# ---- submit: the judge's decision ---------------------------------------------------------------------
def submit(cfg: Config, *, ref: str, decision: str, what: str = "", why: str = "", do: str = "",
           action: dict | None = None, evidence: str = "", steps: str = "", now: datetime | None = None,
           attach: dict | None = None, line: str = "") -> dict:
    """decision: ping | digest | drop. Returns {"ok": True, ...} or {"ok": False, "problems": [...]} to rewrite.

    attach: {"image_url", "link", "title", "description"}: the thing itself (an ad's creative, a campaign link,
    a product photo), sent with the ping as an embed. It never counts toward the 3 lines.
    line: the one-line digest form (the fact, then the agent's call), used whenever this ends up in a digest.

    evidence: what "why" replies with (at most 6 short lines, no headers or bullets).
    steps: what "go" hands over when the gateway can't run the action (at most 4 lines).
    """
    now = now or utcnow()
    s, team = cfg.store, cfg.team
    ev = s.event(ref)
    if ev is None:
        return {"ok": False, "problems": [f"no event {ref}"]}
    person = team.people[ev["owner"]]
    hours = Hours(person)
    if decision == "drop":
        s.db.execute("UPDATE events SET status='dropped' WHERE ref=?", (ref,))
        s.audit(ev["agent"], "judge drop", ref)
        return {"ok": True, "result": "dropped"}

    refused = not_actionable(cfg, ev, do, line, now)
    if refused:
        s.db.execute("UPDATE events SET status='dropped' WHERE ref=?", (ref,))
        s.audit(ev["agent"], "not actionable", ref, {"owner": ev["owner"], "why": refused})
        return {"ok": True, "result": f"dropped: {refused}"}
    if json.loads(ev["numbers"] or "{}").get("blind"):
        decision = "digest"  # a blind-data note is never a ping

    for label, block, cap in (("evidence", evidence, 6), ("steps", steps, 4)):
        probs = _block_problems(label, block, cap)
        if probs:
            return {"ok": False, "problems": probs}
    why = (why or "").replace(" (line not yet confirmed by you)", "")  # defaults apply quietly
    stored = json.dumps({"what": what, "why": why, "do": do, "action": action, "evidence": evidence, "steps": steps, "line": line,
                         **({"attach": attach} if attach else {})}, ensure_ascii=False)
    already = s.ping(ref)
    comp = json.loads(ev["numbers"] or "{}").get("compose") or {}
    if already and comp.get("deadline") and already["last_reply_at"] is None and ev["status"] == "pending":
        # still unanswered: the follow-up ladder speaks for it (current numbers, at most one line a day)
        s.db.execute("UPDATE events SET status='posted', action=? WHERE ref=?", (stored, ref))
        return {"ok": True, "result": "ladder"}
    # Demotions the person asked for win over the model (R24): muted kinds never ping; two dismissals in 14 days
    # turn a ping into a digest line; over the daily cap, non-red goes to the digest.
    if not ev["kind"].startswith("request.") and s.muted(ev["owner"], ev["kind"], now):
        s.db.execute("UPDATE events SET status='dropped' WHERE ref=?", (ref,))
        return {"ok": True, "result": "muted by owner"}
    is_request = ev["kind"].startswith("request.")  # someone asked for it just now: no cap, no demotion, no quiet delay
    if decision == "ping" and ev["severity"] != "red" and not is_request:
        if s.recent_dismissals(ev["owner"], ev["kind"], now=now) >= 2:
            decision = "digest"
        elif s.pings_today(ev["owner"], now) >= int(person.get("daily_cap", 3)):
            decision = "digest"
        elif L.rule_active(cfg, ev["owner"], ev["kind"], "digest"):  # learned: this person lets these go
            decision = "digest"

    involves = [p for p in (json.loads(ev["numbers"] or "{}").get("involves") or []) if p in team.people]
    if decision == "ping" and cfg.raw.get("team_channel_id") and len(set(involves) | {ev["owner"]}) >= 2:
        names = list(dict.fromkeys([ev["owner"], *involves]))
        tags = " ".join(f"<@{team.people[n]['chat_id']}>" for n in names)
        try:  # checked as a normal 3-line message, then everyone involved is tagged on line 1
            text = tags + " " + C.render(owner_id=None, what=what, why=why or None, do=do or None, ref=ref)
        except C.ComposeError as e:
            return {"ok": False, "problems": e.problems}
        poster = ev["agent"] if ev["agent"] in (cfg.raw.get("channel_agents") or list(cfg.agents)) else (cfg.raw.get("channel_via") or next(iter(cfg.agents)))
        s.queue(agent=poster, ref=ref, kind=CHANNEL_KIND, owner=ev["owner"], text=text, not_before=now, meta={"tags": names})
        s.db.execute("UPDATE events SET status='queued', action=? WHERE ref=?", (stored, ref))
        s.audit(ev["agent"], "channel post", ref, {"tags": names, "via": poster})
        return {"ok": True, "result": "channel", "text": text}
    if decision == "digest":
        if not line:
            line = what if not why else f"{what} ({why})"
            stored = json.dumps({**json.loads(stored), "line": line}, ensure_ascii=False)
        try:
            C.check(C._clean(line), max_lines=1)
        except C.ComposeError as e:
            return {"ok": False, "problems": e.problems}
        s.db.execute("UPDATE events SET status='digest', action=? WHERE ref=?", (stored, ref))
        return {"ok": True, "result": "digest"}

    try:
        if already:  # same event, materially changed: one line in its own thread
            text = C.render(owner_id=person["chat_id"], what=f"Changed: {what}", why=why or None, do=do or None, ref=ref)
        else:
            text = C.render(owner_id=person["chat_id"], what=what, why=why or None, do=do or None, ref=ref)
    except C.ComposeError as e:
        return {"ok": False, "problems": e.problems}

    not_before = now
    through = ev["severity"] == "red" and (person.get("red_in_quiet_hours", False) or json.loads(ev["numbers"] or "{}").get("through_quiet"))
    if hours.quiet(now) and not is_request and not through:
        # watching never stops; messaging waits: a non-urgent finding made at night goes at the owner's working start
        not_before = hours.next_work_start(now) if not hours.working(now) else hours.out_of_quiet(now)
    s.queue(agent=ev["agent"], ref=ref, kind="thread" if already else "ping", owner=ev["owner"], text=text, not_before=not_before,
            meta={"attach": attach} if attach else None)
    s.db.execute("UPDATE events SET status='queued', action=? WHERE ref=?", (stored, ref))
    s.audit(ev["agent"], "judge ping", ref, {"not_before": iso(not_before)})
    return {"ok": True, "result": "queued", "posts_at": iso(not_before), "text": text}


def propose(cfg: Config, agent: str, args: dict, now: datetime | None = None) -> dict:
    """A change asked for in chat goes through the same gateway: preview posted for the approver's go."""
    action, approver, reason = args["action"], args["approver"], args.get("reason", "")
    if approver not in cfg.team.people:
        return {"ok": False, "problems": [f"{approver!r} is not in team.md"]}
    t = action.get("type", "")
    if t not in cfg.actions:
        return {"ok": False, "problems": [f"{t!r} is not in actions.json; give the person steps instead"]}
    pv = G.preview(action)
    entity = f"{t}:{action.get('params', {}).get('id', '?')}"
    ref = cfg.store.add_request(agent=agent, owner=approver, action_type=t, entity=entity, summary=pv, now=now)
    what = f"You asked: {pv[5:] if pv.startswith('Will ') else pv}"
    r = submit(cfg, ref=ref, decision="ping", what=what, why=reason, do="Run it",
               action=action, evidence=reason, steps=args.get("steps", ""), now=now)
    if not r.get("ok"):
        cfg.store.db.execute("UPDATE events SET status='dropped' WHERE ref=?", (ref,))
        return r
    return {"ok": True, "ref": ref, "posts_at": r.get("posts_at"), "say_to_person": "Posted for your go."}


def _block_problems(label: str, text: str, cap: int) -> list[str]:
    if not text:
        return []
    lines = text.strip().split("\n")
    out = []
    if len(lines) > cap:
        out.append(f"{label}: {len(lines)} lines; the limit is {cap}")
    for i, l in enumerate(lines, 1):
        if len(l) > C.MAX_LINE:
            out.append(f"{label} line {i} is over {C.MAX_LINE} characters")
        if C._MARKDOWN.search(l):
            out.append(f"{label} line {i} has a header, bullet or bold")
        if C._DASHES.search(l):
            out.append(f"{label} line {i} has a long dash")
    return out


# ---- post ------------------------------------------------------------------------------------------------
DIRECT = ("calibration", "learn", "ask", "intro", "notice", "question")  # always a DM to the person
CHANNEL_KIND = "channel"  # one post in the team channel (harness.json "team_channel_id"), tagging everyone involved



def served(cfg: Config, agent: str) -> list[str]:
    """Everyone this agent may DM: owners of its kinds, their managers, and readers."""
    out = []
    for kind, row in cfg.team.kinds.items():
        if row.get("agent") != agent or row.get("angle_of"):
            continue
        owner = cfg.team.people.get(row.get("owner"))
        b = cfg.team.manager_of(owner) if owner else None
        for name in [row.get("owner"), b["name"] if b else None, *(row.get("readers") or [])]:
            if name and name in cfg.team.people and name not in out:
                out.append(name)
    return out


SIGN_OFFS = ("Have a great day.", "Have a good one.", "Talk soon.")
AGENT_NAME: dict[str, str] = {}  # agent -> how it introduces itself; harness.json agents.<a>.display wins


def _join_areas(xs: list[str]) -> str:
    xs = list(dict.fromkeys(x for x in xs if x))
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def manager_agent(cfg: Config, person: str) -> str | None:
    """The one agent whose intro carries a manager's line: the agent covering most of their reports' areas (ties go
    to the agent listed first in harness.json). None when nobody reports to them."""
    counts: dict[str, int] = {}
    for r in cfg.team.reports_of(person):
        for kind, row in cfg.team.kinds.items():
            if row.get("owner") == r and not row.get("angle_of") and row.get("agent") in cfg.agents:
                counts[row["agent"]] = counts.get(row["agent"], 0) + 1
    order = list(cfg.agents)
    return max(counts, key=lambda a: (counts[a], -order.index(a))) if counts else None


def _team_line(cfg: Config, agent: str, person: str, lead: bool = False) -> str:
    """For a manager, in ONE agent's intro only (manager_agent): they'll hear when their people haven't picked
    something up. lead: it follows their own areas, so it opens with "And if". "" on every other agent."""
    if manager_agent(cfg, person) != agent:
        return ""
    reps = sorted(cfg.team.reports_of(person))
    if not reps:
        return ""
    verb = "hasn't" if len(reps) == 1 else "haven't"
    return f"{'And if' if lead else 'If'} {_or_join(reps)} {verb} picked something up after a few reminders, I'll let you know."


def _or_join(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " or " + xs[-1]


def intro_text(cfg: Config, agent: str, person: str) -> str:
    """One intro per person, plain and short: hello, who it is, what it watches for them, then (for a manager, in
    one agent only) a line that they'll hear when their people haven't picked something up, then a sign-off.

    * a person's written "intro": {"<agent>": "..."} is sent verbatim, and only from that agent; every other agent
      sends them no intro;
    * otherwise it is built from the kinds rows they own on this agent ("area", plain words);
    * an agent with nothing of theirs (and no manager line) sends no intro: "".
    No list of lines: those come up in conversation."""
    p = cfg.team.people.get(person, {})
    written = p.get("intro") or {}
    if written:  # the person's one written intro, verbatim, from that agent only; other agents send none
        own = written.get(agent) if isinstance(written, dict) else None
        return own.strip() if own else ""
    sign = SIGN_OFFS[sum(map(ord, person + agent)) % len(SIGN_OFFS)]  # a few natural variants, so they don't all read the same
    name = cfg.agents.get(agent, {}).get("display") or AGENT_NAME.get(agent) or agent[:1].upper() + agent[1:]
    first = person.split()[0]
    owned = []
    for kind, row in cfg.team.kinds.items():
        if row.get("agent") == agent and not row.get("angle_of") and row.get("owner") == person:
            owned.append(row.get("area") or kind.split(".")[0].replace("_", " "))
    team_line = _team_line(cfg, agent, person, lead=bool(owned))
    if owned:
        body = f"I'll keep an eye on {_join_areas(owned)} and message you when something there needs you."
    elif team_line:
        body = ""
    else:
        return ""  # nothing of theirs on this agent (a reader, or a manager whose line is in another agent's intro)
    return " ".join(x for x in (f"Hi {first}, {name} here.", body, team_line, sign) if x)


def queue_intros(cfg: Config, agent: str, now: datetime | None = None) -> list[str]:
    """One intro DM per person, before anything else, recorded and never resent; an agent with no intro for a
    person (intro_text is "") queues nothing for them. Shadow-mode intros are recorded separately (shadow=1), so
    going live still introduces the agent to the real person."""
    now = now or utcnow()
    s = cfg.store
    s.db.execute("CREATE TABLE IF NOT EXISTS intros (agent TEXT, person TEXT, shadow INTEGER, queued_at TEXT, PRIMARY KEY (agent, person, shadow))")
    sh = 1 if cfg.shadow_to else 0
    done = []
    for person in served(cfg, agent):
        if s.db.execute("SELECT 1 FROM intros WHERE agent=? AND person=? AND shadow=?", (agent, person, sh)).fetchone():
            continue
        text = intro_text(cfg, agent, person)
        if not text:
            continue
        s.queue(agent=agent, ref=f"INTRO:{person}", kind="intro", owner=person, text=text, not_before=now)
        s.db.execute("INSERT INTO intros VALUES(?,?,?,?)", (agent, person, sh, iso(now)))
        done.append(person)
    return done


FOLLOW = ("thread", "remind", "remind_red", "close")  # follow-ups on an item already posted


def _post(chat, fn, *args, attach=None, reply_to=None, **kw):
    """Call a Discord send, passing attachment / reply-to only when there is one (test fakes take no extra kwargs)."""
    if attach:
        kw["attach"] = attach
    if reply_to:
        kw["reply_to"] = reply_to
    return getattr(chat, fn)(*args, **kw)


def post_tick(cfg: Config, agent: str, chat, now: datetime | None = None) -> list[str]:
    now = now or utcnow()
    s = cfg.store
    if s.stopped(f"agent:{agent}", "pings"):
        return []
    L.ensure(s)
    a_cfg = cfg.agents[agent]
    shadow = cfg.shadow_to
    dm_agent = (a_cfg.get("delivery") or ("channel" if a_cfg.get("ping_channel_id") else "dm")) == "dm"
    channel = a_cfg.get("ping_channel_id")
    sent = []
    sent_to: dict[str, int] = {}
    pace = int(cfg.raw.get("max_per_person_per_tick", 2))
    due = s.due_outbox(agent, now)
    gap = timedelta(minutes=0 if shadow else float(cfg.raw.get("min_gap_minutes", 25)))
    if gap:
        due = sorted(due, key=lambda r: (0 if _urgent(s, r) else 1, r["id"]))  # most important, then oldest, first
    if shadow and len(due) >= 2 and cfg.raw.get("shadow_batch_note", True) and not _recent_switch(s, "shadow_batch_label", now, timedelta(minutes=30)):
        try:  # the test compresses time; say so once at the top of the batch
            _post(chat, "dm", shadow, SHADOW_BATCH_NOTE, mentions=False)
            s.set_switch("shadow_batch_label", iso(now), "proactive-harness")
        except Exception:
            pass
    due = sorted(due, key=lambda r: 1 if r["kind"] == "close" else 0)  # a close goes last, so it can ride along with another message
    folded: set = set()
    write_until = time.monotonic() + float(cfg.raw.get("write_budget_seconds", 75))
    for row in due:
        if row["id"] in folded:
            continue
        if gap and not _exempt(s, row) and not _spaced(s, row["owner"], now, gap):
            continue  # a gap between any two messages to one person; it waits its turn
        if row["kind"] == "question" and not _quiet_moment(s, row["owner"], now):
            continue  # line questions only at a quiet moment, never next to a summary or a burst of pings
        if row["kind"] in ("ping", "remind", "remind_red", "thread", CHANNEL_KIND) and row["ref"]:
            ev0 = s.event(row["ref"])
            if ev0 is not None and ev0["status"] in ("resolved", "expired", "dropped", "dismissed", "done") and row["kind"] != "thread":
                # it cleared while it waited (e.g. overnight): nothing is sent
                s.db.execute("UPDATE outbox SET sent_at=?, error='cleared before sending' WHERE id=?", (iso(now), row["id"]))
                continue
        if sent_to.get(row["owner"], 0) >= pace and row["kind"] not in ("remind_red",):
            continue  # never a flood: at most `pace` messages per person per tick; the rest wait their turn, in order
        sent_to[row["owner"]] = sent_to.get(row["owner"], 0) + 1
        meta = json.loads(row["meta"] or "{}") if "meta" in row.keys() else {}
        attach = meta.get("attach")
        reply_to = meta.get("reply_to")
        text = row["text"]
        riders = []
        to_channel = row["kind"] == CHANNEL_KIND or meta.get("channel")
        if row["kind"] in WRITE_KINDS and not to_channel and (dm_agent or row["kind"] in DIRECT) and not meta.get("written"):
            # the agent's model writes the text from the item's facts; a code check (numbers from the facts, no codes,
            # no emojis, no stacked labels) or the clean template. A close due for the same person rides along.
            if row["kind"] != "close":
                riders = [r for r in due if r["kind"] == "close" and r["owner"] == row["owner"] and r["id"] not in folded and r["id"] != row["id"]]
            text, src = _write_out(cfg, agent, row, meta, riders, now, use_model=time.monotonic() < write_until)
            meta["written"] = src
            if riders:
                meta["merged"] = [r["id"] for r in riders]
            s.db.execute("UPDATE outbox SET text=?, meta=? WHERE id=?", (text, json.dumps(meta), row["id"]))
        if row["kind"] in WITH_IMAGE:
            # a message about an ad, creative or product carries its image, whatever its kind (ping, reminder,
            # summary, close); a summary of several carries each one's
            refs = [r for r in (meta.get("refs") or [row["ref"]]) if r] + [r["ref"] for r in riders if r["ref"]]
            found = _attaches(s, ([attach] if isinstance(attach, dict) else attach or []), refs)
            attach = (found[0] if len(found) == 1 else found[:5]) if found else None
        try:
            if shadow:
                # shadow (test) mode: the shadow user's DM only, a label line, then the real message unchanged
                ch, mid = _post(chat, "dm", shadow, shadow_label(cfg, agent, row) + "\n" + text, mentions=False, attach=attach, reply_to=reply_to)
                tid = ch
            elif row["kind"] == CHANNEL_KIND or meta.get("channel"):
                ch = str(cfg.raw["team_channel_id"])
                mid = _post(chat, "post", ch, text, attach=attach)
                tid = ch
            elif dm_agent or row["kind"] in DIRECT:
                person = cfg.team.people[row["owner"]]
                try:
                    ch, mid = _post(chat, "dm", person["chat_id"], text, attach=attach, reply_to=reply_to)
                except Exception as e:
                    if _dm_failed(cfg, agent, chat, row, e, now):
                        continue
                    raise
                tid = ch
            elif row["kind"] in FOLLOW:
                p = s.ping(row["ref"])
                if p is None or not p["thread_id"]:
                    raise RuntimeError("no thread for this ref")
                ch = tid = p["thread_id"]
                mid = _post(chat, "post_in_thread", tid, text, attach=attach)
            else:
                ch = channel
                mid = _post(chat, "post", channel, text, attach=attach)
                first = C._MENTION.sub("", text.split("\n")[0]).strip()
                tid = chat.start_thread(channel, mid, first[:95])  # the thread is named after what moved; no ref
            if row["kind"] in ("ping", "digest", CHANNEL_KIND):
                for r in dict.fromkeys(meta["refs"] if "refs" in meta else [row["ref"]]):
                    if row["kind"] == "digest" and s.ping(r):
                        continue  # a ladder item listed in a digest keeps its own ping row
                    sev = (s.event(r) or {"severity": None})["severity"]
                    s.db.execute("INSERT OR REPLACE INTO pings(ref,agent,channel_id,message_id,thread_id,posted_at,sev_at_post) VALUES(?,?,?,?,?,?,?)",
                                 (r, agent, ch, mid, tid, iso(now), sev))
                    if row["kind"] in ("ping", CHANNEL_KIND):
                        s.db.execute("UPDATE events SET status='posted', last_news=? WHERE ref=?", (iso(now), r))
            elif row["kind"] in FOLLOW:
                s.db.execute("UPDATE events SET status=CASE WHEN status IN ('queued','pending') THEN 'posted' ELSE status END WHERE ref=?", (row["ref"],))
            s.db.execute("INSERT OR REPLACE INTO sent VALUES(?,?,?,?,?,?,?,?)",
                         (str(mid), str(ch), agent, row["kind"], row["ref"], row["owner"],
                          json.dumps({"lines": meta["lines"]}) if meta.get("lines") else None, iso(now)))
            s.db.execute("UPDATE outbox SET sent_at=? WHERE id=?", (iso(now), row["id"]))
            for r in riders:  # the close went out inside this message
                folded.add(r["id"])
                s.db.execute("UPDATE outbox SET sent_at=?, error=? WHERE id=?", (iso(now), f"sent inside outbox {row['id']}", r["id"]))
            sent.append(row["ref"])
            if row["kind"] in ("ping", CHANNEL_KIND) and row["ref"]:
                evk = s.event(row["ref"])
                if evk is not None and not evk["kind"].startswith(("request.", "ops.")):
                    L.maybe_ask(cfg, agent, row["owner"], evk["kind"], now)
        except Exception as e:  # leave it queued for the next tick, unless it can never send
            msg = str(e)[:200]
            if "no thread" in msg:
                s.db.execute("UPDATE outbox SET error=? WHERE id=?", (msg, row["id"]))
            s.audit("proactive-harness", "post failed", row["ref"], {"error": msg})
    return sent


WRITE_KINDS = ("ping", "remind", "remind_red", "digest", "close")
WITH_IMAGE = ("ping", "remind", "remind_red", "digest", "close", "thread", CHANNEL_KIND)


def _item_attach(s: Store, ref: str):
    """The item's own image/link (stored with the event since 2026-12-09; before that only on its ping's outbox row)."""
    ev = s.event(ref)
    if ev is None:
        return None
    a = json.loads(ev["action"] or "{}").get("attach") or (json.loads(ev["numbers"] or "{}").get("compose") or {}).get("attach")
    if a:
        return a
    r = s.db.execute("SELECT meta FROM outbox WHERE ref=? AND meta LIKE '%\"attach\"%' ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
    return json.loads(r["meta"] or "{}").get("attach") if r else None


def _attaches(s: Store, have: list, refs: list) -> list:
    out, seen = [], set()
    for a in [*have, *[_item_attach(s, r) for r in dict.fromkeys(refs)]]:
        for x in (a if isinstance(a, list) else [a] if a else []):
            k = x.get("image_url") or x.get("link") or x.get("title")
            if k and k not in seen:
                seen.add(k)
                out.append(x)
    return out


def _can_do(cfg: Config, ev) -> list[str]:
    """What the agent itself can do about an item, so the message offers it instead of ordering the person:
    a change the gateway can run on their yes (actions.json row via=local, writes on), else nothing beyond a
    reminder. Never claims an ability it doesn't have."""
    parts = json.loads(ev["action"] or "{}")
    typed = parts.get("action") or (json.loads(ev["numbers"] or "{}").get("compose") or {}).get("action")
    out = []
    if typed and cfg.store.switch("writes", "off") == "on" and (cfg.actions.get(typed.get("type")) or {}).get("via") == "local":
        out.append(f"make this change myself if they say yes: {G.preview(typed)}")
    return out


def _write_out(cfg: Config, agent: str, row, meta: dict, riders: list, now: datetime, *, use_model: bool = True) -> tuple[str, str]:
    """The clean text for one queued DM (see writer.py): the items' own facts, when it was first sent (reminders),
    and any close riding along."""
    from . import writer as W
    s = cfg.store
    refs = [r for r in (meta.get("refs") or [row["ref"]]) if r]
    details, can = [], []
    for r in refs[:5]:
        ev = s.event(r)
        if ev is None:
            continue
        parts = json.loads(ev["action"] or "{}")
        d = {k: parts[k] for k in ("what", "why", "do") if parts.get(k)}
        if d:
            details.append(d)
        can.extend(_can_do(cfg, ev))
    first = ""
    if row["kind"] in ("remind", "remind_red") and row["ref"]:
        p = s.ping(row["ref"])
        person = cfg.team.people.get(row["owner"])
        if p is not None and p["posted_at"] and person:
            from .timeutil import when_words
            first = when_words(Hours(person), from_iso(p["posted_at"]), now)
    try:
        return W.outbound(cfg, agent, row["kind"], row["text"], details=details, also=[r["text"] for r in riders],
                          first_sent=first, can_do=can, call=None if use_model else (lambda _p: ""))
    except Exception as e:  # never lose a message over the writer
        s.audit("proactive-harness", "writer failed", row["ref"], {"error": str(e)[:160]})
        m, b = W.clean(row["text"])
        extra = [W.clean(r["text"])[1] for r in riders]
        body = "\n".join(x for x in [b, *extra] if x)
        return (f"{m} {body}" if m else body), "template"


def _dm_failed(cfg: Config, agent: str, chat, row, err: Exception, now: datetime) -> bool:
    """A DM to an owner was refused by Discord (no shared server, or DMs from server members off: HTTP 403,
    code 50007). Record a clear failure, stop retrying that message, and tell the fallback person (config
    "dm_fallback_to", else the team's escalate_to) with the message that didn't land. True when handled."""
    from .chat.base import ChatError
    if not isinstance(err, ChatError) or err.http not in (400, 403, 404):
        return False  # network or rate limit: leave it queued for the next tick
    s = cfg.store
    name = row["owner"]
    why = f"Discord {err.http}" + (f" code {err.code}" if err.code else "")
    s.db.execute("UPDATE outbox SET error=? WHERE id=?", (f"can't DM {name}: {why}", row["id"]))
    s.audit("proactive-harness", "dm failed", row["ref"], {"agent": agent, "person": name, "error": why})
    fb = cfg.team.people.get(cfg.raw.get("dm_fallback_to") or cfg.team.escalate_to or "")
    if fb and fb["name"] != name:
        try:
            chat.dm(fb["chat_id"], f"I can't DM {name} ({why}), so this didn't reach them. They need to share a server with "
                                         f"this bot and allow DMs from its members.\n{row['text']}", mentions=False)
        except Exception as e2:
            s.audit("proactive-harness", "dm fallback failed", row["ref"], {"error": str(e2)[:120]})
    return True


SHADOW_BATCH_NOTE = "[test: in live use these would arrive spread across the day]"


def _urgent(s: Store, row) -> bool:
    """A red reminder, or a ping / team-channel post for an item that is red."""
    if row["kind"] == "remind_red":
        return True
    if row["kind"] in ("ping", CHANNEL_KIND) and row["ref"]:
        ev = s.event(row["ref"])
        return ev is not None and ev["severity"] == "red"
    return False


def _exempt(s: Store, row) -> bool:
    """No gap for urgent items, and for direct answers to something the person just said (kind "thread": replies,
    confirm-backs, "Done:"; kind "notice")."""
    return row["kind"] in ("thread", "notice") or _urgent(s, row)


def _last_sent(s: Store, person: str, kinds: tuple | None = None) -> datetime | None:
    q = "SELECT MAX(sent_at) FROM outbox WHERE owner=? AND sent_at IS NOT NULL AND error IS NULL"
    args: list = [person]
    if kinds:
        q += f" AND kind IN ({','.join('?' * len(kinds))})"
        args += list(kinds)
    v = s.db.execute(q, args).fetchone()[0]
    return from_iso(v) if v else None


def _spaced(s: Store, person: str, now: datetime, gap: timedelta) -> bool:
    last = _last_sent(s, person)
    return last is None or now - last >= gap


def _quiet_moment(s: Store, person: str, now: datetime) -> bool:
    """When a line question may go: not within 2 hours of a daily summary, and nothing pinged in the last hour
    (unless they just acted on something: replied in the last 10 minutes)."""
    dg = _last_sent(s, person, ("digest",))
    if dg and now - dg < timedelta(hours=2):
        return False
    acted = s.db.execute("SELECT MAX(p.last_reply_at) FROM pings p JOIN events e ON e.ref=p.ref WHERE e.owner=?", (person,)).fetchone()[0]
    if acted and now - from_iso(acted) <= timedelta(minutes=10):
        return True
    pg = _last_sent(s, person, ("ping", "remind", "remind_red", CHANNEL_KIND))
    return not (pg and now - pg < timedelta(hours=1))


def _recent_switch(s: Store, name: str, now: datetime, within: timedelta) -> bool:
    v = s.switch(name, "")
    try:
        return bool(v) and now - from_iso(v) < within
    except Exception:
        return False


def digest_time(cfg: Config, agent: str, person: dict) -> tuple[int, int]:
    """A person's daily summary time (local): their own "digest_at", else the agent's (harness.json
    agents.<a>.digest_at), else their working start + 30 minutes."""
    at = person.get("digest_at") or cfg.agents.get(agent, {}).get("digest_at")
    if not at:
        st = (person.get("working_hours") or "10:00-19:00").split("-")[0]
        hh, mm = map(int, st.split(":"))
        t = hh * 60 + mm + 30
        return (t // 60) % 24, t % 60
    hh, mm = map(int, at.split(":"))
    return hh, mm


def shadow_label(cfg: Config, agent: str, row) -> str:
    """The first line of every shadow message: who it would have gone to, and where."""
    a_cfg = cfg.agents.get(agent, {})
    ch = a_cfg.get("ping_channel_id")
    if row["kind"] == CHANNEL_KIND or (json.loads(row["meta"] or "{}") if "meta" in row.keys() else {}).get("channel"):
        tags = (json.loads(row["meta"] or "{}") if "meta" in row.keys() else {}).get("tags") or [row["owner"]]
        return f"[test → would post in #{cfg.raw.get('team_channel_name', 'team')}, tagging {', '.join(tags)}]"
    if (a_cfg.get("delivery") or ("channel" if a_cfg.get("ping_channel_id") else "dm")) == "dm" or not ch or row["kind"] in DIRECT:
        return f"[test → would DM {row['owner']}]"
    where = f"its thread in <#{ch}>" if row["kind"] == "thread" else f"<#{ch}>"
    return f"[test → would go to {row['owner']} in {where}]"


def shadow_replies(cfg: Config, agent: str, chat, adapters: dict | None = None, now: datetime | None = None) -> int:
    """Shadow mode: read the shadow user's replies in this agent's DM and act on them as if they came from the
    owner's own DM or thread (the author is still the shadow user, per Discord, so approvals are checked against
    that person). Plain questions are left to the agent. The first call only marks where to start, so old DM
    history is never replayed. Returns how many answers were posted."""
    shadow = cfg.shadow_to
    if not shadow:
        return 0
    person = cfg.team.by_chat.get(str(shadow))
    if person is None:
        return 0
    s = cfg.store
    ch = chat.open_dm(shadow)
    key = f"thread_seen:{ch}"
    if s.switch(key, "") == "":
        msgs = chat.latest(ch, limit=1)
        s.set_switch(key, msgs[0]["id"] if msgs else "0", "proactive-harness")
        return 0
    out = dm_reply(cfg, agent, person["name"], chat, adapters, now)
    if out.get("say"):
        chat.dm(shadow, "[test reply]\n" + out["say"], mentions=False)
        return 1
    return 0


# ---- replies: Proactive Harness reads its own threads ------------------------------------------------------------------
# Replies are read by meaning: no message ever teaches reply syntax. An acknowledgement to several items covers all of
# them; a reply aimed at one is matched to it by its words (or the agent's model); only when it's still unclear is the
# person asked back once, naming the items.
ACK = re.compile(r"(?i)\b(will (?:check|do|look|see|handle|fix|sort|take care)|on it|take care|taking care|looking into|look into|"
                 r"noted|got it|ok(?:ay)?|sure|fine|thik|theek|haan|ha+n?|ji|dekh(?:ta|ti|unga|lunga|leta|lete|enge)?|karta|kar (?:dunga|deta|lenge)|"
                 r"handle|handling|will be done|done|sorted|fixing|checking|thanks|thank you)\b")
BOTH = re.compile(r"(?i)\b(both|all|all of them|both of them|dono|donon|sab|sabhi|everything|each)\b")
ORDINALS = {0: r"first|1st|pehl[aie]|top", 1: r"second|2nd|doosr[aie]|dusr[aie]", 2: r"third|3rd|teesr[aie]", -1: r"last|aakhri|akhri"}
_STOP_WORDS = {"data", "feed", "stuck", "since", "the", "and", "for", "has", "been", "days", "with", "from", "product",
               "campaign", "one", "item", "line", "this", "that", "out", "now", "list", "more"}
# what a reply asks for, never which item it means
_INTENT_WORDS = {"later", "why", "yes", "go", "no", "not", "stop", "done", "undo", "ok", "okay", "snooze", "drop", "approve",
                 "tomorrow", "today", "kal", "baad", "mein", "haan", "nahi", "please", "do", "it", "check", "will", "take", "care"}
# stale-data kinds: an acknowledged one closes with "when it's updating again" (harness.json "stale_kinds" adds more)
STALE_KINDS = ("dev.pipeline", "tech.stale_data")
ASK ="What should I watch instead, or what was off?"
_DIGEST_PICK = re.compile(r"^(?:<@!?\d+>\s*)*(go|yes|later|why|stop these|stop|no|done|undo)\s+#?([1-5])$", re.I)


def _digest_pick(text: str) -> tuple[str, int | None]:
    m = _DIGEST_PICK.match(" ".join(text.strip().split()))
    return (m.group(1), int(m.group(2))) if m else (text, None)


def _line_ref(s: Store, message_id: str | None, n: int | None) -> str | None:
    if not message_id:
        return None
    row = s.db.execute("SELECT meta FROM sent WHERE message_id=?", (str(message_id),)).fetchone()
    lines = (json.loads(row["meta"] or "{}").get("lines") or []) if row else []
    if n is None:
        return lines[0] if len(lines) == 1 else None  # a one-item digest needs no number
    return lines[n - 1] if 0 < n <= len(lines) else None


def process_threads(cfg: Config, agent: str, chat, adapters: dict | None = None, now: datetime | None = None) -> int:
    """Read every open ping thread's new human messages (author ID from Discord, never from a model), act on
    each, and post the answer in the thread. Returns how many replies were handled."""
    now = now or utcnow()
    s = cfg.store
    since = iso(now - timedelta(days=8))
    # channel threads only; with an agent connected, the agent answers DMs itself (context/update/act tools)
    threads = s.db.execute("SELECT DISTINCT thread_id FROM pings WHERE agent=? AND thread_id IS NOT NULL AND thread_id != channel_id AND posted_at>=?", (agent, since)).fetchall()
    handled = 0
    for t in threads:
        tid = t["thread_id"]
        last = s.switch(f"thread_seen:{tid}", "0")
        try:
            msgs = chat.latest(tid, limit=20)
        except Exception as e:
            s.audit("proactive-harness", "thread read failed", None, {"thread": tid, "error": str(e)[:120]})
            continue
        new = [m for m in reversed(msgs) if not m["bot"] and _key(m["id"]) > _key(last)]
        for m in new:
            out = handle(cfg, agent, tid, m, adapters, now)
            if out:
                chat.post_in_thread(tid, out)
            handled += 1
        if msgs:
            s.set_switch(f"thread_seen:{tid}", max(msgs, key=lambda x: _key(x["id"]))["id"], "proactive-harness")
    return handled


def handle(cfg: Config, agent: str, thread_id: str, m: dict, adapters: dict | None, now: datetime, ref: str | None = None) -> str | None:
    """One human message in a ping thread (or a DM) -> the exact line to post back (or None)."""
    s, team = cfg.store, cfg.team
    L.ensure(s)
    content = m["content"].strip()
    if re.match(r"^<@!?\d+>", content) and parse(content, now=now, hours=Hours({}), default_later_hours=cfg.later_hours).kind == "text":
        return None  # a question for the agent itself; Hermes answers @mentions
    content, n = _digest_pick(content)
    if ref is None:
        shared = [r["ref"] for r in s.db.execute("SELECT ref FROM pings WHERE thread_id=?", (str(thread_id),))]
        if len(shared) == 1:
            ref = shared[0]
        elif shared:  # a digest's thread: the reply is matched to its line(s) by meaning
            mid = s.db.execute("SELECT message_id FROM pings WHERE thread_id=? LIMIT 1", (str(thread_id),)).fetchone()["message_id"]
            ref = _line_ref(s, mid, n)
            if ref is None:
                pr0 = parse(content, now=now, hours=Hours({}), default_later_hours=cfg.later_hours)
                if pr0.kind == "text":
                    a = L.open_ask(cfg, agent, thread_id, now)
                    return L.answer_ask(cfg, a, content, now) if a else None
                picked = pick_items(cfg, agent, content, shared)
                if picked is None:
                    return ask_which(cfg, shared)
                if len(picked) > 1:  # "later both": each item gets the same answer
                    outs = [handle(cfg, agent, thread_id, dict(m, content=content), adapters, now, ref=r) for r in picked]
                    return "\n".join(o for o in outs if o) or None
                ref = picked[0]
    if ref is None:
        return None
    ev = s.event(ref)
    if ev is None:
        return None
    author = team.by_chat.get(str(m["author_id"]))
    who = author["name"] if author else f"chat:{m['author_id']}"
    owner = team.people[ev["owner"]]
    parts = json.loads(ev["action"] or "{}")
    typed = parts.get("action")
    ckey = f"confirm:{thread_id}:{ref}"
    pending = s.switch(ckey, "")
    model = _model(cfg, agent, parts.get("do") or "")
    if pending:  # we asked "…?": a clear yes runs what was asked about, a no drops it
        s.set_switch(ckey, "", "proactive-harness")
        ans = understand(content, now=now, hours=Hours(owner), default_later_hours=cfg.later_hours, model=model)
        if ans.kind == "go" and ans.confidence >= CONFIRM_AT and not ans.change:
            p0 = json.loads(pending)
            until = datetime.fromisoformat(p0["until"]) if p0.get("until") else None
            pr, reason, confirmed = Parsed(p0["kind"], until=until, change=p0.get("change"), confidence=1.0, source="confirmed"), "", True
        elif ans.kind == "stop":
            return "Ok, leaving it."
        else:
            pending, confirmed = "", False
    if not pending:
        confirmed = False
        cmd, reason = L.split_reason(content)
        pr = parse(cmd, now=now, hours=Hours(owner), default_later_hours=cfg.later_hours)
        if pr.kind == "go" and reason:
            pr.change = parse_change(reason)
        if pr.kind == "text":
            pr, reason = understand(content, now=now, hours=Hours(owner), default_later_hours=cfg.later_hours, model=model), ""
            if pr.change and pr.change.get("pct") is not None:
                reason = f"{pr.change['pct']:g}%"  # learned sizes see what people approved
        if pr.kind == "text":
            a = L.open_ask(cfg, agent, thread_id, now)
            if a:
                return L.answer_ask(cfg, a, content, now)
        # never act on a guess: an unsure reading is checked once in one line (money out always is, below)
        if pr.kind not in ("text", "why") and pr.confidence < CONFIRM_AT:
            s.set_switch(ckey, json.dumps({"kind": pr.kind, "change": pr.change, "until": pr.until.isoformat() if pr.until else None}), "proactive-harness")
            return _confirm_question(ev, parts, typed, pr, owner)
    s.db.execute("UPDATE pings SET last_reply_at=? WHERE ref=?", (iso(now), ref))
    s.audit(who, f"reply {pr.kind}", ref, {"text": content[:200], "chat_id": m["author_id"]})
    if reason:
        L.record_reason(cfg, ev["owner"], ev["kind"], ref, pr.kind, reason, now)

    if pr.kind == "later":
        s.clear_timers(ref, "snooze")
        laters = ev["laters"] + 1
        s.db.execute("UPDATE events SET status='snoozed', laters=? WHERE ref=?", (laters, ref))
        s.react(ev["owner"], ev["kind"], "later", ref, now=now)
        s.timer(ref, "snooze", pr.until)
        if laters >= 2 and ev["severity"] == "red":
            b = team.manager_of(owner)
            if b:
                return f"<@{b['chat_id']}> This one is red and {owner['name']} has snoozed it twice. Can you take it or nudge {owner['name']}?"
        return f"Ok, back on this {Hours(owner).local(pr.until).strftime('%a %H:%M')}."

    if pr.kind in ("stop", "stop_kind"):
        s.react(ev["owner"], ev["kind"], "stop", ref, note=reason or pr.note, now=now)
        s.db.execute("UPDATE events SET status='dismissed' WHERE ref=?", (ref,))
        s.clear_timers(ref)
        asked = not reason and not ev["kind"].startswith("ops.carryover") and L.ask(cfg, agent, thread_id, ref, ev["owner"], now)
        tail = f" {ASK}" if asked else (" Noted why." if reason else "")
        if pr.kind == "stop_kind":
            s.mute(ev["owner"], ev["kind"], None)
            return f"Ok, no more {L._label(cfg, ev['kind'])} pings for you. Tell me any time if you want them back.{tail}"
        return f"Ok, dropped.{tail}"

    if pr.kind == "why":
        s.react(ev["owner"], ev["kind"], "why", ref, now=now)
        ev_lines = parts.get("evidence") or (f"Why: {parts['why']}" if parts.get("why") else parts.get("what") or "No more detail saved.")
        angles = s.facts(ev["id"])
        return ev_lines + ("\n" + "\n".join(angles[:2]) if angles else "")

    if pr.kind == "done":
        s.react(ev["owner"], ev["kind"], "done", ref, now=now)
        if ev["kind"].startswith("ops.carryover"):  # a carried-over task: done closes it, nothing to measure
            s.db.execute("UPDATE events SET status='done' WHERE ref=?", (ref,))
            s.clear_timers(ref)
            return "Closed. Thanks."
        s.db.execute("UPDATE events SET status='approved' WHERE ref=?", (ref,))
        _after_action(s, ev, now)
        return "Noted. I'll check the result tomorrow and in a week."

    if pr.kind == "undo":
        if content.lower().startswith("undo stop"):
            s.db.execute("DELETE FROM mutes WHERE person=? AND kind=?", (ev["owner"], ev["kind"]))
            return f"Ok, {L._label(cfg, ev['kind'])} pings are back on."
        res = G.undo(s, adapters or {}, cfg.actions, ref=ref, approver=who)
        return res["line"] or "I can't undo that here. " + (parts.get("steps_undo") or "Put the old value back by hand.")

    if pr.kind == "go":
        if typed and pr.change:
            typed = _apply_change(typed, pr.change)
        s.react(ev["owner"], ev["kind"], "go", ref, now=now)
        steps = parts.get("steps") or "No steps were saved; @mention me for them."
        if not typed:
            s.db.execute("UPDATE events SET status='approved' WHERE ref=?", (ref,))
            _after_action(s, ev, now)
            return f"Over to you, {who}:\n{steps}"
        try:
            row = G.check(s, team, cfg.actions, ref=ref, action={**typed, "agent": ev["agent"]}, approver_chat=m["author_id"], now=now)
        except G.GatewayError as e:
            reason_ = str(e)
            if "needs a go from" in reason_ or "named approver" in reason_:
                return f"{reason_[0].upper()}{reason_[1:]}. <@{owner['chat_id']}>"
            s.db.execute("UPDATE events SET status='approved' WHERE ref=?", (ref,))
            _after_action(s, ev, now)
            return f"{G.preview(typed)} I can't run it ({reason_}). Steps:\n{steps}"
        if row["mode"] == "named_go" and not confirmed:  # money out: always one explicit check first
            s.set_switch(ckey, json.dumps({"kind": "go", "change": pr.change, "until": None}), "proactive-harness")
            pv = G.preview(typed).removeprefix('Will ').rstrip('.')
            return (f"Money out: {pv}. Shall I go ahead?" if typed.get("type") in G.MONEY_OUT else f"{pv[:1].upper()}{pv[1:]}. Shall I go ahead?")
        res = G.execute(s, adapters or {}, row, ref=ref, action=typed, approver=who, approver_chat=m["author_id"])
        s.db.execute("UPDATE events SET status='approved' WHERE ref=?", (ref,))
        if res["status"] == "done":
            cur = s.latest(ev["entity"], ev["metric"]) if ev["metric"] else None
            s.db.execute("UPDATE events SET value_at_action=? WHERE ref=?", (cur[0] if cur else ev["value"], ref))
            _after_action(s, ev, now)
            return res["line"] + (" Reply undo to revert." if row.get("undo") else "")
        if res["status"] == "handed_over":
            _after_action(s, ev, now)
            link = typed.get("approve_link")
            return f"{G.preview(typed)} " + (f"Approve here: {link}" if link else f"Steps:\n{steps}")
        return res["line"]

    return None  # not understood: no syntax lesson; the agent answers it as a normal message


def dm_reply(cfg: Config, agent: str, person: str, chat, adapters: dict | None = None, now: datetime | None = None) -> dict:
    """For DM delivery: the agent calls this when the person replies in its DM. Proactive Harness reads the DM itself (the
    author is that person, per Discord), works out which ping it answers, acts, and returns the exact text to send.

    Which ping: the platform's reply-to (the referenced message_id, stored when posting; on a digest the line is
    matched by meaning), else the open items in this DM matched by the reply's words (an acknowledgement covers all of
    them), else it asks back once, naming them. A "go" is never guessed between several.
    Also here: calibration replies ("ok all", "bleeder 1500"), "my rules", "forget 2", and the answer to
    "what should I watch instead?". {"say": None} means it wasn't for Proactive Harness: answer it normally."""
    now = now or utcnow()
    s, team = cfg.store, cfg.team
    L.ensure(s)
    p = team.people.get(person)
    if p is None:
        return {"say": None, "note": "not in team.md"}
    ch = chat.open_dm(p["chat_id"])
    last = s.switch(f"thread_seen:{ch}", "0")
    msgs = [m for m in reversed(chat.latest(ch, limit=10)) if not m["bot"] and _key(m["id"]) > _key(last) and str(m["author_id"]) == str(p["chat_id"])]
    if not msgs:
        return {"say": None}
    says = []
    for m in msgs:
        out = _dm_one(cfg, agent, p, ch, m, adapters, now)
        s.set_switch(f"dm_handled:{m['id']}", "harness" if out else "agent", "proactive-harness")  # one responder per message
        if out:
            says.append(out)
    s.set_switch(f"thread_seen:{ch}", max(msgs, key=lambda x: _key(x["id"]))["id"], "proactive-harness")
    return {"say": "\n".join(says) if says else None}


def read_dms(cfg: Config, agent: str, chat, adapters: dict | None = None, now: datetime | None = None) -> int:
    """Live DM delivery: read the DM of everyone this agent messaged in the last 8 days and answer what is for
    Proactive Harness (replies to pings, calibration, stop all). Anything else is left for the agent. Returns answers sent."""
    now = now or utcnow()
    since = iso(now - timedelta(days=8))
    s = cfg.store
    people = [r["person"] for r in s.db.execute("SELECT DISTINCT person FROM sent WHERE agent=? AND at>=?", (agent, since))]
    people += [x for x in (cfg.raw.get("stop_all_by") or []) if x not in people]  # "stop all" works in any agent's DM
    n = 0
    for name in people:
        p = cfg.team.people.get(name)
        if not p:
            continue
        try:
            ch = chat.open_dm(p["chat_id"])
            key = f"thread_seen:{ch}"
            if s.switch(key, "") == "":  # first read: start after our first message here, never replay older history
                first = s.db.execute("SELECT MIN(CAST(message_id AS INTEGER)) FROM sent WHERE channel_id=?", (str(ch),)).fetchone()[0]
                if first is None:
                    msgs = chat.latest(ch, limit=1)
                    first = msgs[0]["id"] if msgs else 0
                s.set_switch(key, str(first), "proactive-harness")
            if not _lock(s, ch, now):
                continue  # another reader is handling this DM right now
            try:
                out = dm_reply(cfg, agent, name, chat, adapters, now)
                if out.get("say"):
                    chat.dm(p["chat_id"], out["say"])
                    s.audit(agent, "said", None, {"to": name, "text": out["say"][:1900]})  # what the harness answered, word for word
                    n += 1
            finally:
                _unlock(s, ch)
        except Exception as e:  # one person's DM never stops the others
            cfg.store.audit("proactive-harness", "dm read failed", None, {"person": name, "error": str(e)[:200]})
    return n


DONE_Q = re.compile(r"\b(did you (?:do|change|fix|make|run|apply|pause|cut|raise)\b|have you (?:done|changed|made)\b|is it done\b|"
                    r"was it done\b|did it (?:run|go through)\b|done already\b|kar diya|kiya kya|ho gaya kya|hua kya)", re.I)


def did_answer(s: Store, ref: str | None, h) -> str:
    """"Did you do it?", answered from the action ledger: what ran for this item, if anything."""
    row = s.db.execute("SELECT * FROM actions WHERE ref=? AND status='done' ORDER BY at DESC LIMIT 1", (ref,)).fetchone() if ref else None
    if row is None:
        return "No, I haven't changed anything; I only change things after your yes."
    try:
        a = {"type": row["type"], "params": json.loads(row["params"] or "{}")}
        what = G.preview(a).removeprefix("Will ").rstrip(".")
    except Exception:
        what = row["type"]
    at = h.local(from_iso(row["at"])).strftime("%H:%M") if row["at"] else "earlier"
    return f"Done at {at}: {what}. Reply undo to revert."


def _lock(s: Store, ch, now: datetime) -> bool:
    """A 60-second lock on one DM, so two readers never answer the same message twice (standalone mode)."""
    v = s.switch(f"dm_lock:{ch}", "")
    if v and utcnow() - from_iso(v) < timedelta(seconds=60):
        return False
    s.set_switch(f"dm_lock:{ch}", iso(utcnow()), "proactive-harness")
    return True


def _unlock(s: Store, ch) -> None:
    s.set_switch(f"dm_lock:{ch}", "", "proactive-harness")


def _dm_one(cfg: Config, agent: str, p: dict, ch: str, m: dict, adapters, now) -> str | None:
    s = cfg.store
    text = " ".join(m["content"].strip().split())
    low = re.sub(r"^(<@!?\d+>\s*)+", "", text.lower())
    shadow = cfg.shadow_to and str(p["chat_id"]) == str(cfg.shadow_to)
    # whose rules/lines: the person themselves, or (shadow) anyone this agent pings, named or picked by reply-to
    people = list(L.agent_people(cfg, agent)) if shadow else [p["name"]]
    reply = s.db.execute("SELECT * FROM sent WHERE message_id=?", (str(m.get("reply_to") or ""),)).fetchone()

    # "stop all": a kill switch for every change, for the people named in proactive-harness.json "stop_all_by"
    if p["name"] in (cfg.raw.get("stop_all_by") or []) and re.match(r"^(?:stop all|stop everything|stop all changes)[.! ]*$", low):
        s.set_switch("writes", "off", p["name"])
        s.audit(p["name"], "stop all", None, {"writes": "off"})
        return "Done: every change is off. Nothing runs until writes are switched back on."

    # "my rules" / "what have you learned about me", and "forget 2" / "stop doing that"
    mr = re.match(r"^(?:my )?rules(?: for)?(?: (\w+))?$", low)
    if mr or L._RULES_Q.match(low):
        name = mr.group(1) if mr else None
        who = next((x for x in cfg.team.people if name and x.lower() == name), p["name"] if not shadow or not name else None)
        if who is None:
            return None
        s.set_switch(f"rules_for:{ch}", who, "proactive-harness")
        return L.my_rules(cfg, who)
    mf = re.match(r"^forget #?(\d+)$", low)
    if mf:
        return L.forget(cfg, s.switch(f"rules_for:{ch}", p["name"]), int(mf.group(1)), now)
    if L._FORGET.match(low):  # the most recent rule shown or learned
        who = s.switch(f"rules_for:{ch}", p["name"])
        rs = L.rules(cfg, who)
        return L.forget(cfg, who, len(rs), now) if rs else None

    last_bot = s.db.execute("SELECT * FROM sent WHERE channel_id=? AND agent=? ORDER BY at DESC, rowid DESC LIMIT 1", (ch, agent)).fetchone()
    about = reply if reply is not None else last_bot  # what this message most likely answers
    ans = understand(text, now=now, hours=Hours(p), default_later_hours=cfg.later_hours)
    # a pending one-line check on a calibration change
    ck = f"calconfirm:{ch}"
    pend = s.switch(ck, "")
    if pend:  # the answer to the one confirm-back: apply only on a clear yes; otherwise keep the lines as they were
        s.set_switch(ck, "", "proactive-harness")
        pd = json.loads(pend)
        kept = pd.get("kept") or "Ok, no change."
        if ans.kind == "go" and ans.confidence >= CONFIRM_AT and not ans.change:
            out = []
            if pd.get("changes") or pd.get("ok_all"):
                out.append(L.apply_calibration(cfg, agent, pd, now))
            if pd.get("request"):
                from . import interview as I
                what = pd["request"].removeprefix("also watch ").strip()
                out.append(f"Let's set up a watch for {what}. " + I.request(s, agent=agent, person=pd["person"], what=pd["request"]))
            return "\n".join(out) or kept
        if ans.kind == "stop":
            return "Ok, " + kept[:1].lower() + kept[1:] if kept.startswith("Kept") else kept
        again = L.understand_calibration(cfg, agent, text, people, pd.get("person"))
        if not (again and again.get("changes") and not again.get("ask")):
            return kept  # still unclear: stop here, nothing changed
    # the answer to one natural question about a line ("Is $2,500 with no orders the right point ...?")
    if about is not None and about["kind"] == "question" and str(about["ref"] or "").startswith("ASK:"):
        _, qkind, qkey = str(about["ref"]).split(":", 2)
        if qkind == "_watch":
            if ans.kind in ("stop", "done") or re.match(r"^(no|nothing|nope|all good|that'?s all)\b", low):
                return "Ok. Just tell me any time."
            from . import interview as I
            return "Let's set up a watch for that. " + I.request(s, agent=agent, person=p["name"], what=text)
        said = L.answer_question(cfg, agent, p["name"], qkind, qkey, text, ans, now)
        if said:
            return said
    # a yes to a learned proposal ("Want ₹1,900 as your line?")
    if about is not None and about["kind"] == "learn" and str(about["ref"] or "").startswith("RULE:"):
        if ans.kind == "go" and ans.confidence >= CONFIRM_AT:
            out = L.accept_proposal(cfg, about["person"], int(str(about["ref"]).split(":", 1)[1]), now)
            if out:
                return out
        elif ans.kind == "stop":
            return "Ok, I'll leave it as it is."
    acc = L.accept_digest(cfg, people, text, now)
    if acc:
        return acc
    hint = None
    if reply is not None and reply["kind"] in ("calibration", "learn"):
        hint = reply["person"]
    else:
        open_cal = [r["person"] for r in s.db.execute("SELECT person FROM calibrations WHERE agent=? AND status='sent'", (agent,)) if r["person"] in people]
        hint = open_cal[0] if len(open_cal) == 1 else (people[0] if len(people) == 1 else None)
    on_cal = about is not None and about["kind"] == "calibration"
    cm = None
    c = (cfg.agents.get(agent) or {}).get("classifier") or cfg.raw.get("classifier")
    if c and c.get("command"):
        from .replies import calibration_model
        cm = calibration_model([x.replace("{agent}", agent) for x in c["command"]], timeout=float(c.get("timeout", 30)))
    parsed = L.understand_calibration(cfg, agent, text, people, hint, model=cm if on_cal else None)
    if parsed:
        explicit = bool(parsed.get("changes")) and not parsed.get("ask")
        if on_cal or explicit:  # "ok" only counts as a calibration answer right after the calibration DM
            if parsed.get("needs_person") or parsed.get("person") is None:
                return "Whose line is that for?"
            parsed["self"] = not shadow
            if parsed.get("ask"):
                s.set_switch(ck, json.dumps({k: v for k, v in parsed.items() if k != "ask"}), "proactive-harness")
                return parsed["ask"]
            return L.apply_calibration(cfg, agent, parsed, now)

    if DONE_Q.search(low):  # "did you do it?": answered from the ledger, never from the reason text
        ref = reply["ref"] if reply is not None and reply["ref"] else None
        if ref is None:
            rows = s.db.execute("SELECT p.ref FROM pings p JOIN events e ON e.ref=p.ref WHERE p.agent=? AND p.channel_id=? "
                                "AND e.status IN ('posted','snoozed','approved','digest_sent','done') ORDER BY p.posted_at DESC", (agent, ch)).fetchall()
            ref = rows[0]["ref"] if len(rows) == 1 else None
        return did_answer(s, ref, Hours(p))

    content, n = _digest_pick(text)
    cmd, _reason = L.split_reason(content)
    open_rows = s.db.execute(
        "SELECT p.ref, p.message_id FROM pings p JOIN events e ON e.ref=p.ref WHERE p.agent=? AND p.channel_id=? AND e.status IN ('posted','snoozed','approved','digest_sent') ORDER BY p.posted_at DESC",
        (agent, ch)).fetchall()
    # the person's own words (phrases first; the agent's model only when a ping is open and the phrases can't read it)
    kw = dict(now=now, hours=Hours(p), default_later_hours=cfg.later_hours)
    pr = understand(cmd, **kw)
    if pr.kind == "text":
        pr = understand(content, **kw)
    # which items this message is about: the digest or ping it replies to, else everything open in this DM
    if reply is not None and reply["kind"] == "digest":
        items = _digest_refs(s, reply["message_id"])
    elif reply is not None and reply["ref"] and not str(reply["ref"]).startswith(("CAL:", "RULE:", "ASK:", "INTRO:")):
        items = [reply["ref"]]
    else:
        items = [r["ref"] for r in open_rows]
    items = [r for r in items if (s.event(r) or {"status": "x"})["status"] in ("posted", "snoozed", "approved", "digest_sent", "digest", "queued")]
    pending = s.switch(f"pick:{ch}", "")
    if pending:  # the answer to "which one?": apply the earlier request to what they pick now
        s.set_switch(f"pick:{ch}", "", "proactive-harness")
        st = json.loads(pending)
        picked = pick_items(cfg, agent, text, st["refs"])
        if picked:
            if st.get("ack"):
                return acknowledge(cfg, picked, now, Hours(p))
            outs = [handle(cfg, agent, ch, dict(m, content=st["text"]), adapters, now, ref=r) for r in picked]
            return "\n".join(o for o in outs if o) or None
    if pr.kind == "text" and len(items) > 1 and not ACK.search(text):
        # "the PO one later", "why the first one": find the item, then read what's left as the request
        got = pick_items(cfg, agent, text, items) or []
        if len(got) == 1:
            drop = _words(item_label(cfg, got[0])) | {"the", "one", "wala", "waala", "vala", "wali", "first", "second", "third", "last",
                                                       "1st", "2nd", "3rd", "pehla", "doosra", "top", "for", "of", "about", "item"}
            rest = " ".join(w for w in re.findall(r"[\w%₹$€£.]+", content) if w.lower() not in drop
                            and not (w.lower().endswith("s") and w.lower()[:-1] in drop))
            pr2 = understand(rest, **kw)
            if pr2.kind != "text":
                return handle(cfg, agent, ch, dict(m, content=rest), adapters, now, ref=got[0])
    ack_only = bool(ACK.search(text)) and pr.kind in ("text", "approve", "done", "go") and not (pr.change or {})
    if pr.kind == "text" and not ack_only:
        a = L.open_ask(cfg, agent, ch, now)
        if open_rows and a is None:
            pr = understand(content, model=_model(cfg, agent, ""), **kw)
        if pr.kind == "text":
            return L.answer_ask(cfg, a, text, now) if a else None  # else a normal message: the agent answers it
    if not items:
        return None
    if len(items) == 1:
        if ack_only and reply is None and pr.kind == "text":
            return acknowledge(cfg, items, now, Hours(p))
        return handle(cfg, agent, ch, dict(m, content=content), adapters, now, ref=items[0])
    if n and reply is None:  # a number on its own refers to the last summary's lines (people still do this)
        d = s.db.execute("SELECT message_id FROM sent WHERE agent=? AND channel_id=? AND kind='digest' ORDER BY at DESC LIMIT 1", (agent, ch)).fetchone()
        picked = [_line_ref(s, d["message_id"] if d else None, n)]
    elif n and reply is not None and reply["kind"] == "digest":
        picked = [_line_ref(s, reply["message_id"], n)]
    else:
        picked = pick_items(cfg, agent, text, items)
    picked = [r for r in (picked or []) if r]
    if ack_only and (not picked or len(picked) == len(items)):
        return acknowledge(cfg, items, now, Hours(p))  # "will check and take care": all of them
    if not picked:
        s.set_switch(f"pick:{ch}", json.dumps({"refs": items, "text": content, "ack": ack_only}), "proactive-harness")
        return ask_which(cfg, items)
    if ack_only:
        return acknowledge(cfg, picked, now, Hours(p))
    outs = [handle(cfg, agent, ch, dict(m, content=content), adapters, now, ref=r) for r in picked]
    return "\n".join(o for o in outs if o) or None


def _digest_refs(s: Store, message_id) -> list[str]:
    row = s.db.execute("SELECT meta FROM sent WHERE message_id=?", (str(message_id),)).fetchone()
    return [r for r in ((json.loads(row["meta"] or "{}").get("lines") or []) if row else []) if r]


def item_label(cfg: Config, ref: str) -> str:
    """A short plain name for an item, for asking back: 'Marketplace B sales', 'Marketplace B POs', 'Lamp X'. The
    kind's type opening ("Data feed", "Ad") is left out: the name alone says which one."""
    s = cfg.store
    ev = s.event(ref)
    if ev is None:
        return ref
    what = (json.loads(ev["action"] or "{}").get("what") or _comp(ev).get("what") or ev["summary"] or "").strip()
    try:
        from .sdk.findings import _join, type_prefix
        pres = sorted(set(type_prefix(cfg, ev["kind"])) | ({_join(cfg, ev["kind"])} - {""}), key=len, reverse=True)
    except Exception:
        pres = []
    for pre in pres:
        if what.startswith(pre + " ") or what.startswith(pre + ":"):
            what = what[len(pre):].lstrip(" :")
            break
    what = re.split(r"\s+(?:has|have|is|are|was|were|sells|runs out|got|lost|fell|rose|late)\b|[:;]|,(?!\d)|\.(?!\d)", what, maxsplit=1)[0].strip()
    return short_name(what)


def short_name(t: str, n: int = 40) -> str:
    t = " ".join(t.split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0]


def _words(t: str) -> set:
    w = {x for x in re.findall(r"[a-z0-9]+", (t or "").lower()) if x not in _STOP_WORDS}
    return w | {x[:-1] for x in w if x.endswith("s") and len(x) > 2}


def pick_items(cfg: Config, agent: str, text: str, refs: list[str]) -> list[str] | None:
    """Which of these items a reply means, by its words: 'both'/'dono' -> all; 'the first one'; or the item whose
    name it mentions ('the PO one'); else the agent's model with the item names as context. None = still unclear."""
    if not refs:
        return None
    low = (text or "").lower()
    if BOTH.search(low):
        return list(refs)
    for i, rx in ORDINALS.items():
        if re.search(rf"\b(?:{rx})\b", low) and i < len(refs):
            return [refs[i]]
    labels = {r: item_label(cfg, r) for r in refs}
    said = _words(low) - _INTENT_WORDS  # "later" picks no item, even one named "Pay Later B"
    hits = [r for r, lab in labels.items() if said & (_words(lab) - _words(" ".join(v for k, v in labels.items() if k != r)))]
    if len(hits) == 1:
        return hits
    model = _pick_model(cfg, agent)
    if model:
        got = model(text, [(str(i + 1), labels[r]) for i, r in enumerate(refs)])
        if got == "all":
            return list(refs)
        if isinstance(got, list):
            idx = [int(x) - 1 for x in got if str(x).isdigit() and 0 < int(x) <= len(refs)]
            if idx:
                return [refs[i] for i in idx]
    return None


def ask_which(cfg: Config, refs: list[str]) -> str:
    """Asked back once, naturally, naming the items: 'The Marketplace B sales one, the Marketplace B POs one, or both?'"""
    labs = [item_label(cfg, r) for r in refs][:4]
    if len(labs) == 2:
        return f"The {labs[0]} one, the {labs[1]} one, or both?"
    return "Which one: " + ", ".join(f"the {x} one" for x in labs[:-1]) + f" or the {labs[-1]} one?"


def _stale_kind(cfg: Config, kind: str) -> bool:
    return kind.startswith(STALE_KINDS + tuple(cfg.raw.get("stale_kinds") or ()))


def acknowledge(cfg: Config, refs: list[str], now: datetime, h) -> str:
    """'Will check and take care' covers every item it answers: reminders stop, the watching goes on, each item gets one
    closing line when it clears, and is raised once more if it's still open two days later."""
    s = cfg.store
    stale = all(_stale_kind(cfg, (s.event(r) or {"kind": ""})["kind"]) for r in refs)
    for r in refs:
        if s.ping(r):
            s.db.execute("UPDATE pings SET last_reply_at=? WHERE ref=? AND last_reply_at IS NULL", (iso(now), r))
        s.set_switch(f"ack:{r}", iso(now), "proactive-harness")
        s.clear_timers(r)
        s.timer(r, "ack_recheck", now + timedelta(days=2))
        s.audit("proactive-harness", "acknowledged", r, {})
    if stale:
        return "Thanks. I'll tell you when they're updating again." if len(refs) > 1 else "Thanks. I'll tell you when it's updating again."
    return "Thanks. I'll keep watching and tell you when these clear." if len(refs) > 1 else "Thanks. I'll keep watching and tell you when it clears."


def _pick_model(cfg: Config, agent: str):
    c = (cfg.agents.get(agent) or {}).get("classifier") or cfg.raw.get("classifier")
    if not c or not c.get("command"):
        return None
    from .replies import pick_model
    return pick_model([x.replace("{agent}", agent) for x in c["command"]], timeout=float(c.get("timeout", 30)))


def _model(cfg: Config, agent: str, suggestion: str):
    """Layer 2 of reply understanding: the agent's own model, if proactive-harness.json "classifier" says how to call it
    (one bounded call: a command, a timeout, no tools). None = phrases only."""
    c = (cfg.agents.get(agent) or {}).get("classifier") or cfg.raw.get("classifier")
    if not c or not c.get("command"):
        return None
    cmd = [x.replace("{agent}", agent) for x in c["command"]]
    return classify_with_model(cmd, timeout=float(c.get("timeout", 30)), suggestion=suggestion)


def _apply_change(typed: dict, change: dict) -> dict:
    """An approve with a change: "yes but 10%" re-sizes the proposed step; "cut it to ₹6" sets the value; "send
    500" sets the quantity. The gateway then re-checks the limits on the changed action."""
    t = json.loads(json.dumps(typed))
    p = t.setdefault("params", {})
    if change.get("pct") is not None and p.get("from") is not None:
        frm, to = float(p["from"]), float(p.get("to", p["from"]))
        sign = -1 if to < frm else 1
        p["to"] = round(frm * (1 + sign * float(change["pct"]) / 100), 2)
    elif change.get("to") is not None:
        p["to"] = float(change["to"])
    elif change.get("qty") is not None:
        p["qty" if "qty" in p else "to"] = float(change["qty"])
    return t


def _confirm_question(ev, parts: dict, typed: dict | None, pr: Parsed, owner: dict) -> str:
    """The one-line check before acting on an unsure reading."""
    if pr.kind == "go":
        if typed:
            act = _apply_change(typed, pr.change) if pr.change else typed
            pv = G.preview(act).removeprefix("Will ").rstrip(".")
            return f"{pv[:1].upper() + pv[1:]} now?"
        do = C._clean(parts.get("do") or "go ahead with this").rstrip(".")
        extra = ""
        if pr.change:
            v = pr.change.get("pct")
            extra = f" ({v:g}%)" if v is not None else f" ({(pr.change.get('to') or pr.change.get('qty')):g})"
        return f"{do[0].upper() + do[1:]}{extra}?"
    if pr.kind == "later":
        return f"Snooze this till {Hours(owner).local(pr.until).strftime('%a %H:%M')}?"
    if pr.kind in ("stop", "stop_kind"):
        return "Drop this one?"
    if pr.kind == "done":
        return "Mark this done?"
    return "Shall I go ahead?"


def _after_action(s: Store, ev, now: datetime):
    s.clear_timers(ev["ref"], "snooze")
    s.timer(ev["ref"], "followup_1d", now + timedelta(days=1))
    s.timer(ev["ref"], "followup_7d", now + timedelta(days=7))


# ---- due: snoozes, follow-ups, reminders, escalation, expiry ------------------------------------------------
def _short_what(ev) -> str:
    """What the item is, in one short sentence without a full stop: its digest line if it has one, else its what,
    shortened by whole clauses (never cut off mid-word)."""
    parts = json.loads(ev["action"] or "{}")
    comp = json.loads(ev["numbers"] or "{}").get("compose") or {}
    for t in (comp.get("line"), parts.get("line"), parts.get("what"), comp.get("what")):
        t = C._MENTION.sub("", t or "").strip()
        if t:
            f = C.fit(t, 110)
            if f:
                return f.rstrip(".")
    return "an open item"


def due_tick(cfg: Config, agent: str, now: datetime | None = None) -> int:
    """Queue thread messages for everything due. post_tick sends them. Returns how many were queued."""
    now = now or utcnow()
    s, team = cfg.store, cfg.team
    n = 0
    timers = [t for t in s.due_timers(now) if (s.event(t["ref"]) or {"agent": None})["agent"] == agent]
    # catch-up after downtime: what came due while the service was down goes once, in order, as ONE numbered
    # message per person (never a flood); on-time timers go one by one as usual
    late = [t for t in timers if from_iso(t["due"]) < now - timedelta(minutes=10) and t["kind"] != "ack_recheck"]
    by_owner: dict[str, list] = {}
    for t in late:
        by_owner.setdefault(s.event(t["ref"])["owner"], []).append(t)
    bundled = set()
    for owner_name, ts in by_owner.items():
        if len(ts) < 2:
            continue
        ts.sort(key=lambda t: t["due"])
        items = [(f"Still open: {_short_what(s.event(t['ref']))}.", t["ref"]) for t in ts[:5]]
        owner = team.people[owner_name]
        head = f"<@{owner['chat_id']}> While I was offline, these came due:"
        text = head + "\n" + "\n".join(f"{i}. {line}" for i, (line, _) in enumerate(items, 1))
        s.queue(agent=agent, ref=items[0][1], kind="digest", owner=owner_name, text=text, not_before=Hours(owner).out_of_quiet(now),
                meta={"refs": [r for _, r in items], "lines": [r for _, r in items]})
        for t in ts:
            s.db.execute("UPDATE events SET status='posted' WHERE ref=? AND status='snoozed'", (t["ref"],))
            s.db.execute("UPDATE timers SET done_at=? WHERE id=?", (iso(now), t["id"]))
            # the bundle is its reminder: the ladder doesn't send a second one for it now
            s.db.execute("UPDATE pings SET reminded=1, reminded_at=? WHERE ref=? AND reminded=0", (iso(now), t["ref"]))
            bundled.add(t["id"])
        n += 1
    for t in timers:
        if t["id"] in bundled:
            continue
        ev = s.event(t["ref"])
        owner = team.people[ev["owner"]]
        parts = json.loads(ev["action"] or "{}")
        if t["kind"] == "ack_recheck":  # acknowledged two days ago and still open: raised once more, then left
            s.db.execute("UPDATE timers SET done_at=? WHERE id=?", (iso(now), t["id"]))
            if ev["status"] in ("resolved", "dismissed", "done", "expired", "dropped"):
                continue
            at = s.switch(f"ack:{ev['ref']}", "")
            text = _remind_text(ev, posted=from_iso(at) if at else None, now=now, h=Hours(owner))
            s.queue(agent=agent, ref=ev["ref"], kind="remind", owner=ev["owner"], text=text, not_before=Hours(owner).out_of_quiet(now))
            n += 1
            continue
        if t["kind"] == "snooze":
            if ev["status"] in ("resolved", "dismissed", "done"):
                text = f"This cleared on its own while snoozed: {_short_what(ev)}."
            else:
                text = _reping(s, ev, owner, parts)
            s.db.execute("UPDATE events SET status='posted' WHERE ref=? AND status='snoozed'", (ev["ref"],))
        else:
            text = _followup(s, ev, t["kind"], cfg)
        s.queue(agent=agent, ref=ev["ref"], kind="thread", owner=ev["owner"], text=text, not_before=Hours(owner).out_of_quiet(now))
        s.db.execute("UPDATE timers SET done_at=? WHERE id=?", (iso(now), t["id"]))
        n += 1
    n += ladder_tick(cfg, agent, now)
    return n


# ---- the follow-up ladder for unanswered pings ----------------------------------------------------------------
def _comp(ev) -> dict:
    return json.loads(ev["numbers"] or "{}").get("compose") or {}


def _one_line(text: str, fallback: str) -> str:
    try:
        C.check(text, max_lines=1)
        return text
    except C.ComposeError:
        return fallback


def _remind_text(ev, red: bool = False, posted: datetime | None = None, now: datetime | None = None, h=None) -> str:
    """'From this morning (10:05 am): <current state, short name>. <the call as a question>?' in one line that
    passes the checks: when the first message went, in the reader's own day ('From yesterday 4:30 pm: ',
    'From Tue 8 Dec, 4:30 pm: '); 'Still open: ' when that isn't known. Tries the watcher's remind text, then its
    digest line, then the shortened what; never cut off."""
    c = _comp(ev)
    if posted is not None and now is not None and h is not None:
        from .timeutil import when_words
        head = f"From {when_words(h, posted, now)}{', red' if red else ''}: "
    else:
        head = "Still open, red: " if red else "Still open: "
    for body in (c.get("remind"), c.get("line"), f"{_short_what(ev)}."):
        if not body:
            continue
        body = C.fit(body, 160 - len(head))
        if body:
            t = _one_line(f"{head}{body}", "")
            if t:
                return t
    return f"{head}{_short_what(ev)}."


def _escalate(cfg: Config, agent: str, ev, ping, owner: dict, now: datetime) -> int:
    """Still unanswered after the reminders: tag the person's manager in a DM, and tell the person in one line.
    Nobody above them: it stays in their own daily summary, one line a day until it closes. Solo: one nudge to the
    person in place of the manager step."""
    s, team = cfg.store, cfg.team
    s.db.execute("UPDATE pings SET escalated=1, escalated_at=? WHERE ref=?", (iso(now), ev["ref"]))
    kind = "remind_red" if ev["severity"] == "red" else "remind"
    if cfg.solo:  # nobody to pass it to: one nudge, then a line a day in the summary, then it closes
        s.queue(agent=agent, ref=ev["ref"], kind=kind, owner=owner["name"], not_before=now, meta={"reply_to": ping["message_id"]},
                text=_one_line(f"Still waiting on this: {_short_what(ev)}. Shall I keep it in your daily summary?", "Still waiting on this one."))
        return 1
    m = team.manager_of(owner)
    also = [team.people[n] for n in (team.row_for(ev["kind"]).get("escalate_also") or []) if n in team.people and n != owner["name"]]
    if also and cfg.raw.get("team_channel_id"):
        # the kind names others to tell too (e.g. whoever ships a product): ONE team-channel post tagging the
        # manager and them; the owner gets one line
        names = list(dict.fromkeys(([m["name"]] if m else []) + [p["name"] for p in also]))
        c = _comp(ev)
        body = (c.get("esc") or f"{owner['name']} hasn't picked this up: {_short_what(ev)}.").replace("{owner}", owner["name"]).rstrip()
        tags = " ".join(f"<@{team.people[n]['chat_id']}>" for n in names)
        poster = agent if agent in (cfg.raw.get("channel_agents") or list(cfg.agents)) else (cfg.raw.get("channel_via") or next(iter(cfg.agents)))
        s.queue(agent=poster, ref=ev["ref"], kind="remind", owner=names[0], text=f"{tags} {', '.join(n.split()[0] for n in names)}: {body}",
                not_before=now, meta={"channel": True, "tags": names})
        s.queue(agent=agent, ref=ev["ref"], kind="remind", owner=owner["name"], text=f"I've looped in {_join_areas([n.split()[0] for n in names])}.",
                not_before=now, meta={"reply_to": ping["message_id"]})
        s.audit("proactive-harness", "escalated", ev["ref"], {"to": names, "where": "team channel"})
        return 2
    if not m:
        s.audit("proactive-harness", "kept in summary", ev["ref"], {"owner": owner["name"]})
        return 0
    c = _comp(ev)
    esc = (c.get("esc") or f"{_short_what(ev)}.").replace("{owner}", owner["name"]).rstrip()
    n = int(ping["reminded"] or 0)
    after = f" after {n} reminder{'s' if n != 1 else ''}" if n else ""
    who, mf = owner["name"], m["name"].split()[0]
    text = _one_line(f"{mf}, {who} hasn't picked this up{after}: {esc} Can you take it or nudge {who}?",
                     f"{mf}, {who} hasn't picked this up{after}: {_short_what(ev)}. Can you take it or nudge {who}?")
    s.queue(agent=agent, ref=ev["ref"], kind=kind, owner=m["name"], text=text, not_before=now)
    s.queue(agent=agent, ref=ev["ref"], kind=kind, owner=owner["name"], text=f"I've looped in {mf}.", not_before=now,
            meta={"reply_to": ping["message_id"]})
    s.audit("proactive-harness", "escalated", ev["ref"], {"to": m["name"]})
    return 2


def next_touch(h: Hours, posted: datetime, prev: datetime | None, last: datetime | None, gap: timedelta) -> datetime:
    """When the next reminder (or the manager step) is due on a deadline item. Two touches a working day at most:
    reminder 1 comes `gap` working hours after the ping; after a touch made on the same day as the one before it,
    the next comes at the next working-day start; after the day's first touch, `gap` working hours later that day
    (or the next day's start if that would spill over). Never in quiet hours.
    Ping Mon 10:00 -> R1 Mon 15:00 -> R2 Tue start -> R3 Tue +5h -> manager Wed start."""
    if last is None:
        return h.out_of_quiet(h.add_working(posted, gap))
    before = prev or posted
    if h.local(last).date() == h.local(before).date():
        return h.out_of_quiet(h.next_work_start(last))
    cand = h.add_working(last, gap)
    if h.local(cand).date() != h.local(last).date():
        cand = h.next_work_start(last)
    return h.out_of_quiet(cand)


def _expire(s, ev, now: datetime) -> None:
    s.db.execute("UPDATE events SET status='expired' WHERE ref=?", (ev["ref"],))
    s.react(ev["owner"], ev["kind"], "no_reply", ev["ref"], now=now)


def ladder_tick(cfg: Config, agent: str, now: datetime) -> int:
    """Unanswered pings:

    * deadline items (numbers.compose.deadline: a stock-out date, ETA, month-end, spend running), in the owner's
      working hours (see next_touch): reminder 1 five working hours after the ping (config "remind_after_hours"),
      reminder 2 at the next working-day start, reminder 3 five working hours after that, each a reply to the
      original leading with what changed; then, still unanswered and still open, the person's MANAGER (config
      "escalate_after_reminders", default 3; a kinds row may set its own), and the person gets "I've looped in
      <manager>."; after that one line a day in both daily summaries until it closes (close_resolved);
    * urgent items (red at posting, or turning red): reminders on the clock every `unanswered_red_hours` (2), the
      manager after 1 unanswered reminder; one that just turned red gets a reminder at once;
    * nobody above the person: no manager step; the item stays in their own daily summary until it closes;
    * solo (one person, own agent): every item follows the deadline timing, a nudge takes the manager's place, then
      summary lines, then it closes after 3 days;
    * no-deadline items get one line in the next digest, then expire after 3 days as "no_reply" (not learned from
      until 3 in 14 days, and only after the person says yes).
    Never two touches within an hour; reminders count toward the daily cap (over it, the reminder becomes a digest
    line); red ones don't."""
    s, team = cfg.store, cfg.team
    n = 0
    after_n = int(cfg.raw.get("escalate_after_reminders", 3))
    rows = s.db.execute("SELECT p.* FROM pings p JOIN events e ON e.ref=p.ref WHERE p.agent=? AND p.last_reply_at IS NULL AND e.status='posted'",
                        (agent,)).fetchall()
    for p in rows:
        ev = s.event(p["ref"])
        posted = from_iso(p["posted_at"])
        if ev["kind"].startswith("request."):
            # a request the harness set up itself (e.g. a go-live approval test): no reminders, no summary line, no
            # manager; it lapses after its session (config "request_expire_hours", default 6)
            if now - posted >= timedelta(hours=float(cfg.raw.get("request_expire_hours", 6))):
                s.db.execute("UPDATE events SET status='expired' WHERE ref=?", (ev["ref"],))
                s.audit("proactive-harness", "request expired", ev["ref"], {"after_hours": cfg.raw.get("request_expire_hours", 6)})
            continue
        if p["escalated"]:
            if cfg.solo and now >= posted + timedelta(days=3):  # solo: reminder, nudge, summary lines, then it closes
                _expire(s, ev, now)
            continue  # with the manager, or held in the summary: the digest carries it from here
        owner = team.people[ev["owner"]]
        h = Hours(owner)
        reminded = int(p["reminded"] or 0)
        last = from_iso(p["reminded_at"]) if reminded and p["reminded_at"] else posted
        c = _comp(ev)
        born_red = (p["sev_at_post"] or ev["severity"]) == "red"
        red_gap = timedelta(hours=team.unanswered_red_hours)
        if born_red or ((c.get("deadline") or cfg.solo) and ev["severity"] == "red"):
            # urgent: on the clock, not working hours; one that just turned red gets its reminder now
            due = now if (not born_red and reminded == 0) else last + red_gap
            if now < due:
                continue
            if reminded >= 1:
                n += _escalate(cfg, agent, ev, p, owner, now)
            else:
                s.queue(agent=agent, ref=ev["ref"], kind="remind_red", owner=owner["name"], text=_remind_text(ev, red=True, posted=posted, now=now, h=h),
                        not_before=now, meta={"reply_to": p["message_id"]})
                s.db.execute("UPDATE pings SET prev_touch_at=COALESCE(reminded_at, posted_at), reminded=reminded+1, reminded_at=? WHERE ref=?", (iso(now), ev["ref"]))
                n += 1
        elif c.get("deadline") or cfg.solo:  # solo: every item gets reminders, nudge, summary, close
            if not h.working(now):
                continue
            gap = timedelta(hours=float(cfg.raw.get("remind_after_hours", 5)))
            prev = from_iso(p["prev_touch_at"]) if p["prev_touch_at"] else None
            if cfg.solo:  # one person: one reminder, then the nudge, each `gap` working hours apart
                due = h.out_of_quiet(h.add_working(last if reminded else posted, gap))
            else:
                due = next_touch(h, posted, prev, last if reminded else None, gap)
            if now < due or (reminded and now - last < timedelta(hours=1)):
                continue
            need = 1 if cfg.solo else int(team.row_for(ev["kind"]).get("escalate_after_reminders", after_n))
            if reminded >= need:  # solo: one reminder, then the nudge (no 3-reminder ladder for one person)
                n += _escalate(cfg, agent, ev, p, owner, now)
            elif s.pings_today(owner["name"], now) >= int(owner.get("daily_cap", 3)):
                s.db.execute("UPDATE pings SET prev_touch_at=COALESCE(reminded_at, posted_at), reminded=reminded+1, reminded_at=?, in_digest=1 WHERE ref=?", (iso(now), ev["ref"]))
            else:
                s.queue(agent=agent, ref=ev["ref"], kind="remind", owner=owner["name"], text=_remind_text(ev, posted=posted, now=now, h=h),
                        not_before=now, meta={"reply_to": p["message_id"]})
                s.db.execute("UPDATE pings SET prev_touch_at=COALESCE(reminded_at, posted_at), reminded=reminded+1, reminded_at=? WHERE ref=?", (iso(now), ev["ref"]))
                n += 1
        else:
            if not p["in_digest"] and now >= h.next_work_start(posted):
                s.db.execute("UPDATE pings SET in_digest=1 WHERE ref=?", (ev["ref"],))  # one line in the next digest
            if now >= posted + timedelta(days=3):
                _expire(s, ev, now)
    return n


def close_resolved(cfg: Config, agent: str, refs: list[str], now: datetime | None = None) -> int:
    """An unanswered item that cleared on its own (a PO appeared, stock arrived): one closing line to the owner,
    and to the manager if they were looped in. Then nothing more."""
    now = now or utcnow()
    s, team = cfg.store, cfg.team
    n = 0
    for ref in refs:
        p, ev = s.ping(ref), s.event(ref)
        acked = bool(s.switch(f"ack:{ref}", ""))  # "will check": they still hear once when it clears
        if p is None or ev is None or (p["last_reply_at"] is not None and not acked) or ev["status"] != "resolved":
            continue
        text = _comp(ev).get("closed")
        if not text:
            continue
        owner = team.people[ev["owner"]]
        s.queue(agent=agent, ref=ref, kind="close", owner=owner["name"], text=text, not_before=now, meta={"reply_to": p["message_id"]})
        n += 1
        if p["escalated"]:
            b = team.manager_of(owner)
            if b:
                s.queue(agent=agent, ref=ref, kind="close", owner=b["name"], text=text, not_before=now)
                n += 1
    return n


def _num(v: float | None) -> str:
    if v is None:
        return "?"
    return f"{C.CUR}{v:,.0f}" if abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")


def _reping(s: Store, ev, owner: dict, parts: dict) -> str:
    cur = s.latest(ev["entity"], ev["metric"]) if ev["metric"] else None
    then = ev["value"]
    head = f"<@{owner['chat_id']}> Back on this: {_short_what(ev)}"
    if cur and then is not None and ev["direction"]:
        now_v = cur[0]
        worse = now_v < then if ev["direction"] == "down_bad" else now_v > then
        moved = abs(now_v - then) / abs(then) > 0.05 if then else now_v != then
        if moved and worse:
            head = f"<@{owner['chat_id']}> Worse since you snoozed: {ev['metric']} {_num(then)} → {_num(now_v)}"
        elif moved:
            head = f"<@{owner['chat_id']}> Better since you snoozed: {ev['metric']} {_num(then)} → {_num(now_v)}"
        else:
            head = f"<@{owner['chat_id']}> Back on this: {ev['metric']} still {_num(now_v)}"
    do = parts.get("do") or "decide"
    text = f"{head}.\nDo: {C._clean(do).rstrip('.')}."
    try:
        C.check(text, ref=ev["ref"])
    except C.ComposeError:
        text = f"<@{owner['chat_id']}> Back on this: {_short_what(ev)}."
    return text


def _followup(s: Store, ev, kind: str, cfg: Config | None = None) -> str:
    label = "1 day" if kind.endswith("1d") else "7 days"
    horizon = "1d" if kind.endswith("1d") else "7d"
    cur = s.latest(ev["entity"], ev["metric"]) if ev["metric"] else None
    base = ev["value_at_action"] if ev["value_at_action"] is not None else ev["value"]
    if not cur or base is None or not ev["direction"]:
        if cfg is not None:
            L.record_outcome(cfg, ev, horizon, base, None)
        if not ev["metric"]:  # a task, not a number: ask whether it's done
            return f"Checking back: {_short_what(ev)}. Is it done?"
        return f"{label} after this: no reading to compare yet."
    v = cur[0]
    if cfg is not None:
        L.record_outcome(cfg, ev, horizon, base, v)
    better = v > base if ev["direction"] == "down_bad" else v < base
    flat = base and abs(v - base) / abs(base) <= 0.05
    verdict = "about the same" if flat else ("better" if better else "worse")
    line = f"{label} after this: {ev['metric']} {_num(base)} → {_num(v)}, {verdict}."
    if kind.endswith("7d"):
        if verdict == "worse":
            line += " Reply undo to revert."
            s.react(ev["owner"], ev["kind"], "didnt_work", ev["ref"])
        elif verdict == "better":
            s.react(ev["owner"], ev["kind"], "worked", ev["ref"])
        s.db.execute("UPDATE events SET status='done' WHERE ref=?", (ev["ref"],))
    return line


# ---- digest ------------------------------------------------------------------------------------------------
def _ladder_digest_rows(cfg: Config, agent: str, now: datetime) -> dict[str, list]:
    """person -> open unanswered items for their digest today: items past the manager step (owner and manager, from
    the day after), and items flagged for one digest line (no-deadline, or a reminder held back by the cap)."""
    s, team = cfg.store, cfg.team
    out: dict[str, list] = {}
    for p in s.db.execute("SELECT p.* FROM pings p JOIN events e ON e.ref=p.ref WHERE p.agent=? AND p.last_reply_at IS NULL AND e.status='posted' "
                          "AND (p.escalated=1 OR p.in_digest=1)", (agent,)):
        ev = s.event(p["ref"])
        if ev["kind"].startswith("request."):
            continue  # never in a summary
        owner = team.people[ev["owner"]]
        h = Hours(owner)
        if p["in_digest"] == 1:
            out.setdefault(owner["name"], []).append(ev)
        if p["escalated"] and p["escalated_at"] and h.local(from_iso(p["escalated_at"])).date() < h.local(now).date():
            out.setdefault(owner["name"], []).append(ev) if p["in_digest"] != 1 else None
            b = team.manager_of(owner)
            if b:
                out.setdefault(b["name"], []).append(ev)
    return out


def _reader_rows(cfg: Config, agent: str, now: datetime) -> dict[str, list]:
    """person -> today's new items of kinds they read (team.md kinds row "readers"), once each."""
    s, team = cfg.store, cfg.team
    out: dict[str, list] = {}
    since = iso(now - timedelta(hours=24))
    for kind, row in team.kinds.items():
        for person in row.get("readers") or []:
            if person not in team.people:
                continue
            for ev in s.db.execute("SELECT * FROM events WHERE agent=? AND kind=? AND first_seen>=? AND status NOT IN ('dropped','resolved','pending')",
                                   (agent, kind, since)):
                if ev["owner"] != person and s.switch(f"reader:{person}:{ev['ref']}", "") != "sent":
                    out.setdefault(person, []).append(ev)
    return out


def digest_tick(cfg: Config, agent: str, now: datetime | None = None) -> int:
    """At each person's digest time (digest_time: their "digest_at", else agents.<a>.digest_at, else working start
    + 30 minutes, local), one message that opens with the day ("Wed 10 Dec, 3 small things:") and up to 5 numbered
    items, then it ends. The line map (1 -> ref) is stored with the message. Mondays add up to 3 "what I learned" lines."""
    now = now or utcnow()
    s, team = cfg.store, cfg.team
    L.ensure(s)
    n = 0
    owners = {r["owner"] for r in s.db.execute("SELECT DISTINCT owner FROM events WHERE agent=? AND status='digest'", (agent,))}
    ladder = _ladder_digest_rows(cfg, agent, now)
    owners |= set(ladder)
    readers = _reader_rows(cfg, agent, now)
    owners |= set(readers)
    owners |= {r["person"] for r in s.db.execute("SELECT DISTINCT r.person FROM rules r WHERE r.status IN ('active','proposed') AND r.created_at>=?", (iso(now - timedelta(days=7)),))
               if r["person"] in {e["owner"] for e in s.db.execute("SELECT DISTINCT owner FROM events WHERE agent=?", (agent,))}}
    for name in owners:
        person = team.people[name]
        h = Hours(person)
        lt = h.local(now)
        hh, mm = digest_time(cfg, agent, person)
        if (lt.hour, lt.minute) < (hh, mm):
            continue
        key = f"digest:{agent}:{name}:{lt.date().isoformat()}"
        if s.switch(key, "") == "sent":
            continue
        learned = []
        if lt.weekday() == 0 and s.switch(f"learned_line:{name}:{lt.date().isoformat()}", "") != "sent":
            learned = L.weekly_lines(cfg, name, now)
        rows = s.db.execute("SELECT * FROM events WHERE agent=? AND owner=? AND status='digest' AND kind NOT LIKE 'request.%' ORDER BY CASE severity WHEN 'amber' THEN 0 WHEN 'green' THEN 1 ELSE 2 END, first_seen LIMIT 5", (agent, name)).fetchall()
        items = []
        for ev in ladder.get(name, [])[:5]:  # still open: passed-on items every day, the others once
            pg = s.ping(ev["ref"])
            items.append((_remind_text(ev, posted=from_iso(pg["posted_at"]) if pg and pg["posted_at"] else None, now=now, h=h), ev["ref"]))
            s.db.execute("UPDATE pings SET in_digest=2 WHERE ref=? AND in_digest=1", (ev["ref"],))
        reader_refs = set()
        for ev in readers.get(name, [])[: max(0, 5 - len(items))]:  # for their information: not theirs to act on
            parts = json.loads(ev["action"] or "{}")
            items.append((f"For your information: {(parts.get('line') or parts.get('what') or ev['summary']).rstrip('.')}.", ev["ref"]))
            reader_refs.add(ev["ref"])
            s.set_switch(f"reader:{name}:{ev['ref']}", "sent", "proactive-harness")
        for r in rows[: max(0, 5 - len(items))]:
            parts = json.loads(r["action"] or "{}")
            items.append((parts.get("line") or parts.get("what") or r["summary"], r["ref"]))
            s.db.execute("UPDATE events SET status='digest_sent' WHERE id=?", (r["id"],))
        if not items and not learned:
            continue
        from .timeutil import day_name
        text = C.digest(person["chat_id"], items, extra=learned, day_label=day_name(lt.date()))
        refs = [ref for _, ref in items if ref not in reader_refs]
        lines = [None if ref in reader_refs else ref for _, ref in items]
        s.queue(agent=agent, ref=refs[0] if refs else f"LEARN:{name}", kind="digest", owner=name, text=text, not_before=now,
                meta={"refs": refs, "lines": lines})
        s.set_switch(key, "sent", "proactive-harness")
        if learned:
            s.set_switch(f"learned_line:{name}:{lt.date().isoformat()}", "sent", "proactive-harness")
        n += 1
    return n
