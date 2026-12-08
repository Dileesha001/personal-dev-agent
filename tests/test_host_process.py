import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from personal_dev_agent.worker.host_process import run_command, HostCommandStopped, HostCommandError
from personal_dev_agent.worker.journal import process_identity


class HostProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup_temp)
        self.root = Path(self.temp.name).resolve()

    def _cleanup_temp(self):
        for attempt in range(20):
            try:
                self.temp.cleanup()
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.1)

    def wait_file(self, path):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if path.exists() and path.read_text().strip():
                return
            time.sleep(0.02)
        self.fail("trusted test child did not start")

    def assert_gone(self, pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if process_identity(pid) is None:
                return
            time.sleep(0.02)
        self.fail("host child remained active")

    def child_code(self, path, mid_path=None):
        leaf = "from pathlib import Path;import os,time;Path(" + repr(str(path)) + ").write_text(str(os.getpid()));time.sleep(120)"
        mid_write = (
            "from pathlib import Path;import os;Path(" + repr(str(mid_path)) + ").write_text(str(os.getpid()));"
            if mid_path is not None
            else ""
        )
        return mid_write + "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c'," + repr(leaf) + "]);time.sleep(120)"

    def test_cancellation_stops_host_child_and_grandchild(self):
        marker = self.root / "child.pid"
        mid_marker = self.root / "mid.pid"
        cancel = threading.Event()
        def stop():
            self.wait_file(marker)
            cancel.set()
        thread = threading.Thread(target=stop)
        thread.start()
        with self.assertRaisesRegex(HostCommandStopped, "cancelled"):
            run_command([sys.executable, "-c", self.child_code(marker, mid_marker)], cwd=self.root, env=dict(os.environ),
                        timeout=10, cancel=cancel)
        thread.join(timeout=5)
        self.assert_gone(int(marker.read_text()))
        if mid_marker.exists() and mid_marker.read_text().strip():
            self.assert_gone(int(mid_marker.read_text()))

    def test_controller_death_stops_host_process_tree_without_python_finally(self):
        marker = self.root / "leaf.pid"
        mid_marker = self.root / "mid.pid"
        project = Path(__file__).resolve().parent.parent
        script = self.root / "controller.py"
        script.write_text("import sys,os\nsys.path.insert(0," + repr(str(project)) + ")\n"
            "from personal_dev_agent.worker.host_process import run_command\n"
            "run_command(" + repr([sys.executable, "-c", self.child_code(marker, mid_marker)]) + ",cwd=" + repr(str(self.root)) +
            ",env=dict(os.environ),timeout=120)\n", encoding="utf-8")
        controller = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            self.wait_file(marker)
            controller.kill()
            controller.wait(timeout=5)
            self.assert_gone(int(marker.read_text()))
            if mid_marker.exists() and mid_marker.read_text().strip():
                self.assert_gone(int(mid_marker.read_text()))
        finally:
            if controller.poll() is None:
                controller.kill()
                controller.wait(timeout=5)
            controller.stderr.close()

    def test_host_output_flood_and_deadline_are_bounded(self):
        with self.assertRaises(HostCommandError):
            run_command([sys.executable, "-c", "import os\nwhile True:os.write(1,b'x'*8192)"],
                        cwd=self.root, env=dict(os.environ), timeout=5)
        with self.assertRaisesRegex(HostCommandStopped, "timeout"):
            run_command([sys.executable, "-c", "import time;time.sleep(120)"], cwd=self.root, env=dict(os.environ), timeout=0.2)
