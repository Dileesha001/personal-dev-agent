"""Deterministically zip reviewed runtime source; never include local state."""
import hashlib
from pathlib import Path
import zipfile


def package(destination):
    root = Path(__file__).resolve().parents[1]
    source = root / "personal_dev_agent"
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.suffix not in {".py", ".html", ".js", ".css"} or not path.is_file():
                continue
            if path.is_symlink() or any(part.startswith(".") for part in path.relative_to(source).parts):
                raise ValueError("unsafe_runtime_source")
            entry = zipfile.ZipInfo(path.relative_to(root).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, path.read_bytes())
        for relative in ("deployment/cloud_worker_host.py", "deployment/worker/Dockerfile",
                         "deployment/worker/bootstrap.py", "deployment/worker/collect.py"):
            path = root / relative
            if path.is_symlink() or not path.is_file():
                raise ValueError("unsafe_worker_source")
            entry = zipfile.ZipInfo(relative, date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, path.read_bytes())
    return hashlib.sha256(destination.read_bytes()).hexdigest()


if __name__ == "__main__":
    print(package(".setup-temp/runtime.zip"))
