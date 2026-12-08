"""Offline tests for JARVIS v2.0 Phase D2 (procedural 3D particle talking-face & 30 Hz amplitude SSE)."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import struct
import tempfile
import threading
import unittest

from personal_dev_agent.config import Settings
from personal_dev_agent.voice.service import VoiceHTTPServer, VoicePipeline
from personal_dev_agent.voice.state import VoiceStateController
from personal_dev_agent.voice.streaming import AmplitudeTracker, StreamingSpeechPlayer, compute_pcm16_rms
from personal_dev_agent.voice.stt import TranscriptionResult
from personal_dev_agent.voice.tts import TTSResult
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


def _parse_sse(raw_bytes: bytes) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_bytes.decode("utf-8").split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class _FakeSTT:
    name = "fake-stt"

    def transcribe(self, audio_pcm: bytes, *, sample_rate: int = 16000) -> TranscriptionResult:
        return TranscriptionResult(text="hello", language="en", duration_seconds=0.3, elapsed_ms=2.0, engine="fake-stt")


class _RecordingTTS:
    name = "recording-tts"

    def __init__(self, tracker: AmplitudeTracker | None = None):
        self.tracker = tracker
        self.observed_levels: list[float] = []

    def speak(self, text: str, *, stop_event=None) -> TTSResult:
        if self.tracker is not None:
            self.observed_levels.append(self.tracker.snapshot()["amplitude"])
        return TTSResult(text=text, engine="recording-tts", elapsed_ms=5.0, interrupted=False)


class DesktopD2Tests(unittest.TestCase):
    def test_pcm16_rms_and_amplitude_tracker(self):
        self.assertEqual(compute_pcm16_rms(b""), 0.0)
        self.assertEqual(compute_pcm16_rms(b"\x01"), 0.0)
        silence = b"\x00\x00" * 160
        self.assertEqual(compute_pcm16_rms(silence), 0.0)

        # Generate loud 440 Hz PCM16 frame without numpy
        samples = [int(20000 * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(320)]
        pcm = struct.pack("<" + "h" * len(samples), *samples)
        rms = compute_pcm16_rms(pcm)
        self.assertGreater(rms, 0.5)
        self.assertLessEqual(rms, 1.0)

        tracker = AmplitudeTracker(hz=30)
        level = tracker.push_pcm(pcm)
        self.assertGreater(level, 0.3)
        snap = tracker.snapshot()
        self.assertTrue(snap["speaking"])
        self.assertEqual(snap["hz"], 30)
        frames = list(tracker.iter_frames(max_frames=3, interval=0.005))
        self.assertEqual(len(frames), 3)
        tracker.reset()
        self.assertEqual(tracker.snapshot()["amplitude"], 0.0)
        self.assertFalse(tracker.snapshot()["speaking"])

    def test_streaming_speech_player_drives_and_resets_amplitude(self):
        tracker = AmplitudeTracker(hz=30)
        state = VoiceStateController()
        tts = _RecordingTTS(tracker)
        reply, results, interrupted = StreamingSpeechPlayer.speak_stream(
            ["Good morning, Sir. ", "All systems nominal."],
            tts=tts,
            state=state,
            amplitude=tracker,
        )
        self.assertFalse(interrupted)
        self.assertEqual(len(results), 2)
        self.assertIn("All systems nominal.", reply)
        self.assertTrue(any(level > 0.0 for level in tts.observed_levels))
        self.assertEqual(tracker.snapshot()["amplitude"], 0.0)
        self.assertFalse(tracker.snapshot()["speaking"])

    def test_voice_and_web_amplitude_endpoints(self):
        tracker = AmplitudeTracker(hz=30)
        state = VoiceStateController()
        pipeline = VoicePipeline(
            state=state,
            stt=_FakeSTT(),
            tts=_RecordingTTS(tracker),
            reply_stream_fn=lambda _t: ["Ready."],
            amplitude=tracker,
        )
        voice_srv = VoiceHTTPServer(pipeline, port=0)
        voice_url = voice_srv.start()
        self.addCleanup(voice_srv.close)

        # Direct voice service /voice/amplitude & /voice/amplitude/stream
        tracker.set_level(0.75, speaking=True)
        v_conn = HTTPConnection("127.0.0.1", voice_srv.port, timeout=3)
        self.addCleanup(v_conn.close)
        v_conn.request("GET", "/voice/amplitude")
        v_resp = v_conn.getresponse()
        self.assertEqual(v_resp.status, 200)
        v_data = json.loads(v_resp.read().decode("utf-8"))
        self.assertTrue(v_data["ok"])
        self.assertTrue(v_data["speaking"])
        self.assertGreater(v_data["amplitude"], 0.2)

        tracker.reset()
        v_conn.request("GET", "/voice/amplitude/stream")
        stream_resp = v_conn.getresponse()
        self.assertEqual(stream_resp.status, 200)
        self.assertIn("text/event-stream", stream_resp.getheader("Content-Type", ""))
        v_events = _parse_sse(stream_resp.read())
        self.assertEqual(v_events[0][0], "amplitude")
        self.assertFalse(v_events[0][1]["speaking"])

        # Web proxy /api/voice/amplitude (auth, 405, offline, and live)
        with tempfile.TemporaryDirectory() as tmp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.settings = Settings(workspace=Path(tmp), jarvis_voice_url=voice_url)
            server.auth = OwnerAuth("d2-amp-secret-" * 3)
            cookie = "agent_session=" + server.auth.login("d2-amp-secret-" * 3)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
                self.addCleanup(conn.close)

                # Unauthenticated rejected
                conn.request("GET", "/api/voice/amplitude")
                self.assertEqual(conn.getresponse().status, 401)
                # Note: getresponse() read
                conn.close()

                # POST rejected with 405 + Allow: GET
                conn.request("POST", "/api/voice/amplitude", b"", {"Cookie": cookie})
                post_resp = conn.getresponse()
                post_resp.read()
                self.assertEqual(post_resp.status, 405)
                self.assertEqual(post_resp.getheader("Allow"), "GET")

                # Live connected proxy emits speaking=False single frame when idle
                conn.request("GET", "/api/voice/amplitude", headers={"Cookie": cookie})
                live_resp = conn.getresponse()
                self.assertEqual(live_resp.status, 200)
                self.assertIn("text/event-stream", live_resp.getheader("Content-Type", ""))
                live_events = _parse_sse(live_resp.read())
                self.assertEqual(live_events[0][0], "amplitude")
                self.assertTrue(live_events[0][1]["available"])

                # Offline voice service emits available=False and closes cleanly
                voice_srv.close()
                conn.request("GET", "/api/voice/amplitude", headers={"Cookie": cookie})
                off_resp = conn.getresponse()
                self.assertEqual(off_resp.status, 200)
                off_events = _parse_sse(off_resp.read())
                self.assertEqual(off_events[0][0], "amplitude")
                self.assertFalse(off_events[0][1]["available"])
                self.assertEqual(off_events[0][1]["amplitude"], 0.0)
            finally:
                if hasattr(server, "router"):
                    server.router.close()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_particle_face_assets_and_strict_csp_wiring(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.settings = Settings(workspace=Path(tmp))
            server.auth = OwnerAuth("d2-ui-secret-" * 3)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                self.addCleanup(conn.close)

                conn.request("GET", "/")
                html = conn.getresponse().read().decode("utf-8")
                self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE))
                self.assertIsNone(re.search(r"\sstyle\s*=", html, re.IGNORECASE))
                for expected in (
                    'src="/jarvis-face.js"',
                    'id="jarvis-face-stage"',
                    'id="jarvis-face-canvas"',
                    'id="jarvis-orb"',
                ):
                    self.assertIn(expected, html)

                conn.request("GET", "/jarvis-face.js")
                face_js = conn.getresponse().read().decode("utf-8")
                for token in (
                    "Float32Array",
                    "drawImage",
                    "setState",
                    "setAmplitude",
                    "pulseToken",
                    "bargeIn",
                    "visibilitychange",
                    "prefers-reduced-motion",
                ):
                    self.assertIn(token, face_js)

                conn.request("GET", "/jarvis-ui.js")
                ui_js = conn.getresponse().read().decode("utf-8")
                for token in (
                    "/api/voice/amplitude",
                    "jarvisFace",
                    "pulseToken",
                    "bargeIn",
                ):
                    self.assertIn(token, ui_js)

                conn.request("GET", "/jarvis-ui.css")
                ui_css = conn.getresponse().read().decode("utf-8")
                self.assertIn(".jarvis-face-stage", ui_css)
                self.assertIn("#0B0F23", ui_css)
            finally:
                if hasattr(server, "router"):
                    server.router.close()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
