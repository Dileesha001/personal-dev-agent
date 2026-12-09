"""Transport-independent authenticated routing shared by preview and ASGI."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit
import uuid

from personal_dev_agent.adapters.models.contract import ProviderError
from personal_dev_agent.adapters.models.ollama import validate_ollama_url
from personal_dev_agent.agent.loop import reply
from personal_dev_agent.config import ConfigurationError, load_settings
from personal_dev_agent.desktop import web_assets_dir
from personal_dev_agent.state import StateConflict, StateError
from personal_dev_agent.web.jobs import BrowserJobs, JobCapacity
from personal_dev_agent.web.tunnel import remote_access_status
from personal_dev_agent.live.limits import LimitError


MAX_BODY = 16_384
MAX_HEADERS = 32_768
MAX_RESPONSE = 1_048_576
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/live-chat.js": ("live-chat.js", "text/javascript")}
SECURITY_HEADERS = (
    ("cache-control", "no-store"), ("x-content-type-options", "nosniff"),
    ("x-frame-options", "DENY"), ("referrer-policy", "no-referrer"),
    ("content-security-policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
     "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
)
ASSETS = {
    **ASSETS,
    "/jarvis-ui.js": ("jarvis-ui.js", "text/javascript"),
    "/jarvis-ui.css": ("jarvis-ui.css", "text/css"),
    "/jarvis-face.js": ("jarvis-face.js", "text/javascript"),
    "/jarvis-splash.css": ("jarvis-splash.css", "text/css"),
    "/jarvis-icon.svg": ("jarvis-icon.svg", "image/svg+xml"),
}


def _resolve_asset_bytes(name: str) -> bytes | None:
    assets_dir = web_assets_dir().resolve()
    candidate = (assets_dir / name).resolve()
    if not candidate.is_relative_to(assets_dir) or not candidate.is_file():
        return None
    return candidate.read_bytes()


def _probe_loopback_http(url: str, path: str, *, timeout: float = 0.25) -> bool:
    try:
        host, port, normalized = validate_ollama_url(url)
    except ProviderError:
        return False
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Host": f"{host}:{port}", "Origin": normalized, "Accept": "application/json"})
        resp = conn.getresponse()
        resp.read(4096)
        return 200 <= resp.status < 500
    except (OSError, TimeoutError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def validate_origin(origin, *, secure=True):
    """An exact origin, never a URL prefix or a client supplied forwarding hint."""
    try:
        parsed = urlsplit(origin)
        if (not isinstance(origin, str) or len(origin) > 256 or origin != origin.lower()
                or parsed.scheme != ("https" if secure else "http")
                or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password
                or not parsed.hostname or parsed.port == 0
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?", parsed.netloc)
                or (not secure and parsed.hostname != "127.0.0.1")
                or origin != f"{parsed.scheme}://{parsed.netloc}"):
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ConfigurationError("AGENT_PUBLIC_ORIGIN must be an exact HTTPS origin without a path") from None
    return parsed.netloc


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: tuple = ()
    content_type: str = "application/json"

    def wire_headers(self, *, secure=False):
        headers = [*SECURITY_HEADERS, ("content-type", self.content_type + "; charset=utf-8"),
                   ("content-length", str(len(self.body))), *self.headers]
        if secure:
            headers.append(("strict-transport-security", "max-age=31536000"))
        return headers


@dataclass(frozen=True)
class StreamingResponse:
    status: int
    chunks: object
    headers: tuple = ()
    content_type: str = "text/event-stream"

    def wire_headers(self, *, secure=False):
        headers = [*SECURITY_HEADERS, ("content-type", self.content_type + "; charset=utf-8"),
                   ("x-accel-buffering", "no"), *self.headers]
        if secure:
            headers.append(("strict-transport-security", "max-age=31536000"))
        return headers


def _sse_event(event: str, payload: dict) -> bytes:
    encoded = json.dumps(payload, ensure_ascii=True, allow_nan=False)
    return f"event: {event}\ndata: {encoded}\n\n".encode("utf-8")


def result(status, payload, *, headers=()):
    body = json.dumps(payload, ensure_ascii=True, allow_nan=False).encode("utf-8")
    if len(body) > MAX_RESPONSE:
        return error(503, "response_too_large", "Saved response exceeds the API limit")
    return Response(status, body, tuple(headers))


def error(status, code, message):
    # Preserve the preview's string error field for existing browser clients.
    return result(status, {"error": message, "code": code})


class RequestError(Exception):
    def __init__(self, status, code, message):
        self.response = error(status, code, message)


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    headers: dict
    length: int | None
    body_limit: int
    remote: bool = False


class Router:
    def __init__(self, *, origin, auth, service=None, settings=None, secure=True, browser_jobs=None, live_jobs=None,
                 development_jobs=None, remote_origin=None, boot_probe_fn=None, desktop_bootstrap_token=None,
                 autostart_manager=None):
        self.host = validate_origin(origin, secure=secure)
        self.origin, self.auth, self.service = origin, auth, service
        self.settings, self.secure = settings, secure
        self.remote_origin = remote_origin or None
        self.remote_host = validate_origin(self.remote_origin, secure=True) if self.remote_origin else None
        self.live_jobs = live_jobs
        self.development_jobs = development_jobs
        self._boot_probe = _probe_loopback_http if boot_probe_fn is None else boot_probe_fn
        self._boot_probe_custom = boot_probe_fn is not None
        self._voice_offline_until = 0.0
        self._desktop_bootstrap_token = desktop_bootstrap_token
        self._autostart_manager = autostart_manager
        concurrency = service.settings.max_concurrent_jobs if service is not None else 1
        self._jobs = threading.BoundedSemaphore(concurrency)
        self.browser_jobs = (browser_jobs if browser_jobs is not None else
                             BrowserJobs(service, self._jobs) if service is not None else None)

    def close(self):
        if self.browser_jobs is not None:
            self.browser_jobs.close()

    def _model_settings(self):
        if self.service is not None:
            return self.service.settings
        return self.settings if self.settings is not None else load_settings()

    def _model_settings_payload(self):
        settings = self._model_settings()
        return {
            "model_provider": settings.model_provider,
            "model_name": settings.model_name,
            "ollama_model": settings.jarvis_ollama_model,
            "available_providers": ["mock", "ollama"],
        }

    def prepare(self, method, path, headers, *, scheme):
        if not isinstance(path, str) or len(path) > 2048:
            raise RequestError(414, "path_too_long", "Request path is too long")
        if (not path.startswith("/") or (path != "/" and path.endswith("/")) or "//" in path or "\\" in path or "%" in path
                or "?" in path or "#" in path or any(ord(c) < 33 or ord(c) > 126 for c in path)):
            raise RequestError(400, "invalid_path", "Use a canonical path without a query")
        normalized = {}
        total = 0
        for index, (name, value) in enumerate(headers):
            total += len(name) + len(value)
            if index >= 64 or total > MAX_HEADERS:
                raise RequestError(431, "headers_too_large", "Request headers exceed the API limit")
            name = name.lower()
            if (not re.fullmatch(r"[a-z0-9!#$%&'*+.^_`|~-]+", name)
                    or any(ord(c) < 32 or ord(c) > 126 for c in value)):
                raise RequestError(400, "invalid_headers", "Invalid request headers")
            if name in normalized:
                raise RequestError(400, "duplicate_header", "Duplicate request headers are not supported")
            normalized[name] = value
        if normalized.get("sec-fetch-site") in {"cross-site", "same-site"}:
            raise RequestError(403, "origin_rejected", "Request origin rejected")
        host_header = normalized.get("host")
        header_origin = normalized.get("origin")
        local_match = (scheme == ("https" if self.secure else "http") and host_header == self.host)
        remote_match = (not self.secure and self.remote_host is not None and host_header == self.remote_host)
        if not local_match and not remote_match:
            raise RequestError(403, "origin_rejected", "Request origin rejected")
        expected_origin = self.remote_origin if remote_match else self.origin
        if "origin" in normalized and header_origin != expected_origin:
            raise RequestError(403, "origin_rejected", "Request origin rejected")
        if (self.secure or remote_match) and method not in {"GET", "HEAD"} and header_origin != expected_origin:
            raise RequestError(403, "origin_required", "An exact same-origin header is required")
        if "transfer-encoding" in normalized or normalized.get("content-encoding", "identity") != "identity":
            raise RequestError(400, "unsupported_encoding", "Encoded request bodies are not supported")
        length = normalized.get("content-length")
        if length is not None:
            if not re.fullmatch(r"[0-9]{1,8}", length):
                raise RequestError(400, "invalid_length", "Invalid Content-Length")
            length = int(length)
        limit = 4096 if path == "/api/login" else MAX_BODY
        if length is not None and length > limit:
            raise RequestError(413, "body_too_large", "Request body exceeds the API limit")
        request = Request(method, path, normalized, length, limit, remote=remote_match)
        # Authenticate before accepting private request bodies. Check again at dispatch.
        if (path.startswith("/api/")
                and not self._is_public_route(method, path, remote=remote_match)):
            self.require_owner(request)
        return request

    def _is_public_boot_health(self, method: str, path: str, *, remote: bool = False) -> bool:
        return method == "GET" and path == "/api/health/boot" and not self.secure and not remote

    def _is_public_route(self, method: str, path: str, *, remote: bool = False) -> bool:
        if method == "POST" and path == "/api/login":
            return True
        if method == "POST" and path == "/api/desktop/auto-login" and not self.secure and not remote:
            return True
        return self._is_public_boot_health(method, path, remote=remote)

    def _autostart(self):
        if self._autostart_manager is not None:
            return self._autostart_manager
        from personal_dev_agent.desktop.autostart import AutostartManager
        return AutostartManager()

    def _open_memory_store(self):
        from personal_dev_agent.memory.store import MemoryStore
        if self.service is not None and self.service.memory_store is not None:
            return self.service.memory_store
        settings = self._model_settings()
        owner_id = self.service.store.owner_id if self.service is not None else "local-owner"
        storage_root = settings.data_dir if settings.data_dir is not None else (settings.workspace / "data")
        return MemoryStore(
            storage_root / "jarvis_memory.sqlite3",
            workspace=settings.workspace,
            owner_id=owner_id,
            data_dir=settings.data_dir,
        )

    def _boot_health(self) -> dict:
        settings = self._model_settings()
        ollama_ok = bool(self._boot_probe(settings.jarvis_ollama_url, "/api/tags"))
        if not self._boot_probe_custom and time.monotonic() < self._voice_offline_until:
            voice_ok = False
        else:
            voice_ok = bool(self._boot_probe(settings.jarvis_voice_url, "/voice/status"))
            if not self._boot_probe_custom:
                self._voice_offline_until = 0.0 if voice_ok else (time.monotonic() + 5.0)
        from personal_dev_agent.tools import build_default_registry
        tool_count = len(build_default_registry().list_specs())
        mode = "local" if settings.model_provider == "ollama" else "offline"
        steps = [
            {"id": "kernel", "label": "KERNEL INIT", "percent": 15, "status": "done"},
            {"id": "server", "label": "CALIBRATING", "percent": 33, "status": "done"},
            {"id": "ollama", "label": "NEURAL CORE", "percent": 52, "status": "done" if ollama_ok else "fallback"},
            {"id": "tools", "label": "TOOL MATRIX", "percent": 72, "status": "done" if tool_count > 0 else "error"},
            {"id": "voice", "label": "VOICE LINK", "percent": 88, "status": "done" if voice_ok else "optional"},
            {"id": "ready", "label": "SYSTEM ONLINE", "percent": 100, "status": "done"},
        ]
        return {
            "ok": True,
            "ready": True,
            "percent": 100,
            "stage": "ready",
            "label": "SYSTEM ONLINE",
            "mode": mode,
            "cost": "INR 0 / $0",
            "tool_count": tool_count,
            "ollama_available": ollama_ok,
            "voice_available": voice_ok,
            "steps": steps,
        }

    def require_owner(self, request):
        owner = self.auth.owner(request.headers.get("cookie")) if self.auth is not None else None
        if owner is None or (self.service is not None and self.service.store.owner_id != owner):
            raise RequestError(401, "authentication_required", "Owner login required")

    def handle(self, request, body, cancel=None):
        try:
            if cancel is not None and cancel.is_set():
                return error(504, "request_timeout", "Request deadline exceeded; check saved job state before retrying")
            if len(body) > request.body_limit:
                raise RequestError(413, "body_too_large", "Request body exceeds the API limit")
            if request.length is not None and len(body) != request.length:
                raise RequestError(400, "length_mismatch", "Request body length does not match Content-Length")
            if (request.path.startswith("/api/")
                    and not self._is_public_route(request.method, request.path, remote=request.remote)):
                self.require_owner(request)
            admission = getattr(self.service, 'admission', None)
            if (request.method == 'POST' and admission is not None
                    and not request.path.endswith('/cancel')
                    and request.path not in {'/api/login', '/api/logout'} and admission() is not True):
                return error(503, 'hosted_disabled', 'Hosted execution is disabled; saved state is readable')
            return self._route(request, body, cancel)
        except RequestError as failure:
            return failure.response
        except JobCapacity:
            return error(429, "job_capacity", "Another job is active; retry with the same request identifier")
        except StateConflict:
            return error(409, "state_conflict", "Request conflicts with saved job state")
        except StateError:
            return error(503, "state_unavailable", "Local state is unavailable")
        except LimitError as failure:
            code = str(failure)
            status = 404 if code == 'job_unavailable' else 409 if code in {
                'request_binding_mismatch', 'concurrency_limit', 'authority_conflict'} else 400 if code in {
                'invalid_job', 'invalid_request', 'invalid_request_key'} else 503
            return error(status, 'live_request_unavailable', 'Live request unavailable; refresh saved state before retrying')
        except ValueError:
            return error(503, "model_unavailable", "Configured model is unavailable")
        except Exception:
            return error(500, "internal_error", "Request could not be completed")

    def _json(self, request, body):
        if request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
            raise RequestError(415, "json_required", "JSON required")
        try:
            def unique(pairs):
                value = {}
                for name, item in pairs:
                    if name in value:
                        raise ValueError
                    value[name] = item
                return value
            def reject_constant(_):
                raise ValueError
            payload = json.loads(body.decode("utf-8"), object_pairs_hook=unique,
                                 parse_constant=reject_constant)
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, UnicodeError, RecursionError):
            raise RequestError(400, "invalid_json", "Invalid JSON object") from None
        return payload

    def _cookie(self, token, ttl, *, remote=False):
        suffix = "; Secure" if (self.secure or remote) else ""
        return ("set-cookie", f"agent_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={ttl}{suffix}")

    def _voice_proxy(self, method, voice_path, payload=None, *, timeout=2.0):
        voice_url = self._model_settings().jarvis_voice_url
        try:
            host, port, normalized = validate_ollama_url(voice_url)
        except ProviderError:
            raise RequestError(503, "voice_unavailable", "Voice service configuration is unavailable") from None
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=True, allow_nan=False).encode("utf-8")
        headers = {"Host": f"{host}:{port}", "Origin": normalized, "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            conn.request(method, voice_path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(MAX_RESPONSE)
            data = json.loads(raw.decode("utf-8")) if raw else {}
            return resp.status, data
        finally:
            conn.close()

    def _route(self, request, body, cancel):
        method, path = request.method, request.path
        if path.startswith('/api/development/'):
            if self.development_jobs is None:
                return error(503, 'development_disabled', 'Funded development is not enabled')
            if method == 'POST' and path == '/api/development/jobs':
                payload = self._json(request, body)
                if set(payload) != {'request_id', 'parent_job_id', 'read_paths', 'write_paths', 'proposal'}:
                    return error(400, 'invalid_fields', 'Use a saved model job, explicit file scope and stable request identifier')
                return result(202, self.development_jobs.submit(**payload))
            parts = path.strip('/').split('/')
            if len(parts) >= 4 and parts[:3] == ['api', 'development', 'jobs']:
                if method == 'GET' and len(parts) == 4 and not body:
                    return result(200, self.development_jobs.get(parts[3]))
                if method == 'POST' and len(parts) == 5 and parts[4] == 'cancel' and not body:
                    return result(200, self.development_jobs.cancel(parts[3]))
            return error(404, 'not_found', 'Not found')
        if path.startswith('/api/live/'):
            if self.live_jobs is None:
                return error(503, 'live_disabled', 'Funded live chat is not enabled')
            if method == 'GET' and path == '/api/live/jobs' and not body:
                return result(200, self.live_jobs.list())
            if method == 'POST' and path == '/api/live/jobs':
                payload = self._json(request, body)
                if set(payload) - {'message', 'request_id', 'conversation_id', 'github'} or not {'message', 'request_id'} <= set(payload):
                    return error(400, 'invalid_fields', 'Use message and a stable request identifier')
                return result(202, self.live_jobs.submit(**payload))
            parts = path.strip('/').split('/')
            if method == 'GET' and len(parts) == 4 and parts[:3] == ['api', 'live', 'requests'] and not body:
                return result(200, self.live_jobs.find(parts[3]))
            if len(parts) >= 4 and parts[:3] == ['api', 'live', 'jobs']:
                if method == 'GET' and len(parts) == 4 and not body:
                    return result(200, self.live_jobs.get(parts[3]))
                if method == 'POST' and len(parts) == 5 and parts[4] == 'cancel' and not body:
                    return result(200, self.live_jobs.cancel(parts[3]))
            return error(404, 'not_found', 'Not found')
        if path.startswith("/desktop/launch/"):
            if method != "GET":
                return result(405, {"error": "Method not allowed", "code": "method_not_allowed"}, headers=[("allow", "GET")])
            if body:
                return error(400, "unexpected_body", "This route does not accept a body")
            if self.secure or request.remote or not self._desktop_bootstrap_token:
                return error(403, "desktop_auth_disabled", "Desktop launch is unavailable")
            token_val = path[len("/desktop/launch/"):]
            if not token_val or "/" in token_val or not hmac.compare_digest(token_val, self._desktop_bootstrap_token) or self.auth is None:
                return error(401, "login_failed", "Invalid desktop bootstrap token")
            session_token = self.auth.issue_session()
            return Response(
                302,
                b"",
                headers=(self._cookie(session_token, self.auth.ttl, remote=False), ("location", "/")),
                content_type="text/plain; charset=utf-8",
            )
        if method == "GET" and path in ASSETS:
            if body:
                return error(400, "unexpected_body", "This route does not accept a body")
            name, content_type = ASSETS[path]
            raw = _resolve_asset_bytes(name)
            if raw is None:
                return error(404, "not_found", "Not found")
            return Response(200, raw, content_type=content_type)
        if method == "POST" and path == "/api/login":
            payload = self._json(request, body)
            if set(payload) != {"secret"}:
                return error(400, "invalid_fields", "Login accepts only the secret field")
            token = self.auth.login(payload["secret"]) if self.auth is not None else None
            if token is None:
                return error(401, "login_failed", "Login failed or rate limited")
            return result(200, {"authenticated": True}, headers=[self._cookie(token, self.auth.ttl, remote=request.remote)])
        if method == "POST" and path == "/api/desktop/auto-login":
            if self.secure or request.remote or not self._desktop_bootstrap_token:
                return error(403, "desktop_auth_disabled", "Desktop auto-login is unavailable")
            payload = self._json(request, body)
            token_val = payload.get("token")
            if set(payload) != {"token"} or not isinstance(token_val, str) or not token_val:
                return error(400, "invalid_fields", "Desktop auto-login requires token")
            if not hmac.compare_digest(token_val, self._desktop_bootstrap_token) or self.auth is None:
                return error(401, "login_failed", "Invalid desktop bootstrap token")
            session_token = self.auth.issue_session()
            return result(
                200,
                {"authenticated": True, "desktop": True},
                headers=[self._cookie(session_token, self.auth.ttl, remote=False)],
            )
        parts = path.strip("/").split("/")
        if parts[:2] == ["api", "approvals"] and len(parts) in {3, 4}:
            if self.service is None:
                return error(503, "state_unavailable", "Action review is unavailable")
            try:
                review = self.service.store.review_approval(parts[2])
            except StateError:
                return error(404, "record_unavailable", "Approval unavailable")
            if method == "GET" and len(parts) == 3:
                if body:
                    return error(400, "unexpected_body", "This route does not accept a body")
                return result(200, review)
            if method == "POST" and len(parts) == 4 and parts[3] in {"decision", "resume"}:
                payload = self._json(request, body)
                required = {"digest", "version", "decision"} if parts[3] == "decision" else {"digest", "version"}
                if (set(payload) != required or type(payload.get("version")) is not int
                        or not isinstance(payload.get("digest"), str)
                        or not re.fullmatch(r"[a-f0-9]{64}", payload["digest"])
                        or (parts[3] == "decision" and (not isinstance(payload["decision"], str)
                            or payload["decision"] not in {"approved", "rejected", "revoked"}))):
                    return error(400, "invalid_fields", "Use the exact reviewed digest, version and decision")
                if payload["digest"] != review["plan_digest"] or payload["version"] != review["plan_version"]:
                    raise StateConflict("Review changed")
                if parts[3] == "decision":
                    return result(200, self.service.decide_approval(parts[2], **payload))
                if not self._jobs.acquire(blocking=False):
                    raise JobCapacity()
                try:
                    return result(200, self.service.resume_approved(parts[2], cancel=cancel))
                finally:
                    self._jobs.release()
            return result(405, {"error": "Method not allowed", "code": "method_not_allowed"})
        if method == "POST" and path in {"/api/chat", "/api/jobs"}:
            payload = self._json(request, body)
            if set(payload) - {"message", "conversation_id", "request_id"}:
                return error(400, "invalid_fields", "Unexpected chat fields")
            message = payload.get("message")
            if not isinstance(message, str) or not message.strip() or len(message) > 4000:
                return error(400, "invalid_message", "Enter a message of 1-4000 characters")
            for name in ("conversation_id", "request_id"):
                value = payload.get(name)
                if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value)):
                    return error(400, "invalid_identifier", "Invalid conversation or request identifier")
            if path == "/api/jobs":
                if not payload.get("request_id"):
                    return error(400, "request_id_required", "A stable request identifier is required")
                if self.browser_jobs is None:
                    return error(503, "state_unavailable", "Saved browser jobs are unavailable")
                record = self.browser_jobs.submit(message.strip(), conversation_id=payload.get("conversation_id"),
                                                  request_id=payload["request_id"])
                return result(202 if record["status"] in {"queued", "running"} else 200,
                              {"job_id": record["id"], "conversation_id": record["conversation_id"],
                               "status": record["status"],
                               "mode": "local" if self._model_settings().model_provider == "ollama" else "offline"})
            if not self._jobs.acquire(blocking=False):
                return error(429, "job_capacity", "Another job is active; retry with the same request identifier")
            try:
                mode = "local" if self._model_settings().model_provider == "ollama" else "offline"
                if self.service is None:
                    if self.secure:
                        return error(503, "state_unavailable", "Local state is unavailable")
                    return result(200, {"reply": reply(message.strip(), settings=self.settings), "mode": mode})
                record = self.service.submit(message.strip(), conversation_id=payload.get("conversation_id"),
                                             request_id=payload.get("request_id"), cancel=cancel)
                payload = {"job_id": record["id"], "conversation_id": record["conversation_id"],
                           "status": record["status"], "mode": mode, "report": record["report"]}
                if record["status"] == "completed":
                    payload["reply"] = record["snapshot"]["answer"]["text"]
                    return result(200, payload)
                payload.update(error="Saved offline job did not complete", code="job_incomplete")
                return result(202 if record["status"] in {"queued", "running"} else 503, payload)
            finally:
                self._jobs.release()
        if method == "POST" and path == "/api/chat/stream":
            payload = self._json(request, body)
            if set(payload) - {"message", "conversation_id", "request_id"}:
                return error(400, "invalid_fields", "Unexpected chat fields")
            message = payload.get("message")
            if not isinstance(message, str) or not message.strip() or len(message) > 4000:
                return error(400, "invalid_message", "Enter a message of 1-4000 characters")
            for name in ("conversation_id", "request_id"):
                value = payload.get(name)
                if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value)):
                    return error(400, "invalid_identifier", "Invalid conversation or request identifier")
            if self.service is None and self.secure:
                return error(503, "state_unavailable", "Local state is unavailable")
            if not self._jobs.acquire(blocking=False):
                return error(429, "job_capacity", "Another job is active; retry with the same request identifier")

            def _event_source():
                mode = "local" if self._model_settings().model_provider == "ollama" else "offline"
                if self.service is None:
                    yield ("start", {"mode": mode, "model_name": self._model_settings().model_name})
                    text = reply(message.strip(), settings=self.settings)
                    for part in re.findall(r"\S+\s*", text) or ([text] if text else []):
                        if cancel is not None and cancel.is_set():
                            break
                        yield ("token", {"delta": part})
                    yield ("done", {"status": "completed", "mode": mode, "reply": text})
                    return
                yield from self.service.stream_chat(
                    message.strip(),
                    conversation_id=payload.get("conversation_id"),
                    request_id=payload.get("request_id"),
                    cancel=cancel,
                )

            source = _event_source()
            try:
                first_event = next(source)
            except BaseException:
                try:
                    source.close()
                finally:
                    self._jobs.release()
                raise

            def _chunks():
                try:
                    yield _sse_event(*first_event)
                    for event_name, event_payload in source:
                        yield _sse_event(event_name, event_payload)
                finally:
                    try:
                        source.close()
                    finally:
                        self._jobs.release()

            return StreamingResponse(200, _chunks())
        if path in {"/api/voice/control", "/api/voice/turn", "/api/voice/speak"} and method == "POST":
            payload = self._json(request, body)
            try:
                if path == "/api/voice/control":
                    action = payload.get("action")
                    mapping = {"mute": "/voice/mute", "unmute": "/voice/unmute", "barge_in": "/voice/barge-in"}
                    if set(payload) != {"action"} or action not in mapping:
                        return error(400, "invalid_fields", "Voice control requires action: mute, unmute, or barge_in")
                    status, data = self._voice_proxy("POST", mapping[action], timeout=2.0)
                    return result(status, {"available": True, **data})
                if path == "/api/voice/speak":
                    text = payload.get("text")
                    if set(payload) != {"text"} or not isinstance(text, str) or not text.strip() or len(text) > 4000:
                        return error(400, "invalid_fields", "Provide text of 1-4000 characters")
                    status, data = self._voice_proxy("POST", "/voice/speak", {"text": text.strip()}, timeout=15.0)
                    return result(status, {"available": True, **data})
                if "text" in payload and set(payload) == {"text"}:
                    text = payload["text"]
                    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                        return error(400, "invalid_fields", "Provide text of 1-4000 characters")
                    status, data = self._voice_proxy("POST", "/voice/turn", {"text": text.strip()}, timeout=25.0)
                    return result(status, {"available": True, **data})
                if "audio_b64" in payload and set(payload) <= {"audio_b64", "sample_rate"}:
                    if not isinstance(payload["audio_b64"], str) or not payload["audio_b64"]:
                        return error(400, "invalid_fields", "Provide valid base64 PCM audio")
                    status, data = self._voice_proxy("POST", "/voice/turn", payload, timeout=25.0)
                    return result(status, {"available": True, **data})
                return error(400, "invalid_fields", "Voice turn requires text or audio_b64")
            except (OSError, TimeoutError, ValueError, http.client.HTTPException):
                return error(503, "voice_unavailable", "Local voice service is offline")
        if path == "/api/settings/model":
            if method == "GET":
                if body:
                    return error(400, "unexpected_body", "This route does not accept a body")
                return result(200, self._model_settings_payload())
            if method == "POST":
                payload = self._json(request, body)
                provider = payload.get("model_provider")
                if set(payload) != {"model_provider"} or provider not in {"mock", "ollama"}:
                    return error(400, "invalid_fields", "Model provider must be mock or ollama")
                if not self._jobs.acquire(blocking=False):
                    return error(429, "job_capacity", "Another job is active; wait before changing the model")
                try:
                    if self.service is not None:
                        updated = self.service.set_model_provider(provider)
                        if self.settings is not None:
                            self.settings = updated
                    else:
                        base = self._model_settings()
                        self.settings = replace(
                            base,
                            model_provider=provider,
                            model_name="offline-mock" if provider == "mock" else base.jarvis_ollama_model,
                        )
                    return result(200, self._model_settings_payload())
                finally:
                    self._jobs.release()
        if path == "/api/settings/autostart":
            manager = self._autostart()
            if method == "GET":
                if body:
                    return error(400, "unexpected_body", "This route does not accept a body")
                return result(200, manager.status())
            if method == "POST":
                payload = self._json(request, body)
                enabled = payload.get("enabled")
                if set(payload) != {"enabled"} or type(enabled) is not bool:
                    return error(400, "invalid_fields", "Autostart requires an enabled boolean field")
                if not manager.is_supported():
                    return error(501, "autostart_unsupported", "Start-with-Windows is only supported on Windows")
                return result(200, manager.set_enabled(enabled))
        if method == "POST" and path == "/api/memory/search":
            payload = self._json(request, body)
            query = payload.get("query")
            if set(payload) != {"query"} or not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
                return error(400, "invalid_fields", "Memory search requires a query of 1-200 characters")
            store = self._open_memory_store()
            return result(200, {"matches": store.search_fts(query.strip(), limit=12)})
        if method == "POST" and path == "/api/memory/backup":
            if body:
                payload = self._json(request, body)
                if payload:
                    return error(400, "invalid_fields", "Memory backup takes no extra fields")
            from personal_dev_agent.memory.backup import backup_memory_encrypted, export_memory
            settings = self._model_settings()
            store = self._open_memory_store()
            archive = export_memory(store)
            digest = hashlib.sha256(archive).hexdigest()
            backups_dir = (settings.data_dir if settings.data_dir is not None else (settings.workspace / "data")) / "backups"
            backups_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            suffix = uuid.uuid4().hex[:8]
            encrypted = False
            if os.name == "nt":
                target = backups_dir / f"memory-{stamp}-{suffix}.dpapi"
                backup_memory_encrypted(store, target)
                encrypted = True
            else:
                target = backups_dir / f"memory-{stamp}-{suffix}.json"
                with target.open("xb") as stream:
                    stream.write(archive)
            return result(200, {
                "ok": True,
                "bytes": len(archive),
                "sha256": digest,
                "encrypted": encrypted,
                "filename": target.name,
            })
        if method == "POST" and path == "/api/proactive/briefing":
            if body:
                payload = self._json(request, body)
                if payload:
                    return error(400, "invalid_fields", "Briefing trigger takes no extra fields")
            from personal_dev_agent.proactive import build_morning_briefing, create_proactive_runtime
            settings = self._model_settings()
            runtime = create_proactive_runtime(settings, weather_fn=lambda _loc: None)
            briefing = build_morning_briefing(
                workspace=settings.workspace,
                notes_store=runtime.notes_store,
                proactive_store=runtime.store,
                location=settings.jarvis_briefing_location,
                weather_fn=lambda _loc: None,
                assistant_name=settings.jarvis_assistant_name,
                user_title=settings.jarvis_user_title,
            )
            return result(200, {
                "ok": True,
                "summary_text": briefing["summary_text"],
                "open_todos": len(briefing.get("todos", [])),
                "upcoming_reminders": len(briefing.get("reminders", [])),
            })
        if body:
            return error(400, "unexpected_body", "This route does not accept a body")
        if method == "GET" and path == "/api/health/boot":
            return result(200, self._boot_health())
        if method == "GET" and path == "/api/tools":
            from personal_dev_agent.tools import build_default_registry
            registry = build_default_registry()
            return result(200, {
                "tools": [
                    {
                        "name": spec.name,
                        "description": spec.description,
                        "risk": spec.risk,
                        "approval_mode": spec.approval_mode,
                        "timeout": spec.timeout,
                    }
                    for spec in registry.list_specs()
                ],
            })
        if method == "GET" and path == "/api/voice/status":
            use_cache = type(self)._voice_proxy is Router._voice_proxy
            if use_cache and time.monotonic() < self._voice_offline_until:
                return result(200, {"available": False, "state": "idle", "muted": False, "indicator_visible": True})
            try:
                status, data = self._voice_proxy("GET", "/voice/status", timeout=0.25)
                if status == 200 and isinstance(data, dict):
                    if use_cache:
                        self._voice_offline_until = 0.0
                    return result(200, {"available": True, **data})
            except (OSError, TimeoutError, ValueError, http.client.HTTPException):
                if use_cache:
                    self._voice_offline_until = time.monotonic() + 5.0
            return result(200, {"available": False, "state": "idle", "muted": False, "indicator_visible": True})
        if method == "GET" and path == "/api/voice/amplitude":
            def _amplitude_chunks():
                max_frames = 600
                interval = 1.0 / 30.0
                for frame_idx in range(max_frames):
                    if cancel is not None and cancel.is_set():
                        break
                    try:
                        status, data = self._voice_proxy("GET", "/voice/amplitude", timeout=0.4)
                    except (OSError, TimeoutError, ValueError, http.client.HTTPException, RequestError):
                        yield _sse_event("amplitude", {
                            "available": False,
                            "amplitude": 0.0,
                            "speaking": False,
                            "state": "idle",
                            "hz": 30,
                        })
                        return
                    if status != 200 or not isinstance(data, dict):
                        yield _sse_event("amplitude", {
                            "available": False,
                            "amplitude": 0.0,
                            "speaking": False,
                            "state": "idle",
                            "hz": 30,
                        })
                        return
                    speaking = bool(data.get("speaking", False))
                    yield _sse_event("amplitude", {
                        "available": True,
                        "amplitude": float(data.get("amplitude", 0.0)),
                        "speaking": speaking,
                        "state": str(data.get("state", "idle")),
                        "hz": int(data.get("hz", 30)),
                    })
                    if not speaking:
                        return
                    if frame_idx + 1 < max_frames:
                        if cancel is not None:
                            if cancel.wait(interval):
                                break
                        else:
                            time.sleep(interval)

            return StreamingResponse(200, _amplitude_chunks())
        if method == "GET" and path == "/api/memory/summary":
            prof = self._open_memory_store().profile()
            return result(200, {
                "facts": prof["facts"][:20],
                "preferences": prof["preferences"][:20],
                "episodes": prof["episodes"][:20],
                "counts": {
                    "facts": len(prof["facts"]),
                    "preferences": len(prof["preferences"]),
                    "episodes": len(prof["episodes"]),
                },
            })
        if method == "GET" and path == "/api/proactive/summary":
            from personal_dev_agent.proactive import create_proactive_runtime
            settings = self._model_settings()
            runtime = create_proactive_runtime(settings, weather_fn=lambda _loc: None)
            return result(200, {
                "quiet_hours": settings.jarvis_quiet_hours or "off",
                "jobs": runtime.store.list_jobs(include_disabled=True, limit=20),
                "todos": runtime.notes_store.list_todos(include_done=False, limit=20),
                "notes_count": len(runtime.notes_store.list_notes(limit=100)),
            })
        if method == "GET" and path == "/api/copilot/status":
            settings = self._model_settings()
            return result(200, {
                "ok": True,
                "worker_modes": ["host", "docker"],
                "ec2_disabled": True,
                "repositories": sorted(settings.repositories),
                "model_provider": settings.model_provider,
                "model_name": settings.model_name,
            })
        if method == "GET" and path == "/api/settings/remote":
            return result(200, remote_access_status(remote_origin=self.remote_origin or ""))
        if method == "GET" and path == "/api/session":
            return result(200, {"authenticated": True})
        if method == "POST" and path == "/api/logout":
            self.auth.logout(request.headers.get("cookie"))
            return result(200, {"authenticated": False}, headers=[self._cookie("", 0, remote=request.remote)])
        parts = path.strip("/").split("/")
        request_lookup = parts[:2] == ["api", "requests"] and len(parts) == 3
        cancel_job = parts[:2] == ["api", "jobs"] and len(parts) == 4 and parts[3] == "cancel"
        if (request_lookup and method == "GET") or (cancel_job and method == "POST"):
            if self.browser_jobs is None:
                return error(503, "state_unavailable", "Saved browser jobs are unavailable")
            self.service.store.recover_interrupted()
            try:
                record = (self.service.store.find_request(parts[2]) if request_lookup
                          else self.browser_jobs.cancel(parts[2]))
                if record is None:
                    return error(404, "record_unavailable", "Saved request unavailable")
                return result(202 if cancel_job and record["status"] in {"queued", "running"} else 200, record)
            except StateConflict:
                raise
            except StateError:
                return error(404, "record_unavailable", "Saved job unavailable")
        history = parts[:2] == ["api", "conversations"] and len(parts) in {2, 3}
        job = parts[:2] == ["api", "jobs"] and (len(parts) == 3 or (len(parts) == 5 and parts[3] == "evidence"))
        if (history and method == "GET") or (job and method == "GET") or (history and len(parts) == 3 and method == "DELETE"):
            if self.service is None:
                return error(503, "state_unavailable", "History is unavailable")
            self.service.store.recover_interrupted()
            try:
                if method == "DELETE":
                    self.service.store.delete_conversation(parts[2])
                    return result(200, {"deleted": True})
                if history:
                    return result(200, self.service.store.history(conversation_id=parts[2] if len(parts) == 3 else None))
                if len(parts) == 5:
                    return result(200, self.service.store.get_evidence(parts[2], parts[4]))
                return result(200, self.service.store.get_job(parts[2]))
            except StateConflict:
                raise
            except StateError:
                return error(404, "record_unavailable", "History record unavailable")
        if path in {*ASSETS, "/api/health/boot", "/api/login", "/api/desktop/auto-login", "/api/logout",
                    "/api/session", "/api/chat", "/api/chat/stream",
                    "/api/jobs", "/api/settings/model", "/api/settings/autostart", "/api/tools",
                    "/api/voice/status", "/api/voice/amplitude",
                    "/api/voice/control", "/api/voice/turn", "/api/voice/speak",
                    "/api/memory/summary", "/api/memory/search", "/api/memory/backup",
                    "/api/proactive/summary", "/api/proactive/briefing", "/api/copilot/status",
                    "/api/settings/remote"} or history or job or request_lookup or cancel_job:
            return result(405, {"error": "Method not allowed", "code": "method_not_allowed"},
                          headers=[("allow", "GET, POST" if path in {"/api/settings/model", "/api/settings/autostart"} else
                                    "GET, DELETE" if history and len(parts) == 3 else
                                    "GET" if path in {*ASSETS, "/api/health/boot", "/api/session", "/api/tools",
                                                       "/api/voice/status", "/api/voice/amplitude",
                                                       "/api/memory/summary", "/api/proactive/summary",
                                                       "/api/copilot/status", "/api/settings/remote"}
                                    or history or job or request_lookup else "POST")])
        return error(404, "not_found", "Not found")
