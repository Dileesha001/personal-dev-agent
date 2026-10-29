"""Offline permission boundaries and credential isolation; no AWS requests."""
import unittest
from unittest.mock import patch

from deployment.hosting import template
from personal_dev_agent.worker.environment import control_environment
from personal_dev_agent.worker.docker import DockerWorker, WorkerError, _image_environment
from personal_dev_agent.worker.development import _git


class RuntimePermissionsTests(unittest.TestCase):
    def test_runtime_cannot_escalate_or_read_secrets(self):
        resources = template()["Resources"]
        role = resources["RuntimeRole"]["Properties"]
        self.assertEqual(role["AssumeRolePolicyDocument"]["Statement"][0]["Principal"],
                         {"Service": "lambda.amazonaws.com"})
        self.assertEqual(role["PermissionsBoundary"], {"Ref": "RuntimeBoundary"})
        policy = role["Policies"][0]["PolicyDocument"]
        self.assertEqual(policy, resources["RuntimeBoundary"]["Properties"]["PolicyDocument"])
        allowed = {action for statement in policy["Statement"] if statement["Effect"] == "Allow"
                   for action in statement["Action"]}
        self.assertEqual(allowed, {"dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
            "dynamodb:DeleteItem", "dynamodb:Query", "sqs:SendMessage",
            "logs:CreateLogStream", "logs:PutLogEvents"})
        deny = next(s for s in policy["Statement"] if "NotAction" in s)
        self.assertEqual(deny["Effect"], "Deny")
        self.assertEqual(set(deny["NotAction"]), allowed)
        # Each allowed operation also explicitly denies different resource ARNs.
        for statement in policy["Statement"]:
            if statement["Effect"] == "Allow":
                self.assertNotEqual(statement["Resource"], "*")
                self.assertIn({"Sid": statement["Sid"] + "OutsideScope", "Effect": "Deny",
                    "Action": statement["Action"], "NotResource": statement["Resource"]}, policy["Statement"])

    def test_worker_role_is_denied_even_with_future_resource_grants(self):
        resources = template()["Resources"]
        role = resources["WorkerRole"]["Properties"]
        trust = role["AssumeRolePolicyDocument"]["Statement"][0]
        self.assertEqual(trust["Principal"], {"Service": "ecs-tasks.amazonaws.com"})
        self.assertEqual(trust["Condition"]["StringEquals"]["aws:SourceAccount"], {"Ref": "AWS::AccountId"})
        self.assertIn("${AWS::Region}:${AWS::AccountId}", trust["Condition"]["ArnLike"]["aws:SourceArn"]["Fn::Sub"])
        self.assertEqual(role["PermissionsBoundary"], {"Ref": "WorkerBoundary"})
        expected = [{"Sid": "NoAwsCapabilities", "Effect": "Deny", "Action": "*", "Resource": "*"}]
        self.assertEqual(role["Policies"][0]["PolicyDocument"]["Statement"], expected)
        self.assertEqual(resources["WorkerBoundary"]["Properties"]["PolicyDocument"]["Statement"], expected)

    def test_control_process_environment_drops_all_application_and_credential_values(self):
        environment = {"PATH": "test-path", "SystemRoot": "Windows", "TEMP": "temp-dir",
            "AWS_ACCESS_KEY_ID": "SECRET", "AWS_SECRET_ACCESS_KEY": "SECRET", "AWS_SESSION_TOKEN": "SECRET",
            "AWS_PROFILE": "personal-dev-agent-setup", "AWS_SHARED_CREDENTIALS_FILE": "SECRET",
            "AGENT_OWNER_SECRET": "SECRET", "OPENAI_API_KEY": "SECRET", "GH_TOKEN": "SECRET",
            "GITHUB_TOKEN": "SECRET", "CUSTOM_PASSWORD": "SECRET", "HTTP_PROXY": "SECRET",
            "GIT_CONFIG_COUNT": "SECRET", "PYTHONPATH": "SECRET", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "SECRET"}
        self.assertEqual(control_environment(environment), {"PATH": "test-path", "SystemRoot": "Windows", "TEMP": "temp-dir"})

    def test_baked_image_secrets_and_unknown_environment_fail_before_dispatch(self):
        for entries in (["AWS_SECRET_ACCESS_KEY=SECRET"], ["AGENT_OWNER_SECRET=SECRET"],
                        ["CUSTOM_PASSWORD=SECRET"], ["PATH=/secret/path"], ["PYTHON_VERSION=SECRET"],
                        ["LANG=C", "LANG=C"], ["malformed"], {"PATH": "bad"}):
            with self.subTest(entries=entries), self.assertRaisesRegex(WorkerError, "worker_image_environment_denied"):
                _image_environment(entries)
        safe = ["PATH=/usr/local/bin:/usr/bin:/bin", "LANG=C.UTF-8", "PYTHON_VERSION=3.14.7"]
        self.assertEqual(_image_environment(safe)["PYTHON_VERSION"], "3.14.7")

    def test_docker_control_uses_filtered_environment(self):
        worker = DockerWorker("sha256:" + "a" * 64)
        with patch.dict("os.environ", {"AWS_SECRET_ACCESS_KEY": "SECRET", "AGENT_OWNER_SECRET": "SECRET"}), \
                patch("personal_dev_agent.worker.docker.run_command") as command:
            command.return_value.returncode = 0
            command.return_value.stdout = b"ok"
            self.assertEqual(worker._command("version"), b"ok")
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", command.call_args.kwargs["env"])
        self.assertNotIn("AGENT_OWNER_SECRET", command.call_args.kwargs["env"])

    def test_git_control_drops_credentials_and_disables_user_configuration(self):
        with patch.dict("os.environ", {"AWS_PROFILE": "personal-dev-agent-setup", "GH_TOKEN": "SECRET"}), \
                patch("personal_dev_agent.worker.development.run_command") as command:
            command.return_value.returncode = 0
            command.return_value.stdout = b"ok"
            self.assertEqual(_git(".", ".", "status"), b"ok")
        environment = command.call_args.kwargs["env"]
        self.assertNotIn("AWS_PROFILE", environment)
        self.assertNotIn("GH_TOKEN", environment)
        self.assertEqual(environment["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(environment["GIT_ALLOW_PROTOCOL"], "file")

    def test_image_with_baked_credentials_never_creates_container(self):
        worker = DockerWorker("sha256:" + "a" * 64)
        info = {"OSType": "linux", "CgroupVersion": "2", "CgroupDriver": "systemd",
                "MemoryLimit": True, "SwapLimit": True, "CpuCfsQuota": True, "PidsLimit": True,
                "SecurityOptions": ["name=seccomp,profile=builtin"]}
        for key in ("AWS_SECRET_ACCESS_KEY", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AGENT_OWNER_SECRET"):
            with self.subTest(key=key), patch.object(worker, "_json", side_effect=[
                    [{"Endpoints": {"docker": {"Host": "unix:///var/run/docker.sock"}}}],
                    info, [{"Config": {"Env": [key + "=SECRET"]}}]]), \
                    patch.object(worker, "_command") as command, \
                    self.assertRaisesRegex(WorkerError, "worker_image_environment_denied"):
                worker.run({"main.py": "raise RuntimeError('must not execute')"})
            command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
