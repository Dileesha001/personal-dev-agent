"""Allow-listed workspace file listing, reading, and searching tools."""
from fnmatch import fnmatchcase
import ntpath
import os
from pathlib import Path, PureWindowsPath
import stat

from personal_dev_agent.policy.workspace import (
    _DENIED_DIRS, _DENIED_NAMES, WorkspaceReadError, WorkspaceReader,
)
from personal_dev_agent.tools.registry import ToolContext, ToolPolicyError, ToolRegistry, ToolSpec

_EXTRA_DENIED_DIRS = _DENIED_DIRS | {".venv-voice"}
_MAX_SCAN_FILES = 500


def _is_denied_part(part: str) -> bool:
    folded = part.casefold()
    return folded in _EXTRA_DENIED_DIRS or any(fnmatchcase(folded, pattern) for pattern in _DENIED_NAMES)


def _is_runtime_protected(target: Path, context: ToolContext) -> bool:
    for protected in (context.state_path, context.notes_db_path):
        if protected is None:
            continue
        parent = protected.parent
        if ((parent != context.workspace and target.is_relative_to(parent))
                or target == protected
                or (target.parent == parent and target.name.startswith(protected.name + "-"))):
            return True
    return False


def _is_link_or_reparse(metadata: os.stat_result) -> bool:
    return bool(
        stat.S_ISLNK(metadata.st_mode)
        or (getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
    )


def resolve_workspace_path(
    context: ToolContext,
    relative_path: str,
    *,
    allow_root: bool = False,
    must_exist: bool = True,
) -> Path:
    """Resolve a safe workspace-relative path without symlink escapes or sensitive files."""
    if not isinstance(relative_path, str):
        raise ToolPolicyError("invalid_path")
    if allow_root and relative_path == ".":
        resolved_root = context.workspace.resolve(strict=True)
        if not resolved_root.is_dir():
            raise ToolPolicyError("workspace_unavailable")
        return resolved_root
    if (not 1 <= len(relative_path) <= 500 or "\\" in relative_path or ":" in relative_path
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in relative_path)
            or PureWindowsPath(relative_path).drive or relative_path.startswith("/")):
        raise ToolPolicyError("invalid_path")
    parts = relative_path.split("/")
    if any(part in {"", ".", ".."} or part.endswith((".", " ")) or ntpath.isreserved(part) for part in parts):
        raise ToolPolicyError("invalid_path")
    if any(_is_denied_part(part) for part in parts):
        raise ToolPolicyError("excluded_path")
    target = context.workspace.joinpath(*parts)
    if _is_runtime_protected(target, context):
        raise ToolPolicyError("excluded_path")
    current = context.workspace
    for index, part in enumerate(parts):
        current = current / part
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            if must_exist:
                raise ToolPolicyError("path_not_found") from None
            # Remaining non-existent segments cannot be symlinks; check parent containment below.
            break
        except OSError:
            raise ToolPolicyError("path_unavailable") from None
        if _is_link_or_reparse(metadata):
            raise ToolPolicyError("linked_path")
        if index < len(parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            raise ToolPolicyError("invalid_path")
    resolved = target.resolve(strict=must_exist)
    if not resolved.is_relative_to(context.workspace):
        raise ToolPolicyError("outside_workspace")
    if must_exist and resolved != target:
        raise ToolPolicyError("linked_path")
    return target


def _list_files(args: dict, context: ToolContext) -> dict:
    rel = args.get("path", ".")
    max_entries = args.get("max_entries", 100)
    target = resolve_workspace_path(context, rel, allow_root=True, must_exist=True)
    if not target.is_dir():
        raise ToolPolicyError("not_a_directory")
    entries = []
    for entry in sorted(target.iterdir(), key=lambda item: item.name.casefold()):
        if _is_denied_part(entry.name) or _is_runtime_protected(entry, context):
            continue
        try:
            meta = entry.lstat()
        except OSError:
            continue
        if _is_link_or_reparse(meta):
            continue
        kind = "dir" if stat.S_ISDIR(meta.st_mode) else "file" if stat.S_ISREG(meta.st_mode) else "other"
        if kind == "other":
            continue
        entries.append({"name": entry.name, "type": kind, "size": meta.st_size if kind == "file" else 0})
        if len(entries) >= max_entries:
            break
    lines = [f"{item['type']:>4}  {item['size']:>8}  {item['name']}" for item in entries]
    summary = "\n".join(lines) if lines else "(empty directory)"
    return {
        "ok": True,
        "path": rel,
        "entries": entries,
        "evidence": f"LOCAL: listed {len(entries)} entries in {rel}\n{summary}",
    }


def _read_file(args: dict, context: ToolContext) -> dict:
    rel = args["path"]
    resolve_workspace_path(context, rel, allow_root=False, must_exist=True)
    reader = WorkspaceReader(context.workspace, state_path=context.state_path, redactor=context.redactor)
    try:
        result = reader.read_text(rel)
    except WorkspaceReadError as error:
        raise ToolPolicyError(str(error)) from None
    return {
        "ok": True,
        "path": result.path,
        "bytes_read": result.bytes_read,
        "redacted": result.redacted,
        "content": result.text,
        "evidence": f"LOCAL: read {result.path} ({result.bytes_read} bytes)\n{result.text}",
    }


def _search_files(args: dict, context: ToolContext) -> dict:
    query = args["query"]
    rel = args.get("path", ".")
    case_sensitive = args.get("case_sensitive", False)
    max_results = args.get("max_results", 20)
    root = resolve_workspace_path(context, rel, allow_root=True, must_exist=True)
    if not root.is_dir():
        raise ToolPolicyError("not_a_directory")
    reader = WorkspaceReader(context.workspace, state_path=context.state_path, redactor=context.redactor)
    needle = query if case_sensitive else query.casefold()
    matches = []
    scanned = 0
    stack = [root]
    while stack and scanned < _MAX_SCAN_FILES and len(matches) < max_results:
        current = stack.pop()
        try:
            children = sorted(current.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            continue
        subdirs = []
        for child in children:
            if _is_denied_part(child.name) or _is_runtime_protected(child, context):
                continue
            try:
                meta = child.lstat()
            except OSError:
                continue
            if _is_link_or_reparse(meta):
                continue
            if stat.S_ISDIR(meta.st_mode):
                subdirs.append(child)
            elif stat.S_ISREG(meta.st_mode):
                scanned += 1
                rel_file = child.relative_to(context.workspace).as_posix()
                try:
                    text_obj = reader.read_text(rel_file)
                except WorkspaceReadError:
                    continue
                for line_no, line in enumerate(text_obj.text.splitlines(), start=1):
                    haystack = line if case_sensitive else line.casefold()
                    if needle in haystack:
                        matches.append({"path": rel_file, "line": line_no, "text": line[:200]})
                        if len(matches) >= max_results:
                            break
                if scanned >= _MAX_SCAN_FILES or len(matches) >= max_results:
                    break
        stack.extend(reversed(subdirs))
    lines = [f"{m['path']}:{m['line']}: {m['text']}" for m in matches]
    summary = "\n".join(lines) if lines else "No matches found."
    return {
        "ok": True,
        "matches": matches,
        "scanned_files": scanned,
        "evidence": f"LOCAL: {len(matches)} matches across {scanned} files\n{summary}",
    }


def register_file_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="list_files",
        description="List non-sensitive files and directories inside the workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
                "max_entries": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=8.0,
        handler=_list_files,
    ))
    registry.register(ToolSpec(
        name="read_file",
        description="Read a bounded UTF-8 text file inside the workspace with secret redaction.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=8.0,
        handler=_read_file,
    ))
    registry.register(ToolSpec(
        name="search_files",
        description="Search non-sensitive UTF-8 workspace files for a text substring.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "path": {"type": "string", "minLength": 1, "maxLength": 500},
                "case_sensitive": {"type": "boolean"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=8.0,
        handler=_search_files,
    ))
