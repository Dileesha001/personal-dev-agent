import copy
import json
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.worker import DockerWorker, WorkerError, WorkerLimits
from personal_dev_agent.worker.docker import ENTRYPOINT, LABEL, PROXIES, TMPFS, _payload
from personal_dev_agent.worker.host_process import HostCommandError


IMAGE = "sha256:" + "a" * 64


class WorkerPolicyTests(unittest.TestCase):
    def test_bad_files_never_reach_runtime(self):
        invalid = [{}, [], {"../main.py": "x"}, {"/main.py": "x"}, {"C:/main.py": "x"},
                   {"main.py:stream": "x"}, {"main.py": b"x"}, {"main.py": "x" * 65537},
                   {".env": "x", "main.py": "x"}, {"data/main.py": "x"}, {"src\\main.py": "x"},
                   {"main.py": "x", "MAIN.PY": "x"}, {"main.py": "\ud800"}, {"NUL": "x"},
                   {"main.py ": "x"}, {"main.py": "x", "src/../file": "x"},
                   {"main.py": "x", "src": "file", "src/a.py": "collision"}]
        with patch("subprocess.run") as command, patch("subprocess.Popen") as process:
            for files in invalid:
                with self.subTest(files=list(files) if isinstance(files, dict) else files), self.assertRaises(WorkerError):
                    DockerWorker(IMAGE).run(files)
            command.assert_not_called()
            process.assert_not_called()

    def test_aggregate_input_and_file_count_are_bounded(self):
        for files in ({f"file{i}.py": "x" for i in range(101)},
                      {f"file{i}.py": "x" * 65536 for i in range(17)}):
            with self.assertRaises(WorkerError):
                _payload(files, "file0.py")
        self.assertIn(b'"entrypoint": "main.py"', _payload({"main.py": "print(1)"}, "main.py"))

    def test_image_tags_and_invalid_limits_are_rejected(self):
        for image in ("python:latest", "--privileged", "sha256:abc", None):
            with self.subTest(image=image), self.assertRaises(WorkerError):
                DockerWorker(image)
        for kwargs in ({"timeout_seconds": 0}, {"timeout_seconds": 61}, {"memory_mb": 63},
                       {"memory_mb": 513}, {"output_bytes": 65537}, {"output_bytes": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(WorkerError):
                WorkerLimits(**kwargs)

    def test_cancelled_job_does_not_contact_docker(self):
        cancel = threading.Event()
        cancel.set()
        with patch("subprocess.run") as command, self.assertRaisesRegex(WorkerError, "cancelled_before_dispatch"):
            DockerWorker(IMAGE).run({"main.py": "print(1)"}, cancel=cancel)
        command.assert_not_called()

    def test_missing_docker_fails_without_local_execution_fallback(self):
        with patch("personal_dev_agent.worker.docker.run_command", side_effect=HostCommandError("sensitive host path")), \
                patch("personal_dev_agent.worker.docker.start_command") as process, self.assertRaises(WorkerError) as caught:
            DockerWorker(IMAGE).run({"main.py": "raise Exception('must not execute')"})
        self.assertNotIn("sensitive", str(caught.exception))
        process.assert_not_called()

    def test_remote_daemon_is_rejected_before_dispatch(self):
        worker = DockerWorker(IMAGE)
        for endpoint in ("tcp://remote:2375", "ssh://remote", "npipe:////remote/pipe/docker_engine", "unix://remote/socket"):
            with self.subTest(endpoint=endpoint), patch.object(worker, "_json", return_value=[
                    {"Endpoints": {"docker": {"Host": endpoint}}}]), patch("subprocess.Popen") as process, \
                    self.assertRaisesRegex(WorkerError, "local_docker_required"):
                worker.run({"main.py": "print(1)"})
            process.assert_not_called()

    def test_missing_resource_enforcement_fails_closed(self):
        worker = DockerWorker(IMAGE)
        for info in ({"OSType": "windows"}, {"OSType": "linux", "CgroupVersion": "2", "MemoryLimit": False}):
            with self.subTest(info=info), patch.object(worker, "_json", side_effect=[
                [{"Endpoints": {"docker": {"Host": "unix:///var/run/docker.sock"}}}], info]), \
                    self.assertRaisesRegex(WorkerError, "isolation_unavailable"):
                worker.run({"main.py": "print(1)"})

    def fixture(self):
        image = {"Env": ["PATH=/usr/local/bin:/usr/bin:/bin"]}
        config = {"Entrypoint": ENTRYPOINT, "User": "10001:10001", "WorkingDir": "/work",
                  "Labels": {LABEL: "test"}, "Env": image["Env"] + [key + "=" for key in PROXIES]}
        host = {"NetworkMode": "none", "ReadonlyRootfs": True, "Privileged": False, "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges=true"], "IpcMode": "private", "CgroupnsMode": "private",
                "Memory": 134217728, "MemorySwap": 134217728, "NanoCpus": 500000000, "PidsLimit": 32,
                "Tmpfs": TMPFS, "LogConfig": {"Type": "none"}}
        return image, {"Image": IMAGE, "Config": config, "HostConfig": host}

    def test_daemon_policy_drift_and_injected_proxy_credentials_are_rejected(self):
        image, container = self.fixture()
        worker = DockerWorker(IMAGE)
        worker._verify(container, "test", image)
        changes = [("HostConfig", "NetworkMode", "host"), ("HostConfig", "Memory", 0),
                   ("HostConfig", "Binds", ["/home:/host"]), ("HostConfig", "Privileged", True),
                   ("HostConfig", "SecurityOpt", ["seccomp=unconfined"]), ("Config", "User", "0"),
                   ("HostConfig", "SecurityOpt", ["no-new-privileges=true", "seccomp=unconfined"]),
                   ("Config", "Env", ["HTTP_PROXY=http://user:password@proxy"])]
        for section, key, value in changes:
            altered = copy.deepcopy(container)
            altered[section][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(WorkerError, "worker_policy_mismatch"):
                worker._verify(altered, "test", image)

    def test_policy_failure_removes_container_without_starting_code(self):
        worker = DockerWorker(IMAGE)
        with patch.object(worker, "_preflight", return_value={}), \
                patch.object(worker, "_command") as command, patch.object(worker, "_json", return_value=[{}]), \
                patch.object(worker, "_verify", side_effect=WorkerError("worker_policy_mismatch")), \
                patch("subprocess.Popen") as process, self.assertRaisesRegex(WorkerError, "worker_policy_mismatch"):
            worker.run({"main.py": "print(1)"})
        process.assert_not_called()
        self.assertEqual(command.call_args.args[:3], ("container", "rm", "--force"))

    def test_cleanup_failure_is_never_reported_as_success(self):
        worker = DockerWorker(IMAGE)
        with patch.object(worker, "_preflight", return_value={}), \
                patch.object(worker, "_command", side_effect=WorkerError("docker_control_failed")), \
                self.assertRaisesRegex(WorkerError, "worker_cleanup_unconfirmed"):
            worker.run({"main.py": "print(1)"})
