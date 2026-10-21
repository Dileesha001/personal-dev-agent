"""Bounded workspace DATA collector. Never import code from the job workspace."""
import os
from pathlib import Path
import signal
import stat
import sys
import tarfile
import time


def main():
    # Stop any test descendants before taking a snapshot. PID 1 is the trusted
    # idle bootstrap; all other processes are in this private PID namespace.
    own_pid = os.getpid()
    for _ in range(64):
        running = []
        for item in Path("/proc").iterdir():
            if not item.name.isdigit() or int(item.name) in {1, own_pid}:
                continue
            try:
                state = next(line for line in (item / "status").read_text().splitlines() if line.startswith("State:"))
                if state.split()[1] not in {"T", "t", "Z", "X"}:
                    running.append(int(item.name))
            except FileNotFoundError:
                continue
        if not running:
            break
        for pid in running:
            try:
                os.kill(pid, signal.SIGSTOP)
            except ProcessLookupError:
                pass
        time.sleep(0.01)
    else:
        raise ValueError
    count = total = 0
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        for directory, directories, files in os.walk("/work", followlinks=False):
            for name in sorted([*directories, *files]):
                path = Path(directory) / name
                info = path.lstat()
                count += 1
                if count > 250:
                    raise ValueError
                if stat.S_ISDIR(info.st_mode):
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                    raise ValueError
                total += info.st_size
                if total > 1_048_576:
                    raise ValueError
                archive.add(str(path), arcname=path.relative_to("/work").as_posix(), recursive=False)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("Workspace collection rejected", file=sys.stderr)
        sys.exit(65)
