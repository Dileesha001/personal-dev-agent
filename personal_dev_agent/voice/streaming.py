"""Sentence-by-sentence streaming speech chunker and background TTS player."""
from collections.abc import Iterable
import queue
import re
import threading

from personal_dev_agent.voice.state import LatencyProfile, LatencyTracker, VoiceStateController
from personal_dev_agent.voice.tts import TTSBackend, TTSResult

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
                        continue
                    if not first_audio:
                        first_audio = True
                        state.set_state("speaking")
                        if tracker is not None:
                            tracker.mark_first_audio()
                    res = tts.speak(item, stop_event=state.barge_in_event)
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
        return "".join(full_parts).strip(), results, interrupted_flag[0] or state.barge_in_event.is_set()
