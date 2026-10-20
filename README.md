# personal-dev-agent

Offline-first personal agent scaffold, separate from the existing Flask workload. The CLI and browser chat use the mock model through a shared provider contract. A fake tool-calling model and simulated tool catalogue support offline testing. Live providers remain disabled; no real tool executor or agent AWS deployment is implemented.

## Browser chat preview

CLI and browser submissions save local history under ignored `data/agent.sqlite3`. Use `--history`, `--history --conversation <id>`, or `--delete-conversation <id>` from the CLI. [Persistence documentation](docs/persistence.md) covers retries, recovery, history APIs, redaction, and 30-day inactive-history retention. Browser history controls remain T25 work.

The [local approval workflow](docs/approvals.md) supports exact-plan review, approve/reject/revoke decisions, expiry and one-time simulated execution. Use `--demo-proposal` with exactly one configured repository to rehearse it. Approvals grant simulator access only; no real PR or cloud resource is created.

Run `.\.venv\Scripts\python.exe -m personal_dev_agent --web` and open http://127.0.0.1:8765 on your PC. The interface adapts to mobile screen sizes; phone access requires the later authenticated HTTPS deployment. This preview uses offline replies and does not execute tasks.

See [the staged development roadmap](docs/development-roadmap.md) for GitHub, AWS hosting, authentication and the $0 cost boundary. Telegram is excluded from the planned product; the old receiver directory is an unused scaffold.

Use [the agent completion checklist](docs/task-list.md) for prioritized implementation tasks, acceptance criteria, and release gates.

## Layout

```text
personal_dev_agent/
  telegram_receiver/   # unused legacy scaffold; excluded from product scope
  agent/               # orchestration
  policy/              # explicit authorization boundaries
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

If uv is installed, use `uv sync --locked` to reproduce the environment. The project has no runtime or development package dependencies. Add future packages to pyproject.toml and regenerate uv.lock together.

## Provider switching

`MODEL_PROVIDER=mock` and `MODEL_NAME=offline-mock` are the only supported combination. [Validated configuration](docs/configuration.md) centralizes intended repository scope, workspace, execution limits, and disabled feature flags. Invalid settings fail before startup without echoing supplied values. `.env.example` lists supported defaults; dotenv files are not loaded automatically.

The [provider contract](docs/provider-contract.md) normalizes messages, tool calls, usage, final answers, and safe failures. The [bounded offline loop](docs/tool-loop.md) validates proposed tools, returns simulated results to the model, and enforces per-job limits, cancellation, and deadlines. Browser/CLI chat offers no tools and saves mock replies through the persistent local service. `ResponsesModel` remains disabled pending T20; live models, mutations, and generated-code workers cannot be enabled through configuration. Paid usage quotas and security isolation remain later tasks.

See docs/setup-worksheet.md for identifiers and pending setup, and docs/credentials.md for secret handling. Policy helpers are not an OS sandbox. No executor is included; future tools must enforce policy and approvals before acting.
