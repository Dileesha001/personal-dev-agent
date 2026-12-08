"""Sentence-by-sentence streaming speech chunker, RMS amplitude tracker, and background TTS player."""
import array
from collections.abc import Iterable, Iterator
import math
import queue
import re
import sys
import threading
import time

from personal_dev_agent.voice.state import LatencyProfile, LatencyTracker, VoiceStateController
from personal_dev_agent.voice.tts import TTSBackend, TTSResult


def compute_pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute speech-normalized RMS amplitude in [0.0, 1.0] from 16-bit little-endian PCM."""
    if not pcm_bytes:
        return 0.0
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable <= 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return 0.0
    mean_sq = sum(sample * sample for sample in samples) / len(samples)
    rms = math.sqrt(mean_sq) / 32768.0
    return min(1.0, round(rms * 3.2, 4))


class AmplitudeTracker:
    """Thread-safe 30 Hz audio amplitude tracker for holographic face lip-sync."""

    def __init__(self, *, hz: int = 30):
        self.hz = max(1, min(120, int(hz)))
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._level = 0.0
        self._speaking = False
        self._seq = 0
        self._updated_at = time.monotonic()

    def set_level(self, level: float, *, speaking: bool | None = None) -> float:
        clamped = max(0.0, min(1.0, float(level)))
        with self._cond:
            alpha = 0.65 if clamped >= self._level else 0.35
            self._level = round(self._level + (clamped - self._level) * alpha, 4)
            if self._level < 0.005 and clamped == 0.0:
                self._level = 0.0
            if speaking is not None:
                self._speaking = bool(speaking)
            self._seq += 1
            self._updated_at = time.monotonic()
            self._cond.notify_all()
            return self._level

    def push_pcm(self, pcm_bytes: bytes) -> float:
        return self.set_level(compute_pcm16_rms(pcm_bytes), speaking=True)

    def reset(self) -> None:
        with self._cond:
            self._level = 0.0
            self._speaking = False
            self._seq += 1
            self._updated_at = time.monotonic()
            self._cond.notify_all()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "amplitude": round(self._level, 4),
                "speaking": self._speaking,
                "seq": self._seq,
                "hz": self.hz,
            }

    def iter_frames(
        self,
        *,
        stop_event: threading.Event | None = None,
        max_frames: int | None = None,
        interval: float | None = None,
    ) -> Iterator[dict]:
        step = (1.0 / self.hz) if interval is None else max(0.005, float(interval))
        emitted = 0
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            yield self.snapshot()
            emitted += 1
            if max_frames is not None and emitted >= max_frames:
                return
            if stop_event is not None:
                if stop_event.wait(step):
                    return
            else:
                time.sleep(step)

_ABBREVIATIONS = frozenset({"dr.", "mr.", "mrs.", "ms.", "st.", "jr.", "sr.", "prof.", "e.g.", "i.e.", "etc.", "vs."})
_BOUNDARY_RE = re.compile(r"([.!?]+(?:\s+|$)|\n+)")


class SentenceChunker:
    """Incrementally emit complete speakable sentences while respecting abbreviations/decimals."""

    def __init__(self, *, min_chars: int = 12, max_chars: int = 220):
        self.min_chars = int(min_chars)
        self.max_chars = int(max_chars)
        self._buffer = ""

    @staticmethod
    def _is_false_boundary(prefix: str, sep: str) -> bool:
        if "\n" in sep:
            return False
        stripped = prefix.rstrip()
        if not stripped.endswith("."):
            return False
        token = stripped.rsplit(None, 1)[-1].lower()
        if token in _ABBREVIATIONS:
            return True
        if len(token) >= 2 and token[-2].isdigit():
            # Avoid splitting decimals/versions like 3.14 or v1.0.
            return True
        return False

    def feed(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buffer += delta
        emitted: list[str] = []
        while True:
            split_at = self._find_split_point()
            if split_at is None:
                break
            chunk = self._buffer[:split_at].strip()
            self._buffer = self._buffer[split_at:].lstrip()
            if chunk:
                emitted.append(chunk)
        return emitted

    def _find_split_point(self) -> int | None:
        buf = self._buffer
        search_from = 0
        while True:
            match = _BOUNDARY_RE.search(buf, search_from)
            if match is None:
                break
            end = match.end()
            prefix = buf[: match.start() + 1]
            sep = match.group(1)
            # Wait for trailing whitespace after '.'/'!'/'?' unless buffer ends in newline,
            # so '3.14' or 'e.g.' split across deltas isn't cut prematurely.
            if "\n" not in sep and end == len(buf) and not sep.endswith((" ", "\t")):
                return None
            if self._is_false_boundary(prefix, sep) or len(prefix.strip()) < self.min_chars:
                search_from = end
                continue
            return end

        if len(buf) >= self.max_chars:
            window = buf[: self.max_chars]
            for punct in (", ", "; ", ": ", " "):
                pos = window.rfind(punct)
                if pos >= self.min_chars:
                    return pos + len(punct)
            return self.max_chars
        return None

    def flush(self) -> list[str]:
        tail = self._buffer.strip()
        self._buffer = ""
        return [tail] if tail else []


class StreamingSpeechPlayer:
    """Streams text deltas into a single TTS worker thread with immediate barge-in."""

    @staticmethod
    def speak_stream(
        deltas: Iterable[str],
        *,
        tts: TTSBackend,
        state: VoiceStateController,
        tracker: LatencyTracker | None = None,
        profile: LatencyProfile | None = None,
        amplitude: AmplitudeTracker | None = None,
    ) -> tuple[str, list[TTSResult], bool]:
        cfg = LatencyProfile() if profile is None else profile
        chunker = SentenceChunker(min_chars=cfg.min_sentence_chars, max_chars=cfg.max_sentence_chars)
        work_queue: queue.Queue[str | None] = queue.Queue()
        results: list[TTSResult] = []
        interrupted_flag = [False]
        full_parts: list[str] = []

        def worker() -> None:
            first_audio = False
            while True:
                item = work_queue.get()
                try:
                    if item is None:
                        return
                    if state.barge_in_event.is_set():
                        interrupted_flag[0] = True
                        if amplitude is not None:
                            amplitude.reset()
                        continue
                    if not first_audio:
                        first_audio = True
                        state.set_state("speaking")
                        if tracker is not None:
                            tracker.mark_first_audio()
                    pulse_stop = threading.Event()
                    pulse_thread = None
                    if amplitude is not None:
                        amplitude.set_level(0.52, speaking=True)

                        def _pulse_cadence(sentence: str, stop_ev: threading.Event) -> None:
                            vowels = sum(1 for ch in sentence.lower() if ch in "aeiouy")
                            density = min(1.0, max(0.25, vowels / max(1, len(sentence)) * 2.1))
                            tick = 0
                            while not stop_ev.is_set() and not state.barge_in_event.is_set():
                                wave = 0.25 + 0.65 * density * (0.5 + 0.5 * math.sin(tick * 0.85))
                                amplitude.set_level(wave, speaking=True)
                                tick += 1
                                if stop_ev.wait(1.0 / amplitude.hz):
                                    break

                        pulse_thread = threading.Thread(
                            target=_pulse_cadence,
                            args=(item, pulse_stop),
                            name="jarvis-tts-amp",
                            daemon=True,
                        )
                        pulse_thread.start()
                    try:
                        res = tts.speak(item, stop_event=state.barge_in_event)
                    finally:
                        pulse_stop.set()
                        if pulse_thread is not None:
                            pulse_thread.join(timeout=0.5)
                        if amplitude is not None and state.barge_in_event.is_set():
                            amplitude.reset()
                    results.append(res)
                    if res.interrupted or state.barge_in_event.is_set():
                        interrupted_flag[0] = True
                finally:
                    work_queue.task_done()

        thread = threading.Thread(target=worker, name="jarvis-tts-stream", daemon=True)
        thread.start()
        saw_token = False
        saw_sentence = False
        try:
            for delta in deltas:
                if state.barge_in_event.is_set():
                    interrupted_flag[0] = True
                    break
                if not delta:
                    continue
                if not saw_token:
                    saw_token = True
                    if tracker is not None:
                        tracker.mark_first_token()
                full_parts.append(delta)
                for sentence in chunker.feed(delta):
                    if state.barge_in_event.is_set():
                        interrupted_flag[0] = True
                        break
                    if not saw_sentence:
                        saw_sentence = True
                        if tracker is not None:
                            tracker.mark_first_sentence()
                    work_queue.put(sentence)
            if not state.barge_in_event.is_set():
                for sentence in chunker.flush():
                    if not saw_sentence:
                        saw_sentence = True
                        if tracker is not None:
                            tracker.mark_first_sentence()
                    work_queue.put(sentence)
            else:
                interrupted_flag[0] = True
        finally:
            if state.barge_in_event.is_set():
                while True:
                    try:
                        pending = work_queue.get_nowait()
                        work_queue.task_done()
                        if pending is None:
                            break
                    except queue.Empty:
                        break
            work_queue.put(None)
            thread.join(timeout=15.0)
            if amplitude is not None:
                amplitude.reset()
        return "".join(full_parts).strip(), results, interrupted_flag[0] or state.barge_in_event.is_set()
