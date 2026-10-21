"""Explicit Docker integration suite. Missing runtime/image is an error, no skips."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.worker import DockerWorker, WorkerLimits
from personal_dev_agent.state.redaction import SecretRedactor


class DockerIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = os.environ["PDA_TEST_WORKER_IMAGE"]
        cls.worker = DockerWorker(cls.image, limits=WorkerLimits(timeout_seconds=15))
        cls.worker._preflight()

    def run_code(self, code, *, worker=None, files=None, expected="completed", cancel=None):
        worker = self.worker if worker is None else worker
        result = worker.run({"main.py": code, **(files or {})}, cancel=cancel)
        self.assertEqual(result.status, expected, result)
        self.assertTrue(result.cleanup_confirmed)
        remaining = worker._command("container", "ls", "--all", "--filter", "name=^/" + result.container_name + "$",
                                    "--format", "{{.ID}}")
        self.assertEqual(remaining.strip(), b"")
        return result

    def test_generated_edit_and_tests_run_only_in_disposable_workspace(self):
        code = """from pathlib import Path
import unittest
Path('slug.py').write_text('def slug(value):\\n    return value.strip().lower().replace(\" \", \"-\")\\n')
suite = unittest.defaultTestLoader.discover('tests')
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
"""
        result = self.run_code(code, files={"tests/test_slug.py": "import unittest\nfrom slug import slug\nclass SlugTest(unittest.TestCase):\n def test_slug(self):\n  self.assertEqual(slug(' Hello World '), 'hello-world')\n"})
        self.assertIn("OK", result.stderr)
        self.run_code("from pathlib import Path\nassert not Path('slug.py').exists()\nprint('workspace is fresh')")

    def test_host_credentials_files_and_docker_socket_are_inaccessible(self):
        with tempfile.TemporaryDirectory() as directory:
            sentinel = Path(directory) / "host-private.txt"
            sentinel.write_text("host-only-private-sentinel", encoding="utf-8")
            code = f"""import os
from pathlib import Path
assert 'PDA_HOST_SECRET' not in os.environ
assert not Path({str(sentinel)!r}).exists()
for path in ['/root/.aws/credentials', '/root/.ssh/id_rsa', '/var/run/docker.sock', '/host', '/mnt/host', '/run/desktop/mnt/host']:
 assert not Path(path).exists(), path
assert not any(key.startswith(('AWS_', 'OPENAI_', 'DOCKER_')) for key in os.environ)
print('host boundaries denied')
"""
            with patch.dict(os.environ, {"PDA_HOST_SECRET": "host-only-private-sentinel", "AWS_SECRET_ACCESS_KEY": "host-only-private-sentinel"}):
                result = self.run_code(code)
            self.assertNotIn("host-only-private-sentinel", result.stdout + result.stderr)
            self.assertEqual(sentinel.read_text(), "host-only-private-sentinel")

    def test_network_nonroot_capabilities_seccomp_and_readonly_root(self):
        self.run_code("""import os, socket
from pathlib import Path
assert os.getuid() == 10001
status = Path('/proc/self/status').read_text()
assert 'CapEff:\\t0000000000000000' in status
assert 'NoNewPrivs:\\t1' in status
assert 'Seccomp:\\t2' in status
assert list(Path('/sys/class/net').iterdir())[0].name == 'lo'
assert len(list(Path('/sys/class/net').iterdir())) == 1
for address in ['1.1.1.1', '169.254.169.254', '192.168.65.254']:
 sock = socket.socket()
 sock.settimeout(0.3)
 try:
  sock.connect((address, 443))
 except OSError:
  pass
 else:
  raise AssertionError('network available')
 finally:
  sock.close()
try:
 Path('/etc/pda-test').write_text('must fail')
except OSError:
 pass
else:
 raise AssertionError('root filesystem writable')
