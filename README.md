# personal-dev-agent

Offline-first personal agent scaffold, separate from the existing Flask workload. Default model: mock. No Telegram traffic, API model calls, AWS resource creation or tool execution is implemented.

## Browser chat preview

Run `.\.venv\Scripts\python.exe -m personal_dev_agent --web` and open http://127.0.0.1:8765 on your PC. The interface adapts to mobile screen sizes; phone access requires the later authenticated HTTPS deployment. This preview uses offline replies and does not execute tasks.

See [the staged development roadmap](docs/development-roadmap.md) for GitHub, AWS hosting, authentication and the $0 cost boundary. Telegram is excluded from the planned product; the old receiver directory is an unused scaffold.

## Layout

```text
personal_dev_agent/
  telegram_receiver/   # future Telegram receiver and sender allowlist
  agent/               # orchestration
  policy/              # explicit authorization boundaries
  adapters/models/     # provider interface and offline mock
  state/               # persistence implementation; runtime data is ignored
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

The model adapter interface keeps orchestration separate from providers. `MODEL_PROVIDER=mock` is the only enabled provider. OpenAI and local-model adapters are future implementations, not working integrations. Setting any other provider fails closed without an external request. Model name, endpoint and provider-specific credentials should be configuration, with compatibility tests when adding a provider.

See docs/setup-worksheet.md for identifiers and pending setup, and docs/credentials.md for secret handling. Policy helpers are not an OS sandbox. No executor is included; future tools must enforce policy and approvals before acting.
