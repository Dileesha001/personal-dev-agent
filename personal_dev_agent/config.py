"""Validated application settings. Loading settings performs no external actions."""
from collections.abc import Mapping
from dataclasses import dataclass, field
import os
from pathlib import Path
import re


class ConfigurationError(ValueError):
    """A configuration error whose message never includes the supplied value."""


# name: (environment variable, inclusive minimum, inclusive maximum)
_LIMITS = {
    "max_tool_iterations": ("AGENT_MAX_TOOL_ITERATIONS", 1, 50),
    "max_tool_calls": ("AGENT_MAX_TOOL_CALLS", 1, 100),
    "max_consecutive_tool_failures": ("AGENT_MAX_CONSECUTIVE_TOOL_FAILURES", 1, 5),
    "max_job_tokens": ("AGENT_MAX_JOB_TOKENS", 1, 100_000),
    "max_output_tokens": ("AGENT_MAX_OUTPUT_TOKENS", 1, 8_192),
    "daily_token_limit": ("AGENT_DAILY_TOKEN_LIMIT", 1, 1_000_000),
    "tool_timeout_seconds": ("AGENT_TOOL_TIMEOUT_SECONDS", 1, 300),
    "job_timeout_seconds": ("AGENT_JOB_TIMEOUT_SECONDS", 1, 900),
    "max_concurrent_jobs": ("AGENT_MAX_CONCURRENT_JOBS", 1, 4),
    "history_retention_days": ("AGENT_HISTORY_RETENTION_DAYS", 1, 365),
}
_FLAGS = {
    "live_model_enabled": "AGENT_ENABLE_LIVE_MODEL",
    "mutations_enabled": "AGENT_ENABLE_MUTATIONS",
    "worker_enabled": "AGENT_ENABLE_WORKER",
}
_OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
_REPOSITORY = re.compile(rf"{_OWNER}/[A-Za-z0-9_.-]{{1,100}}", re.ASCII)


@dataclass(frozen=True)
class Settings:
    model_provider: str = "mock"
    model_name: str = "offline-mock"
    repositories: frozenset[str] = field(default_factory=frozenset)
    workspace: Path = field(default_factory=Path.cwd, repr=False)
    state_path: Path | None = field(default=None, repr=False)
    max_tool_iterations: int = 10
    max_tool_calls: int = 20
    max_consecutive_tool_failures: int = 2
    max_job_tokens: int = 20_000
    max_output_tokens: int = 1_024
    daily_token_limit: int = 50_000
    tool_timeout_seconds: int = 30
    job_timeout_seconds: int = 300
    max_concurrent_jobs: int = 1
    history_retention_days: int = 30
    live_model_enabled: bool = False
    mutations_enabled: bool = False
    worker_enabled: bool = False

    def __post_init__(self):
        # Validate direct construction too, not only environment parsing.
        if self.model_provider != "mock":
            raise ConfigurationError("MODEL_PROVIDER supports only mock in this release")
        if self.model_name != "offline-mock":
            raise ConfigurationError("MODEL_NAME must be offline-mock for the mock provider")
        if not isinstance(self.repositories, frozenset) or len(self.repositories) > 20:
            raise ConfigurationError("AGENT_REPOSITORIES must contain at most 20 exact repositories")
        for repository in self.repositories:
            if (not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
                    or repository.split("/")[1] in {".", ".."}
                    or "--" in repository.split("/")[0]):
                raise ConfigurationError("AGENT_REPOSITORIES requires exact owner/repository names")
        normalized = frozenset(repository.lower() for repository in self.repositories)
        if len(normalized) != len(self.repositories):
            raise ConfigurationError("AGENT_REPOSITORIES contains duplicate repositories")
        object.__setattr__(self, "repositories", normalized)
        try:
            if not isinstance(self.workspace, Path):
                raise ValueError
            workspace = self.workspace.resolve(strict=True)
            if not workspace.is_dir():
                raise ValueError
        except (OSError, RuntimeError, ValueError):
            raise ConfigurationError("AGENT_WORKSPACE must resolve to an existing directory") from None
        object.__setattr__(self, "workspace", workspace)
        try:
            state_path = self.state_path if self.state_path is not None else Path("data/agent.sqlite3")
            if not isinstance(state_path, Path):
                raise ValueError
            state_path = (workspace / state_path).resolve()
            if (not state_path.is_relative_to(workspace) or state_path.is_dir()
                    or state_path.suffix not in {".sqlite3", ".sqlite", ".db"}):
                raise ValueError
        except (OSError, RuntimeError, ValueError):
            raise ConfigurationError("AGENT_STATE_PATH must be a file within the workspace") from None
        object.__setattr__(self, "state_path", state_path)
        for name, (variable, minimum, maximum) in _LIMITS.items():
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ConfigurationError(f"{variable} must be an integer from {minimum} to {maximum}")
        if not self.max_output_tokens <= self.max_job_tokens <= self.daily_token_limit:
            raise ConfigurationError("Token limits must satisfy output <= job <= daily")
        if self.tool_timeout_seconds > self.job_timeout_seconds:
            raise ConfigurationError("Tool timeout must not exceed job timeout")
        for name, variable in _FLAGS.items():
            value = getattr(self, name)
            if type(value) is not bool or value:
                raise ConfigurationError(f"{variable} cannot be enabled before its execution controls exist")


