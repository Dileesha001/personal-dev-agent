from pathlib import Path


def allows(action: str, target: Path, workspace: Path) -> bool:
    """Only authorize workspace reads; callers must enforce this before access.

    This helper checks containment only, not secrets, size or file type. Actual
    text reads must use WorkspaceReader; neither API is an OS sandbox.
    """
    if action != "read_workspace":
        return False
    return target.resolve().is_relative_to(workspace.resolve())
