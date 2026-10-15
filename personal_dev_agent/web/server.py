"""Local-only preview server. Cloud hosting requires authentication first."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from personal_dev_agent.agent.loop import reply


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

    def do_GET(self):
        if not self.valid_host():
            return self.respond(403, '{"error":"Use the printed local URL"}')
        assets = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
        if self.path not in assets:
            return self.respond(404, '{"error":"Not found"}')
        name, content_type = assets[self.path]
        self.respond(200, Path(__file__).with_name(name).read_text(encoding="utf-8"), content_type)

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self.valid_host() or origin not in (None, f"http://127.0.0.1:{self.server.server_port}"):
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
            answer = reply(message.strip())
        except ValueError:
            return self.respond(503, '{"error":"Configured model is unavailable; use MODEL_PROVIDER=mock for this preview"}')
        self.respond(200, json.dumps({"reply": answer, "mode": "offline"}))


def serve(port=8765):
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Local preview: http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()
