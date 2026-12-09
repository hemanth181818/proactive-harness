"""Plain HTTP for agents without MCP (and the WhatsApp webhook). Started by `serve --http PORT` or `proactive-harness http`.

Every call except /health and the webhook needs "Authorization: Bearer <token>", where the token is the secret
named by harness.json "http_token_env" (default PROACTIVE_HARNESS_HTTP_TOKEN) in secrets.env or the environment.
Binds to 127.0.0.1 unless "http_host" says otherwise.

    GET  /health                                  {"ok": true, "name", "version"}
    GET  /pending?agent=marketing                 events waiting for a decision
    POST /events      {"agent", "kind", "entity", "severity", "band", "summary", ...}
    POST /submit      {"agent", "ref", "decision", "what", "why", "do", ...}
    POST /context     {"agent", "person" | "message_id"}   what the harness knows for this person (their open items, facts)
    POST /update      {"agent", "ref", "kind", ...}         record what the person decided (acknowledged, snooze, done, a note)
    POST /act         {"agent", "ref", "change", "validate_only", "undo"}   run/check/undo a change through the gateway
    POST /call/<tool> {"agent", ...arguments}     any MCP tool by name (same arguments)
    GET  /whatsapp/webhook                        Meta's verify handshake
    POST /whatsapp/webhook                        incoming WhatsApp messages (X-Hub-Signature-256 checked)
"""
from __future__ import annotations

import hmac
import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .._names import ENV_PREFIX, NAME, VERSION


def make_server(cfg_path: str, host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    from ..ops import Config

    class Handler(BaseHTTPRequestHandler):
        server_version = f"{NAME}/{VERSION}"

        def log_message(self, *a):  # quiet: no request lines (they could carry ids) on stdout
            return

        def _cfg(self) -> "Config":
            return Config(cfg_path)

        def _send(self, code: int, obj, ctype="application/json"):
            body = obj.encode() if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self, cfg) -> bool:
            name = cfg.raw.get("http_token_env", f"{ENV_PREFIX}HTTP_TOKEN")
            want = cfg.secrets().get(name) or os.environ.get(name, "")
            got = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            return bool(want) and hmac.compare_digest(got, want)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            if u.path == "/health":
                return self._send(200, {"ok": True, "name": NAME, "version": VERSION})
            cfg = self._cfg()
            if u.path == "/whatsapp/webhook":
                from ..chat.whatsapp import WhatsApp
                name = (cfg.raw.get("chat") or {}).get("verify_token_env", "WHATSAPP_VERIFY_TOKEN")
                ch = WhatsApp.verify(q, cfg.secrets().get(name) or os.environ.get(name, ""))
                return self._send(200, ch, "text/plain") if ch is not None else self._send(403, {"error": "verify failed"})
            if not self._authorized(cfg):
                return self._send(401, {"error": "unauthorized"})
            if u.path == "/pending":
                return self._send(200, cfg.store.pending(q.get("agent", "")))
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            raw = self._body()
            cfg = self._cfg()
            if u.path == "/whatsapp/webhook":
                from ..chat.whatsapp import WhatsApp
                name = (cfg.raw.get("chat") or {}).get("app_secret_env", "WHATSAPP_APP_SECRET")
                if not WhatsApp.signed(raw, self.headers.get("X-Hub-Signature-256") or "", cfg.secrets().get(name) or os.environ.get(name, "")):
                    return self._send(403, {"error": "bad signature"})
                agent = (cfg.raw.get("chat") or {}).get("webhook_agent") or next(iter(cfg.agents), "")
                wa = cfg.chat(agent).inner if cfg.shadow_to else cfg.chat(agent)
                n = wa.receive(json.loads(raw or b"{}"))
                return self._send(200, {"received": n})
            if not self._authorized(cfg):
                return self._send(401, {"error": "unauthorized"})
            try:
                body = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                return self._send(400, {"error": "body is not JSON"})
            agent = body.pop("agent", None)
            if not agent or agent not in cfg.agents:
                return self._send(400, {"error": "agent missing or not in harness.json"})
            from ..mcp_server import call
            route = {"/events": "add_event", "/submit": "submit", "/context": "context", "/update": "update", "/act": "act"}
            tool = route.get(u.path) or (u.path[len("/call/"):] if u.path.startswith("/call/") else None)
            if not tool:
                return self._send(404, {"error": "not found"})
            try:
                return self._send(200, call(cfg, agent, tool, body))
            except Exception as e:
                return self._send(400, {"error": f"{type(e).__name__}: {str(e)[:300]}"})

    return ThreadingHTTPServer((host, port), Handler)
