# Bounded offline tool loop

T07 implemented on 21 October 2026. `personal_dev_agent.agent.loop.run_job()` repeatedly calls a provider, validates its proposed tools, dispatches permitted simulated reads, and returns structured tool results to the next model turn. The public CLI/browser reply uses the same runner with an empty tool list, preserving its existing offline reply text.

## Dispatch and stopping rules

The job starts with application instructions, owner input, validated settings, and an explicit tool list. The default internal job offers only `inspect_repository`; the configured repository allowlist defaults to empty. The loop checks tool names against offered catalogue entries and validates exact keys, bounded string arguments, repository scope, and permitted agent-branch names before dispatch. An arbitrary model-supplied tool name never selects executable code.

Invalid/unoffered tools and failed/malformed connector results produce sanitized JSON tool results linked to the call ID. Results contain `ok` (boolean), `evidence` (bounded text prefixed `SIMULATION:`), and optional strictly validated simulation artifacts. T10 defines the [receipt and report schema](results.md). Errors do not copy exception messages or arbitrary connector payloads into job state. A successful tool resets the consecutive-failure counter; repeated failures terminate the job. Provider errors stop immediately without automatic retries.

The loop rejects live response mode, unknown usage, incomplete responses, reused call IDs, and missing/duplicate completion IDs without successful dispatched receipts. T10 builds final action summaries from execution evidence, replacing model prose and distinguishing simulations from real completion. Stopped jobs also have reports, and undispatched proposals remain visible at job limits. Tool arguments remain immutable through the T06 contract.

The loop does not dispatch non-read operations. A valid, explicitly offered write proposal stops with `approval_required`; unoffered writes are rejected. The [persistent service](persistence.md) saves the proposal and a pending digest-bound approval request; the transient loop retains it only in memory. T09's separate [approval workflow](approvals.md) reviews, authorizes and resumes the exact stored step using only the built-in simulator. It produces a deterministic receipt without another model call; later proposals in the same batch are denied. Real publication remains T18 work.

## Limits

| Limit | Enforcement |
| --- | --- |
| `AGENT_MAX_TOOL_ITERATIONS` | Maximum model calls. Calls proposed on the final permitted iteration are not dispatched because no next turn remains to consume their results |
| `AGENT_MAX_TOOL_CALLS` | Maximum processed tool attempts per job, default 20, valid range 1–100. If an entire batch exceeds the remaining allowance, none of that batch executes |
| `AGENT_MAX_CONSECUTIVE_TOOL_FAILURES` | Stop after consecutive validation/connector failures, default 2, valid range 1–5 |
| `AGENT_MAX_JOB_TOKENS` | Conservative per-job input/output accounting; preflight before each model call and recheck before tools execute |
| `AGENT_MAX_OUTPUT_TOKENS` | Explicit per-request limit reduced to the remaining job allowance; oversized observed output stops the loop |
| `AGENT_TOOL_TIMEOUT_SECONDS` | Model-call deadline and upper bound for connector calls; each tool's shorter catalogue timeout also applies |
| `AGENT_JOB_TIMEOUT_SECONDS` | Monotonic whole-job deadline including child startup and all model/tool turns |
| Cancellation | Optional owner/application event with `is_set()`; checked before work, while calls run, and before further dispatch |

Token accounting uses UTF-8 byte lengths plus framing allowance as conservative **offline accounting units**, taking the larger of this estimate and reported usage. Unknown counts fail closed; simulated zero counts do not permit unlimited iterations. Actual provider tokenization and paid quota enforcement require T20/T21. Per-call usage records are retained separately from the conservative `accounted_tokens` total. Daily quotas and cross-job concurrency are not enforced by this per-job loop yet.

## Stoppable runner

`agent/runner.py` keeps trusted provider/connector instances in one persistent spawned child process. This preserves adapter state across turns. The parent polls cancellation/deadlines while waiting, caps returned IPC payloads at 1 MiB, and terminates/joins the child when the job finishes or stops. Tests verify that a blocked model/tool is interrupted and cancellation leaves no child behind. Dependencies must be picklable; invalid dependencies fail safely before a partially initialized child starts.

This is a timeout/cancellation mechanism, **not an OS sandbox**. It can inherit host environment state and uses trusted application object serialization. Do not pass generated code, repository-defined Python plugins, credentials, or real connectors into it. T12–T14 now provide a separate [isolated development interface](development-recovery.md) with credential-free generated execution and process-tree cleanup; that worker is not wired into this loop. Live adapters/connectors remain disabled; cancelling a future real write will require uncertain-outcome reconciliation and persisted dispatch records before it can be supported.

## Results and use

`JobResult` contains status, immutable message history, tool execution records, final answer only on success, model/tool attempt counts, accounting units, usage records, and a safe error code where applicable. Tool records distinguish rejected requests from dispatched simulations. Terminal statuses are `completed`, `cancelled`, `timeout`, `token_limit`, `iteration_limit`, `tool_limit`, `tool_failures`, `provider_error`, `invalid_response`, `incomplete`, or `approval_required`. A stopped job can have successful earlier tool results; that does not make the overall job complete.

On cancellation/timeouts during a call, history may contain unanswered proposals. This is evidence of interruption, not permission to replay them. T08 journals dispatch intents and recovers expired jobs without automatic replay. T09 applies the same single-use rule to approved simulations; external write reconciliation remains later work.

Save an offline rehearsal as a Python script and run it from the repository root. The main guard is required for Windows process spawning:

```python
from personal_dev_agent.adapters.models.responses import FakeResponsesModel
from personal_dev_agent.agent.loop import run_job
from personal_dev_agent.config import Settings

if __name__ == "__main__":
    config = Settings(repositories=frozenset({"owner/sandbox"}))
    result = run_job("Inspect owner/sandbox", settings=config, provider=FakeResponsesModel())
    print(result.status)
    if result.answer:
        print(result.answer.text)
```

The result is a simulation; it makes no GitHub request. No shell, AWS, filesystem-edit, or live-model tools are exposed. Browser progress/cancel controls are later T25 work; cancellation is currently an internal API.

Verification: all **51 tests passed** on 21 October 2026. Coverage includes automatic read/result/final flow, invalid and out-of-scope arguments, unknown/unoffered tools, write blocking, repeated failures and reset, batch/iteration/token limits, malformed/incomplete responses, duplicate IDs, provider errors, whole-job and per-call timeouts, pre-start/mid-call cancellation, and child cleanup. Existing CLI/browser/configuration tests also pass. No external calls were used for T07.
