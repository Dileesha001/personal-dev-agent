"""Offline tests for JARVIS P4 voice service, triggers, STT/TTS, streaming, and latency."""
from array import array
import base64
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.voice import (
    CallableSTT, ConsoleMicIndicator, CoreBridgeClient, FallbackTTS,
    FasterWhisperSTT, LatencyProfile, LatencyTracker, PiperTTS,
    PushToTalkHotkey, SentenceChunker, STTUnavailableError,
    StreamingSpeechPlayer, TTSResult, VoiceActivityDetector, VoiceHTTPServer,
    VoicePipeline, VoicePolicyError, VoiceStateController, WakeWordDetector,
    WindowsSAPITTS, parse_hotkey,
)
from personal_dev_agent.web.auth import OwnerAuth
from personal_dev_agent.web.server import Handler


def _pcm_tone(amplitude: int, frames: int = 480) -> bytes:
    samples = array("h", [amplitude if i % 2 == 0 else -amplitude for i in range(frames)])
    return samples.tobytes()


class P4VoiceTests(unittest.TestCase):
    def test_jarvis_voice_url_config_validation(self):
        cfg = load_settings({"JARVIS_VOICE_URL": "http://localhost:8799"})
        self.assertEqual(cfg.jarvis_voice_url, "http://localhost:8799")
        for bad in (
            "https://127.0.0.1:8766",
            "http://example.com:8766",
            "http://127.0.0.1:8766@evil.com",
            "http://127.0.0.1",
            "http://127.0.0.1:8766/voice",
        ):
            with self.subTest(bad=bad), self.assertRaises(ConfigurationError):
                load_settings({"JARVIS_VOICE_URL": bad})

    def test_state_controller_indicator_gate_mute_and_barge_in(self):
        state = VoiceStateController(indicator_visible=False)
        with self.assertRaises(VoicePolicyError):
            state.begin_listening()

        buf = io.StringIO()
        indicator = ConsoleMicIndicator(state, stream=buf)
        self.assertEqual(state.begin_listening(), "listening")
        state.set_state("speaking")
        self.assertEqual(state.trigger_barge_in(), "idle")
        self.assertTrue(state.barge_in_event.is_set())

        state.mute()
        self.assertEqual(state.state, "muted")
        with self.assertRaises(VoicePolicyError):
            state.begin_listening()
        self.assertEqual(state.unmute(), "idle")
        self.assertIn("[MIC: LISTENING]", indicator.history)
        self.assertIn("[MIC: MUTED]", buf.getvalue())

    def test_hotkey_wake_word_and_vad(self):
        modifiers, key = parse_hotkey("Ctrl+Shift+Space")
        self.assertEqual((modifiers, key), (("ctrl", "shift"), "space"))
        with self.assertRaises(VoicePolicyError):
            parse_hotkey("space")
        with self.assertRaises(VoicePolicyError):
            parse_hotkey("ctrl+unknownkey")

        state = VoiceStateController(indicator_visible=True)
        fired = []
        ptt = PushToTalkHotkey("ctrl+shift+space", state=state, on_trigger=lambda: fired.append(1))
        down = {0x11, 0x10, 0x20}
        self.assertTrue(ptt.poll_once(lambda vk: vk in down))
        # Holding keys down does not retrigger until released
        self.assertFalse(ptt.poll_once(lambda vk: vk in down))
        self.assertFalse(ptt.poll_once(lambda _vk: False))
        state.mute()
        self.assertFalse(ptt.poll_once(lambda vk: vk in down))
        self.assertEqual(len(fired), 1)
        state.unmute()

        # Wake word threshold, cooldown, mute guard, and barge-in during speaking
        scores = {"hey_jarvis": 0.9}
        wake = WakeWordDetector(
            model_name="hey_jarvis",
            threshold=0.5,
            cooldown_seconds=2.0,
            state=state,
            predict_fn=lambda _f: scores,
        )
        state.set_state("speaking")
        self.assertTrue(wake.process_frame(b"frame", now=10.0))
        self.assertEqual(state.state, "idle")
        self.assertTrue(state.barge_in_event.is_set())
        # Cooldown blocks immediate retrigger
        self.assertFalse(wake.process_frame(b"frame", now=10.5))
        self.assertTrue(wake.process_frame(b"frame", now=12.5))
        state.mute()
        self.assertFalse(wake.process_frame(b"frame", now=20.0))

        # VAD onset and silence endpointing
        vad = VoiceActivityDetector(rms_threshold=0.02, silence_ms=90)
        silent = _pcm_tone(0)
        loud = _pcm_tone(6000)
        self.assertEqual(vad.feed_frame(silent, frame_ms=30), "idle")
        self.assertEqual(vad.feed_frame(loud, frame_ms=30), "speech")
        self.assertEqual(vad.feed_frame(silent, frame_ms=30), "speech")
        self.assertEqual(vad.feed_frame(silent, frame_ms=30), "speech")
        self.assertEqual(vad.feed_frame(silent, frame_ms=30), "end_of_speech")

    def test_faster_whisper_stt_mocked_and_missing_module(self):
        with patch.dict(sys.modules, {"faster_whisper": None}):
            stt = FasterWhisperSTT()
            with self.assertRaises(STTUnavailableError):
                stt.preload()

        calls = {}

        class FakeModel:
            def __init__(self, model_size, device, compute_type):
                calls["init"] = (model_size, device, compute_type)

            def transcribe(self, audio_input, beam_size, vad_filter, language):
                calls["transcribe"] = (audio_input, beam_size, vad_filter, language)
                return [SimpleNamespace(text=" Hello"), SimpleNamespace(text="Jarvis ")], SimpleNamespace(language="en")

        fake_mod = ModuleType("faster_whisper")
        fake_mod.WhisperModel = FakeModel
        with patch.dict(sys.modules, {"faster_whisper": fake_mod}):
            stt = FasterWhisperSTT(model_size="base.en", compute_type="int8", beam_size=1, vad_filter=True)
            res = stt.transcribe(_pcm_tone(1000, frames=1600), sample_rate=16000)
        self.assertEqual(res.text, "Hello Jarvis")
        self.assertEqual(res.engine, "faster-whisper")
        self.assertEqual(calls["init"], ("base.en", "auto", "int8"))
        self.assertEqual(calls["transcribe"][1:], (1, True, "en"))

    def test_piper_sapi_and_fallback_tts(self):
        chunks = []
        piper = PiperTTS(
            synthesize_fn=lambda _text: b"\x01\x00" * 2000,
            play_chunk_fn=lambda data, sr: chunks.append((len(data), sr)),
        )
        self.assertTrue(piper.is_available())
        res = piper.speak("Hello Sir.")
        self.assertEqual(res.engine, "piper")
        self.assertFalse(res.interrupted)
        self.assertGreater(len(chunks), 1)

        # Fallback from unavailable Piper to Windows SAPI
        unavailable_piper = PiperTTS(model_path=Path("nonexistent_voice.onnx"), piper_executable="nonexistent_piper_bin")
        self.assertFalse(unavailable_piper.is_available())
        spoken_sapi = []
        sapi = WindowsSAPITTS(runner_fn=lambda txt, _ev: spoken_sapi.append(txt) and False)
        fallback = FallbackTTS(unavailable_piper, sapi)
        fb_res = fallback.speak("Fallback speaking.")
        self.assertEqual(fb_res.engine, "windows-sapi")
        self.assertEqual(spoken_sapi, ["Fallback speaking."])

        # Real WindowsSAPITTS passes text via stdin (not CLI arg) and terminates on stop_event
        class FakeStdin(io.BytesIO):
            def __init__(self):
                super().__init__()
                self.captured = b""

            def close(self):
                self.captured = self.getvalue()
                super().close()

        class FakeProc:
            def __init__(self):
                self.stdin = FakeStdin()
                self.terminated = False
                self._polls = 0

            def poll(self):
                self._polls += 1
                return None

            def terminate(self):
                self.terminated = True

            def wait(self, timeout=1.0):
                return 0

        fake_proc = FakeProc()
        stop_ev = threading.Event()
        stop_timer = threading.Timer(0.05, stop_ev.set)
        stop_timer.start()
        try:
            with patch("personal_dev_agent.voice.tts.os.name", "nt"), \
                    patch("personal_dev_agent.voice.tts.subprocess.Popen", return_value=fake_proc) as popen:
                sapi_real = WindowsSAPITTS()
                sapi_res = sapi_real.speak("$(whoami); rm -rf /", stop_event=stop_ev)
        finally:
            stop_timer.join(timeout=1.0)
        self.assertTrue(sapi_res.interrupted)
        self.assertTrue(fake_proc.terminated)
        cmd_args = popen.call_args[0][0]
        self.assertNotIn("whoami", " ".join(cmd_args))
        self.assertEqual(fake_proc.stdin.captured.decode("utf-8"), "$(whoami); rm -rf /")

    def test_sentence_chunker_streaming_speech_and_barge_in(self):
        chunker = SentenceChunker(min_chars=12, max_chars=80)
        emitted = []
        for delta in ["Dr. Smith ", "checked v1.0 at ", "3.14 seconds. ", "All systems ", "are nominal! ", "Ready."]:
            emitted.extend(chunker.feed(delta))
        emitted.extend(chunker.flush())
        self.assertEqual(emitted, [
            "Dr. Smith checked v1.0 at 3.14 seconds.",
            "All systems are nominal!",
            "Ready.",
        ])

        # Streaming proof: first sentence speaks BEFORE second sentence arrives
        state = VoiceStateController(indicator_visible=True)
        first_spoken = threading.Event()
        spoken_sentences = []

        class SignalingTTS:
            def is_available(self):
                return True

            def speak(self, text, *, stop_event=None):
                spoken_sentences.append(text)
                if len(spoken_sentences) == 1:
                    first_spoken.set()
                return TTSResult(text, "fake", 5.0, interrupted=bool(stop_event and stop_event.is_set()))

        def stream_gen():
            yield "First sentence is ready now. "
            assert first_spoken.wait(timeout=2.0), "Sentence 1 should speak before sentence 2 streams"
            yield "Second sentence arrives later."

        tracker = LatencyTracker(LatencyProfile())
        full, results, interrupted = StreamingSpeechPlayer.speak_stream(
            stream_gen(),
            tts=SignalingTTS(),
            state=state,
            tracker=tracker,
        )
        metrics = tracker.finish()
        self.assertFalse(interrupted)
        self.assertEqual(spoken_sentences, ["First sentence is ready now.", "Second sentence arrives later."])
        self.assertIn("First sentence", full)
        self.assertTrue(metrics.within_target)

        # Mid-stream barge-in stops remaining sentences
        state.barge_in_event.clear()
        barge_spoken = []

        class SlowInterruptTTS:
            def is_available(self):
                return True

            def speak(self, text, *, stop_event=None):
                barge_spoken.append(text)
                state.trigger_barge_in()
                return TTSResult(text, "fake", 5.0, interrupted=True)

        _full, _res, interrupted2 = StreamingSpeechPlayer.speak_stream(
            ["First spoken sentence. ", "Second should never speak. ", "Third should never speak."],
            tts=SlowInterruptTTS(),
            state=state,
        )
        self.assertTrue(interrupted2)
        self.assertEqual(barge_spoken, ["First spoken sentence."])

    def test_voice_pipeline_and_http_bridge_to_core(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        secret = "voice-owner-secret-" * 3
        settings = Settings(workspace=Path(temp.name))
        core_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        core_server.settings = settings
        core_server.service = AgentService(settings)
        core_server.auth = OwnerAuth(secret)
        core_thread = threading.Thread(target=core_server.serve_forever, daemon=True)
        core_thread.start()

        def stop_core():
            if hasattr(core_server, "router"):
                core_server.router.close()
            core_server.shutdown()
            core_server.server_close()
            core_thread.join(timeout=2)

        self.addCleanup(stop_core)
        core_url = f"http://127.0.0.1:{core_server.server_port}"

        with self.assertRaises(VoicePolicyError):
            CoreBridgeClient(core_url="https://example.com:8765")

        spoken = []
        tts = WindowsSAPITTS(runner_fn=lambda txt, _ev: spoken.append(txt) and False)
        stt = CallableSTT(lambda _pcm, _sr: "Hello from microphone")
        state = VoiceStateController()
        ConsoleMicIndicator(state, stream=io.StringIO())
        bridge = CoreBridgeClient(core_url=core_url, owner_secret=secret)
        pipeline = VoicePipeline(state=state, stt=stt, tts=tts, core=bridge)
        voice_server = VoiceHTTPServer(pipeline, port=0)
        voice_server.start()
        self.addCleanup(voice_server.close)

        conn = HTTPConnection("127.0.0.1", voice_server.port, timeout=5)
        self.addCleanup(conn.close)

        def call(method, path, payload=None):
            headers = {}
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload)
            conn.request(method, path, body, headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))

        status, health = call("GET", "/voice/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["state"], "idle")

        # Text turn -> real core Handler -> offline mock reply -> TTS spoken
        status, text_turn = call("POST", "/voice/turn", {"text": "Status check"})
        self.assertEqual(status, 200)
        self.assertTrue(text_turn["ok"])
        self.assertIn("[offline mock] Received: Status check", text_turn["reply"])
        self.assertTrue(text_turn["latency"]["within_target"])
        self.assertTrue(any("Status check" in line for line in spoken))

        # Audio turn (base64 PCM) -> STT -> real core Handler -> TTS spoken
        audio_b64 = base64.b64encode(_pcm_tone(1200, frames=320)).decode("ascii")
        status, audio_turn = call("POST", "/voice/turn", {"audio_b64": audio_b64, "sample_rate": 16000})
        self.assertEqual(status, 200)
        self.assertEqual(audio_turn["transcript"], "Hello from microphone")
        self.assertIn("[offline mock] Received: Hello from microphone", audio_turn["reply"])
        self.assertLess(audio_turn["latency"]["time_to_first_word_ms"], 3000.0)

        # Direct speak endpoint
        status, speak_res = call("POST", "/voice/speak", {"text": "Systems online."})
        self.assertEqual(status, 200)
        self.assertEqual(speak_res["engine"], "windows-sapi")

        # Mute blocks turns with 409, unmute restores
        status, snap = call("POST", "/voice/mute")
        self.assertEqual((status, snap["muted"], snap["state"]), (200, True, "muted"))
        status, muted_err = call("POST", "/voice/turn", {"text": "Should be blocked"})
        self.assertEqual((status, muted_err["code"]), (409, "mic_muted"))

        status, snap = call("POST", "/voice/unmute")
        self.assertEqual((status, snap["muted"], snap["state"]), (200, False, "idle"))

        status, barge = call("POST", "/voice/barge-in")
        self.assertEqual((status, barge["barge_in"]), (200, True))


if __name__ == "__main__":
    unittest.main()
