"""Bounded local Ollama chat adapter. No remote hosts or paid APIs."""
from collections.abc import Callable, Iterator
from dataclasses import dataclass
import http.client
import json
import re
import socket
import time
from urllib.parse import urlsplit

from personal_dev_agent.adapters.models.contract import (
    ContractError, FinalAnswer, ModelRequest, ModelResponse, ProviderError,
    TokenUsage, ToolCall, json_object,
)
from personal_dev_agent.adapters.models.mock import MockModel

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "deepseek-v4-pro:latest"
MAX_BYTES = 262_144
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)


def _reject_constant(_value):
    raise ValueError


def _identifier(value) -> bool:
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def _valid_model_name(model: str) -> bool:
    return (isinstance(model, str) and bool(model.strip()) and len(model) <= 128
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in model))


def bounded_json(value, code: str) -> str:
    """Bound serialization in UTF-8 bytes and reject non-finite numbers."""
    try:
        parts, size = [], 0
        for part in json.JSONEncoder(allow_nan=False, ensure_ascii=False).iterencode(value):
            size += len(part.encode("utf-8"))
            if size > MAX_BYTES:
                raise ValueError
            parts.append(part)
        return "".join(parts)
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise ProviderError(code) from None


def validate_ollama_url(url: str) -> tuple[str, int, str]:
    """Require an exact local loopback HTTP origin without credentials or paths."""
    if (not isinstance(url, str) or not url or len(url) > 256
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url)):
        raise ProviderError("invalid_request")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ProviderError("invalid_request") from None
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}
            or port is None or not 1 <= port <= 65535
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ProviderError("invalid_request")
    return parsed.hostname, port, f"http://{parsed.hostname}:{port}"


@dataclass(frozen=True)
class StreamChunk:
    delta: str
    done: bool = False
    response: ModelResponse | None = None


def encode_request(request: ModelRequest, *, model: str = DEFAULT_MODEL,
                   think: bool = False, stream: bool = False) -> dict:
    if (not isinstance(request, ModelRequest) or not _valid_model_name(model)
            or type(think) is not bool or type(stream) is not bool):
        raise ProviderError("invalid_request")
    messages = []
    seen_non_system = False
    call_names: dict[str, str] = {}
    for message in request.messages:
        if message.role == "system":
            if seen_non_system:
                raise ProviderError("invalid_request")
            messages.append({"role": "system", "content": message.content})
            continue
        seen_non_system = True
        if message.role == "tool":
            if not _identifier(message.call_id) or message.call_id not in call_names:
                raise ProviderError("invalid_request")
            messages.append({
                "role": "tool",
                "content": message.content,
                "tool_call_id": message.call_id,
                "tool_name": call_names[message.call_id],
            })
            continue
        entry: dict = {"role": message.role, "content": message.content}
        if message.tool_calls:
            encoded_calls = []
            for call in message.tool_calls:
                if not _identifier(call.call_id) or not _identifier(call.name):
                    raise ProviderError("invalid_request")
                call_names[call.call_id] = call.name
                encoded_calls.append({
                    "id": call.call_id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                })
            entry["tool_calls"] = encoded_calls
        messages.append(entry)
    if not messages or all(item["role"] == "system" for item in messages):
        raise ProviderError("invalid_request")
    payload: dict = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "think": think,
        "options": {"num_predict": request.max_output_tokens},
    }
    if request.tools:
        if len(request.tools) > 32:
            raise ProviderError("invalid_request")
        tools = []
        for tool in request.tools:
            if not _identifier(tool.name) or tool.parameters.get("type") != "object":
                raise ProviderError("invalid_request")
            tools.append({
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            })
        payload["tools"] = tools
    bounded_json(payload, "invalid_request")
    return payload


def _token_count(raw: dict, key: str) -> int:
    if key not in raw or raw[key] is None:
        return 0
    value = raw[key]
    if type(value) is not int or value < 0:
        raise ValueError
    return value


