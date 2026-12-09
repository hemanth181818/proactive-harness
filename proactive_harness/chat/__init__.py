"""Chat adapters: Discord, Slack, Telegram, WhatsApp Cloud API. One interface (see base.py)."""
from __future__ import annotations

from .base import ChatError, Inbox, ShadowGuard  # noqa: F401

PLATFORMS = ("discord", "slack", "telegram", "whatsapp")


def make(cfg, agent: str, token: str, opener=None):
    """The configured platform's adapter for this agent (cfg: a proactive_harness.ops.Config)."""
    chat = cfg.raw.get("chat") or {}
    platform = chat.get("platform", "discord")
    names = {p["chat_id"]: p["name"] for p in cfg.team.people.values() if p.get("chat_id")}
    if platform == "discord":
        from .discord import Discord
        return Discord(token, opener=opener)
    if platform == "slack":
        from .slack import Slack
        return Slack(token, opener=opener)
    if platform == "telegram":
        from .telegram import Telegram
        return Telegram(token, opener=opener, inbox=Inbox(cfg.store_path, "telegram"), names=names)
    if platform == "whatsapp":
        from .whatsapp import WhatsApp
        return WhatsApp(token, opener=opener, inbox=Inbox(cfg.store_path, "whatsapp"), names=names,
                        phone_number_id=chat.get("phone_number_id", ""), template=chat.get("template", ""),
                        template_lang=chat.get("template_lang", "en"))
    raise ChatError(f"unknown chat platform {platform!r}; use one of {', '.join(PLATFORMS)}")
