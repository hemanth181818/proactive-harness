"""The proactive-harness command line (also `ph`).

  proactive-harness init [DIR]                write an install (shadow mode on; nothing is sent)
  proactive-harness selftest [--send]         check the install; --send DMs one test line to the shadow user only
  proactive-harness serve [--once] [--http PORT]   run watchers on schedule and tick every agent each minute
  proactive-harness watch [--agent A] [--dry]      run the watchers once now (--dry: nothing is recorded)
  proactive-harness tick --agent A            one tick for one agent (for an external scheduler, e.g. Hermes cron)
  proactive-harness mcp --agent A             the MCP server on stdio, scoped to one agent
  proactive-harness http [--port 8787]        the HTTP API (bearer token) for agents without MCP
  proactive-harness connect hermes --profile P [--dry-run]
  proactive-harness service install|uninstall|print
  proactive-harness validate ACTION ID [TO] [--customer-id C]   ask Meta/Google to check one change without making it
  proactive-harness switch writes on|off      gateway writes (default off)
  proactive-harness kill all|agent:A|system:S [--on]
  proactive-harness status | event | reading | resolve | interview | watches | precheck | version

The config is --config PATH, else $PROACTIVE_HARNESS_CONFIG, else ./proactive-harness/harness.json, else
./harness.json, else ~/.proactive-harness/harness.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from ._names import CONFIG_DIR, CONFIG_FILE, DISPLAY, ENV_PREFIX, NAME, VERSION


def find_config(explicit: str | None = None) -> str | None:
    for p in (explicit, os.environ.get(f"{ENV_PREFIX}CONFIG"), os.path.join(CONFIG_DIR, CONFIG_FILE), CONFIG_FILE,
              os.path.expanduser(f"~/.{CONFIG_DIR}/{CONFIG_FILE}")):
        if p and os.path.exists(p):
            return p
    return explicit


def _ask(prompt: str, default: str, interactive: bool) -> str:
    if not interactive:
        return default
    v = input(f"{prompt} [{default}]: ").strip()
    return v or default


def cmd_init(a) -> int:
    from .ops import Config
    from .scaffold import write_install
    d = a.dir or CONFIG_DIR
    tty = sys.stdin.isatty() and not a.yes
    platform = a.chat or _ask("Chat platform (discord, slack, telegram, whatsapp)", "discord", tty)
    owner = a.owner or _ask("Your name (you get every message while shadow mode is on)", "Owner", tty)
    owner_id = a.owner_id or _ask(f"Your {platform} user id (for shadow mode)", "", tty)
    agents = a.agent or [x.strip() for x in _ask("Agent names, comma separated", "ops", tty).split(",") if x.strip()]
    solo = not a.team  # solo unless asked for a team
    written = write_install(d, platform=platform, agents=agents, owner=owner, owner_id=owner_id, tz=a.tz,
                            currency=a.currency, force=a.force, solo=solo)
    cfg = Config(os.path.join(d, CONFIG_FILE))
    print(f"{DISPLAY} install in {os.path.abspath(d)}: wrote {', '.join(written) or 'nothing (files already there)'}; "
          f"ledger ready, {'just you' if cfg.solo else str(len(cfg.team.people)) + ' people'}, {len(cfg.agents)} agents, "
          f"writes={cfg.store.switch('writes', 'off')}.")
    print("Next:\n"
          f"  1. paste your bot token into {os.path.join(d, 'secrets.env')} (by its name; nothing prints it)\n"
          f"  2. {NAME} selftest --send        one test line to your own DM\n"
          f"  3. {NAME} serve                  or: {NAME} service install\n"
          f"  4. {NAME} connect hermes --profile <name>   (or see docs/agents-any.md)\n"
          + ("  Shadow mode is on: everything goes to you, labelled. Remove \"shadow_to\" from harness.json to go live."
             if cfg.shadow_to else "  Shadow mode is OFF (no --owner-id): set \"shadow_to\" to your chat id before you start it."))
    return 0


def cmd_selftest(cfg_path: str, send: bool) -> int:
    from . import compose as C
    from .ops import Config
    from .sdk.runtime import run_watchers, specs
    problems = []
    cfg = Config(cfg_path)
    try:
        C.check(C.render(owner_id="1", what="Spend on the test campaign is 40% over plan today.",
                         why="Same time last week it was on plan.", do="Cut its budget 20%", ref="X100"))
    except Exception as e:  # noqa: BLE001
        problems.append(f"composer: {e}")
    try:
        n = len(specs(cfg))
        res = run_watchers(cfg, dry=True)
        bad = [r for r in res if r.get("skipped")]
        print(f"watchers: {n} loaded, {len(res) - len(bad)} ran clean" + (f", {len(bad)} skipped: {[r.get('reason') for r in bad]}" if bad else ""))
    except Exception as e:  # noqa: BLE001
        problems.append(f"watchers: {type(e).__name__}: {e}")
    for agent in cfg.agents:
        tok = cfg.bot_token(agent)
        name = cfg.agents[agent].get("token_env") or (cfg.raw.get("chat") or {}).get("token_env")
        print(f"agent {agent}: chat token {'found' if tok else 'MISSING'} ({name})")
        if not tok:
            problems.append(f"no chat token for {agent}")
    if send:
        if not cfg.shadow_to:
            problems.append("--send only works in shadow mode (set shadow_to to your own chat id)")
        elif cfg.agents:
            agent = next(iter(cfg.agents))
            try:
                cfg.chat(agent).dm(cfg.shadow_to, f"{DISPLAY} test: this install can reach you. Nothing else was sent.")
                print("sent one test line to the shadow user")
            except Exception as e:  # noqa: BLE001
                problems.append(f"test message failed: {type(e).__name__}: {str(e)[:200]}")
    print("selftest: " + ("ok" if not problems else "problems:\n  " + "\n  ".join(problems)))
    return 0 if not problems else 1


def cmd_validate(cfg, a, adapters: dict | None = None) -> int:
    """Validate-only: the platform checks the change (Meta execution_options=validate_only, Google validateOnly) and
    changes nothing. Works with writes off. Amazon Ads has no such mode."""
    from .adapters import AdapterError
    system = a.action.split(".")[0]
    if system == "amazon_ads":
        print("refused: Amazon Ads has no validate-only mode; test it with one small change and undo (docs/gateway.md)")
        return 1
    ads = adapters if adapters is not None else cfg.adapters(validate_only=True)
    ad = ads.get(system)
    if ad is None:
        print(f"refused: no credentials for {system} (see docs/gateway.md for the names)")
        return 1
    params = {"id": a.id}
    if a.to is not None:
        params["to"] = a.to
    if a.customer_id:
        params["customer_id"] = a.customer_id
    action = {"type": a.action, "params": params}
    try:
        before = ad.read(action)
        ad.write(action)
    except AdapterError as e:
        print(f"refused: {e}")
        return 1
    print(f"valid: {a.action} on {before.get('name')!r} would be accepted (nothing changed)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=NAME, description=f"{DISPLAY} {VERSION}")
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init"); i.add_argument("dir", nargs="?"); i.add_argument("--chat"); i.add_argument("--agent", action="append")
    i.add_argument("--owner"); i.add_argument("--owner-id"); i.add_argument("--tz", default="UTC"); i.add_argument("--currency", default="$")
    i.add_argument("--yes", action="store_true"); i.add_argument("--force", action="store_true")
    i.add_argument("--solo", action="store_true", help="just you and your agent (the default)")
    i.add_argument("--team", action="store_true", help="a team: people, their managers and escalation (add people to team.json)")
    st = sub.add_parser("selftest"); st.add_argument("--send", action="store_true")
    sv = sub.add_parser("serve"); sv.add_argument("--once", action="store_true"); sv.add_argument("--http", type=int)
    w = sub.add_parser("watch"); w.add_argument("--agent"); w.add_argument("--dry", action="store_true")
    t = sub.add_parser("tick"); t.add_argument("--agent", required=True)
    m = sub.add_parser("mcp"); m.add_argument("--agent", required=True)
    h = sub.add_parser("http"); h.add_argument("--port", type=int, default=8787)
    c = sub.add_parser("connect"); c.add_argument("runtime", choices=["hermes"]); c.add_argument("--profile", required=True)
    c.add_argument("--dry-run", action="store_true"); c.add_argument("--hermes-home")
    se = sub.add_parser("service"); se.add_argument("action", choices=["install", "uninstall", "print"]); se.add_argument("--dry-run", action="store_true")
    va = sub.add_parser("validate"); va.add_argument("action"); va.add_argument("id"); va.add_argument("to", nargs="?", type=float)
    va.add_argument("--customer-id")
    p = sub.add_parser("precheck"); p.add_argument("--agent", required=True)
    sw = sub.add_parser("switch"); sw.add_argument("name"); sw.add_argument("value")
    k = sub.add_parser("kill"); k.add_argument("target"); k.add_argument("--on", action="store_true")
    sub.add_parser("status")
    sub.add_parser("go-live", help="at go-live: store watch_from and drop open dated items so only recent ones are alerted")
    sub.add_parser("version")
    iv = sub.add_parser("interview"); iv.add_argument("--agent", required=True); iv.add_argument("--person", action="append", required=True); iv.add_argument("--display")
    lw = sub.add_parser("watches"); lw.add_argument("--agent", required=True)
    e = sub.add_parser("event"); e.add_argument("--agent", required=True); e.add_argument("--json", required=True)
    r = sub.add_parser("reading"); r.add_argument("entity"); r.add_argument("metric"); r.add_argument("value", type=float)
    rs = sub.add_parser("resolve"); rs.add_argument("--agent", required=True); rs.add_argument("--kinds", required=True); rs.add_argument("--open-json", required=True)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    if a.cmd == "version":
        print(f"{NAME} {VERSION}")
        return 0
    if a.cmd == "init":
        return cmd_init(a)
    cfg_path = find_config(a.config)
    if not cfg_path or not os.path.exists(cfg_path):
        print(f"no {CONFIG_FILE} found; run `{NAME} init` or pass --config", file=sys.stderr)
        return 2
    if a.cmd == "selftest":
        return cmd_selftest(cfg_path, a.send)
    if a.cmd == "serve":
        from .serve import serve
        serve(cfg_path, once=a.once, http_port=a.http)
        return 0
    if a.cmd == "mcp":
        from . import mcp_server
        mcp_server.main(["--config", cfg_path, "--agent", a.agent])
        return 0
    if a.cmd == "http":
        import threading

        from .ops import Config
        from .serve import start_http
        cfg = Config(cfg_path)
        srv = start_http(cfg_path, a.port, cfg.raw.get("http_host", "127.0.0.1"))
        print(f"listening on {srv.server_address[0]}:{srv.server_address[1]}")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            srv.shutdown()
        return 0
    if a.cmd == "connect":
        from .hermes import connect
        return connect(cfg_path, a.profile, dry_run=a.dry_run, home=a.hermes_home)
    if a.cmd == "service":
        from . import service as S
        if a.action == "uninstall":
            return S.uninstall()
        return S.install(cfg_path, dry_run=a.dry_run or a.action == "print")

    from .ops import Config
    cfg = Config(cfg_path)
    if a.cmd == "validate":
        return cmd_validate(cfg, a)
    if a.cmd == "watch":
        from .sdk.runtime import run_watchers
        print(json.dumps(run_watchers(cfg, agent=a.agent, dry=a.dry), ensure_ascii=False, indent=1, default=str))
        return 0
    if a.cmd == "tick":
        from .serve import tick
        if not cfg.bot_token(a.agent):
            print(f"no chat token for {a.agent}", file=sys.stderr)
            return 2
        tick(cfg, a.agent)
        return 0  # empty stdout = silent tick for no-agent schedulers
    if a.cmd == "precheck":
        from . import interview as I
        pend = cfg.store.pending(a.agent)
        due = I.due_watches(cfg.store, agent=a.agent)
        if (not pend and not due) or cfg.store.stopped(f"agent:{a.agent}", "pings"):
            print(json.dumps({"wakeAgent": False}))
        else:
            print(json.dumps({"wakeAgent": True, "context": {"pending_events": pend[:5], "personal_watches_due": due[:10]}}, ensure_ascii=False))
        return 0
    if a.cmd == "go-live":
        from .sdk.findings import fresh_start
        r = fresh_start(cfg, state_dir=cfg._p(cfg.raw.get("state_dir", "state")))
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "switch":
        cfg.store.set_switch(a.name, a.value, "cli")
        print(f"{a.name}={a.value}")
        return 0
    if a.cmd == "kill":
        cfg.store.set_switch(a.target, "on" if a.on else "off", "cli")
        print(f"{a.target} {'on' if a.on else 'OFF'}")
        return 0
    if a.cmd == "event":
        ev = json.loads(a.json)
        out = cfg.store.add_event(cfg.team, seen_by=a.agent, kind=ev["kind"], entity=ev["entity"], severity=ev["severity"],
                                  band=ev["band"], summary=ev["summary"], metric=ev.get("metric"), value=ev.get("value"),
                                  direction=ev.get("direction"), numbers=ev.get("numbers"))
        if ev.get("metric") and ev.get("value") is not None:
            cfg.store.reading(ev["entity"], ev["metric"], ev["value"])
        print(json.dumps(out))
        return 0
    if a.cmd == "reading":
        cfg.store.reading(a.entity, a.metric, a.value)
        return 0
    if a.cmd == "resolve":
        still = {tuple(x) for x in json.loads(a.open_json)}
        print(json.dumps(cfg.store.resolve_missing(agent_seen=a.agent, kinds=a.kinds.split(","), still_open=still)))
        return 0
    if a.cmd == "interview":
        from . import interview as I
        if not cfg.interviews_on:
            print("interviews are off (shadow mode, or \"interviews\": false in harness.json)", file=sys.stderr)
            return 3
        ch = cfg.chat(a.agent)
        for person in a.person:
            I.start(cfg.store, cfg.team, agent=a.agent, person=person, chat=ch, agent_display=a.display)
            print(f"interview started: {person}")
        return 0
    if a.cmd == "watches":
        from . import interview as I
        print(json.dumps(I.list_watches(cfg.store, agent=a.agent), ensure_ascii=False))
        return 0
    if a.cmd == "status":
        s = cfg.store
        rows = s.db.execute("SELECT agent, status, COUNT(*) n FROM events GROUP BY agent, status").fetchall()
        from . import health as HL
        runs = HL.last_runs(s)
        errs = s.db.execute("SELECT agent, kind, owner, error FROM outbox WHERE error IS NOT NULL AND error NOT IN "
                            "('cleared before sending', 'recovered before sending') ORDER BY id DESC LIMIT 5").fetchall()
        fails = s.db.execute("SELECT at, ref, detail FROM audit WHERE what IN ('post failed', 'dm read failed') ORDER BY rowid DESC LIMIT 5").fetchall()
        print(json.dumps({"last_tick": HL.last_beat(s), "writes": s.switch("writes", "off"), "all": s.switch("all", "on"),
                          "shadow": bool(cfg.shadow_to),
                          "watchers": {k: {x: v[x] for x in ("last_run_at", "last_ok_at", "fails", "last_error")} for k, v in runs.items()},
                          "events": [dict(r) for r in rows],
                          "outbox_waiting": s.db.execute("SELECT COUNT(*) FROM outbox WHERE sent_at IS NULL AND error IS NULL").fetchone()[0],
                          "recent_errors": [dict(r) for r in errs] + [dict(r) for r in fails]}, indent=1, default=str))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
