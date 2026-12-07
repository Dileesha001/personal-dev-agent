"""Speech-to-text backends (faster-whisper lazy loader + callable wrapper)."""
from dataclasses import dataclass
import io
import time
from typing import Protocol, runtime_checkable
import wave

MAX_AUDIO_BYTES = 2 * 1024 * 1024


class STTUnavailableError(RuntimeError):
    """Raised when the configured local STT backend is unavailable."""


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    language: str
    duration_seconds: float
    elapsed_ms: float
    engine: str


@runtime_checkable
class STTBackend(Protocol):
    def transcribe(self, audio_pcm: bytes, *, sample_rate: int = 16000) -> TranscriptionResult: ...


def _pcm_to_input(audio_pcm: bytes, sample_rate: int):
    try:
        import numpy as np

        return np.frombuffer(audio_pcm, dtype=np.int16).astype(np.float32) / 32768.0
    except ImportError:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(audio_pcm)
        buf.seek(0)
        return buf


class FasterWhisperSTT:
    """Lazy-imported faster-whisper STT configured for low-latency local inference."""

    def __init__(
        self,
        *,
        model_size: str = "base.en",
        device: str = "auto",
        compute_type: str = "int8",
        beam_size: int = 1,
        vad_filter: bool = True,
        language: str = "en",
    ):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.beam_size = int(beam_size)
        self.vad_filter = bool(vad_filter)
        self.language = language
        self._model = None

    def preload(self):
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
        except ImportError as error:
            raise STTUnavailableError(
                "faster-whisper is not installed; install requirements-voice.txt in .venv-voice"
            ) from error
        self._model = WhisperModel(
            self.model_size,
            device=self.device,
            compute_type=self.compute_type,
        )
        return self._model

    def transcribe(self, audio_pcm: bytes, *, sample_rate: int = 16000) -> TranscriptionResult:
        if not isinstance(audio_pcm, (bytes, bytearray)) or not audio_pcm:
            raise ValueError("Audio PCM buffer must be non-empty bytes")
        if len(audio_pcm) > MAX_AUDIO_BYTES or len(audio_pcm) % 2 != 0:
            raise ValueError("Audio PCM buffer must be valid bounded 16-bit mono PCM")
        if type(sample_rate) is not int or not 8000 <= sample_rate <= 48000:
            raise ValueError("Sample rate must be between 8000 and 48000 Hz")
        started = time.monotonic()
        model = self.preload()
        audio_input = _pcm_to_input(bytes(audio_pcm), sample_rate)
        segments, info = model.transcribe(
            audio_input,
            beam_size=self.beam_size,
            vad_filter=self.vad_filter,
            language=self.language,
        )
        parts = [seg.text.strip() for seg in segments if getattr(seg, "text", "").strip()]
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        duration = round((len(audio_pcm) / 2) / sample_rate, 3)
        detected_lang = getattr(info, "language", self.language) or self.language
        return TranscriptionResult(
            text=" ".join(parts).strip(),
            language=str(detected_lang),
            duration_seconds=duration,
            elapsed_ms=elapsed_ms,
            engine="faster-whisper",
        )


class CallableSTT:
    """Adapter wrapping a plain transcription callable as an STTBackend."""

    def __init__(self, fn, *, engine: str = "custom"):
        self._fn = fn
        self.engine = engine

    def transcribe(self, audio_pcm: bytes, *, sample_rate: int = 16000) -> TranscriptionResult:
        started = time.monotonic()
        result = self._fn(audio_pcm, sample_rate)
        if isinstance(result, TranscriptionResult):
            return result
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        duration = round((len(audio_pcm) / 2) / max(1, sample_rate), 3)
        return TranscriptionResult(
            text=str(result).strip(),
            language="en",
            duration_seconds=duration,
            elapsed_ms=elapsed_ms,
            engine=self.engine,
        )
