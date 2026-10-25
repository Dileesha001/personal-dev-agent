# Bedrock adapter (T20)

Implemented and verified offline on 25 October 2026. `BedrockModel` implements
the existing `ModelAdapter.respond(ModelRequest)` contract and is exported by
`personal_dev_agent.adapters.models`. `call_model` accepts its normalized live
responses. The selected transport is Bedrock Converse, pinned to
`qwen.qwen3-coder-30b-a3b-v1:0` in Sydney (`ap-southeast-2`). See the
[T19 selection and eligibility assessment](model-selection.md).

## Activation boundary

Constructing or importing the adapter reads no credentials and opens no network
connection. Its default `BedrockTransport` is disabled. Application settings,
CLI/browser chat and the existing offline loop retain their live-execution
gates. The offline loop deliberately rejects live responses. T21 supplies a separate
owner-operated live loop with admission, accounting and cancellation controls;
see [live usage and evaluation](live-usage-and-evaluation.md).

`BedrockModel(transport=...)` is a trusted dependency-injection interface for
controllers and tests. `BedrockTransport(enabled=True, cancel=..., admission=...)` is the
explicit host-side transport seam for the controlled owner interface; it is not exposed
to chat, repository content or environment settings. T21 requires a single-use, exact-request
admission permit from `LimitedModel` before transport dispatch. Explicit
activation without a permit is refused. Browser integration remains pending. No unrestricted shell or
generated-code worker receives a model client or credentials.

The OpenAI `ResponsesModel` placeholder stays disabled because T19 selected
Bedrock. Provider switching remains behind the shared contract rather than
embedding AWS objects in jobs, messages or tools.

## Request and response mapping

Leading system instructions become Converse `system` blocks. A system message
inside conversation history is rejected instead of being promoted to a leading
instruction. User/assistant text retains its role. Tool definitions become
`toolSpec` entries with JSON input schemas. Assistant proposals become `toolUse`
blocks. Correlated tool results become user `toolResult` blocks; adjacent
results are grouped into one user message, with failed results marked `error`.
Every request sets `inferenceConfig.maxTokens` explicitly.

Responses are normalized as follows:

| Provider result | Contract result |
| --- | --- |
| `end_turn` / `stop_sequence` and text | `completed`, live answer; no invented completion evidence |
| `tool_use` and valid offered calls | `tool_calls`; no tool execution or final-answer claim |
| Token/context limit, filtered or malformed output | `incomplete`; retain valid partial text and usage, never executable calls |
| Output usage exceeds the requested limit | `incomplete`, preserving the actual reported counts |
| Missing usage | Unknown counts, never zero usage |
| Malformed usage, wrong role, unsupported block/stop reason, unoffered/duplicate/reused call | Safe `invalid_response` |

Tool inputs remain proposals: application tools must validate arguments, scope
and approvals before dispatch. SDK dictionaries never establish completed work.
The mapping follows the [Converse API](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html).
Real Qwen tool compatibility and coding quality remain unmeasured until funded
evaluation; unsupported API behavior fails rather than switching endpoints or
models automatically.

## Transport limits and identity

Each explicitly enabled call runs in a disposable spawned host process. The
whole-call deadline includes SDK import, credential discovery, STS verification,
inference and decoding. Socket connect/read timeouts are bounded as well; SDK
attempts are fixed to one. Cancellation or expiry terminates and reaps the
child; cleanup can add up to two seconds beyond the request deadline. Local
cancellation maps to `disabled` because the common contract has no cancellation
error code. Killing a client cannot undo inference already received/billed by
AWS. No failed or uncertain call is automatically retried.

The SDK freezes one credential snapshot for both STS and inference. STS must
return an assumed role in account `145305170734`; IAM users, other accounts and
the existing `AccountFullAccessRole` setup administrator are refused. A separate
Bedrock bearer token is refused because it would not be bound to that STS
identity. HTTPS endpoints and SigV4 are explicit, and configured endpoint
overrides are ignored. A scoped runtime role still needs provisioning in T29;
checking an ARN is not proof of least-privilege IAM permissions.

Requests, raw HTTP bodies (including service errors), normalized responses and
child IPC have a 262,144-byte cap. HTTP content length is checked when present,
and streamed reads enforce the same cap when absent. Encoded HTTP bodies are
refused. JSON bodies reject duplicate keys, invalid JSON and non-finite
constants before SDK parsing. Both SDK clients close their sessions. The raw
body guard uses botocore's internal endpoint HTTP-session seam; SDK upgrades
must rerun its compatibility tests.

Authentication, throttling, validation, timeouts and availability failures map
to fixed common error codes. SDK error messages, prompts and credentials are
never interpolated into errors sent across the process boundary. Optional SDK
absence produces `unavailable` only after explicit activation.

## Dependencies and verification

The optional `bedrock` extra and `uv.lock` pin the resolved SDK; normal project
dependencies remain empty. Install alongside the existing GitHub extra when
needed:

```powershell
.\.venv\Scripts\python.exe -m uv sync --locked --extra bedrock --extra github
.\.venv\Scripts\python.exe -m unittest discover -s tests/bedrock -v
.\.venv\Scripts\python.exe -S -m unittest discover -s tests -p test_bedrock.py -v
```

Verification passed without skips: 15 dependency-free adapter/process tests,
7 optional SDK tests and 44 existing provider/configuration/loop tests (66
total). SDK tests use dummy credentials, Stubber and a fake HTTP session; they
exercise real signing, parsing, error mapping, body limits and single-attempt
behavior without AWS access. The process tests verify hard timeout and
cancellation cleanup. No live inference, AWS resource changes or billing-plan
changes were performed. Funding admission, integrated live usage limits and a
measured model/tool round trip remain T21/T22 gates.

## Subsequent T21/T22 verification

The [controlled live interface and evaluation](live-usage-and-evaluation.md) now verify real Qwen Converse tool calls and an isolated model-generated sandbox fix, with bounded credit usage and temporary runtime-role cleanup. The original T20 offline verification above remains its historical scope; live requests were made only during the separately requested T22 evaluation.
