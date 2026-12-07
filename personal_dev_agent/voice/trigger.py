"""Push-to-talk hotkey, openWakeWord detector, and PCM RMS voice activity detection."""
from array import array
import math
import os
import threading
import time

from personal_dev_agent.voice.state import VoicePolicyError, VoiceStateController

_MODIFIER_VKS = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
}

_KEY_VKS = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "esc": 0x1B,
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(i): ord(str(i)) for i in range(10)},
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


def parse_hotkey(combo: str) -> tuple[tuple[str, ...], str]:
    """Validate and normalize a modifier+key hotkey string (e.g. 'ctrl+shift+space')."""
    if not isinstance(combo, str) or not combo.strip() or len(combo) > 64:
        raise VoicePolicyError("Invalid hotkey combination")
    parts = [part.strip().lower() for part in combo.split("+") if part.strip()]
    if len(parts) < 2:
        raise VoicePolicyError("Hotkey must include at least one modifier and one key")
    *raw_mods, raw_key = parts
    modifiers: list[str] = []
    for mod in raw_mods:
        canonical = "ctrl" if mod == "control" else mod
        if canonical not in _MODIFIER_VKS:
            raise VoicePolicyError(f"Unsupported hotkey modifier: {mod}")
        if canonical not in modifiers:
            modifiers.append(canonical)
    key_lookup = raw_key.upper() if len(raw_key) == 1 and raw_key.isalpha() else raw_key
    if key_lookup not in _KEY_VKS:
        raise VoicePolicyError(f"Unsupported hotkey key: {raw_key}")
    return tuple(modifiers), key_lookup


def _win_key_down(vk_code: int) -> bool:
    if os.name != "nt":
        return False
    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    return bool(user32.GetAsyncKeyState(vk_code) & 0x8000)


class PushToTalkHotkey:
    """Edge-triggered push-to-talk hotkey bound to a VoiceStateController."""

    def __init__(
        self,
        combo: str = "ctrl+shift+space",
        *,
        state: VoiceStateController | None = None,
        on_trigger=None,
        poll_interval: float = 0.03,
    ):
        self.modifiers, self.key = parse_hotkey(combo)
        self.combo = "+".join((*self.modifiers, self.key.lower()))
        self._vks = tuple(_MODIFIER_VKS[m] for m in self.modifiers) + (_KEY_VKS[self.key],)
        self.state = VoiceStateController() if state is None else state
        self.on_trigger = on_trigger
        self.poll_interval = float(poll_interval)
        self._was_pressed = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def trigger(self) -> bool:
        if self.state.muted:
            return False
        if self.state.state in {"speaking", "thinking"}:
            self.state.trigger_barge_in()
        if self.on_trigger is not None:
            self.on_trigger()
        return True

    def poll_once(self, key_state_fn=None) -> bool:
        probe = _win_key_down if key_state_fn is None else key_state_fn
        pressed = all(bool(probe(vk)) for vk in self._vks)
        triggered = False
        if pressed and not self._was_pressed:
            triggered = self.trigger()
        self._was_pressed = pressed
        return triggered

    def start(self, key_state_fn=None) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop():
            while not self._stop_event.is_set():
                self.poll_once(key_state_fn=key_state_fn)
                self._stop_event.wait(self.poll_interval)

        self._thread = threading.Thread(target=_loop, name="jarvis-ptt", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None


class WakeWordDetector:
    """Lazy-loading openWakeWord detector with threshold, cooldown, and barge-in."""

    def __init__(
        self,
        *,
        model_name: str = "hey_jarvis",
        threshold: float = 0.5,
        cooldown_seconds: float = 1.5,
        state: VoiceStateController | None = None,
        predict_fn=None,
    ):
        if not isinstance(model_name, str) or not model_name.strip():
            raise VoicePolicyError("Wake word model name must be non-empty")
        if not 0.0 < float(threshold) <= 1.0:
            raise VoicePolicyError("Wake word threshold must be in (0, 1]")
        self.model_name = model_name.strip()
        self.threshold = float(threshold)
        self.cooldown_seconds = float(cooldown_seconds)
        self.state = VoiceStateController() if state is None else state
        self._predict_fn = predict_fn
        self._model = None
        self._last_trigger_at = -1e9

    def _predict(self, frame) -> dict[str, float]:
        if self._predict_fn is not None:
            return self._predict_fn(frame)
        if self._model is None:
            try:
                from openwakeword.model import Model
            except ImportError as error:
                raise RuntimeError("openwakeword is not installed; install requirements-voice.txt in .venv-voice") from error
            self._model = Model(wakeword_models=[self.model_name])
        return self._model.predict(frame)

    def process_frame(self, frame, *, now: float | None = None) -> bool:
        if self.state.muted:
            return False
        current = time.monotonic() if now is None else float(now)
        scores = self._predict(frame)
        if not isinstance(scores, dict):
            return False
        score = float(scores.get(self.model_name, 0.0))
        if score < self.threshold:
            return False
        if (current - self._last_trigger_at) < self.cooldown_seconds:
            return False
        self._last_trigger_at = current
        if self.state.state in {"speaking", "thinking"}:
            self.state.trigger_barge_in()
        return True


class VoiceActivityDetector:
    """Pure-Python PCM int16 RMS endpoint detector."""

    def __init__(self, *, rms_threshold: float = 0.015, silence_ms: int = 450):
        self.rms_threshold = float(rms_threshold)
        self.silence_ms = int(silence_ms)
        self._speech_started = False
        self._quiet_ms = 0

    def reset(self) -> None:
        self._speech_started = False
        self._quiet_ms = 0

    @staticmethod
    def pcm_rms(pcm_bytes: bytes) -> float:
        if not pcm_bytes or len(pcm_bytes) % 2 != 0:
            return 0.0
        samples = array("h")
        samples.frombytes(pcm_bytes)
        if not samples:
            return 0.0
        energy = sum((sample / 32768.0) ** 2 for sample in samples)
        return math.sqrt(energy / len(samples))

    def feed_frame(self, pcm_bytes: bytes, frame_ms: int = 30) -> str:
        rms = self.pcm_rms(pcm_bytes)
        if rms >= self.rms_threshold:
            self._speech_started = True
            self._quiet_ms = 0
            return "speech"
        if not self._speech_started:
            return "idle"
        self._quiet_ms += max(1, int(frame_ms))
        if self._quiet_ms >= self.silence_ms:
            self.reset()
            return "end_of_speech"
        return "speech"
