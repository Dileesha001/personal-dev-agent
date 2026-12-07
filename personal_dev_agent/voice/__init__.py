"""Local JARVIS voice service package (Python 3.12 voice venv + stdlib core bridge)."""
from personal_dev_agent.voice.service import (
    CoreBridgeClient, VoiceHTTPServer, VoicePipeline, create_default_voice_server,
)
from personal_dev_agent.voice.state import (
    ConsoleMicIndicator, LatencyMetrics, LatencyProfile, LatencyTracker,
    MicState, VoicePolicyError, VoiceStateController,
)
from personal_dev_agent.voice.streaming import SentenceChunker, StreamingSpeechPlayer
from personal_dev_agent.voice.stt import (
    CallableSTT, FasterWhisperSTT, STTBackend, STTUnavailableError, TranscriptionResult,
)
from personal_dev_agent.voice.trigger import (
    PushToTalkHotkey, VoiceActivityDetector, WakeWordDetector, parse_hotkey,
)
from personal_dev_agent.voice.tts import (
    FallbackTTS, PiperTTS, TTSBackend, TTSResult, TTSUnavailableError, WindowsSAPITTS,
)

__all__ = [
    "CallableSTT",
    "ConsoleMicIndicator",
    "CoreBridgeClient",
    "FallbackTTS",
    "FasterWhisperSTT",
    "LatencyMetrics",
    "LatencyProfile",
    "LatencyTracker",
    "MicState",
    "PiperTTS",
    "PushToTalkHotkey",
    "STTBackend",
    "STTUnavailableError",
    "SentenceChunker",
    "StreamingSpeechPlayer",
    "TTSBackend",
    "TTSResult",
    "TTSUnavailableError",
    "TranscriptionResult",
    "VoiceActivityDetector",
    "VoiceHTTPServer",
    "VoicePipeline",
    "VoicePolicyError",
    "VoiceStateController",
    "WakeWordDetector",
    "WindowsSAPITTS",
    "create_default_voice_server",
    "parse_hotkey",
]
