"""ASGI 3 entry point. Importing this module creates no state or credentials."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
import os
import threading

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import ConfigurationError, load_settings
from personal_dev_agent.web.api import Router, RequestError, StreamingResponse, error, validate_origin
from personal_dev_agent.web.auth import OwnerAuth


@dataclass(frozen=True)
class WebSettings:
    public_origin: str
    body_timeout: float = 5
    request_timeout: float = 30

    def __post_init__(self):
        validate_origin(self.public_origin)
        for name, maximum in (("body_timeout", 30), ("request_timeout", 120)):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or not 0.01 <= value <= maximum:
                raise ConfigurationError("HTTP deadlines must be positive bounded seconds")
        if self.body_timeout > self.request_timeout:
            raise ConfigurationError("HTTP body deadline must not exceed the request deadline")

    @classmethod
    def from_environment(cls, env):
        try:
            return cls(env.get("AGENT_PUBLIC_ORIGIN"),
                       float(env.get("AGENT_HTTP_BODY_TIMEOUT_SECONDS", "5")),
                       float(env.get("AGENT_HTTP_REQUEST_TIMEOUT_SECONDS", "30")))
        except (ValueError, TypeError):
            raise ConfigurationError("Invalid HTTP origin or deadline configuration") from None


class Application:
    """One process/instance with process-local sessions and bounded controller I/O.

    A timed-out synchronous operation keeps its dispatch slot until it actually
    exits. Cancellation is cooperative; storage writes already committed are
    never rolled back or replayed by this adapter.
    """

    def __init__(self, router, web_settings):
        if not router.secure or router.origin != web_settings.public_origin:
            raise ConfigurationError("The hosted API requires a matching HTTPS router")
        self.router, self.settings = router, web_settings
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-api")
        self._slots = threading.BoundedSemaphore(4)
        self._operations = {}
        self._lock = threading.Lock()
        self._receiving = 0
        self._closed = False

    def close(self):
        with self._lock:
            self._closed = True
            for cancel in self._operations.values():
                cancel.set()
        self._executor.shutdown(wait=False, cancel_futures=True)
        self.router.close()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                event = await receive()
                if event["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif event["type"] == "lifespan.shutdown":
                    self.close()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            return
        if self._closed:
            return await self._send(error(503, "shutting_down", "API is shutting down"), send)
        # ASGI executes these non-awaiting admission operations on one event loop.
        if self._receiving >= 8:
            return await self._send(error(429, "request_capacity", "Too many active requests"), send)
        self._receiving += 1
        cancel = threading.Event()
        started = asyncio.get_running_loop().time()
        try:
            response = await self._request(scope, receive, cancel, started)
            if response is not None:
                await self._send(response, send)
        except asyncio.CancelledError:
            cancel.set()
            raise
        except OSError:
            # ASGI raises OSError on a disconnected response stream.
            cancel.set()
        finally:
            self._receiving -= 1

    async def _request(self, scope, receive, cancel, started):
        try:
            path = scope.get("path", "")
            if scope.get("query_string") or scope.get("root_path"):
                raise RequestError(400, "invalid_path", "Use a canonical path without a query or mount prefix")
            raw_path = scope.get("raw_path")
            if raw_path is not None and raw_path != path.encode("utf-8"):
                raise RequestError(400, "invalid_path", "Encoded path aliases are not supported")
            headers = ((name.decode("latin-1"), value.decode("latin-1")) for name, value in scope.get("headers", ()))
            request = self.router.prepare(scope["method"], path, headers, scheme=scope.get("scheme", "http"))
        except RequestError as failure:
            return failure.response
        body = bytearray()
        try:
            async with asyncio.timeout_at(started + self.settings.body_timeout):
                while True:
                    event = await receive()
                    if event["type"] == "http.disconnect":
                        cancel.set()
                        return None
                    if event["type"] != "http.request":
                        return error(400, "invalid_request", "Invalid request event")
                    chunk = event.get("body", b"")
                    if len(body) + len(chunk) > request.body_limit:
                        return error(413, "body_too_large", "Request body exceeds the API limit")
                    body.extend(chunk)
                    if request.length is not None and len(body) > request.length:
                        return error(400, "length_mismatch", "Request body length does not match Content-Length")
                    if not event.get("more_body", False):
                        break
        except TimeoutError:
            return error(408, "body_timeout", "Request body deadline exceeded")
        if not self._slots.acquire(blocking=False):
            return error(429, "dispatch_capacity", "API dispatch capacity reached")
        with self._lock:
            if self._closed:
                self._slots.release()
                return error(503, "shutting_down", "API is shutting down")
            future = self._executor.submit(self.router.handle, request, bytes(body), cancel)
            self._operations[future] = cancel

        def finished(operation):
            with self._lock:
                self._operations.pop(operation, None)
            self._slots.release()

        future.add_done_callback(finished)
        wrapped = asyncio.wrap_future(future)
        disconnect = asyncio.create_task(self._disconnected(receive))
        try:
            remaining = started + self.settings.request_timeout - asyncio.get_running_loop().time()
            done, _ = await asyncio.wait({wrapped, disconnect}, timeout=max(0, remaining),
                                         return_when=asyncio.FIRST_COMPLETED)
            if disconnect in done:
                cancel.set()
                return None
            if wrapped in done:
                return wrapped.result()
            cancel.set()
            return error(504, "request_timeout", "Request deadline exceeded; check saved job state before retrying")
        except asyncio.CancelledError:
            cancel.set()
            raise
        finally:
            disconnect.cancel()
            await asyncio.gather(disconnect, return_exceptions=True)

    @staticmethod
    async def _disconnected(receive):
        # A disconnect or an unexpected event after the completed body stops work.
        await receive()

    @staticmethod
    async def _send(response, send):
        try:
            async with asyncio.timeout(5):
                await send({"type": "http.response.start", "status": response.status,
                            "headers": [(name.encode("ascii"), value.encode("ascii"))
                                        for name, value in response.wire_headers(secure=True)]})
                if not isinstance(response, StreamingResponse):
                    await send({"type": "http.response.body", "body": response.body})
                    return
            if isinstance(response, StreamingResponse):
                try:
                    iterator = iter(response.chunks)
                    while True:
                        chunk = await asyncio.to_thread(next, iterator, None)
                        if chunk is None:
                            break
                        if chunk:
                            async with asyncio.timeout(5):
                                await send({"type": "http.response.body", "body": chunk, "more_body": True})
                    async with asyncio.timeout(5):
                        await send({"type": "http.response.body", "body": b"", "more_body": False})
                finally:
                    if hasattr(response.chunks, "close"):
                        response.chunks.close()
        except TimeoutError:
            pass


def create_app():
    """Uvicorn factory; explicitly invoked after deployment environment setup."""
    settings = load_settings()
    web = WebSettings.from_environment(os.environ)
    if os.environ.get("WEB_CONCURRENCY", "1") != "1":
        raise ConfigurationError("The session store supports exactly one API process")
    auth = OwnerAuth(os.environ.get("AGENT_OWNER_SECRET"))
    service = AgentService(settings)
    return Application(Router(origin=web.public_origin, auth=auth, service=service), web)
