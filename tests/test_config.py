from dataclasses import FrozenInstanceError
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.adapters.models.responses import ResponsesModel
from personal_dev_agent.agent.loop import reply
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.web.server import serve


class ConfigurationTests(unittest.TestCase):
    def test_defaults_are_offline_empty_scope_and_immutable(self):
        settings = load_settings({})
        self.assertEqual(settings.model_provider, "mock")
        self.assertEqual(settings.model_name, "offline-mock")
        self.assertEqual(settings.repositories, frozenset())
        self.assertEqual(settings.workspace, Path.cwd().resolve())
        self.assertFalse(settings.live_model_enabled)
        self.assertFalse(settings.mutations_enabled)
        self.assertFalse(settings.worker_enabled)
        with self.assertRaises(FrozenInstanceError):
            settings.mutations_enabled = True

    def test_explicit_scope_workspace_and_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "checkout").mkdir()
            settings = load_settings({
                "AGENT_WORKSPACE": "checkout",
                "AGENT_REPOSITORIES": "Dileesha001/personal-dev-agent-sandbox, Owner/Other",
                "AGENT_MAX_TOOL_ITERATIONS": "4",
                "AGENT_MAX_JOB_TOKENS": "4000",
                "AGENT_MAX_OUTPUT_TOKENS": "500",
                "AGENT_DAILY_TOKEN_LIMIT": "8000",
                "AGENT_TOOL_TIMEOUT_SECONDS": "5",
                "AGENT_JOB_TIMEOUT_SECONDS": "60",
                "AGENT_MAX_CONCURRENT_JOBS": "2",
            }, base_directory=root)
            self.assertEqual(settings.workspace, (root / "checkout").resolve())
            self.assertEqual(settings.repositories, frozenset({
                "dileesha001/personal-dev-agent-sandbox", "owner/other"}))
            self.assertEqual(settings.max_tool_iterations, 4)
            self.assertEqual(settings.max_job_tokens, 4000)
            self.assertEqual(settings.job_timeout_seconds, 60)

    def test_invalid_settings_fail_closed_without_echoing_values(self):
        cases = [
            {"MODEL_PROVIDER": "secret-provider-value"},
            {"MODEL_NAME": "secret-model-value"},
            {"AGENT_WORKSPACE": "\x00secret-path-value"},
            {"AGENT_WORKSPACE": ""},
            {"AGENT_REPOSITORIES": "owner/*"},
            {"AGENT_REPOSITORIES": "https://github.com/owner/repo"},
            {"AGENT_REPOSITORIES": "owner/.."},
            {"AGENT_REPOSITORIES": "owner/repo,"},
            {"AGENT_REPOSITORIES": "Owner/Repo,owner/repo"},
            {"AGENT_REPOSITORIES": ",".join(f"owner/repo{i}" for i in range(21))},
            {"AGENT_MAX_TOOL_ITERATIONS": "0"},
            {"AGENT_MAX_TOOL_ITERATIONS": "51"},
            {"AGENT_MAX_TOOL_CALLS": "101"},
            {"AGENT_MAX_CONSECUTIVE_TOOL_FAILURES": "0"},
            {"AGENT_MAX_JOB_TOKENS": "100001"},
            {"AGENT_MAX_OUTPUT_TOKENS": "8193"},
            {"AGENT_DAILY_TOKEN_LIMIT": "1"},
            {"AGENT_MAX_CONCURRENT_JOBS": "5"},
            {"AGENT_JOB_TIMEOUT_SECONDS": "10"},
            {"AGENT_TOOL_TIMEOUT_SECONDS": "NaN"},
            {"AGENT_TOOL_TIMEOUT_SECONDS": "1.5"},
            {"AGENT_TOOL_TIMEOUT_SECONDS": "9" * 5000},
            {"AGENT_ENABLE_MUTATIONS": "yes"},
            {"AGENT_ENABLE_MUTATIONS": "1"},
            {"AGENT_ENABLE_LIVE_MODEL": "1"},
            {"AGENT_ENABLE_WORKER": "1"},
            {"OPENAI_ALLOW_PAID": "1"},
            {"AGENT_ENABLE_MUTATONS": "1"},
        ]
        for env in cases:
            with self.subTest(keys=list(env)):
                with self.assertRaises(ConfigurationError) as caught:
                    load_settings(env)
                self.assertNotIn("secret-", str(caught.exception))

    def test_workspace_must_exist_and_be_a_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "file").write_text("hello")
            for value in ("missing", "file"):
                with self.subTest(value=value), self.assertRaises(ConfigurationError):
                    load_settings({"AGENT_WORKSPACE": value}, base_directory=root)

    def test_direct_construction_cannot_skip_validation(self):
        for values in ({"mutations_enabled": True}, {"max_tool_iterations": True},
                       {"model_provider": "openai"}, {"repositories": {"owner/repo"}}):
            with self.subTest(values=values), self.assertRaises(ConfigurationError):
                Settings(**values)

    def test_secrets_are_not_retained_and_settings_are_a_snapshot(self):
        env = {"OPENAI_API_KEY": "secret-api-key-value", "AWS_SECRET_ACCESS_KEY": "secret-aws-value"}
        settings = load_settings(env)
        env["MODEL_PROVIDER"] = "openai"
        self.assertEqual(settings.model_provider, "mock")
        self.assertNotIn("secret-", repr(settings))
        self.assertNotIn("OPENAI_API_KEY", vars(settings))
        with patch.dict(os.environ, env, clear=True):
            self.assertIn("offline mock", reply("hello", settings=settings))

    def test_bad_config_prevents_model_or_server_startup(self):
        with patch.dict(os.environ, {"AGENT_ENABLE_MUTATIONS": "1"}, clear=True):
            with patch("personal_dev_agent.agent.loop.MockModel") as model:
                with self.assertRaises(ConfigurationError):
                    reply("hello")
                model.assert_not_called()
            with patch("personal_dev_agent.web.server.ThreadingHTTPServer") as server:
                with self.assertRaises(ConfigurationError):
                    serve()
                server.assert_not_called()

    def test_cli_error_is_sanitized_before_opening_browser_server(self):
        with patch.dict(os.environ, {"MODEL_PROVIDER": "secret-provider-value"}, clear=True), \
                patch("sys.argv", ["personal_dev_agent", "--web"]), \
                patch("sys.stderr", new_callable=io.StringIO) as stderr, \
                patch("personal_dev_agent.web.server.ThreadingHTTPServer") as server:
            with self.assertRaises(SystemExit) as caught:
                main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("Configuration error:", stderr.getvalue())
            self.assertNotIn("secret-provider-value", stderr.getvalue())
            self.assertNotIn("Traceback", stderr.getvalue())
            server.assert_not_called()

    def test_legacy_adapter_cannot_bypass_disabled_live_gate(self):
        with patch.dict(os.environ, {"OPENAI_ALLOW_PAID": "1", "OPENAI_API_KEY": "secret-key",
                                     "OPENAI_MODEL": "unused"}, clear=True), \
                patch("urllib.request.urlopen") as network:
            with self.assertRaises(ConfigurationError):
                ResponsesModel()
            network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
