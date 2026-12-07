"""Thread-safe voice mic-state controller, visible indicator, and latency metrics."""
from dataclasses import dataclass, field
import sys
import threading
import time
from typing import Literal

MicState = Literal["idle", "listening", "thinking", "speaking", "muted"]
_VALID_STATES = frozenset({"idle", "listening", "thinking", "speaking", "muted"})


class VoicePolicyError(ValueError):
    """Raised when voice recording or transport violates safety/privacy rules."""


@dataclass(frozen=True)
class LatencyProfile:
    sample_rate: int = 16000
    silence_ms: int = 450
    vad_rms_threshold: float = 0.015
    whisper_model: str = "base.en"
    whisper_compute_type: str = "int8"
    whisper_beam_size: int = 1
    ollama_think: bool = False
    ollama_keep_alive: str = "10m"
    min_sentence_chars: int = 12
    max_sentence_chars: int = 220
    target_first_word_ms: float = 3000.0


@dataclass(frozen=True)
class LatencyMetrics:
    stt_ms: float
    first_token_ms: float | None
    first_sentence_ms: float | None
    first_audio_ms: float | None
    time_to_first_word_ms: float | None
    total_ms: float
    within_target: bool

    def to_dict(self) -> dict:
        return {
            "stt_ms": self.stt_ms,
            "first_token_ms": self.first_token_ms,
            "first_sentence_ms": self.first_sentence_ms,
            "first_audio_ms": self.first_audio_ms,
            "time_to_first_word_ms": self.time_to_first_word_ms,
            "total_ms": self.total_ms,
            "within_target": self.within_target,
        }


class LatencyTracker:
    """Tracks monotonic latency milestones from turn start to first spoken word."""

    def __init__(self, profile: LatencyProfile | None = None, *, clock=time.monotonic):
        self.profile = LatencyProfile() if profile is None else profile
        self._clock = clock
        self._t0 = self._clock()
        self._t_stt: float | None = None
        self._t_token: float | None = None
        self._t_sentence: float | None = None
        self._t_audio: float | None = None

    def mark_stt_done(self) -> None:
        if self._t_stt is None:
            self._t_stt = self._clock()

    def mark_first_token(self) -> None:
        if self._t_token is None:
            self._t_token = self._clock()

    def mark_first_sentence(self) -> None:
        if self._t_sentence is None:
            self._t_sentence = self._clock()

    def mark_first_audio(self) -> None:
        if self._t_audio is None:
            self._t_audio = self._clock()

    def _ms(self, ts: float | None, *, base: float | None = None) -> float | None:
        if ts is None:
            return None
        origin = self._t0 if base is None else base
        return round(max(0.0, (ts - origin) * 1000.0), 2)

    def finish(self) -> LatencyMetrics:
        end = self._clock()
        stt_ms = self._ms(self._t_stt) if self._t_stt is not None else 0.0
        post_stt_base = self._t_stt if self._t_stt is not None else self._t0
        first_token_ms = self._ms(self._t_token, base=post_stt_base)
        first_sentence_ms = self._ms(self._t_sentence, base=post_stt_base)
        first_audio_ms = self._ms(self._t_audio, base=post_stt_base)
        ttfw_ms = self._ms(self._t_audio)
        total_ms = self._ms(end) or 0.0
        within = ttfw_ms is not None and ttfw_ms <= self.profile.target_first_word_ms
        return LatencyMetrics(
            stt_ms=stt_ms,
            first_token_ms=first_token_ms,
            first_sentence_ms=first_sentence_ms,
            first_audio_ms=first_audio_ms,
            time_to_first_word_ms=ttfw_ms,
            total_ms=total_ms,
            within_target=within,
        )


class VoiceStateController:
    """Thread-safe mic state machine with mute, barge-in, and visible indicator gate."""

    def __init__(self, *, indicator_visible: bool = False):
        self._lock = threading.RLock()
        self.state: MicState = "idle"
        self.muted: bool = False
        self.indicator_visible: bool = bool(indicator_visible)
        self.barge_in_event = threading.Event()
        self.last_transcript: str = ""
        self.last_reply: str = ""
        self.last_latency: dict | None = None
        self._listeners: list = []

    def add_listener(self, callback) -> None:
        with self._lock:
            self._listeners.append(callback)

    def _notify(self, current_state: MicState) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(current_state)
            except Exception:
                pass

    def set_indicator_visible(self, visible: bool) -> None:
        with self._lock:
            self.indicator_visible = bool(visible)

    def set_state(self, new_state: MicState) -> MicState:
        if new_state not in _VALID_STATES:
            raise VoicePolicyError(f"Invalid voice state: {new_state}")
        with self._lock:
            if self.muted and new_state != "muted":
                new_state = "muted"
            self.state = new_state
        self._notify(new_state)
        return new_state

    def begin_listening(self) -> MicState:
        with self._lock:
            if self.muted or self.state == "muted":
                raise VoicePolicyError("Microphone is muted")
            if not self.indicator_visible:
                raise VoicePolicyError("Visible microphone indicator is required before recording")
            self.barge_in_event.clear()
            self.state = "listening"
        self._notify("listening")
        return "listening"

    def mute(self) -> MicState:
        with self._lock:
            self.muted = True
            self.barge_in_event.set()
            self.state = "muted"
        self._notify("muted")
        return "muted"

    def unmute(self) -> MicState:
        with self._lock:
            self.muted = False
            self.barge_in_event.clear()
            self.state = "idle"
        self._notify("idle")
        return "idle"

    def trigger_barge_in(self) -> MicState:
        with self._lock:
            self.barge_in_event.set()
            if self.muted:
                self.state = "muted"
            elif self.state in {"speaking", "thinking"}:
                self.state = "idle"
            next_state = self.state
        self._notify(next_state)
        return next_state

    def record_turn(self, *, transcript: str = "", reply: str = "", latency: LatencyMetrics | None = None) -> None:
        with self._lock:
            if transcript:
                self.last_transcript = transcript
            if reply:
                self.last_reply = reply
            if latency is not None:
                self.last_latency = latency.to_dict()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "muted": self.muted,
                "indicator_visible": self.indicator_visible,
                "barge_in": self.barge_in_event.is_set(),
                "last_transcript": self.last_transcript,
                "last_reply": self.last_reply,
                "last_latency": self.last_latency,
            }


class ConsoleMicIndicator:
    """Visible console indicator that satisfies VoiceStateController's privacy gate."""

    def __init__(self, controller: VoiceStateController, *, stream=None):
        self.controller = controller
        self.stream = sys.stdout if stream is None else stream
        self.history: list[str] = []
        self.controller.set_indicator_visible(True)
        self.controller.add_listener(self._on_state)

    def _on_state(self, state: MicState) -> None:
        line = f"[MIC: {state.upper()}]"
        self.history.append(line)
        try:
            self.stream.write(line + "\n")
            self.stream.flush()
        except Exception:
            pass