def decode_response(raw: dict, request: ModelRequest) -> ModelResponse:
    try:
        if not isinstance(raw, dict):
            raise ValueError
        bounded_json(raw, "invalid_response")
        if raw.get("done") is not True:
            raise ValueError
        message = raw["message"]
        if not isinstance(message, dict) or message.get("role") != "assistant":
            raise ValueError
        usage = TokenUsage(
            _token_count(raw, "prompt_eval_count"),
            _token_count(raw, "eval_count"),
            "local",
        )
        content = message.get("content", "")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise ValueError
        done_reason = raw.get("done_reason")
        if done_reason is None:
            done_reason = "stop"
        elif not isinstance(done_reason, str):
            raise ValueError
        elif not done_reason:
            done_reason = "stop"
        incomplete = done_reason == "length"
        over_limit = usage.output_tokens is not None and usage.output_tokens > request.max_output_tokens
        raw_calls = message.get("tool_calls")
        if raw_calls is None:
            raw_calls = []
        if not isinstance(raw_calls, list) or len(raw_calls) > 32:
            raise ValueError
        if raw_calls and not request.tools:
            raise ValueError
        calls = []
        if not (incomplete or over_limit):
            used_ids = {call.call_id for msg in request.messages for call in msg.tool_calls}
            synth_index = 1
            for item in raw_calls:
                if not isinstance(item, dict):
                    raise ValueError
                func = item.get("function")
                if not isinstance(func, dict):
                    raise ValueError
                name = func.get("name")
                if not _identifier(name):
                    raise ValueError
                args = func.get("arguments")
                if isinstance(args, dict):
                    args_json = bounded_json(args, "invalid_response")
                elif isinstance(args, str):
                    args_json = bounded_json(json_object(args), "invalid_response")
                else:
                    raise ValueError
                raw_id = item.get("id")
                if isinstance(raw_id, str) and raw_id != "":
                    if not _identifier(raw_id) or raw_id in used_ids:
                        raise ValueError
                    call_id = raw_id
                elif raw_id is None or raw_id == "":
                    while f"ollama_call_{synth_index}" in used_ids:
                        synth_index += 1
                    call_id = f"ollama_call_{synth_index}"
                    synth_index += 1
                else:
                    raise ValueError
                used_ids.add(call_id)
                calls.append(ToolCall(call_id, name, args_json))
        if incomplete or over_limit:
            return ModelResponse(
                "incomplete",
                usage,
                "local",
                answer=FinalAnswer(content) if content.strip() else None,
            )
        if calls:
            return ModelResponse("tool_calls", usage, "local", tool_calls=tuple(calls))
        if content.strip():
            return ModelResponse("completed", usage, "local", answer=FinalAnswer(content))
        raise ValueError
    except ProviderError:
        raise
    except (ContractError, ValueError, TypeError, KeyError, RecursionError):
        raise ProviderError("invalid_response") from None


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ProviderError("timeout")
    return remaining