print('kernel restrictions verified')
""")

    def test_timeout_kills_infinite_code_and_descendant(self):
        worker = DockerWorker(self.image, limits=WorkerLimits(timeout_seconds=2))
        self.run_code("import subprocess, time\nsubprocess.Popen(['python','-c','import time;time.sleep(120)'])\nwhile True: time.sleep(1)",
                      worker=worker, expected="timeout")

    def test_cancellation_stops_running_container(self):
        cancel = threading.Event()
        worker = DockerWorker(self.image, limits=WorkerLimits(timeout_seconds=30))
        timer = threading.Timer(5, cancel.set)
        timer.start()
        try:
            self.run_code("import time\nwhile True: time.sleep(1)", worker=worker, cancel=cancel, expected="cancelled")
        finally:
            timer.cancel()

    def test_output_flood_is_bounded_and_container_is_removed(self):
        worker = DockerWorker(self.image, limits=WorkerLimits(output_bytes=8192))
        result = self.run_code("import os\nwhile True: os.write(1,b'x'*4096)", worker=worker, expected="output_limit")
        self.assertLessEqual(len((result.stdout + result.stderr).encode()), 8192)

    def test_memory_limit_kills_overallocation(self):
        self.run_code("data=bytearray(512*1024*1024)\nprint(len(data))", expected="oom_killed")

    def test_process_and_storage_limits_are_enforced(self):
        result = self.run_code("""import errno, os, signal, time
from pathlib import Path
assert Path('/sys/fs/cgroup/pids.max').read_text().strip() == '32'
assert Path('/sys/fs/cgroup/memory.max').read_text().strip() == '134217728'
assert Path('/sys/fs/cgroup/memory.swap.max').read_text().strip() == '0'
quota, period = map(int, Path('/sys/fs/cgroup/cpu.max').read_text().split())
assert quota / period == 0.5
children=[]
try:
 for _ in range(64):
  pid=os.fork()
  if pid == 0:
   time.sleep(30)
   os._exit(0)
  children.append(pid)
except OSError as error:
 assert error.errno == errno.EAGAIN
else:
 raise AssertionError('pids limit missing')
finally:
 for pid in children:
  os.kill(pid, signal.SIGKILL)
 for pid in children:
  os.waitpid(pid, 0)
assert len(children) <= 31
for target, size in [('/work/full', 40), ('/tmp/full', 12)]:
 try:
  with open(target, 'wb') as output:
   for _ in range(size): output.write(b'x'*1024*1024)
 except OSError as error:
  assert error.errno == errno.ENOSPC
 else:
  raise AssertionError('storage cap missing')
print('resource caps verified')
""")
        self.assertIn("resource caps verified", result.stdout)

    def test_failure_exit_and_stderr_are_retained(self):
        result = self.run_code("import sys\nprint('failure evidence',file=sys.stderr)\nsys.exit(7)", expected="failed")
        self.assertEqual(result.exit_code, 7)
        self.assertIn("failure evidence", result.stderr)

    def test_returned_output_is_redacted(self):
        worker = DockerWorker(self.image, redactor=SecretRedactor({"EXAMPLE_SECRET": "worker-output-fixture"}))
        result = self.run_code("print('worker-output-fixture')", worker=worker)
        self.assertNotIn("worker-output-fixture", result.stdout)
        self.assertIn("[REDACTED]", result.stdout)

    def test_linux_host_process_guard_stops_descendants_after_controller_loss(self):
        package = Path(__file__).resolve().parents[2] / "personal_dev_agent/worker"
        code = '''import os,sys,time,subprocess
from pathlib import Path
leaf="from pathlib import Path;import os,time;Path('/tmp/leaf.pid').write_text(str(os.getpid()));time.sleep(120)"
child="import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',"+repr(leaf)+"]);time.sleep(120)"
controller="import sys,os;sys.path.insert(0,'/work');from host_process import run_command;run_command([sys.executable,'-c',"+repr(child)+"],cwd='/work',env=dict(os.environ),timeout=120)"
process=subprocess.Popen([sys.executable,'-I','-c',controller])
deadline=time.monotonic()+6
while not Path('/tmp/leaf.pid').exists() and time.monotonic()<deadline:
 time.sleep(0.02)
assert Path('/tmp/leaf.pid').exists()
pid=int(Path('/tmp/leaf.pid').read_text())
process.kill();process.wait(timeout=3)
deadline=time.monotonic()+4
while time.monotonic()<deadline:
 try:
  state=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[0]
  if state=='Z':break
 except FileNotFoundError:break
 time.sleep(0.02)
else:raise AssertionError('Linux host command descendant survived')
print('Linux process guard verified')
'''
        result = self.run_code(code, files={name: (package / name).read_text(encoding="utf-8")
                                           for name in ("host_process.py", "process_guard.py")})
        self.assertIn("Linux process guard verified", result.stdout)
