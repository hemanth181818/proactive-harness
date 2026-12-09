"""team.md: who owns what. People and the kind→owner table live in one fenced JSON block so code can read
exactly what the team confirmed. The prose around it is for people.

```json team
{
  "people": [{"name": "...", "chat_id": "...", "tz": "Asia/Kolkata", "working_hours": "10:00-19:00",
              "working_days": "mon-sat", "quiet_hours": "22:00-08:00", "daily_cap": 3,
              "manager": "<name>", "approves": {"meta.adset.budget": {"max_change_pct": 20}}}],
  "kinds": {"meta.roas_drop": {"agent": "marketing", "owner": "<name>"}},
  "escalate_to": "<name>",
  "unanswered_red_hours": 2
}
```
"""
from __future__ import annotations

import json
import re

_BLOCK = re.compile(r"```json\s+[\w-]*team\s*\n(.*?)\n```", re.S)


class TeamError(ValueError):
    pass


class Team:
    def __init__(self, data: dict):
        self.data = data
        for p in data.get("people", []):  # chat_id is the person's id on the chat platform; discord_id is the old name
            if not p.get("chat_id") and p.get("discord_id"):
                p["chat_id"] = str(p["discord_id"])
            if p.get("chat_id") is not None:
                p["chat_id"] = str(p["chat_id"])
        self.people = {p["name"]: p for p in data.get("people", [])}
        self.by_chat = {str(p.get("chat_id")): p for p in data.get("people", []) if p.get("chat_id")}
        self.kinds = data.get("kinds", {})
        self.escalate_to = data.get("escalate_to")
        self.unanswered_red_hours = float(data.get("unanswered_red_hours", 2))
        self.validate()

    def validate(self) -> None:
        problems = []
        for name, p in self.people.items():
            if not p.get("chat_id") or " " in str(p["chat_id"]):
                problems.append(f"{name}: chat_id missing or has spaces")
        for kind, row in self.kinds.items():
            if row.get("owner") not in self.people:
                problems.append(f"kind {kind}: owner {row.get('owner')!r} is not in people")
            if not row.get("agent"):
                problems.append(f"kind {kind}: no agent")
            for n in row.get("escalate_also") or []:
                if n not in self.people:
                    problems.append(f"kind {kind}: escalate_also {n!r} is not in people")
        for name, p in self.people.items():
            if p.get("manager") and p["manager"] not in self.people:
                problems.append(f"{name}: manager {p['manager']!r} is not in people")
        if self.escalate_to and self.escalate_to not in self.people:
            problems.append(f"escalate_to {self.escalate_to!r} is not in people")
        if problems:
            raise TeamError("; ".join(problems))

    def owner_of(self, kind: str) -> tuple[str, dict]:
        """(agent, person) for an event kind. A kind not in the table falls to its family (meta.*), then raises."""
        row = self.kinds.get(kind)
        if row is None:  # the longest matching wildcard wins: dev.creatorhub_* before dev.*
            hits = [k for k in self.kinds if k.endswith("*") and kind.startswith(k[:-1])]
            row = self.kinds[max(hits, key=len)] if hits else None
        if row is None:
            raise TeamError(f"no owner for kind {kind!r}; add it to team.md")
        return row["agent"], self.people[row["owner"]]

    def row_for(self, kind: str) -> dict:
        """The kinds row for an event kind (exact, else the longest matching family), or {}."""
        row = self.kinds.get(kind)
        if row is None:
            hits = [k for k in self.kinds if k.endswith("*") and kind.startswith(k[:-1])]
            row = self.kinds[max(hits, key=len)] if hits else {}
        return row

    def manager_of(self, person: dict | None) -> dict | None:
        """Who an unanswered item goes to after the reminders (people "manager"). None: nobody above them; the
        item stays in their own daily summary instead, one line a day."""
        m = (person or {}).get("manager")
        return self.people.get(m) if m and m != (person or {}).get("name") else None

    def reports_of(self, name: str) -> list[str]:
        return [n for n, p in self.people.items() if p.get("manager") == name]

    def may_approve(self, discord_id: str, action: str) -> dict | None:
        """The person's approval terms for this action, or None."""
        p = self.by_chat.get(str(discord_id))
        if not p:
            return None
        appr = p.get("approves") or {}
        for key in (action, action.split(".")[0] + ".*", "*"):
            if key in appr:
                return appr[key] or {}
        return None


def load(text: str) -> Team:
    """team.json (a JSON object), or a team.md whose ```json team block holds the same object."""
    t = text.lstrip()
    if t.startswith("{"):
        try:
            return Team(json.loads(t))
        except json.JSONDecodeError as e:
            raise TeamError(f"team.json: {e}") from e
    m = _BLOCK.search(text)
    if not m:
        raise TeamError("team.md has no ```json team block")
    try:
        return Team(json.loads(m.group(1)))
    except json.JSONDecodeError as e:
        raise TeamError(f"team.md JSON block: {e}") from e
