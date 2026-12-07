"""Validated application settings. Loading settings performs no external actions."""
from collections.abc import Mapping
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from personal_dev_agent.desktop import is_frozen, resolve_desktop_paths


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


def _validate_loopback_http_url(url: str, message: str) -> None:
    if (not isinstance(url, str) or not url or len(url) > 256
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url)):
        raise ConfigurationError(message)
    try:
        parsed_url = urlsplit(url)
        port = parsed_url.port
    except ValueError:
        raise ConfigurationError(message) from None
    if (parsed_url.scheme != "http" or parsed_url.hostname not in {"127.0.0.1", "localhost"}
            or port is None or not 1 <= port <= 65535
            or parsed_url.username is not None or parsed_url.password is not None
            or parsed_url.path not in {"", "/"} or parsed_url.query or parsed_url.fragment):
        raise ConfigurationError(message)


def _validate_https_origin(origin: str, message: str) -> None:
    try:
        if (not isinstance(origin, str) or len(origin) > 256 or origin != origin.lower()
                or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in origin)):
            raise ValueError
        parsed = urlsplit(origin)
        port = parsed.port
        if (parsed.scheme != "https" or parsed.path or parsed.query or parsed.fragment
                or parsed.username is not None or parsed.password is not None
                or not parsed.hostname or port == 0 or (port is not None and not 1 <= port <= 65535)
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?", parsed.netloc)
                or origin != f"{parsed.scheme}://{parsed.netloc}"):
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ConfigurationError(message) from None


