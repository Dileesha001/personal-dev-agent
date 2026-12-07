"""Local TTS backends: Piper neural TTS with Windows SAPI fallback and barge-in."""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from typing import Protocol, runtime_checkable

_SAPI_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "$t = [Console]::In.ReadToEnd(); "
    "if ($t) { $s.Speak($t) }"
)


class TTSUnavailableError(RuntimeError):
    """Raised when a TTS backend cannot run."""


@dataclass(frozen=True)
class TTSResult:
    text: str
    engine: str
    elapsed_ms: float
    interrupted: bool = False


@runtime_checkable
class TTSBackend(Protocol):
    def is_available(self) -> bool: ...
    def speak(self, text: str, *, stop_event: threading.Event | None = None) -> TTSResult: ...


def _play_pcm_chunks(pcm_bytes: bytes, *, sample_rate: int, stop_event: threading.Event | None) -> bool:
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as error:
        raise TTSUnavailableError("sounddevice/numpy unavailable for Piper playback") from error
    samples = np.frombuffer(pcm_bytes, dtype=np.int16)
    chunk_frames = max(1, int(sample_rate * 0.04))
    with sd.OutputStream(samplerate=sample_rate, channels=1, dtype="int16") as stream:
        for offset in range(0, len(samples), chunk_frames):
            if stop_event is not None and stop_event.is_set():
                return True
            stream.write(samples[offset: offset + chunk_frames])
    return False


class PiperTTS:
    """Offline neural TTS via Piper CLI, playing audio in barge-in-interruptible chunks."""

    def __init__(
        self,
        *,
        model_path: Path | None = None,
        piper_executable: str = "piper",
        sample_rate: int = 22050,
        synthesize_fn=None,
        play_chunk_fn=None,
    ):
        self.model_path = None if model_path is None else Path(model_path)
        self.piper_executable = piper_executable
        self.sample_rate = int(sample_rate)
        self._synthesize_fn = synthesize_fn
        self._play_chunk_fn = play_chunk_fn

    def is_available(self) -> bool:
        if self._synthesize_fn is not None:
            return True
        if self.model_path is None or not self.model_path.is_file():
            return False
        return shutil.which(self.piper_executable) is not None

    def _synthesize(self, text: str) -> bytes:
        if self._synthesize_fn is not None:
            return self._synthesize_fn(text)
        if not self.is_available():
            raise TTSUnavailableError("Piper model or binary is not available")
        completed = subprocess.run(
            [self.piper_executable, "--model", str(self.model_path), "--output-raw"],
            input=text.encode("utf-8"),
            shell=False,
            capture_output=True,
            timeout=20,
        )
        if completed.returncode != 0 or not completed.stdout:
            raise TTSUnavailableError("Piper synthesis failed")
        return completed.stdout

    def speak(self, text: str, *, stop_event: threading.Event | None = None) -> TTSResult:
        started = time.monotonic()
        cleaned = (text or "").strip()
        if not cleaned:
            return TTSResult("", "piper", 0.0, interrupted=False)
        if stop_event is not None and stop_event.is_set():
            return TTSResult(cleaned, "piper", 0.0, interrupted=True)
        pcm = self._synthesize(cleaned)
        if stop_event is not None and stop_event.is_set():
            return TTSResult(cleaned, "piper", round((time.monotonic() - started) * 1000.0, 2), interrupted=True)
        if self._play_chunk_fn is not None:
            chunk_bytes = max(2, int(self.sample_rate * 0.04) * 2)
            interrupted = False
            for offset in range(0, len(pcm), chunk_bytes):
                if stop_event is not None and stop_event.is_set():
                    interrupted = True
                    break
                self._play_chunk_fn(pcm[offset: offset + chunk_bytes], self.sample_rate)
        else:
            interrupted = _play_pcm_chunks(pcm, sample_rate=self.sample_rate, stop_event=stop_event)
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return TTSResult(cleaned, "piper", elapsed_ms, interrupted=interrupted)


class WindowsSAPITTS:
    """Windows System.Speech fallback piping text via stdin (never interpolated)."""

    def __init__(self, *, runner_fn=None):
        self._runner_fn = runner_fn

    def is_available(self) -> bool:
        return self._runner_fn is not None or os.name == "nt"

    def speak(self, text: str, *, stop_event: threading.Event | None = None) -> TTSResult:
        started = time.monotonic()
        cleaned = (text or "").strip()
        if not cleaned:
            return TTSResult("", "windows-sapi", 0.0, interrupted=False)
        if stop_event is not None and stop_event.is_set():
            return TTSResult(cleaned, "windows-sapi", 0.0, interrupted=True)
        if self._runner_fn is not None:
            interrupted = bool(self._runner_fn(cleaned, stop_event))
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            return TTSResult(cleaned, "windows-sapi", elapsed_ms, interrupted=interrupted)
        if os.name != "nt":
            raise TTSUnavailableError("Windows SAPI is only available on Windows")
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SAPI_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
        )
        assert proc.stdin is not None
        try:
            proc.stdin.write(cleaned.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass
        interrupted = False
        while proc.poll() is None:
            if stop_event is not None and stop_event.is_set():
                interrupted = True
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break
            time.sleep(0.025)
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return TTSResult(cleaned, "windows-sapi", elapsed_ms, interrupted=interrupted)


class FallbackTTS:
    """Use primary TTS when available; automatically fall back on unavailability/error."""

    def __init__(self, primary: TTSBackend, fallback: TTSBackend):
        self.primary = primary
        self.fallback = fallback

    def is_available(self) -> bool:
        return self.primary.is_available() or self.fallback.is_available()

    def speak(self, text: str, *, stop_event: threading.Event | None = None) -> TTSResult:
        if self.primary.is_available():
            try:
                return self.primary.speak(text, stop_event=stop_event)
            except (TTSUnavailableError, OSError):
                pass
        return self.fallback.speak(text, stop_event=stop_event)
