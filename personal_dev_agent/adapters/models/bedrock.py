"""Bounded Bedrock Converse adapter. No credentials are read on import."""
import json
import re

from personal_dev_agent.adapters.models.contract import (
    ContractError, FinalAnswer, ModelRequest, ModelResponse, ProviderError,
    TokenUsage, ToolCall,
)

MODEL_ID = "qwen.qwen3-coder-30b-a3b-v1:0"
REGION = "ap-southeast-2"
ACCOUNT_ID = "145305170734"
MAX_BYTES = 262_144
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)


def bounded_json(value, code):
    """Bound serialization in bytes, including non-ASCII data and SDK documents."""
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


def _identifier(value):
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def encode_request(request):
    if not isinstance(request, ModelRequest):
        raise ProviderError("invalid_request")
    # Prevent system messages in the middle of a transcript from being silently
    # promoted to a higher-priority leading instruction.
    system, messages = [], []
    seen_non_system = False
    for message in request.messages:
        if message.role == "system":
            if seen_non_system:
                raise ProviderError("invalid_request")
            system.append({"text": message.content})
            continue
        seen_non_system = True
        blocks = []
        role = "user" if message.role == "tool" else message.role
        if message.role == "tool":
            if not _identifier(message.call_id):
                raise ProviderError("invalid_request")
            result = json.loads(message.content)
            blocks.append({"toolResult": {
                "toolUseId": message.call_id, "content": [{"json": result}],
                "status": "error" if result.get("ok") is False else "success",
            }})
        else:
            if message.content:
                blocks.append({"text": message.content})
            for call in message.tool_calls:
                if not _identifier(call.call_id) or not _identifier(call.name):
                    raise ProviderError("invalid_request")
                blocks.append({"toolUse": {"toolUseId": call.call_id,
                              "name": call.name, "input": call.arguments}})
        # Consecutive tool results belong to one user message in Converse.
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"].extend(blocks)
        else:
            messages.append({"role": role, "content": blocks})
    if not messages or messages[0]["role"] != "user":
        raise ProviderError("invalid_request")
    payload = {"modelId": MODEL_ID, "messages": messages,
               "inferenceConfig": {"maxTokens": request.max_output_tokens}}
    if system:
        payload["system"] = system
    if request.tools:
        if len(request.tools) > 32:
            raise ProviderError("invalid_request")
        tools = []
        for tool in request.tools:
            if not _identifier(tool.name) or tool.parameters.get("type") != "object":
                raise ProviderError("invalid_request")
            tools.append({"toolSpec": {"name": tool.name, "description": tool.description,
                          "inputSchema": {"json": tool.parameters}}})
        payload["toolConfig"] = {"tools": tools}
    bounded_json(payload, "invalid_request")
    return payload


def decode_response(raw, request):
    try:
        if not isinstance(raw, dict):
            raise ValueError
        bounded_json(raw, "invalid_response")
        usage = raw.get("usage")
        if usage is None:
            counts = TokenUsage()
        else:
            if not isinstance(usage, dict):
                raise ValueError
            counts = TokenUsage(usage["inputTokens"], usage["outputTokens"], "reported")
            if "totalTokens" in usage and (type(usage["totalTokens"]) is not int
                    or usage["totalTokens"] != counts.total_tokens):
                raise ValueError
        message = raw["output"]["message"]
        blocks = message["content"]
        if message["role"] != "assistant" or not isinstance(blocks, list) or not blocks:
            raise ValueError
        if len(blocks) > 128:
            raise ValueError
        stop = raw["stopReason"]
        incomplete = stop in {"max_tokens", "model_context_window_exceeded", "guardrail_intervened",
                              "content_filtered", "malformed_model_output", "malformed_tool_use"}
        over_limit = (counts.output_tokens is not None
                      and counts.output_tokens > request.max_output_tokens)
        texts, calls = [], []
        offered = {tool.name for tool in request.tools}
        previous = {call.call_id for msg in request.messages for call in msg.tool_calls}
        for block in blocks:
            if not isinstance(block, dict) or len(block) != 1:
                raise ValueError
            if "text" in block:
                if not isinstance(block["text"], str):
                    raise ValueError
                texts.append(block["text"])
            elif "toolUse" in block:
                if incomplete or over_limit:
                    # Truncated tool JSON is advisory only; never executable.
                    continue
                call = block["toolUse"]
                if (not isinstance(call, dict) or set(call) != {"toolUseId", "name", "input"}
                        or not _identifier(call["toolUseId"]) or not _identifier(call["name"])
                        or call["name"] not in offered or call["toolUseId"] in previous
                        or not isinstance(call["input"], dict)):
                    raise ValueError
                calls.append(ToolCall(call["toolUseId"], call["name"],
                                     bounded_json(call["input"], "invalid_response")))
            else:
                # No silent interpretation of reasoning, multimodal or future unions.
                raise ValueError
        if len(calls) > 32 or len({call.call_id for call in calls}) != len(calls):
            raise ValueError
        text = "\n".join(texts)
        if incomplete or over_limit:
            return ModelResponse("incomplete", counts, "live",
                                 answer=FinalAnswer(text) if text.strip() else None)
        if stop == "tool_use" and calls:
            return ModelResponse("tool_calls", counts, "live", tool_calls=tuple(calls))
        if stop in {"end_turn", "stop_sequence"} and not calls and text.strip():
            return ModelResponse("completed", counts, "live", answer=FinalAnswer(text))
        raise ValueError
    except ProviderError:
        raise
    except (ContractError, ValueError, TypeError, KeyError, RecursionError):
        raise ProviderError("invalid_response") from None


class BedrockModel:
    """Shared-contract adapter; default transport is disabled pending live gates.

    A trusted controller may supply a transport implementing
    converse(payload, timeout_seconds). Injection is not an application setting.
    """
    def __init__(self, transport=None):
        if transport is None:
            from personal_dev_agent.adapters.models.bedrock_transport import BedrockTransport
            transport = BedrockTransport()
        self.transport = transport

    def respond(self, request):
        payload = encode_request(request)
        try:
            raw = self.transport.converse(payload, request.timeout_seconds)
        except ProviderError:
            raise
        except TimeoutError:
            raise ProviderError("timeout") from None
        except Exception:
            raise ProviderError("unavailable") from None
        return decode_response(raw, request)
