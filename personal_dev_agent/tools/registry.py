"""Policy-gated local tool registry, schema validation, and picklable connector."""
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Literal

from personal_dev_agent.adapters.models.contract import ToolDefinition
from personal_dev_agent.state.redaction import SecretRedactor

MAX_EVIDENCE_BYTES = 16_384
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$", re.ASCII)
_RISK_APPROVAL = {
    "read": "auto",
    "low": "auto_logged",
    "risky": "approve_exact",
}


class ToolPolicyError(ValueError):
    """Tool selection, schema, or policy validation error."""


class ApprovalRequiredError(ToolPolicyError):
    """Raised when a risky tool is invoked without explicit owner approval."""


class ToolExecutionError(RuntimeError):
    """Bounded tool execution error with safe diagnostics."""


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    suffix = " [truncated]"
    limit = max(0, max_bytes - len(suffix.encode("utf-8")))
    clipped = encoded[:limit].decode("utf-8", errors="ignore")
    return clipped + suffix


@dataclass(frozen=True)
class ToolContext:
    workspace: Path
    state_path: Path | None = None
    notes_db_path: Path | None = None
    redactor: SecretRedactor = field(default_factory=SecretRedactor)
    http_get: Callable[[str, float, int], bytes] | None = None
    app_launcher: Callable[[list[str]], None] | None = None
    url_opener: Callable[[str], bool] | None = None
    key_sender: Callable[[int, int], None] | None = None
    clipboard_get: Callable[[], str] | None = None
    clipboard_set: Callable[[str], None] | None = None

    def __post_init__(self):
        try:
            workspace = Path(self.workspace).resolve(strict=True)
            if not workspace.is_dir():
                raise ValueError
        except (OSError, ValueError, RuntimeError):
            raise ToolPolicyError("Invalid tool workspace") from None
        object.__setattr__(self, "workspace", workspace)
        if self.state_path is not None:
            try:
                state_path = Path(self.state_path)
                if not state_path.is_absolute():
                    state_path = (workspace / state_path).resolve()
                else:
                    state_path = state_path.resolve()
                if not state_path.is_relative_to(workspace):
                    raise ValueError
            except (OSError, ValueError, RuntimeError):
                raise ToolPolicyError("Invalid tool state path") from None
            object.__setattr__(self, "state_path", state_path)
        notes_path = self.notes_db_path
        if notes_path is None:
            notes_path = (workspace / "data" / "jarvis_notes.sqlite3").resolve()
        else:
            try:
                notes_path = Path(notes_path)
                if not notes_path.is_absolute():
                    notes_path = (workspace / notes_path).resolve()
                else:
                    notes_path = notes_path.resolve()
                if not notes_path.is_relative_to(workspace) or notes_path.is_dir():
                    raise ValueError
            except (OSError, ValueError, RuntimeError):
                raise ToolPolicyError("Invalid notes database path") from None
        object.__setattr__(self, "notes_db_path", notes_path)


def _validate_property_schema(name: str, prop: dict) -> None:
    if not isinstance(name, str) or not name or not isinstance(prop, dict):
        raise ToolPolicyError("Invalid property schema")
    prop_type = prop.get("type")
    if prop_type not in {"string", "integer", "boolean", "array"}:
        raise ToolPolicyError("Unsupported schema property type")
    if prop_type == "array":
        items = prop.get("items")
        if not isinstance(items, dict) or items.get("type") not in {"string", "integer"}:
            raise ToolPolicyError("Invalid array items schema")


def _validate_value(value, schema: dict):
    prop_type = schema.get("type")
    if prop_type == "string":
        if not isinstance(value, str):
            raise ValueError("Expected string")
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if min_len is not None and len(value) < min_len:
            raise ValueError("String below minimum length")
        if max_len is not None and len(value) > max_len:
            raise ValueError("String exceeds maximum length")
        enum = schema.get("enum")
        if enum is not None and value not in enum:
            raise ValueError("Value not in allowed enum")
        return value
    if prop_type == "integer":
        if type(value) is not int:
            raise ValueError("Expected integer")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and value < minimum:
            raise ValueError("Integer below minimum")
        if maximum is not None and value > maximum:
            raise ValueError("Integer above maximum")
        return value
    if prop_type == "boolean":
        if type(value) is not bool:
            raise ValueError("Expected boolean")
        return value
    if prop_type == "array":
        if not isinstance(value, list):
            raise ValueError("Expected array")
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if min_items is not None and len(value) < min_items:
            raise ValueError("Array below minimum length")
        if max_items is not None and len(value) > max_items:
            raise ValueError("Array exceeds maximum length")
        item_schema = schema["items"]
        return [_validate_value(item, item_schema) for item in value]
    raise ValueError("Unsupported property type")


