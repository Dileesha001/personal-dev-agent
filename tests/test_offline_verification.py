import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deployment.verify_offline import main


class OfflineVerificationTests(unittest.TestCase):
    def test_failure_does_not_skip_suites_and_children_cannot_inherit_credentials(self):
        observed = []

        def child(arguments, *, cwd, env, check):
            suite = arguments[arguments.index("-s") + 1]
            observed.append(suite)
            self.assertFalse(check)
            self.assertFalse(any(key.upper().startswith(("GH_", "GITHUB_", "OPENAI_", "ANTHROPIC_", "AGENT_")) for key in env))
            self.assertNotIn("MODEL_PROVIDER", env)
            self.assertNotIn("MODEL_NAME", env)
            self.assertNotIn("AWS_ACCESS_KEY_ID", env)
            self.assertNotIn("AWS_PROFILE", env)
            self.assertEqual(env["AWS_EC2_METADATA_DISABLED"], "true")
            from pathlib import Path
            self.assertEqual(Path(env["AWS_SHARED_CREDENTIALS_FILE"]).read_text(), "")
            self.assertEqual(Path(env["AWS_CONFIG_FILE"]).read_text(), "")
            return SimpleNamespace(returncode=1 if suite == "tests" else 0)

        with patch.dict(os.environ, {"AWS_ACCESS_KEY_ID": "fake-secret", "AWS_PROFILE": "live-profile",
                "GITHUB_TOKEN": "fake-secret", "OPENAI_API_KEY": "fake-secret",
                "AGENT_TOOLSDIRECTORY": "hosted-runner-tools", "AGENT_OWNER_SECRET": "fake-secret",
                "MODEL_PROVIDER": "ambient-provider", "MODEL_NAME": "ambient-model"}), patch(
                "deployment.verify_offline.subprocess.run", side_effect=child):
            self.assertEqual(main(), 1)
        self.assertEqual(observed, ["tests", "tests/github", "tests/aws", "tests/bedrock"])

