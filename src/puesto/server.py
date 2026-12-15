"""A small threaded HTTP server around :class:`puesto.engine.Service`."""

from __future__ import annotations

import hmac
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import __version__
from .engine import Result, Service, error
from .pages import dashboard_page, docs_page, openapi

log = logging.getLogger("puesto")
MAX_BODY = 64 * 1024
ADMIN_ENV = "PUESTO_ADMIN_TOKEN"


def make_handler(service: Service, admin_token: str | None = None):
    admin_token = admin_token if admin_token is not None else os.environ.get(ADMIN_ENV, "")

    class Handler(BaseHTTPRequestHandler):
        server_version = f"puesto/{__version__}"
        sys_version = ""

        # helpers -----------------------------------------------------------

        def log_message(self, fmt, *args):  # quieter, and never logs headers
            log.info("%s %s", self.address_string(), fmt % args)

        def base_url(self) -> str:
            if service.config.public_url:
                return service.config.public_url
            proto = self.headers.get("X-Forwarded-Proto", "http")
            host = self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost"
            return f"{proto}://{host}"

        def bearer(self) -> str | None:
            value = self.headers.get("Authorization", "")
            if value.lower().startswith("bearer "):
                return value[7:].strip() or None
            return self.headers.get("X-API-Key") or None

        def send(self, status: int, body: bytes, content_type: str, headers: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_result(self, result: Result):
            body = json.dumps(result.body, ensure_ascii=False, indent=None).encode("utf-8")
            self.send(result.status, body, "application/json; charset=utf-8", result.headers)

        def send_html(self, text: str):
            self.send(200, text.encode("utf-8"), "text/html; charset=utf-8", {
                "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; "
                                           "script-src 'unsafe-inline'; frame-ancestors 'none'",
            })

        def read_json(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                return None, error(413, "too_large", f"The request body must be {MAX_BODY // 1024} KB or less.")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                return json.loads(raw.decode("utf-8")), None
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None, error(400, "invalid_json", "The request body is not valid JSON.")

        def is_admin(self) -> bool:
            given = self.bearer() or ""
            return bool(admin_token) and hmac.compare_digest(given.encode(), admin_token.encode())

        # routes ------------------------------------------------------------

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = urlsplit(self.path).path.rstrip("/") or "/"
            if path == "/":
                self.send_html(docs_page(service.config, self.base_url()))
            elif path == "/dashboard":
                self.send_html(dashboard_page(service.config))
            elif path == "/openapi.json":
                body = json.dumps(openapi(service.config, self.base_url()), indent=2).encode("utf-8")
                self.send(200, body, "application/json; charset=utf-8")
            elif path == "/health":
                self.send_result(Result(200, {"ok": True, "version": __version__}))
            elif path == "/v1/usage":
                self.send_result(service.usage(self.bearer()))
            else:
                self.send_result(error(404, "not_found", "Nothing here. The API docs are at /."))

        def do_POST(self):
            path = urlsplit(self.path).path.rstrip("/")
            if path.startswith("/admin/"):
                return self.admin(path)
            if not path.startswith("/v1/") or path.count("/") != 2:
                return self.send_result(error(404, "not_found", "Nothing here. The API docs are at /."))
            payload, problem = self.read_json()
            if problem:
                return self.send_result(problem)
            result = service.call(self.bearer(), path[4:], payload, self.headers.get("Idempotency-Key"))
            self.send_result(result)

        def admin(self, path: str):
            if not admin_token:
                return self.send_result(error(404, "not_found", f"Admin routes are off. Set {ADMIN_ENV} to use them."))
            if not self.is_admin():
                return self.send_result(error(401, "not_admin", "This route needs the admin token."))
            payload, problem = self.read_json()
            if problem:
                return self.send_result(problem)
            if not isinstance(payload, dict):
                return self.send_result(error(422, "invalid_input",
                                              "Send a JSON object, for example {\"plan\": \"pro\"}."))
            store, plans = service.store, service.config.plans
            if path == "/admin/keys":
                name, plan = str(payload.get("name", "")).strip(), payload.get("plan", "")
                if not name or plan not in plans:
                    return self.send_result(error(422, "invalid_input",
                                                  f"Send a name and a plan ({', '.join(plans)})."))
                raw, key = store.create_key(name, plan, str(payload.get("email", "")))
                return self.send_result(Result(201, {"key": raw, "prefix": key.prefix, "plan": key.plan}))
            parts = path.split("/")
            if len(parts) == 5 and parts[2] == "keys" and parts[4] in ("revoke", "plan"):
                matches = [k for k in store.find_by_prefix(parts[3]) if k.prefix == parts[3]]
                if len(matches) != 1:
                    return self.send_result(error(404, "unknown_key", "No key has that prefix."))
                if parts[4] == "revoke":
                    store.revoke(matches[0].id)
                    return self.send_result(Result(200, {"revoked": parts[3]}))
                plan = payload.get("plan", "")
                if plan not in plans:
                    return self.send_result(error(422, "invalid_input", f"plan must be one of {', '.join(plans)}."))
                store.set_plan(matches[0].id, plan)
                return self.send_result(Result(200, {"prefix": parts[3], "plan": plan}))
            return self.send_result(error(404, "not_found", "Unknown admin route."))

    return Handler


def make_server(service: Service, host: str = "127.0.0.1", port: int = 8000,
                admin_token: str | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(service, admin_token))
    server.daemon_threads = True
    return server
