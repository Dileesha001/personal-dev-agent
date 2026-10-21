"""Linux-only trusted host-command supervisor, isolated Python startup required."""
import ctypes
import os
import signal
import subprocess
import sys
import threading


def main():
    watch = int(sys.argv[1])
    supervisor_pid = os.getpid()
    def child_guard():
        # Called before any supervisor threads exist. Kill the direct Git process
        # if this supervisor dies; normal API death also kills the process group.
        libc = ctypes.CDLL(None)
        if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != supervisor_pid:
            os._exit(125)
    process = subprocess.Popen(sys.argv[2:], start_new_session=True, preexec_fn=child_guard,
                               stdin=sys.stdin.buffer, stdout=sys.stdout.buffer, stderr=sys.stderr.buffer)
    def stop(*unused):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    def monitor():
        try:
            while os.read(watch, 1):
                pass
        finally:
            stop()
    signal.signal(signal.SIGTERM, stop)
    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    code = process.wait()
    stop()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main())