def _validate_schema(schema: dict, arguments: dict) -> dict:
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    properties = schema["properties"]
    required = schema["required"]
    extra = set(arguments) - set(properties)
    if extra:
        raise ValueError("Unexpected tool arguments")
    missing = [key for key in required if key not in arguments]
    if missing:
        raise ValueError("Missing required tool arguments")
    normalized = {}
    for key, value in arguments.items():
        normalized[key] = _validate_value(value, properties[key])
    return normalized


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict
    risk: Literal["read", "low", "risky"]
    approval_mode: Literal["auto", "auto_logged", "approve_exact"]
    timeout: float
    handler: Callable[[dict, ToolContext], dict]
    validator: Callable[[dict, ToolContext], dict] | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not _TOOL_NAME.fullmatch(self.name):
            raise ToolPolicyError("Invalid tool name")
        if not isinstance(self.description, str) or not self.description.strip() or len(self.description) > 300:
            raise ToolPolicyError("Invalid tool description")
        if self.risk not in _RISK_APPROVAL or _RISK_APPROVAL[self.risk] != self.approval_mode:
            raise ToolPolicyError("Invalid risk/approval pairing")
        if type(self.timeout) not in (int, float) or not 0.5 <= float(self.timeout) <= 60.0:
            raise ToolPolicyError("Invalid tool timeout")
        if not callable(self.handler):
            raise ToolPolicyError("Tool handler must be callable")
        if self.validator is not None and not callable(self.validator):
            raise ToolPolicyError("Tool validator must be callable")
        params = self.parameters
        if (not isinstance(params, dict) or params.get("type") != "object"
                or params.get("additionalProperties") is not False):
            raise ToolPolicyError("Tool parameters must be a strict object schema")
        properties = params.get("properties")
        required = params.get("required")
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise ToolPolicyError("Tool parameters must declare properties and required")
        for prop_name, prop_schema in properties.items():
            _validate_property_schema(prop_name, prop_schema)
        if any(not isinstance(req, str) or req not in properties for req in required):
            raise ToolPolicyError("Tool required fields must be declared properties")
        # Freeze schema serialization early to reject NaN/Infinity or non-JSON types.
        json.dumps(params, allow_nan=False)

    @property
    def requires_approval(self) -> bool:
        return self.risk == "risky" or self.approval_mode == "approve_exact"

    def to_tool_definition(self) -> ToolDefinition:
        return ToolDefinition(
            self.name,
            self.description,
            json.dumps(self.parameters, allow_nan=False),
        )


class ToolRegistry:
    def __init__(self):
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        if not isinstance(spec, ToolSpec):
            raise ToolPolicyError("Expected ToolSpec")
        if spec.name in self._specs:
            raise ToolPolicyError(f"Duplicate tool registration: {spec.name}")
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._specs.keys())

    def list_specs(self, *, risk: str | None = None) -> tuple[ToolSpec, ...]:
        if risk is None:
            return tuple(self._specs.values())
        return tuple(spec for spec in self._specs.values() if spec.risk == risk)

    def definitions(self, names: Iterable[str] | None = None) -> tuple[ToolDefinition, ...]:
        if names is None:
            selected = self._specs.values()
        else:
            selected = []
            for name in names:
                spec = self._specs.get(name)
                if spec is None:
                    raise ToolPolicyError(f"Unknown tool: {name}")
                selected.append(spec)
        return tuple(spec.to_tool_definition() for spec in selected)

    def validate_call(self, name: str, arguments: dict, context: ToolContext) -> dict:
        spec = self._specs.get(name)
        if spec is None:
            raise ToolPolicyError(f"Unknown tool: {name}")
        normalized = _validate_schema(spec.parameters, arguments)
        if spec.validator is not None:
            normalized = spec.validator(normalized, context)
            if not isinstance(normalized, dict):
                raise ToolPolicyError("Validator must return normalized arguments")
        return normalized

    def authorize(self, name: str, arguments: dict, context: ToolContext, *, approved: bool = False) -> tuple[ToolSpec, dict]:
        normalized = self.validate_call(name, arguments, context)
        spec = self._specs[name]
        if spec.requires_approval and not approved:
            raise ApprovalRequiredError(f"Tool '{name}' requires explicit owner approval")
        return spec, normalized

    def execute(self, name: str, arguments: dict, context: ToolContext, *, approved: bool = False) -> dict:
        spec, normalized = self.authorize(name, arguments, context, approved=approved)
        raw = spec.handler(normalized, context)
        if not isinstance(raw, dict) or type(raw.get("ok")) is not bool or not isinstance(raw.get("evidence"), str):
            raise ToolExecutionError("Tool handler returned an invalid result")
        cleaned = context.redactor.clean(raw)
        prefix = "LOCAL [logged]: " if spec.risk == "low" else "LOCAL: "
        evidence = cleaned["evidence"]
        if not evidence.startswith(("LOCAL:", "LOCAL [logged]:")):
            evidence = prefix + evidence
        elif spec.risk == "low" and evidence.startswith("LOCAL: "):
            evidence = "LOCAL [logged]: " + evidence[len("LOCAL: "):]
        cleaned["evidence"] = _truncate_utf8(evidence, MAX_EVIDENCE_BYTES)
        return cleaned


class LocalToolConnector:
    """Picklable connector for OfflineRunner execution of local JARVIS tools."""

    def __init__(
        self,
        *,
        workspace: str,
        state_path: str | None = None,
        notes_db_path: str | None = None,
        approved: bool = False,
    ):
        self.workspace = str(workspace)
        self.state_path = None if state_path is None else str(state_path)
        self.notes_db_path = None if notes_db_path is None else str(notes_db_path)
        self.approved = bool(approved)

    def execute(self, name: str, arguments: dict) -> dict:
        from personal_dev_agent.tools import build_default_registry

        context = ToolContext(
            workspace=Path(self.workspace),
            state_path=None if self.state_path is None else Path(self.state_path),
            notes_db_path=None if self.notes_db_path is None else Path(self.notes_db_path),
        )
        registry = build_default_registry()
        try:
            result = registry.execute(name, arguments, context, approved=self.approved)
            return {"ok": bool(result["ok"]), "evidence": result["evidence"]}
        except ApprovalRequiredError:
            return {"ok": False, "evidence": "LOCAL: action requires owner approval", "error": "approval_required"}
        except (ToolPolicyError, ToolExecutionError, ValueError) as error:
            safe = context.redactor.clean(str(error)) or "tool_failed"
            return {"ok": False, "evidence": _truncate_utf8(f"LOCAL: {safe}", MAX_EVIDENCE_BYTES)}