class OllamaModel:
    """Local Ollama /api/chat adapter with optional streaming and mock fallback."""

    def __init__(
        self,
        *,
        url: str = DEFAULT_URL,
        model: str = DEFAULT_MODEL,
        think: bool = False,
        fallback_to_mock: bool = True,
        stream_responses: bool = False,
    ):
        host, port, normalized_url = validate_ollama_url(url)
        if not _valid_model_name(model) or type(think) is not bool:
            raise ProviderError("invalid_request")
        self._host = host
        self._port = port
        self.url = normalized_url
        self.model = model
        self.think = think
        self.fallback_to_mock = bool(fallback_to_mock)
        self.stream_responses = bool(stream_responses)

    @classmethod
    def from_settings(
        cls,
        settings,
        *,
        fallback_to_mock: bool = True,
        stream_responses: bool = False,
    ) -> "OllamaModel":
        model = settings.model_name if settings.model_provider == "ollama" else settings.jarvis_ollama_model
        return cls(
            url=settings.jarvis_ollama_url,
            model=model,
            think=settings.jarvis_ollama_think,
            fallback_to_mock=fallback_to_mock,
            stream_responses=stream_responses,
        )

    def _open_chat_response(self, payload: dict, deadline: float):
        body = bounded_json(payload, "invalid_request").encode("utf-8")
        connection = http.client.HTTPConnection(self._host, self._port, timeout=_remaining(deadline))
        try:
            connection.request(
                "POST",
                "/api/chat",
                body=body,
                headers={"Content-Type": "application/json", "Accept": "application/x-ndjson, application/json"},
            )
            if connection.sock is not None:
                connection.sock.settimeout(_remaining(deadline))
            response = connection.getresponse()
        except TimeoutError:
            connection.close()
            raise ProviderError("timeout") from None
        except (ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError, socket.gaierror, OSError):
            connection.close()
            return None, None
        except http.client.HTTPException:
            connection.close()
            raise ProviderError("invalid_response") from None
        if response.status == 400:
            connection.close()
            raise ProviderError("invalid_request")
        if response.status != 200:
            connection.close()
            raise ProviderError("unavailable")
        return connection, response

    def _fallback(self, request: ModelRequest) -> ModelResponse:
        if not self.fallback_to_mock:
            raise ProviderError("unavailable")
        return MockModel().respond(request)

    def stream(self, request: ModelRequest) -> Iterator[StreamChunk]:
        payload = encode_request(request, model=self.model, think=self.think, stream=True)
        deadline = time.monotonic() + request.timeout_seconds
        connection, response = self._open_chat_response(payload, deadline)
        if response is None:
            fallback = self._fallback(request)
            text = fallback.answer.text if fallback.answer is not None else ""
            if text:
                yield StreamChunk(delta=text, done=False)
            yield StreamChunk(delta="", done=True, response=fallback)
            return
        total_bytes = 0
        content_parts: list[str] = []
        tool_calls: list = []
        done_reason = None
        prompt_eval_count = None
        eval_count = None
        try:
            while True:
                remaining = _remaining(deadline)
                if connection.sock is not None:
                    connection.sock.settimeout(remaining)
                limit = MAX_BYTES - total_bytes + 1
                line = response.readline(limit)
                if not line:
                    raise ProviderError("incomplete")
                total_bytes += len(line)
                if total_bytes > MAX_BYTES:
                    raise ProviderError("invalid_response")
                text = line.decode("utf-8", errors="strict").strip()
                if not text:
                    continue
                chunk = json.loads(text, parse_constant=_reject_constant)
                if not isinstance(chunk, dict):
                    raise ProviderError("invalid_response")
                if "error" in chunk:
                    raise ProviderError("unavailable")
                message = chunk.get("message")
                if message is not None:
                    if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
                        raise ProviderError("invalid_response")
                    piece = message.get("content", "")
                    if piece is None:
                        piece = ""
                    if not isinstance(piece, str):
                        raise ProviderError("invalid_response")
                    if piece:
                        content_parts.append(piece)
                        yield StreamChunk(delta=piece, done=False)
                    chunk_calls = message.get("tool_calls")
                    if chunk_calls is not None:
                        if not isinstance(chunk_calls, list) or len(tool_calls) + len(chunk_calls) > 32:
                            raise ProviderError("invalid_response")
                        tool_calls.extend(chunk_calls)
                elif not chunk.get("done"):
                    raise ProviderError("invalid_response")
                if "done_reason" in chunk and chunk["done_reason"] is not None:
                    if not isinstance(chunk["done_reason"], str):
                        raise ProviderError("invalid_response")
                    done_reason = chunk["done_reason"]
                if "prompt_eval_count" in chunk:
                    prompt_eval_count = chunk["prompt_eval_count"]
                if "eval_count" in chunk:
                    eval_count = chunk["eval_count"]
                if chunk.get("done") is True:
                    assembled: dict = {
                        "done": True,
                        "done_reason": done_reason if done_reason is not None else "stop",
                        "message": {"role": "assistant", "content": "".join(content_parts)},
                    }
                    if tool_calls:
                        assembled["message"]["tool_calls"] = tool_calls
                    if prompt_eval_count is not None:
                        assembled["prompt_eval_count"] = prompt_eval_count
                    if eval_count is not None:
                        assembled["eval_count"] = eval_count
                    final = decode_response(assembled, request)
                    yield StreamChunk(delta="", done=True, response=final)
                    return
        except ProviderError:
            raise
        except TimeoutError:
            raise ProviderError("timeout") from None
        except (http.client.IncompleteRead, OSError):
            raise ProviderError("incomplete") from None
        except (ValueError, UnicodeError, RecursionError):
            raise ProviderError("invalid_response") from None
        finally:
            connection.close()

    def respond(
        self,
        request: ModelRequest,
        *,
        on_chunk: Callable[[str], None] | None = None,
    ) -> ModelResponse:
        if on_chunk is not None or self.stream_responses:
            final = None
            for chunk in self.stream(request):
                if chunk.delta and on_chunk is not None:
                    on_chunk(chunk.delta)
                if chunk.done:
                    final = chunk.response
            if final is None:
                raise ProviderError("incomplete")
            return final
        payload = encode_request(request, model=self.model, think=self.think, stream=False)
        deadline = time.monotonic() + request.timeout_seconds
        connection, response = self._open_chat_response(payload, deadline)
        if response is None:
            return self._fallback(request)
        try:
            if connection.sock is not None:
                connection.sock.settimeout(_remaining(deadline))
            raw_bytes = response.read(MAX_BYTES + 1)
            if len(raw_bytes) > MAX_BYTES:
                raise ProviderError("invalid_response")
            raw = json.loads(raw_bytes.decode("utf-8", errors="strict"), parse_constant=_reject_constant)
        except ProviderError:
            raise
        except TimeoutError:
            raise ProviderError("timeout") from None
        except (http.client.HTTPException, OSError):
            raise ProviderError("incomplete") from None
        except (ValueError, UnicodeError, RecursionError):
            raise ProviderError("invalid_response") from None
        finally:
            connection.close()
        return decode_response(raw, request)
