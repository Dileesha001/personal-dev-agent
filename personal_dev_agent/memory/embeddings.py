"""Local Ollama embedding client and pure-Python cosine similarity."""
from collections.abc import Sequence
import http.client
import json
import math
import socket
import time

from personal_dev_agent.adapters.models.contract import ProviderError
from personal_dev_agent.adapters.models.ollama import DEFAULT_URL, validate_ollama_url

DEFAULT_EMBED_MODEL = "nomic-embed-text"
MAX_EMBED_BYTES = 262_144
MAX_EMBED_DIM = 8192


class EmbeddingError(RuntimeError):
    """Safe error raised when local embedding generation fails."""


def _reject_constant(_value):
    raise ValueError


def _valid_model(model: str) -> bool:
    return (isinstance(model, str) and bool(model.strip()) and len(model) <= 128
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in model))


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity; returns 0.0 on empty, mismatched, or zero vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        fa = float(a)
        fb = float(b)
        dot += fa * fb
        norm_a += fa * fa
        norm_b += fb * fb
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


class OllamaEmbedder:
    """Bounded loopback HTTP client for Ollama /api/embed (with /api/embeddings fallback)."""

    def __init__(
        self,
        *,
        url: str = DEFAULT_URL,
        model: str = DEFAULT_EMBED_MODEL,
        timeout_seconds: float = 5.0,
        fallback_none: bool = True,
    ):
        try:
            host, port, normalized_url = validate_ollama_url(url)
        except ProviderError:
            raise EmbeddingError("Invalid local Ollama URL") from None
        if not _valid_model(model):
            raise EmbeddingError("Invalid local embedding model name")
        if type(timeout_seconds) not in (int, float) or not 0.5 <= float(timeout_seconds) <= 60.0:
            raise EmbeddingError("Invalid embedding timeout")
        self._host = host
        self._port = port
        self.url = normalized_url
        self.model = model
        self.timeout_seconds = float(timeout_seconds)
        self.fallback_none = bool(fallback_none)

    @classmethod
    def from_settings(
        cls,
        settings,
        *,
        timeout_seconds: float = 5.0,
        fallback_none: bool = True,
    ) -> "OllamaEmbedder":
        return cls(
            url=settings.jarvis_ollama_url,
            model=getattr(settings, "jarvis_embed_model", DEFAULT_EMBED_MODEL),
            timeout_seconds=timeout_seconds,
            fallback_none=fallback_none,
        )

    def _post_json(self, path: str, payload: dict, deadline: float) -> tuple[int, dict | None]:
        body = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_EMBED_BYTES:
            raise EmbeddingError("Embedding request exceeds size limit")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        connection = http.client.HTTPConnection(self._host, self._port, timeout=remaining)
        try:
            connection.request(
                "POST",
                path,
                body=body,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
            )
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError
            if connection.sock is not None:
                connection.sock.settimeout(rem)
            response = connection.getresponse()
            raw_bytes = response.read(MAX_EMBED_BYTES + 1)
            if len(raw_bytes) > MAX_EMBED_BYTES:
                raise EmbeddingError("Embedding response exceeds size limit")
            if response.status != 200:
                return response.status, None
            data = json.loads(raw_bytes.decode("utf-8", errors="strict"), parse_constant=_reject_constant)
            if not isinstance(data, dict):
                raise EmbeddingError("Invalid embedding response shape")
            return 200, data
        finally:
            connection.close()

    def _extract_vector(self, data: dict) -> list[float]:
        vec = None
        if isinstance(data.get("embeddings"), list) and data["embeddings"]:
            vec = data["embeddings"][0]
        elif isinstance(data.get("embedding"), list):
            vec = data["embedding"]
        if not isinstance(vec, list) or not 1 <= len(vec) <= MAX_EMBED_DIM:
            raise EmbeddingError("Invalid embedding vector")
        out: list[float] = []
        for item in vec:
            if type(item) not in (int, float) or not math.isfinite(float(item)):
                raise EmbeddingError("Invalid embedding element")
            out.append(float(item))
        return out

    def embed(self, text: str) -> list[float] | None:
        if not isinstance(text, str) or not text.strip():
            return None
        deadline = time.monotonic() + self.timeout_seconds
        try:
            status, data = self._post_json("/api/embed", {"model": self.model, "input": text}, deadline)
            if status == 404:
                status, data = self._post_json("/api/embeddings", {"model": self.model, "prompt": text}, deadline)
            if status != 200 or data is None:
                if self.fallback_none:
                    return None
                raise EmbeddingError(f"Embedding endpoint returned HTTP {status}")
            return self._extract_vector(data)
        except EmbeddingError:
            raise
        except (TimeoutError, ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError,
                socket.gaierror, OSError, http.client.HTTPException):
            if self.fallback_none:
                return None
            raise EmbeddingError("Local embedding service unavailable") from None
        except (ValueError, UnicodeError, RecursionError):
            raise EmbeddingError("Invalid embedding payload") from None
