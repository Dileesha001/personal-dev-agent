"""Owner-authenticated loopback preview. Hosting uses web.asgi instead."""
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket
import threading

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import Settings, load_settings
from personal_dev_agent.web.api import Router, RequestError, StreamingResponse, error
from personal_dev_agent.web.auth import OwnerAuth


_ROUTER_LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def handle_one_request(self):
        # Bound total header/body receipt, including clients sending slow trickles.
        self._read_expired = False
        def expire():
            self._read_expired = True
            try:
                self.connection.shutdown(socket.SHUT_RD)
            except OSError:
                pass
        self._read_timer = threading.Timer(5, expire)
        self._read_timer.daemon = True
        self._read_timer.start()
        try:
            super().handle_one_request()
        finally:
            self._read_timer.cancel()

    def log_message(self, format, *args):
        # Request paths and authentication bodies must not enter access logs.
        pass

    def respond(self, response, *, cancel=None):
        self.close_connection = True
        self.send_response(response.status)
        for name, value in response.wire_headers():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()
        if getattr(self, "command", None) == "HEAD":
            if isinstance(response, StreamingResponse) and hasattr(response.chunks, "close"):
                response.chunks.close()
            return
        if isinstance(response, StreamingResponse):
            try:
                for chunk in response.chunks:
                    if cancel is not None and cancel.is_set():
                        break
                    if chunk:
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                if cancel is not None:
                    cancel.set()
            finally:
                if hasattr(response.chunks, "close"):
                    response.chunks.close()
            return
        self.wfile.write(response.body)

    def send_error(self, code, message=None, explain=None):
        # Also sanitize errors raised by the standard library request parser.
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Request rejected"
        self.respond(error(code, "http_error", phrase))

    def router(self):
        auth = getattr(self.server, "auth", None)
        service = getattr(self.server, "service", None)
        settings = getattr(self.server, "settings", None)
        desktop_bootstrap_token = getattr(self.server, "desktop_bootstrap_token", None)
        active_settings = service.settings if service is not None else settings
        remote_origin = (active_settings.jarvis_remote_origin or None) if active_settings is not None else None
        with _ROUTER_LOCK:
            router = getattr(self.server, "router", None)
            if (router is None or router.auth is not auth or router.service is not service
                    or router.settings is not settings or router.remote_origin != remote_origin
                    or getattr(router, "_desktop_bootstrap_token", None) != desktop_bootstrap_token):
                if router is not None:
                    router.close()
                router = Router(origin=f"http://127.0.0.1:{self.server.server_port}",
                                auth=auth, service=service, settings=settings, secure=False,
                                remote_origin=remote_origin,
                                desktop_bootstrap_token=desktop_bootstrap_token)
                self.server.router = router
            return router

    def dispatch(self):
        try:
            router = self.router()
            request = router.prepare(self.command, self.path, self.headers.raw_items(), scheme="http")
            if request.length is None and self.command == "POST":
                return self.respond(error(411, "length_required", "Content-Length is required"))
            size = request.length or 0
            try:
                body = self.rfile.read(size)
            except TimeoutError:
                return self.respond(error(408, "body_timeout", "Request body deadline exceeded"))
            if self._read_expired:
                return self.respond(error(408, "body_timeout", "Request body deadline exceeded"))
            self._read_timer.cancel()
            cancel = threading.Event()
            active_settings = getattr(self.server, "settings", None)
            if request.path in {"/api/chat/stream", "/api/chat"}:
                timeout_s = max(30, min(180, int(getattr(active_settings, "job_timeout_seconds", 120))))
            else:
                timeout_s = 30
            timer = threading.Timer(timeout_s, cancel.set)
            timer.daemon = True
            timer.start()
            try:
                response = router.handle(request, body, cancel)
                return self.respond(response, cancel=cancel)
            finally:
                timer.cancel()
        except RequestError as failure:
            return self.respond(failure.response)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = do_OPTIONS = do_HEAD = dispatch


def serve(port=8765, *, settings: Settings | None = None):
    settings = load_settings() if settings is None else settings
    auth = OwnerAuth(os.environ.get("AGENT_OWNER_SECRET"))
    service = AgentService(settings)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.settings = settings
        server.auth = auth
        server.service = service
        print(f"Local preview: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        finally:
            if hasattr(server, "router"):
                server.router.close()
