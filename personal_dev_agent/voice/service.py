"""Loopback voice HTTP service, CoreBridgeClient, and end-to-end voice turn pipeline."""
import base64
from collections.abc import Callable, Iterable, Iterator
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading

from personal_dev_agent.adapters.models.contract import Message, ModelRequest, ProviderError
from personal_dev_agent.adapters.models.ollama import OllamaModel, validate_ollama_url
from personal_dev_agent.agent.instructions import INSTRUCTIONS
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.voice.state import (
    ConsoleMicIndicator, LatencyProfile, LatencyTracker, VoicePolicyError, VoiceStateController,
)
from personal_dev_agent.voice.streaming import AmplitudeTracker, StreamingSpeechPlayer
from personal_dev_agent.voice.stt import MAX_AUDIO_BYTES, STTBackend
from personal_dev_agent.voice.tts import FallbackTTS, PiperTTS, TTSBackend, WindowsSAPITTS

MAX_VOICE_BODY = 3 * 1024 * 1024


class CoreBridgeClient:
    """Loopback-only HTTP client talking to the personal_dev_agent core web API."""

    def __init__(
        self,
        *,
        core_url: str = "http://127.0.0.1:8765",
        owner_secret: str | None = None,
        timeout_seconds: float = 30.0,
        ollama_model: OllamaModel | None = None,
    ):
        try:
            host, port, normalized = validate_ollama_url(core_url)
        except ProviderError:
            raise VoicePolicyError("Core URL must be a local loopback HTTP origin") from None
        self._host = host
        self._port = port
        self.core_url = normalized
        self.owner_secret = owner_secret
        self.timeout_seconds = float(timeout_seconds)
        self.ollama_model = ollama_model
        self._cookie: str | None = None
        self._lock = threading.Lock()

    def _request(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict, list[tuple[str, str]]]:
        body = b"" if payload is None else json.dumps(payload, allow_nan=False).encode("utf-8")
        headers = {
            "Host": f"{self._host}:{self._port}",
            "Origin": self.core_url,
            "Accept": "application/json",
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
        with self._lock:
            if self._cookie:
                headers["Cookie"] = self._cookie
        conn = http.client.HTTPConnection(self._host, self._port, timeout=self.timeout_seconds)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(1_048_576)
            data = json.loads(raw.decode("utf-8")) if raw else {}
            return resp.status, data, resp.getheaders()
        except (OSError, TimeoutError, ValueError, http.client.HTTPException) as error:
            raise VoicePolicyError("Core service request failed") from error
        finally:
            conn.close()

    def login(self) -> bool:
        if not self.owner_secret:
            raise VoicePolicyError("Owner secret is required to log in to core service")
        status, _data, resp_headers = self._request("POST", "/api/login", {"secret": self.owner_secret})
        if status != 200:
            raise VoicePolicyError("Core owner login failed")
        for name, value in resp_headers:
            if name.lower() == "set-cookie" and "agent_session=" in value:
                cookie = value.split(";", 1)[0].strip()
                with self._lock:
                    self._cookie = cookie
                return True
        raise VoicePolicyError("Core login did not return a session cookie")

    def send_message(
        self,
        text: str,
        *,
        conversation_id: str | None = None,
        request_id: str | None = None,
    ) -> dict:
        with self._lock:
            has_cookie = self._cookie is not None
        if not has_cookie and self.owner_secret:
            self.login()
        payload: dict = {"message": text}
        if conversation_id is not None:
            payload["conversation_id"] = conversation_id
        if request_id is not None:
            payload["request_id"] = request_id
        status, data, _ = self._request("POST", "/api/chat", payload)
        if status == 401 and self.owner_secret:
            self.login()
            status, data, _ = self._request("POST", "/api/chat", payload)
        if status != 200:
            raise VoicePolicyError(f"Core chat returned HTTP {status}")
        return data

    def stream_reply(self, text: str, *, conversation_id: str | None = None) -> Iterator[str]:
        if self.ollama_model is not None:
            request = ModelRequest(
                (Message("system", INSTRUCTIONS), Message("user", text)),
                max_output_tokens=512,
                timeout_seconds=int(max(1, min(300, self.timeout_seconds))),
            )
            for chunk in self.ollama_model.stream(request):
                if chunk.delta:
                    yield chunk.delta
            return
        data = self.send_message(text, conversation_id=conversation_id)
        reply = str(data.get("reply", ""))
        if reply:
            yield reply


class VoicePipeline:
    """Coordinates STT -> core streaming reply -> sentence-by-sentence TTS + latency."""

    def __init__(
        self,
        *,
        state: VoiceStateController | None = None,
        stt: STTBackend | None = None,
        tts: TTSBackend | None = None,
        core: CoreBridgeClient | None = None,
        reply_stream_fn: Callable[[str], Iterable[str]] | None = None,
        profile: LatencyProfile | None = None,
        redactor: SecretRedactor | None = None,
        amplitude: AmplitudeTracker | None = None,
    ):
        self.state = VoiceStateController(indicator_visible=True) if state is None else state
        self.stt = stt
        self.tts = FallbackTTS(PiperTTS(), WindowsSAPITTS()) if tts is None else tts
        self.core = core
        self._reply_stream_fn = reply_stream_fn
        self.profile = LatencyProfile() if profile is None else profile
        self.redactor = SecretRedactor() if redactor is None else redactor
        self.amplitude = AmplitudeTracker() if amplitude is None else amplitude

    def _reply_stream(self, text: str) -> Iterable[str]:
        if self._reply_stream_fn is not None:
            return self._reply_stream_fn(text)
        if self.core is not None:
            return self.core.stream_reply(text)
        raise VoicePolicyError("No core bridge or reply stream configured")

    def handle_audio_turn(self, audio_pcm: bytes, *, sample_rate: int = 16000) -> dict:
        if self.stt is None:
            raise VoicePolicyError("No STT backend configured")
        tracker = LatencyTracker(self.profile)
        self.state.begin_listening()
        try:
            stt_res = self.stt.transcribe(audio_pcm, sample_rate=sample_rate)
            tracker.mark_stt_done()
            transcript = self.redactor.clean(stt_res.text.strip())
            if not transcript:
                metrics = tracker.finish()
                self.state.set_state("muted" if self.state.muted else "idle")
                return {
                    "ok": False,
                    "transcript": "",
                    "reply": "",
                    "spoken_segments": 0,
                    "interrupted": False,
                    "latency": metrics.to_dict(),
                }
            self.state.set_state("thinking")
            reply_text, results, interrupted = StreamingSpeechPlayer.speak_stream(
                self._reply_stream(transcript),
                tts=self.tts,
                state=self.state,
                tracker=tracker,
                profile=self.profile,
                amplitude=self.amplitude,
            )
            cleaned_reply = self.redactor.clean(reply_text)
            metrics = tracker.finish()
            self.state.record_turn(transcript=transcript, reply=cleaned_reply, latency=metrics)
            return {
                "ok": True,
                "transcript": transcript,
                "reply": cleaned_reply,
                "spoken_segments": len(results),
                "interrupted": interrupted,
                "latency": metrics.to_dict(),
            }
        finally:
            self.state.set_state("muted" if self.state.muted else "idle")

    def handle_text_turn(self, text: str) -> dict:
        if not isinstance(text, str) or not text.strip():
            raise VoicePolicyError("Text turn requires a non-empty message")
        if self.state.muted:
            raise VoicePolicyError("Microphone is muted")
        self.state.barge_in_event.clear()
        tracker = LatencyTracker(self.profile)
        tracker.mark_stt_done()
        cleaned_input = self.redactor.clean(text.strip())
        self.state.set_state("thinking")
        try:
            reply_text, results, interrupted = StreamingSpeechPlayer.speak_stream(
                self._reply_stream(cleaned_input),
                tts=self.tts,
                state=self.state,
                tracker=tracker,
                profile=self.profile,
                amplitude=self.amplitude,
            )
            cleaned_reply = self.redactor.clean(reply_text)
            metrics = tracker.finish()
            self.state.record_turn(transcript=cleaned_input, reply=cleaned_reply, latency=metrics)
            return {
                "ok": True,
                "transcript": cleaned_input,
                "reply": cleaned_reply,
                "spoken_segments": len(results),
                "interrupted": interrupted,
                "latency": metrics.to_dict(),
            }
        finally:
            self.state.set_state("muted" if self.state.muted else "idle")


class VoiceHTTPServer:
    """Loopback HTTP server exposing local voice control and turn endpoints."""

    def __init__(self, pipeline: VoicePipeline, *, host: str = "127.0.0.1", port: int = 8766):
        if host not in {"127.0.0.1", "localhost"}:
            raise VoicePolicyError("Voice service must bind to a loopback host")
        self.pipeline = pipeline
        parent = self

        class RequestHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def _send(self, status: int, payload: dict) -> None:
                raw = json.dumps(payload, allow_nan=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict | None:
                length_raw = self.headers.get("Content-Length")
                if length_raw is None:
                    self._send(400, {"error": "Content-Length required", "code": "invalid_request"})
                    return None
                try:
                    length = int(length_raw)
                except ValueError:
                    self._send(400, {"error": "Invalid Content-Length", "code": "invalid_request"})
                    return None
                if length < 0 or length > MAX_VOICE_BODY:
                    self._send(413, {"error": "Request body too large", "code": "body_too_large"})
                    return None
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    self._send(400, {"error": "Invalid JSON body", "code": "invalid_json"})
                    return None
                if not isinstance(data, dict):
                    self._send(400, {"error": "Expected JSON object", "code": "invalid_json"})
                    return None
                return data

            def do_GET(self):
                if self.path == "/voice/health":
                    snap = parent.pipeline.state.snapshot()
                    self._send(200, {"ok": True, "state": snap["state"], "muted": snap["muted"]})
                    return
                if self.path == "/voice/status":
                    self._send(200, parent.pipeline.state.snapshot())
                    return
                if self.path == "/voice/amplitude":
                    snap = parent.pipeline.state.snapshot()
                    self._send(200, {"ok": True, "state": snap["state"], **parent.pipeline.amplitude.snapshot()})
                    return
                if self.path == "/voice/amplitude/stream":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    try:
                        for frame in parent.pipeline.amplitude.iter_frames(max_frames=180):
                            state_name = parent.pipeline.state.snapshot()["state"]
                            payload = json.dumps(
                                {"ok": True, "state": state_name, **frame},
                                ensure_ascii=True,
                                allow_nan=False,
                            )
                            self.wfile.write(f"event: amplitude\ndata: {payload}\n\n".encode("utf-8"))
                            self.wfile.flush()
                            if not frame["speaking"]:
                                break
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    return
                self._send(404, {"error": "Not found", "code": "not_found"})

            def do_POST(self):
                if self.path == "/voice/mute":
                    parent.pipeline.state.mute()
                    parent.pipeline.amplitude.reset()
                    self._send(200, parent.pipeline.state.snapshot())
                    return
                if self.path == "/voice/unmute":
                    parent.pipeline.state.unmute()
                    self._send(200, parent.pipeline.state.snapshot())
                    return
                if self.path == "/voice/barge-in":
                    parent.pipeline.state.trigger_barge_in()
                    parent.pipeline.amplitude.reset()
                    self._send(200, parent.pipeline.state.snapshot())
                    return
                if self.path == "/voice/speak":
                    payload = self._read_json()
                    if payload is None:
                        return
                    text = payload.get("text")
                    if set(payload) != {"text"} or not isinstance(text, str) or not text.strip():
                        self._send(400, {"error": "Provide non-empty text", "code": "invalid_fields"})
                        return
                    if parent.pipeline.state.muted:
                        self._send(409, {"error": "Microphone and voice output are muted", "code": "mic_muted"})
                        return
                    parent.pipeline.state.barge_in_event.clear()
                    parent.pipeline.state.set_state("speaking")
                    parent.pipeline.amplitude.set_level(0.55, speaking=True)
                    try:
                        res = parent.pipeline.tts.speak(text.strip(), stop_event=parent.pipeline.state.barge_in_event)
                    finally:
                        parent.pipeline.amplitude.reset()
                        parent.pipeline.state.set_state("muted" if parent.pipeline.state.muted else "idle")
                    self._send(200, {
                        "ok": True,
                        "engine": res.engine,
                        "interrupted": res.interrupted,
                        "elapsed_ms": res.elapsed_ms,
                    })
                    return
                if self.path == "/voice/turn":
                    payload = self._read_json()
                    if payload is None:
                        return
                    if parent.pipeline.state.muted:
                        self._send(409, {"error": "Microphone is muted", "code": "mic_muted"})
                        return
                    try:
                        if "text" in payload and set(payload) == {"text"}:
                            result = parent.pipeline.handle_text_turn(payload["text"])
                            self._send(200, result)
                            return
                        if "audio_b64" in payload and set(payload) <= {"audio_b64", "sample_rate"}:
                            raw_b64 = payload["audio_b64"]
                            sample_rate = payload.get("sample_rate", 16000)
                            if not isinstance(raw_b64, str) or type(sample_rate) is not int:
                                raise ValueError("Invalid audio turn fields")
                            pcm = base64.b64decode(raw_b64, validate=True)
                            if not pcm or len(pcm) > MAX_AUDIO_BYTES:
                                raise ValueError("Invalid audio size")
                            result = parent.pipeline.handle_audio_turn(pcm, sample_rate=sample_rate)
                            self._send(200, result)
                            return
                        self._send(400, {"error": "Provide text or audio_b64", "code": "invalid_fields"})
                        return
                    except VoicePolicyError as error:
                        code = "mic_muted" if "muted" in str(error).lower() else "voice_policy_error"
                        status = 409 if code == "mic_muted" else 400
                        self._send(status, {"error": str(error), "code": code})
                        return
                    except (ValueError, KeyError):
                        self._send(400, {"error": "Invalid turn request", "code": "invalid_fields"})
                        return
                self._send(404, {"error": "Not found", "code": "not_found"})

        self._server = ThreadingHTTPServer((host, port), RequestHandler)
        self.port = int(self._server.server_port)
        self.url = f"http://{host}:{self.port}"
        self._thread: threading.Thread | None = None

    def serve_forever(self) -> None:
        self._server.serve_forever()

    def start(self) -> str:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._server.serve_forever, name="jarvis-voice-http", daemon=True)
            self._thread.start()
        return self.url

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


def create_default_voice_server(*, port: int = 8766, core_url: str = "http://127.0.0.1:8765",
                                owner_secret: str | None = None) -> VoiceHTTPServer:
    state = VoiceStateController()
    ConsoleMicIndicator(state)
    core = CoreBridgeClient(core_url=core_url, owner_secret=owner_secret)
    pipeline = VoicePipeline(state=state, core=core)
    return VoiceHTTPServer(pipeline, port=port)
