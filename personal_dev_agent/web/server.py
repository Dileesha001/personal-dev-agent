"""Loopback-only preview and private local history. Authenticate before hosting."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from personal_dev_agent.agent.loop import reply
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings, load_settings
from personal_dev_agent.state import StateConflict, StateError


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, body, content_type="application/json"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def valid_origin(self):
        return self.valid_host() and self.headers.get("Origin") in (
            None, f"http://127.0.0.1:{self.server.server_port}")

    def do_GET(self):
        if not self.valid_host():
            return self.respond(403, '{"error":"Use the printed local URL"}')
        service = getattr(self.server, "service", None)
        if self.path == "/api/conversations" or self.path.startswith(("/api/conversations/", "/api/jobs/")):
            if service is None:
                return self.respond(503, '{"error":"History is unavailable"}')
            try:
                if self.path == "/api/conversations":
                    data = service.store.history()
                elif self.path.startswith("/api/jobs/"):
                    parts = self.path.removeprefix("/api/jobs/").split("/")
                    if len(parts) == 3 and parts[1] == "evidence":
                        data = service.store.get_evidence(parts[0], parts[2])
                    elif len(parts) == 1:
                        data = service.store.get_job(parts[0])
                    else:
                        raise StateError("Record not found")
                else:
                    data = service.store.history(conversation_id=self.path.removeprefix("/api/conversations/"))
                return self.respond(200, json.dumps(data))
            except StateError:
                return self.respond(404, '{"error":"History record unavailable"}')
        assets = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
        if self.path not in assets:
            return self.respond(404, '{"error":"Not found"}')
        name, content_type = assets[self.path]
        self.respond(200, Path(__file__).with_name(name).read_text(encoding="utf-8"), content_type)

    def do_POST(self):
        if not self.valid_origin():
            return self.respond(403, '{"error":"Origin rejected"}')
        if self.path != "/api/chat":
            return self.respond(404, '{"error":"Not found"}')
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.respond(415, '{"error":"JSON required"}')
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384:
                return self.respond(413, '{"error":"Message too large or empty"}')
            payload = json.loads(self.rfile.read(size))
            message = payload.get("message") if isinstance(payload, dict) else None
            if not isinstance(message, str) or not message.strip() or len(message) > 4000:
                return self.respond(400, '{"error":"Enter a message of 1–4000 characters"}')
        except (ValueError, UnicodeError):
            return self.respond(400, '{"error":"Invalid JSON request"}')
        try:
            service = getattr(self.server, "service", None)
            if service is not None:
                record = service.submit(message.strip(), conversation_id=payload.get("conversation_id"),
                                        request_id=payload.get("request_id"))
                response = {"job_id": record["id"], "conversation_id": record["conversation_id"],
                            "status": record["status"], "mode": "offline", "report": record["report"]}
                if record["status"] == "completed":
                    response["reply"] = record["snapshot"]["answer"]["text"]
                    return self.respond(200, json.dumps(response))
                response["error"] = "Saved offline job did not complete"
                return self.respond(202 if record["status"] in {"queued", "running"} else 503, json.dumps(response))
            answer = reply(message.strip(), settings=getattr(self.server, "settings", None))
        except StateConflict:
            return self.respond(409, '{"error":"Request conflicts with saved job state"}')
        except StateError:
            return self.respond(503, '{"error":"Local state is unavailable"}')
        except ValueError:
            return self.respond(503, '{"error":"Configured model is unavailable; use MODEL_PROVIDER=mock for this preview"}')
        self.respond(200, json.dumps({"reply": answer, "mode": "offline"}))

    def do_DELETE(self):
        if not self.valid_origin():
            return self.respond(403, '{"error":"Origin rejected"}')
        if not self.path.startswith("/api/conversations/"):
            return self.respond(404, '{"error":"Not found"}')
        service = getattr(self.server, "service", None)
        if service is None:
            return self.respond(503, '{"error":"History is unavailable"}')
        try:
            service.store.delete_conversation(self.path.removeprefix("/api/conversations/"))
        except StateConflict:
            return self.respond(409, '{"error":"Conversation has an active job"}')
        except StateError:
            return self.respond(404, '{"error":"Conversation unavailable"}')
        self.respond(200, '{"deleted":true}')


def serve(port=8765, *, settings: Settings | None = None):
    settings = load_settings() if settings is None else settings
    service = AgentService(settings)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.settings = settings
        server.service = service
        print(f"Local preview: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
