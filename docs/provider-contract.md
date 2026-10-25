# Provider contract

T06 implemented on 21 October 2026. Public types are exported from `personal_dev_agent.adapters.models`; the implementation is in `contract.py`. The interface is `ModelAdapter.respond(ModelRequest) -> ModelResponse`. Adapters receive normalized objects, never application-specific HTTP payloads or a bare chat string.

## Common data

| Type | Meaning |
| --- | --- |
| `Message` | System, user, assistant, or tool content. Assistant messages may carry proposed `ToolCall` objects; tool results carry the matching call ID and a JSON object |
| `ToolDefinition` | Name, description, and JSON parameter schema; this describes a tool, not authorization to run it |
| `ToolCall` | Call ID, tool name, and strict JSON object arguments |
| `ModelRequest` | Immutable message history, offered tools, explicit output-token limit and timeout |
| `TokenUsage` | Input/output counts with source: reported, estimated, simulated, or unknown. Unknown counts are `None`, not zero |
| `FinalAnswer` | Text and optional immutable completed/planned/question entries. Completed entries from the fake provider reference successful simulated call IDs |
| `ModelResponse` | One status: completed with an answer, tool_calls with proposals, or incomplete with optional partial answer. Also contains usage and execution mode |
| `ProviderError` | Fixed safe error code/message; no raw provider exception body or request content |

Dataclasses are frozen, collections are tuples, and JSON is stored as immutable text. Reading `ToolCall.arguments` or `ToolDefinition.parameters` returns a new parsed object, so changing it cannot alter recorded output. JSON objects reject duplicate keys, invalid syntax, non-finite numbers, and oversized payloads. Nested duplicate keys and numeric overflow are rejected too.

Requests reject missing/duplicate/unmatched tool results and repeated call IDs across history. A complete batch of tool results must precede the next user/assistant message. Tool names and arguments still require authorization/schema validation by T07 before dispatch; structural contract validation is not tool execution or approval.

Responses cannot combine a final answer with executable tool calls, repeat call IDs within a batch, or provide executable calls in an incomplete response. The mode is set by the adapter as `simulation` or `live`; live usage cannot be marked simulated. Offline adapters report zero counts with source `simulated`, which are not measured provider token counts or a model quality evaluation.

## Single-call boundary

Use `call_model(adapter, request)` at the orchestration boundary. It calls the adapter once and requires a normalized response. Invalid requests fail without invoking the adapter; malformed returns or contract errors become `invalid_response`; timeouts become `timeout`; unexpected exceptions become `unavailable`. Known provider errors retain their safe codes. No exception message from an external provider is interpolated into the public error.

Available error codes: `disabled`, `authentication`, `timeout`, `rate_limit`, `unavailable`, `invalid_request`, `invalid_response`, and `incomplete`. The `retryable` attribute identifies potentially transient timeout/rate-limit/unavailable failures. It never triggers a retry: T07 must decide whether another model call is safe and within limits, and uncertain writes must be reconciled independently.

The request timeout is a transport obligation, not a mechanism for interrupting arbitrary Python code. T20 implements bounded Bedrock I/O and maps provider-specific authentication/rate-limit/HTTP errors into these common codes; see the Bedrock integration below. T07 implements offline job/token limits and cancellation; T21 still owns live usage budgets and integrated concurrency/accounting. None of those are inferred from a successful contract check.

## Implemented adapters

- `MockModel`: returns the existing `[offline mock] Received: …` text from the latest user message, with normalized simulation metadata. CLI/browser replies now use this contract internally and retain their existing text/HTTP shape.
- `FakeResponsesModel`: deterministic, offline tool proposals using the offered schema's repository enum; ambiguous or unavailable operations produce questions. It never invokes a connector. Supplied results are acknowledged only when `ok` is the boolean `true` and evidence begins with `SIMULATION:`. T10's [application-generated reports](results.md) verify and classify receipts independently of model claims. A server-generated final answer does not classify simulated receipts as real completed work.
- `ResponsesModel`: explicitly disabled placeholder for the unselected OpenAI provider. The old unreachable HTTP scaffold was removed; the placeholder validates configuration and raises `disabled` without reading credentials or opening a connection. Live environment flags remain rejected by T05. No live provider is implemented or selected here.

The fake class keeps its historical name for imports; its public input/output is now provider-neutral rather than the old raw Responses-shaped dictionaries. It is used directly by tests, not exposed as an enabled application provider. This avoids accidentally enabling a task executor through chat.

## Offline example

```python
from personal_dev_agent.adapters.models import Message, ModelRequest, call_model
from personal_dev_agent.adapters.models.mock import MockModel

request = ModelRequest(
    messages=(Message("user", "Hello"),),
    max_output_tokens=1024,
    timeout_seconds=30,
)
response = call_model(MockModel(), request)
print(response.answer.text)
```

For the manual simulated tool round trip, see `tests/test_models.py`: the test receives a proposal, explicitly invokes `FakeConnector`, records the assistant call and matching tool-result message, and makes the next model call. T07 now provides the [bounded automatic offline loop](tool-loop.md), with integration tests in `tests/test_loop.py`.

Verification on 21 October 2026: all **30 tests passed**, including the existing configuration, boundary, and HTTP checks. Tests cover both offline implementations, proposal/result correlation, simulation labels, failed evidence, strict JSON, immutable arguments, token usage, safe failure mapping/no retries, disabled live access, and incomplete output. No network provider calls or external resources were used for T06.

## T20 Bedrock integration

`BedrockModel` now implements this contract through the [bounded Bedrock transport](bedrock-adapter.md). It is exported by the models package and can be used with `call_model`; the application offline loop still rejects live responses; T21 now supplies admission and accounting through a separate owner-operated live loop. Mock/fake operation remains dependency-free. The unselected `ResponsesModel` remains disabled. The 15 new dependency-free adapter tests and 7 optional SDK tests passed without skips; the existing 44 provider/configuration/loop checks passed too. No live model call was performed.

T21 and T22 now provide [durable live admission and measured evaluation](live-usage-and-evaluation.md). Every production transport request needs an exact, single-use ledger permit. The owner evaluation verified real tool/result exchanges and an isolated model-generated patch; browser chat remains offline.