def load_settings(environ: Mapping[str, str] | None = None, *, base_directory: Path | None = None) -> Settings:
    """Read the process environment (never dotenv), or an explicit mapping for tests.

    Relative workspace paths are anchored to base_directory, defaulting to cwd.
    Neither credentials nor raw environment mappings are retained in Settings.
    """
    env = os.environ if environ is None else environ
    # Web configuration is validated at its entry point; secrets never enter Settings.
    known_agent_keys = {"AGENT_WORKSPACE", "AGENT_STATE_PATH", "AGENT_REPOSITORIES",
                        "AGENT_OWNER_SECRET", "AGENT_PUBLIC_ORIGIN", "AGENT_HTTP_BODY_TIMEOUT_SECONDS",
                        "AGENT_HTTP_REQUEST_TIMEOUT_SECONDS", *_FLAGS.values(),
                        *(entry[0] for entry in _LIMITS.values())}
    if any(key.startswith("AGENT_") and key not in known_agent_keys for key in env):
        raise ConfigurationError("Unknown AGENT_ configuration setting")

    def text(variable: str, default: str) -> str:
        value = env.get(variable, default)
        if not isinstance(value, str) or len(value) > 4096:
            raise ConfigurationError(f"{variable} must be bounded text")
        return value.strip()

    values = {}
    for name, (variable, minimum, maximum) in _LIMITS.items():
        raw = text(variable, str(getattr(Settings, name)))
        if not re.fullmatch(r"[0-9]{1,7}", raw, re.ASCII):
            raise ConfigurationError(f"{variable} must be an integer from {minimum} to {maximum}")
        values[name] = int(raw)
    for name, variable in _FLAGS.items():
        raw = text(variable, "0")
        if raw not in {"0", "1"}:
            raise ConfigurationError(f"{variable} must be 0 or 1")
        values[name] = raw == "1"
    if text("OPENAI_ALLOW_PAID", "0") != "0":
        raise ConfigurationError("OPENAI_ALLOW_PAID is disabled until live integration and usage controls exist")
    raw_repositories = text("AGENT_REPOSITORIES", "")
    repositories = [item.strip() for item in raw_repositories.split(",")] if raw_repositories else []
    if len(repositories) != len(set(repository.lower() for repository in repositories)):
        raise ConfigurationError("AGENT_REPOSITORIES contains duplicate repositories")
    raw_workspace = text("AGENT_WORKSPACE", ".")
    raw_state_path = text("AGENT_STATE_PATH", "data/agent.sqlite3")
    if not raw_state_path or "\x00" in raw_state_path:
        raise ConfigurationError("AGENT_STATE_PATH must be a file within the workspace")
    if not raw_workspace or "\x00" in raw_workspace:
        raise ConfigurationError("AGENT_WORKSPACE must resolve to an existing directory")
    try:
        workspace = Path(raw_workspace)
        if not workspace.is_absolute():
            workspace = (Path.cwd() if base_directory is None else base_directory) / workspace
    except (OSError, ValueError):
        raise ConfigurationError("AGENT_WORKSPACE must resolve to an existing directory") from None
    return Settings(
        model_provider=text("MODEL_PROVIDER", "mock"),
        model_name=text("MODEL_NAME", "offline-mock"),
        repositories=frozenset(repositories), workspace=workspace, state_path=Path(raw_state_path), **values,
    )
