"""Trusted image entrypoint. No application package or host filesystem needed."""
import json
import os
from pathlib import Path, PurePosixPath
import sys
import time


def main():
    # This environment contains image defaults only, but minimize it again before
    # executing generated code. Nothing from the API process is forwarded.
    os.environ.clear()
    if sys.argv[1:] == ["idle"]:
        while True:
            time.sleep(3600)
    raw = sys.stdin.buffer.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError
    payload = json.loads(raw)
    if (set(payload) not in ({"files", "entrypoint"}, {"files", "entrypoint", "operation"})
            or not isinstance(payload["files"], dict)):
        raise ValueError
    files = payload["files"]
    operation = payload.get("operation", "python")
    if (not 1 <= len(files) <= 100 or operation not in {"python", "unittest", "stage"}
            or (operation == "python" and payload["entrypoint"] not in files)):
        raise ValueError
    for name, content in files.items():
        parts = name.split("/")
        if (not isinstance(content, str) or len(content.encode("utf-8")) > 65536
                or PurePosixPath(name).is_absolute() or "\\" in name or ":" in name
                or any(part in {"", ".", ".."} for part in parts)):
            raise ValueError
        path = Path("/work") / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="")
    if operation == "stage":
        return
    entrypoint = payload["entrypoint"]
    if operation == "python" and not entrypoint.endswith(".py"):
        raise ValueError
    # Replace PID 1 so there is no credential-bearing supervising Python process
    # inside the container. Local source imports are intentional after -I startup.
    launcher = "import runpy,sys; sys.path.insert(0, '/work'); runpy.run_path(sys.argv[1], run_name='__main__')"
    arguments = ["python", "-I", "-B", "-c", launcher, "/work/" + entrypoint] if operation == "python" else [
        "python", "-I", "-B", "-c", "import runpy,sys; sys.path.insert(0, '/work'); sys.argv=['unittest','discover','-s','tests','-v']; runpy.run_module('unittest',run_name='__main__')"]
    os.execve("/usr/local/bin/python", arguments,
              {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
               "PYTHONUNBUFFERED": "1"})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("Worker input rejected", file=sys.stderr)
        sys.exit(64)