def _validate_quiet_hours(value: str, message: str) -> None:
    if not isinstance(value, str):
        raise ConfigurationError(message)
    if not value:
        return
    match = re.fullmatch(r"([0-9]{2}):([0-9]{2})-([0-9]{2}):([0-9]{2})", value, re.ASCII)
    if match is None:
        raise ConfigurationError(message)
    sh, sm, eh, em = (int(group) for group in match.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        raise ConfigurationError(message)


@dataclass(frozen=True)
class Settings:
    model_provider: str = "mock"
    model_name: str = "offline-mock"
    repositories: frozenset[str] = field(default_factory=frozenset)
    workspace: Path = field(default_factory=Path.cwd, repr=False)
    state_path: Path | None = field(default=None, repr=False)
    data_dir: Path | None = field(default=None, repr=False)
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
    jarvis_ollama_url: str = "http://127.0.0.1:11434"
    jarvis_ollama_model: str = "deepseek-v4-pro:latest"
    jarvis_ollama_think: bool = False
    jarvis_embed_model: str = "nomic-embed-text"
    jarvis_assistant_name: str = "JARVIS"
    jarvis_user_title: str = "Sir"
    jarvis_voice_url: str = "http://127.0.0.1:8766"
    jarvis_remote_origin: str = ""
    jarvis_briefing_location: str = ""
    jarvis_quiet_hours: str = ""

    def __post_init__(self):
        # Validate direct construction too, not only environment parsing.
        if self.model_provider not in {"mock", "ollama"}:
            raise ConfigurationError("MODEL_PROVIDER supports only mock or ollama")
        if self.model_provider == "mock":
            if self.model_name != "offline-mock":
                raise ConfigurationError("MODEL_NAME must be offline-mock for the mock provider")
        else:
            if self.model_name == "offline-mock":
                object.__setattr__(self, "model_name", self.jarvis_ollama_model)
            if (not isinstance(self.model_name, str) or not self.model_name.strip() or len(self.model_name) > 128
                    or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in self.model_name)):
                raise ConfigurationError("MODEL_NAME must be a valid local model name for the ollama provider")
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
        data_dir = self.data_dir
        if data_dir is not None:
            try:
                if not isinstance(data_dir, Path):
                    raise ValueError
                data_dir = data_dir.resolve()
                if data_dir.is_file():
                    raise ValueError
            except (OSError, RuntimeError, ValueError):
                raise ConfigurationError("JARVIS_DATA_DIR must resolve to a directory") from None
            object.__setattr__(self, "data_dir", data_dir)
        try:
            if data_dir is not None:
                state_path = self.state_path if self.state_path is not None else Path("agent.sqlite3")
                if not isinstance(state_path, Path):
                    raise ValueError
                state_path = (data_dir / state_path).resolve() if not state_path.is_absolute() else state_path.resolve()
                allowed_root = state_path.is_relative_to(data_dir) or state_path.is_relative_to(workspace)
            else:
                state_path = self.state_path if self.state_path is not None else Path("data/agent.sqlite3")
                if not isinstance(state_path, Path):
                    raise ValueError
                state_path = (workspace / state_path).resolve()
                allowed_root = state_path.is_relative_to(workspace)
            if (not allowed_root or state_path.is_dir()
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
        _validate_loopback_http_url(
            self.jarvis_ollama_url,
            "JARVIS_OLLAMA_URL must be a local loopback http://127.0.0.1: or http://localhost: URL",
        )
        _validate_loopback_http_url(
            self.jarvis_voice_url,
            "JARVIS_VOICE_URL must be a local loopback http://127.0.0.1: or http://localhost: URL",
        )
        if (not isinstance(self.jarvis_ollama_model, str) or not self.jarvis_ollama_model.strip()
                or len(self.jarvis_ollama_model) > 128
                or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in self.jarvis_ollama_model)):
            raise ConfigurationError("JARVIS_OLLAMA_MODEL must be a non-empty string up to 128 characters")
        if type(self.jarvis_ollama_think) is not bool:
            raise ConfigurationError("JARVIS_OLLAMA_THINK must be 0 or 1")
        if (not isinstance(self.jarvis_embed_model, str) or not self.jarvis_embed_model.strip()
                or len(self.jarvis_embed_model) > 128
                or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in self.jarvis_embed_model)):
            raise ConfigurationError("JARVIS_EMBED_MODEL must be a non-empty string up to 128 characters")
        if not isinstance(self.jarvis_assistant_name, str) or not self.jarvis_assistant_name.strip() or len(self.jarvis_assistant_name) > 64:
            raise ConfigurationError("JARVIS_ASSISTANT_NAME must be a non-empty string up to 64 characters")
        if not isinstance(self.jarvis_user_title, str) or len(self.jarvis_user_title) > 64:
            raise ConfigurationError("JARVIS_USER_TITLE must be a string up to 64 characters")
        if not isinstance(self.jarvis_remote_origin, str):
            raise ConfigurationError("JARVIS_REMOTE_ORIGIN must be an exact HTTPS origin without a path")
        if self.jarvis_remote_origin:
            _validate_https_origin(
                self.jarvis_remote_origin,
                "JARVIS_REMOTE_ORIGIN must be an exact HTTPS origin without a path",
            )
        if (not isinstance(self.jarvis_briefing_location, str)
                or len(self.jarvis_briefing_location) > 100
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in self.jarvis_briefing_location)):
            raise ConfigurationError("JARVIS_BRIEFING_LOCATION must be safe text up to 100 characters")
        _validate_quiet_hours(
            self.jarvis_quiet_hours,
            "JARVIS_QUIET_HOURS must be empty or HH:MM-HH:MM",
        )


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
    known_jarvis_keys = {"JARVIS_OLLAMA_URL", "JARVIS_OLLAMA_MODEL", "JARVIS_OLLAMA_THINK",
                         "JARVIS_EMBED_MODEL", "JARVIS_ASSISTANT_NAME", "JARVIS_USER_TITLE",
                         "JARVIS_VOICE_URL", "JARVIS_REMOTE_ORIGIN",
                         "JARVIS_BRIEFING_LOCATION", "JARVIS_QUIET_HOURS", "JARVIS_GITHUB_TOKEN",
                         "JARVIS_DATA_DIR"}
    if any(key.startswith("JARVIS_") and key not in known_jarvis_keys for key in env):
        raise ConfigurationError("Unknown JARVIS_ configuration setting")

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
    raw_data_dir = text("JARVIS_DATA_DIR", "")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_data_dir):
        raise ConfigurationError("JARVIS_DATA_DIR must resolve to a directory")
    if not raw_workspace or "\x00" in raw_workspace:
        raise ConfigurationError("AGENT_WORKSPACE must resolve to an existing directory")
    try:
        workspace = Path(raw_workspace)
        if not workspace.is_absolute():
            workspace = (Path.cwd() if base_directory is None else base_directory) / workspace
    except (OSError, ValueError):
        raise ConfigurationError("AGENT_WORKSPACE must resolve to an existing directory") from None
    data_dir: Path | None = None
    if raw_data_dir:
        try:
            candidate = Path(raw_data_dir)
            if not candidate.is_absolute():
                candidate = (Path.cwd() if base_directory is None else base_directory) / candidate
            data_dir = candidate
        except (OSError, ValueError):
            raise ConfigurationError("JARVIS_DATA_DIR must resolve to a directory") from None
    elif is_frozen() and base_directory is None and "AGENT_STATE_PATH" not in env:
        try:
            data_dir = resolve_desktop_paths(environ=env).data_dir
        except ValueError:
            raise ConfigurationError("JARVIS_DATA_DIR must resolve to a directory") from None
    default_state_path = "agent.sqlite3" if data_dir is not None else "data/agent.sqlite3"
    raw_state_path = text("AGENT_STATE_PATH", default_state_path)
    if not raw_state_path or "\x00" in raw_state_path:
        raise ConfigurationError("AGENT_STATE_PATH must be a file within the workspace")
    raw_jarvis_think = text("JARVIS_OLLAMA_THINK", "0")
    if raw_jarvis_think not in {"0", "1"}:
        raise ConfigurationError("JARVIS_OLLAMA_THINK must be 0 or 1")
    provider = text("MODEL_PROVIDER", "mock")
    jarvis_ollama_model = text("JARVIS_OLLAMA_MODEL", Settings.jarvis_ollama_model)
    model_name = (text("MODEL_NAME", "") if "MODEL_NAME" in env
                  else (jarvis_ollama_model if provider == "ollama" else "offline-mock"))
    return Settings(
        model_provider=provider,
        model_name=model_name,
        repositories=frozenset(repositories), workspace=workspace, state_path=Path(raw_state_path),
        data_dir=data_dir,
        jarvis_ollama_url=text("JARVIS_OLLAMA_URL", Settings.jarvis_ollama_url),
        jarvis_ollama_model=jarvis_ollama_model,
        jarvis_ollama_think=(raw_jarvis_think == "1"),
        jarvis_embed_model=text("JARVIS_EMBED_MODEL", Settings.jarvis_embed_model),
        jarvis_assistant_name=text("JARVIS_ASSISTANT_NAME", Settings.jarvis_assistant_name),
        jarvis_user_title=text("JARVIS_USER_TITLE", Settings.jarvis_user_title),
        jarvis_voice_url=text("JARVIS_VOICE_URL", Settings.jarvis_voice_url),
        jarvis_remote_origin=text("JARVIS_REMOTE_ORIGIN", Settings.jarvis_remote_origin),
        jarvis_briefing_location=text("JARVIS_BRIEFING_LOCATION", Settings.jarvis_briefing_location),
        jarvis_quiet_hours=text("JARVIS_QUIET_HOURS", Settings.jarvis_quiet_hours),
        **values,
    )
