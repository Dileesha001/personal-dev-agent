# Application configuration

T05 implemented on 21 October 2026. `personal_dev_agent/config.py` owns immutable, validated `Settings`; CLI startup, browser-server startup, and direct chat calls load them. An already running preview uses its startup snapshot; restart after changing configuration. Loading settings creates no files and makes no model, GitHub, or AWS requests.

The source is the process environment, with safe defaults. `.env.example` is a template only; neither `.env` nor another dotenv file is automatically loaded. Tests can pass an explicit mapping to `load_settings()` without reading ambient variables. Credentials are not stored in Settings or its representation.

## Supported settings

T08 adds [local persistent state](persistence.md). Settings validation creates no files; the CLI/server's persistent service opens the database after validation.

| Variable | Default | Validation / meaning |
| --- | --- | --- |
| `MODEL_PROVIDER` | `mock` | Only mock is currently implemented by chat; other values fail closed |
| `MODEL_NAME` | `offline-mock` | Must match the mock model; no arbitrary provider/model combination |
| `AGENT_WORKSPACE` | `.` | Existing directory, resolved at load time; relative paths are anchored to startup cwd (or explicit test base directory) |
| `AGENT_STATE_PATH` | `data/agent.sqlite3` | File inside the workspace; relative to that workspace; lowercase .sqlite3, .sqlite, or .db suffix |
| `AGENT_HISTORY_RETENTION_DAYS` | `30` | Integer 1–365; inactive history retention, checked on startup/submission |
| `AGENT_REPOSITORIES` | empty | Comma-separated exact `owner/repository` names, at most 20, normalized to lowercase; no URLs, wildcards, empty entries, traversal names, or case-insensitive duplicates |
| `AGENT_MAX_TOOL_ITERATIONS` | `10` | Integer 1–50 |
| `AGENT_MAX_TOOL_CALLS` | `20` | Integer 1–100; maximum processed tool attempts per offline job |
| `AGENT_MAX_CONSECUTIVE_TOOL_FAILURES` | `2` | Integer 1–5; resets after a successful tool result |
| `AGENT_MAX_JOB_TOKENS` | `20000` | Integer 1–100000 |
| `AGENT_MAX_OUTPUT_TOKENS` | `1024` | Integer 1–8192; no greater than job token limit |
| `AGENT_DAILY_TOKEN_LIMIT` | `50000` | Integer 1–1000000; no smaller than job token limit |
| `AGENT_TOOL_TIMEOUT_SECONDS` | `30` | Integer 1–300; no greater than job timeout |
| `AGENT_JOB_TIMEOUT_SECONDS` | `300` | Integer 1–900 |
| `AGENT_MAX_CONCURRENT_JOBS` | `1` | Integer 1–4 |
| `AGENT_ENABLE_LIVE_MODEL` | `0` | Boolean syntax `0`/`1`; enabling is rejected in this release |
| `AGENT_ENABLE_MUTATIONS` | `0` | Boolean syntax `0`/`1`; enabling is rejected in this release |
| `AGENT_ENABLE_WORKER` | `0` | Boolean syntax `0`/`1`; enabling is rejected in this release |

Known values are trimmed; blank numeric, model, boolean, and workspace values are invalid. Decimal/floating-point forms and negative numbers are rejected for integer settings. Unknown `AGENT_` variables are rejected to catch configuration typos. Other process variables are ignored unless explicitly documented here; this allows ordinary OS/AWS environment variables without importing their credentials into Settings.

The legacy `OPENAI_ALLOW_PAID` toggle is accepted only as absent or `0`. The Responses placeholder loads central validation too, so setting that legacy toggle to `1` cannot bypass the disabled live gate. T06 replaced the unreachable HTTP scaffold with an explicitly disabled provider placeholder; T20 implements bounded Bedrock transport through the shared contract; its default transport remains disabled pending T21 live admission and accounting. Previous manual credit exercises were separately authorized setup activity and do not enable the application provider.

## Local example

From the repository root in PowerShell:

```powershell
$env:MODEL_PROVIDER = 'mock'
$env:MODEL_NAME = 'offline-mock'
$env:AGENT_WORKSPACE = '.'
$env:AGENT_REPOSITORIES = 'Dileesha001/personal-dev-agent-sandbox'
.\.venv\Scripts\python.exe -m personal_dev_agent --message 'Hello'
```

That repository setting records intended scope only. An empty allowlist is the default; configuration never automatically grants the agent every repository owned by the user. T15–T18 must verify immutable repository/installation identities and enforce scope at dispatch time.

## Failure behavior and remaining enforcement

Invalid settings raise `ConfigurationError` with fixed explanations and variable names, never supplied values. CLI startup exits with status 2 and no traceback before starting a model/server. The preview's chat error response remains generic. No raw environment dump or credential is logged. The configuration object is immutable, and directly constructing it validates the same invariants.

The [T07 offline loop](tool-loop.md) enforces per-job model/tool counts, conservative token accounting, cancellation, and call/job deadlines. T09 implements exact approvals for simulations. The [T11 workspace reader](workspace-reader.md) enforces scoped, bounded local text reads and excludes secret/runtime paths. The [T12 worker](isolated-worker.md) independently provides bounded execution in disposable local Docker containers, and [T13](controlled-development.md) adds explicit scoped local Git edits/checks and review artifacts. [T14](development-recovery.md) adds a separate durable development journal, stable-request guards, cancellation and owned-resource recovery; its claims enforce the configured concurrency limit, including pending cleanup. Its companion database has no automatic retention yet. T21 must enforce actual provider usage budgets and integrated cross-job concurrency. The chat worker flag remains disabled pending safe chat/tool integration. A resolved workspace path alone is not a filesystem executor or sandbox. Flags cannot be enabled merely by setting an environment variable while these controls are missing. No AWS setup profile, administrative role, or credit balance is configured as an application runtime identity; the temporary offline runner is not a credential-isolation boundary.

Validation: run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`. Coverage includes invalid ranges/types and combinations, bad scope/paths, feature-flag bypass, secret-safe errors, immutable snapshots, startup rejection before server/model creation, and the direct legacy adapter's live gate.

Verified on 21 October 2026: all **16 tests passed**, `.env.example` loaded successfully, the CLI returned an offline mock reply, and `git diff --check` found no whitespace errors. No external calls were needed for T05.

## T21 owner-operated live controls

The [live usage ledger and evaluation interface](live-usage-and-evaluation.md) now implement bounded live admission separately from browser chat. Environment flags still cannot activate live execution. Trusted owner controllers must use the shared ledger, a fresh funding attestation and a single-use request permit. The evaluation disables the ledger on completion.
