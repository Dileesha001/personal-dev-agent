from pathlib import Path


def allows(action: str, target: Path, workspace: Path) -> bool:
    """Only authorize workspace reads; callers must enforce this before access.

    This helper is not an OS sandbox. No filesystem executor is implemented yet.
    """
    if action != "read_workspace":
        return False
    return target.resolve().is_relative_to(workspace.resolve())
