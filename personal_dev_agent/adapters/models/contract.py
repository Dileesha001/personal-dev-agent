"""Provider-neutral messages and results; no transport or tool execution here."""
from dataclasses import dataclass
import json
from typing import Literal, Protocol, runtime_checkable


class ContractError(ValueError):
    """Invalid normalized data; diagnostics never echo supplied content."""


_ERRORS = {
    "disabled": "Model provider is disabled",
    "authentication": "Model provider authentication failed",
    "timeout": "Model provider timed out",
    "rate_limit": "Model provider rate limit reached",
    "unavailable": "Model provider is unavailable",
    "invalid_request": "Model request is invalid",
    "invalid_response": "Model provider returned an invalid response",
    "incomplete": "Model response is incomplete",
}


class ProviderError(ValueError):
    """Safe error code, not a provider's raw exception/body or credentials."""

    def __init__(self, code: str):
        self.code = code if isinstance(code, str) and code in _ERRORS else "unavailable"
        self.retryable = self.code in {"timeout", "rate_limit", "unavailable"}
        super().__init__(_ERRORS[self.code])


def _text(value, *, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ContractError("Expected text with valid content")


def _tuple(value, item_type):
    if not isinstance(value, tuple) or any(not isinstance(item, item_type) for item in value):
        raise ContractError("Expected an immutable sequence of contract objects")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _constant(_value):
    raise ValueError


def json_object(value: str) -> dict:
    """Strict, bounded JSON object; reject duplicate keys and non-finite numbers."""
    if not isinstance(value, str) or len(value) > 65_536:
        raise ContractError("Expected a bounded JSON object")
    try:
        result = json.loads(value, object_pairs_hook=_pairs, parse_constant=_constant)
        if not isinstance(result, dict):
            raise ValueError
        # Also reject numeric overflow such as 1e999.
        json.dumps(result, allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        raise ContractError("Expected a valid JSON object") from None
    return result


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments_json: str

    def __post_init__(self):
        _text(self.call_id)
        _text(self.name)
        json_object(self.arguments_json)

    @property
    def arguments(self) -> dict:
        # Return a fresh object: consumers cannot mutate recorded model output.
        return json_object(self.arguments_json)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters_json: str

    def __post_init__(self):
        _text(self.name)
        _text(self.description)
        json_object(self.parameters_json)

    @property
    def parameters(self) -> dict:
        return json_object(self.parameters_json)


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    call_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.role, str) or self.role not in {"system", "user", "assistant", "tool"}:
            raise ContractError("Unsupported message role")
        _text(self.content, empty=True)
        _tuple(self.tool_calls, ToolCall)
        if self.role == "tool":
            _text(self.call_id)
            json_object(self.content)
            if self.tool_calls:
                raise ContractError("Tool results cannot contain tool calls")
        else:
            if self.call_id is not None or (self.tool_calls and self.role != "assistant"):
                raise ContractError("Invalid tool-call message fields")
            if not self.content.strip() and not self.tool_calls:
                raise ContractError("Message must have content or tool calls")


@dataclass(frozen=True)
class ModelRequest:
    messages: tuple[Message, ...]
    tools: tuple[ToolDefinition, ...] = ()
    max_output_tokens: int = 1_024
    timeout_seconds: int = 30

    def __post_init__(self):
        _tuple(self.messages, Message)
        _tuple(self.tools, ToolDefinition)
        if not self.messages or self.messages[-1].role not in {"user", "tool"}:
            raise ContractError("Request must end with user input or tool results")
        if len({tool.name for tool in self.tools}) != len(self.tools):
            raise ContractError("Duplicate tool definitions")
        if (type(self.max_output_tokens) is not int or not 1 <= self.max_output_tokens <= 8192
                or type(self.timeout_seconds) is not int or not 1 <= self.timeout_seconds <= 300):
            raise ContractError("Invalid request output limit or timeout")
        seen, pending = set(), set()
        for message in self.messages:
            if message.role == "tool":
                if message.call_id not in pending:
                    raise ContractError("Tool result has no unanswered call")
                pending.remove(message.call_id)
            else:
                if pending:
                    raise ContractError("Tool results are missing before the next message")
                for call in message.tool_calls:
                    if call.call_id in seen:
                        raise ContractError("Duplicate tool call ID")
                    seen.add(call.call_id)
                    pending.add(call.call_id)
        if pending:
            raise ContractError("Tool results are missing")


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    source: Literal["reported", "estimated", "simulated", "local", "unknown"] = "unknown"

    def __post_init__(self):
        if not isinstance(self.source, str) or self.source not in {"reported", "estimated", "simulated", "local", "unknown"}:
            raise ContractError("Invalid token usage source")
        counts = (self.input_tokens, self.output_tokens)
        if any(value is not None and (type(value) is not int or value < 0) for value in counts):
            raise ContractError("Invalid token usage counts")
        if (self.source == "unknown") != all(value is None for value in counts):
            raise ContractError("Unknown usage must be distinguished from measured usage")
        if self.source != "unknown" and any(value is None for value in counts):
            raise ContractError("Token usage must include both counts")

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class FinalAnswer:
    text: str
    completed: tuple[str, ...] = ()
    planned: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()

    def __post_init__(self):
        _text(self.text)
        for entries in (self.completed, self.planned, self.questions):
            _tuple(entries, str)
            for entry in entries:
                _text(entry)


@dataclass(frozen=True)
class ModelResponse:
    status: Literal["completed", "tool_calls", "incomplete"]
    usage: TokenUsage
    mode: Literal["simulation", "local", "live"]
    answer: FinalAnswer | None = None
    tool_calls: tuple[ToolCall, ...] = ()

    def __post_init__(self):
        _tuple(self.tool_calls, ToolCall)
        if (not isinstance(self.usage, TokenUsage) or not isinstance(self.mode, str)
                or self.mode not in {"simulation", "local", "live"}):
            raise ContractError("Invalid response usage or execution mode")
        if self.mode in {"live", "local"} and self.usage.source == "simulated":
            raise ContractError("Live or local responses cannot report simulated usage")
        if self.answer is not None and not isinstance(self.answer, FinalAnswer):
            raise ContractError("Invalid final answer")
        if self.status == "completed":
            if self.answer is None or self.tool_calls:
                raise ContractError("Completed responses require an answer and no calls")
        elif self.status == "tool_calls":
            if self.answer is not None or not self.tool_calls:
                raise ContractError("Tool responses require calls and no final answer")
        elif self.status == "incomplete":
            if self.tool_calls:
                raise ContractError("Incomplete responses cannot propose executable calls")
        else:
            raise ContractError("Unsupported response status")
        if len({call.call_id for call in self.tool_calls}) != len(self.tool_calls):
            raise ContractError("Duplicate response call IDs")


@runtime_checkable
class ModelAdapter(Protocol):
    def respond(self, request: ModelRequest) -> ModelResponse: ...


def call_model(provider: ModelAdapter, request: ModelRequest) -> ModelResponse:
    """One provider call, safe failure mapping, no automatic retry or execution.

    timeout_seconds is a transport obligation, not a Python thread interrupter.
    Live adapters must implement their own bounded transport in T20.
    """
    if not isinstance(request, ModelRequest):
        raise ProviderError("invalid_request")
    try:
        result = provider.respond(request)
        if not isinstance(result, ModelResponse):
            raise ProviderError("invalid_response")
        return result
    except ProviderError:
        raise
    except ContractError:
        raise ProviderError("invalid_response") from None
    except TimeoutError:
        raise ProviderError("timeout") from None
    except Exception:
        raise ProviderError("unavailable") from None
