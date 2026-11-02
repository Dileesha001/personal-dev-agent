# personal-dev-agent

Offline-first personal agent scaffold, separate from the existing Flask workload. The CLI and browser chat use the mock model through a shared provider contract. A fake tool-calling model and simulated tool catalogue support offline testing. An explicit [isolated local Docker worker](docs/isolated-worker.md) can execute supplied Python job files; model/worker integration, live providers and agent AWS deployment remain pending.

## Browser chat preview

CLI and browser submissions save local history under ignored `data/agent.sqlite3`. Use `--history`, `--history --conversation <id>`, or `--delete-conversation <id>` from the CLI. [Persistence documentation](docs/persistence.md) covers retries, recovery, history APIs, redaction, and 30-day inactive-history retention. Browser history controls remain T25 work.

The [local approval workflow](docs/approvals.md) supports exact-plan review, approve/reject/revoke decisions, expiry and one-time simulated execution. Use `--demo-proposal` with exactly one configured repository to rehearse it. Approvals grant simulator access only; no real PR or cloud resource is created.

Use `--report <job-id>` to view an [evidence-based report](docs/results.md). Reports separate simulated, proposed, failed, blocked and uncertain actions and link to tool receipts and available artifact output. Real completed work remains empty until real executors and provenance checks are implemented.

Use `--read-workspace <relative/path>` for an actual bounded, read-only UTF-8 file read under the configured workspace. The [scoped reader](docs/workspace-reader.md) rejects links, traversal, secret/runtime paths and oversized output, and redacts supported secret patterns. This command does not invoke a model or save history.

T12's [worker setup and verification](docs/isolated-worker.md) covers disposable Linux containers, disabled network/host mounts, non-root execution, resource/time/output caps and confirmed cleanup. T13 adds [controlled local checkout/edit/check operations](docs/controlled-development.md), including a runnable three-phase slug-fix rehearsal and reviewable diffs/logs. These interfaces are invoked separately from chat.

T14 adds [durable development jobs](docs/development-recovery.md): saved receipts and partial logs, cross-process cancellation, owned-resource recovery after controller loss, and stable-request retry protection. Use `DurableDevelopmentService` for retryable jobs; the local `worker.jobs` CLI inspects, cancels and recovers them.

Set `AGENT_OWNER_SECRET` to a random secret of at least 32 characters ([owner login setup](docs/owner-authentication.md)), then run `.\.venv\Scripts\python.exe -m personal_dev_agent --web` and open http://127.0.0.1:8765 on your PC. The interface adapts to mobile screen sizes; phone access requires the later authenticated HTTPS deployment. The [saved browser workspace](docs/browser-jobs.md) restores conversations, follows bounded offline jobs, displays evidence and supports cancellation and reconnects. It uses mock replies and performs no external work. The [deployable ASGI API](docs/deployable-api.md) adds HTTPS-only authenticated routing, strict request limits and structured errors; the preview remains bound to loopback.

See [the staged development roadmap](docs/development-roadmap.md) for GitHub, AWS hosting, authentication and the $0 cost boundary. Telegram is excluded from the planned product; the old receiver directory is an unused scaffold.

Use [the agent completion checklist](docs/task-list.md) for prioritized implementation tasks, acceptance criteria, and release gates.

The [pre-GitHub audit](docs/pre-github-audit.md) verifies T01–T14 and the acceptance criteria for steps 1–3. It records 181 offline and 22 real Docker checks passing without skips; GitHub connection starts at T15.

## Layout

```text
personal_dev_agent/
  telegram_receiver/   # unused legacy scaffold; excluded from product scope
  agent/               # orchestration
  policy/              # explicit authorization boundaries
  worker/              # explicit disposable Linux Docker execution
  adapters/models/     # shared contract, offline mock/fake, disabled live placeholder
  state/               # SQLite records, recovery, retention, and redaction
tests/                 # boundary and offline-mode checks
deployment/            # local Docker assets; cloud deployment deferred
docs/                  # setup worksheet and credential procedures
pyproject.toml         # Python requirement and dependency manifest
uv.lock                # generated reproducibility lock; no third-party dependencies
```

## Run without installing packages

