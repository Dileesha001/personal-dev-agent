from dataclasses import asdict
import io
import json
import os
from pathlib import Path
import subprocess
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from personal_dev_agent.__main__ import main
from personal_dev_agent.config import Settings
from personal_dev_agent.policy.workspace import WorkspaceReader, WorkspaceReadError
from personal_dev_agent.state.redaction import SecretRedactor


class WorkspaceReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.reader = WorkspaceReader(self.root, redactor=SecretRedactor({}))
        self.file("src/app.py", "print('hello')\n")

    def file(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        return target

    def denied(self, path, code=None):
        with self.assertRaises(WorkspaceReadError) as caught:
            self.reader.read_text(path)
        if code:
            self.assertEqual(str(caught.exception), code)
        self.assertNotIn(str(self.base), str(caught.exception))

    def test_actual_utf8_read_is_bounded_and_does_not_modify_file(self):
        target = self.file("src/unicode.txt", "Hello 🌍\n")
        before = target.read_bytes()
        result = self.reader.read_text("src/unicode.txt")
        self.assertEqual(result.text, "Hello 🌍\n")
        self.assertEqual(result.bytes_read, len(before))
        self.assertEqual(result.path, "src/unicode.txt")
        self.assertFalse(result.redacted)
        self.assertEqual(target.read_bytes(), before)
        self.assertNotIn(str(self.root), json.dumps(asdict(result)))

    def test_traversal_absolute_device_and_ambiguous_paths_fail_before_open(self):
        paths = [None, 42, "", ".", "..", "../outside", "src/../app.py", "/etc/passwd",
                 str(self.root / "src/app.py"), "C:/Windows/win.ini", "C:secret", "//server/share",
                 "\\\\?\\C:\\secret", "src\\app.py", "src//app.py", "src/./app.py", "src/app.py/",
                 "src/app.py:secret", "src/app.py.", "src/app.py ", "NUL", "con.txt", "COM1",
                 "src/a\x00b", "src/a\nb", "x" * 501]
        with patch("personal_dev_agent.policy.workspace.os.open") as opening:
            for path in paths:
                with self.subTest(path=path):
                    self.denied(path, "invalid_path")
            opening.assert_not_called()

    def test_secret_and_runtime_names_are_case_insensitive_and_never_opened(self):
        paths = [".env", ".env.example", "src/.ENV.production", ".git/config", ".aws/config",
                 ".ssh/id_rsa", ".codex/config.toml", ".agents/rules.md", "secrets/password.txt",
                 ".docker/config.json", ".config/gcloud/access_tokens.db", ".vscode/settings.json",
                 "src/key.PEM", "src/credentials.json", "src/Secrets.yaml", "src/access-token.txt",
                 "data/history.txt", "logs/job.txt", ".setup-temp/output.txt", "src/a.db-wal",
                 "node_modules/lib/a.js", ".venv/config.txt", "src/terraform.tfstate.backup"]
        with patch("personal_dev_agent.policy.workspace.os.open") as opening:
            for path in paths:
                with self.subTest(path=path):
                    self.denied(path, "excluded_path")
            opening.assert_not_called()

    def test_custom_state_directory_and_sidecars_are_excluded(self):
        settings = Settings(workspace=self.root, state_path=Path("private/session.db"))
        self.reader = WorkspaceReader.from_settings(settings)
        self.denied("private/notes.txt", "excluded_path")
        self.reader = WorkspaceReader(self.root, state_path=Path("session.db"))
        self.denied("session.db-journal", "excluded_path")
        self.assertIn("hello", self.reader.read_text("src/app.py").text)

    def test_file_and_utf8_output_limits_are_independent(self):
        self.file("large.txt", "x" * 65537)
        with patch("personal_dev_agent.policy.workspace.os.open") as opening:
            self.denied("large.txt", "file_too_large")
            opening.assert_not_called()
        self.file("output.txt", "🌍" * 4097)
        self.denied("output.txt", "output_too_large")
        self.file("exact.txt", "x" * 16384)
        self.assertEqual(len(self.reader.read_text("exact.txt").text), 16384)
        self.reader = WorkspaceReader(self.root, max_file_bytes=4, max_output_bytes=4)
        self.file("tiny.txt", "1234")
        self.assertEqual(self.reader.read_text("tiny.txt").text, "1234")
        self.file("tiny.txt", "12345")
        self.denied("tiny.txt", "file_too_large")

    def test_binary_invalid_utf8_directories_and_missing_files_are_safe_errors(self):
        self.file("binary.txt", "a\x00b")
        (self.root / "bad.txt").write_bytes(b"\xff\xfe")
        self.denied("binary.txt", "unsupported_encoding")
        self.denied("bad.txt", "unsupported_encoding")
        self.denied("src", "unsupported_file")
        self.denied("missing.txt", "file_unavailable")

    def test_known_and_pattern_secrets_are_redacted_before_output(self):
        self.reader = WorkspaceReader(self.root, redactor=SecretRedactor({"SERVICE_SECRET": "very-private-value"}))
        self.file("notes.txt", 'value very-private-value\npassword=hunter22\nBearer abcdefghijkl\n')
        result = self.reader.read_text("notes.txt")
        self.assertTrue(result.redacted)
        for secret in ("very-private-value", "hunter22", "abcdefghijkl"):
            self.assertNotIn(secret, result.text)
        self.assertIn("[REDACTED]", result.text)

    def test_hard_link_alias_cannot_bypass_exclusions(self):
        secret = self.file(".env", "SECRET DATA")
        try:
            os.link(secret, self.root / "innocent.txt")
        except OSError:
            self.skipTest("Hard links unavailable")
        self.denied("innocent.txt", "unsupported_file")

    def test_symlinks_inside_and_outside_workspace_are_denied(self):
        outside = self.base / "outside.txt"
        outside.write_text("OUTSIDE SECRET", encoding="utf-8")
        try:
            (self.root / "alias.txt").symlink_to(outside)
        except OSError:
            self.skipTest("Symlink creation requires OS permission")
        (self.root / "inside.txt").symlink_to(self.root / "src/app.py")
        (self.root / "linked-dir").symlink_to(self.root / "src", target_is_directory=True)
        for path in ("alias.txt", "inside.txt", "linked-dir/app.py"):
            self.denied(path, "linked_path")

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_junction_cannot_escape_workspace(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "private.txt").write_text("OUTSIDE SECRET", encoding="utf-8")
        junction = self.root / "junction"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0)
        try:
            self.denied("junction/private.txt", "linked_path")
        finally:
            junction.rmdir()

    def test_replaced_opened_object_is_rejected_before_reading(self):
        outside = self.base / "outside.txt"
        outside.write_text("OUTSIDE SECRET", encoding="utf-8")
        opening = os.open
        with patch("personal_dev_agent.policy.workspace.os.open", side_effect=lambda path, flags: opening(outside, flags)), \
                patch("personal_dev_agent.policy.workspace.os.read") as reading:
            self.denied("src/app.py", "file_changed")
            reading.assert_not_called()

    def test_opened_handle_path_mismatch_fails_before_reading(self):
        with patch("personal_dev_agent.policy.workspace._opened_path", return_value=self.base / "outside.txt"), \
                patch("personal_dev_agent.policy.workspace.os.read") as reading:
            self.denied("src/app.py", "file_changed")
            reading.assert_not_called()

    def test_symlink_metadata_is_rejected_without_developer_mode(self):
        original = Path.lstat
        target = self.root / "src/app.py"
        def metadata(path, *args, **kwargs):
            if path == target:
                return SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)
            return original(path, *args, **kwargs)
        with patch.object(Path, "lstat", metadata), patch("personal_dev_agent.policy.workspace.os.open") as opening:
            self.denied("src/app.py", "linked_path")
            opening.assert_not_called()

    def test_replaced_workspace_root_is_rejected(self):
        self.root.rename(self.base / "original")
        self.root.mkdir()
        self.file("src/app.py", "replacement")
        with patch("personal_dev_agent.policy.workspace.os.open") as opening:
            self.denied("src/app.py", "workspace_changed")
            opening.assert_not_called()

    def test_growing_file_is_bounded_even_when_preflight_size_was_small(self):
        self.reader = WorkspaceReader(self.root, max_file_bytes=4)
        self.file("tiny.txt", "1")
        with patch("personal_dev_agent.policy.workspace.os.read", return_value=b"12345") as reading:
            self.denied("tiny.txt", "file_too_large")
            reading.assert_called_once_with(unittest.mock.ANY, 5)

    def test_configuration_cannot_raise_hard_limits_or_exclude_outside_scope(self):
        for kwargs in ({"max_file_bytes": 65537}, {"max_file_bytes": True}, {"max_output_bytes": 16385},
                       {"max_output_bytes": 0}, {"state_path": self.base / "outside.db"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(WorkspaceReadError):
                WorkspaceReader(self.root, **kwargs)

    def test_cli_reads_without_creating_history_or_invoking_model(self):
        output = io.StringIO()
        with patch("personal_dev_agent.__main__.load_settings", return_value=Settings(workspace=self.root)), \
                patch("sys.argv", ["agent", "--read-workspace", "src/app.py"]), \
                patch("sys.stdout", output), patch("personal_dev_agent.__main__.AgentService") as service:
            main()
        self.assertIn("hello", json.loads(output.getvalue())["text"])
        service.assert_not_called()
        self.assertFalse((self.root / "data").exists())
