"""Local JARVIS tool registry and default tool registration."""
from personal_dev_agent.tools.apps import ALLOWED_APPS, register_app_tools
from personal_dev_agent.tools.files import register_file_tools, resolve_workspace_path
from personal_dev_agent.tools.notes import NotesTodoStore, register_notes_tools
from personal_dev_agent.tools.registry import (
    ApprovalRequiredError, LocalToolConnector, MAX_EVIDENCE_BYTES,
    ToolContext, ToolExecutionError, ToolPolicyError, ToolRegistry, ToolSpec,
)
from personal_dev_agent.tools.risky import ShellPolicy, register_risky_tools
from personal_dev_agent.tools.system import register_system_tools
from personal_dev_agent.tools.web import register_web_tools, validate_public_https_url


def build_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_system_tools(registry)
    register_web_tools(registry)
    register_file_tools(registry)
    register_app_tools(registry)
    register_notes_tools(registry)
    register_risky_tools(registry)
    return registry


__all__ = [
    "ALLOWED_APPS",
    "ApprovalRequiredError",
    "LocalToolConnector",
    "MAX_EVIDENCE_BYTES",
    "NotesTodoStore",
    "ShellPolicy",
    "ToolContext",
    "ToolExecutionError",
    "ToolPolicyError",
    "ToolRegistry",
    "ToolSpec",
    "build_default_registry",
    "resolve_workspace_path",
    "validate_public_https_url",
]