From this repository's root on Windows:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --message "Hello"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -c "import sys; print(sys.executable); print(sys.prefix)"
```

The existing verified virtual environment is local and not tracked. A fresh clone needs Python 3.14 and `python -m venv .venv`. Always inspect the printed interpreter path. Activation is optional.

If uv is installed, use `uv sync --locked` to reproduce the offline environment. The offline path has no runtime or development package dependencies. Keep dependency declarations and uv.lock in sync when adding optional integrations.

The [offline CI workflow](docs/continuous-integration.md) runs the baseline and connector suites on pull requests and `main` pushes using pinned Python/uv/actions and all locked extras. It uses no live account credentials and rejects skipped checks. Reproduce its strict test step with `python deployment/verify_offline.py --ci` on Windows with symlink privileges.

The optional [GitHub App authentication setup](docs/github-authentication.md) uses `uv sync --locked --extra github` for locked RSA-signing dependencies. Its dedicated offline tests run with `python -m unittest discover -s tests/github -v`; the dependency-free offline suite remains separate. T15 verified sandbox-only metadata authentication; T16 subsequently verified the separately approved read-only profile. Reviewed remote publication is available through the separate T17–T18 owner CLI.

T16 adds an explicit [read-only GitHub connector and CLI](docs/github-reads.md) for the pinned sandbox: metadata, branches, exact-commit text files, issues and PR context. The owner approved the exact Contents/Issues/Pull requests read-only App profile, all 39 security/read tests passed without skips, and the live sandbox read check passed on 22 October 2026. The offline chat loop retains its simulator; repository writes use the separate T17–T18 publication CLI.

A separate [live-publication prototype and owner CLI](docs/github-publication-live.md) provides exact worker-plan approvals, create-only agent branches, draft PRs, durable write intents and reconciliation. Following owner authorization of write permissions on the sandbox-only App, T17 live acceptance passed on 22 October 2026: a durable worker job executed baseline, regression and final checks in the isolated Docker container, and published draft [Pull Request #2](https://github.com/Dileesha001/personal-dev-agent-sandbox/pull/2) to an agent branch in `personal-dev-agent-sandbox`. Repeat execution verified safe idempotent reconciliation without re-posting. T18 added final dispatch checks for repository/base/head state, exact approval and worker diff bindings. All 64 offline tests in `tests/github` pass with zero skips on 23 October 2026. Merges, deletions and existing-branch updates remain unavailable; see [boundary evidence](docs/evidence/t18-write-boundaries.json).

## Provider switching

T21 and T22 add [bounded owner-operated live jobs and a measured coding evaluation](docs/live-usage-and-evaluation.md), with a durable usage ledger, exact request permits, a kill switch and expiry shutdown. The model-generated sandbox patch passed isolated regression/final checks. The original evaluation scored 4/5; a targeted injection recheck passed after the model instruction was improved. All 88 relevant offline tests passed. Cumulative inference was conservatively estimated at USD 0.003545 of credits; live execution is disabled after evaluation.

T20 adds the [Bedrock adapter](docs/bedrock-adapter.md) behind the shared provider contract, with optional locked SDK dependencies, bounded host-side transport and offline verification. Its default transport and browser/CLI chat settings remain disabled; T21 adds a separate controlled owner live interface. Its original T20 verification passed 66 offline checks without live inference; the later T22 results are described above.

T19 selected **Amazon Bedrock Qwen3 Coder 30B A3B in Sydney** for the small coding pilot. The [selection assessment](docs/model-selection.md) records current account/model eligibility, pricing, USD 200 remaining credits and the limits of documentation-only tool verification. T21 and T22 add controlled owner live jobs and measured tool/coding evaluation; funding and quota admission is still required for every authorization. This selection leaves live execution disabled.

`MODEL_PROVIDER=mock` and `MODEL_NAME=offline-mock` are the only supported combination. [Validated configuration](docs/configuration.md) centralizes intended repository scope, workspace, execution limits, and disabled feature flags. Invalid settings fail before startup without echoing supplied values. `.env.example` lists supported defaults; dotenv files are not loaded automatically.

The [provider contract](docs/provider-contract.md) normalizes messages, tool calls, usage, final answers, and safe failures. The [bounded offline loop](docs/tool-loop.md) validates proposed tools, returns simulated results to the model, and enforces per-job limits, cancellation, and deadlines. Browser/CLI chat offers no tools and saves mock replies through the persistent local service. `ResponsesModel` remains disabled because Bedrock was selected; live models, mutations, and generated-code workers cannot be enabled through configuration. T21 supplies owner-operated live usage quotas; authenticated chat/worker integration remains later work; the explicit local worker supplies generated-code isolation separately.

See docs/setup-worksheet.md for identifiers and pending setup, and docs/credentials.md for secret handling. Policy helpers are not an OS sandbox. Generated code must use the isolated worker; future tool integration must enforce job scope and approvals before acting.
