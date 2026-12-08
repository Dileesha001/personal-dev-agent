"""Offline tests for JARVIS v2.0 Phase D5 (PyInstaller spec, build pipeline, installer, signing docs)."""
import ast
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from personal_dev_agent.config import Settings
from personal_dev_agent.desktop.lifecycle import (
    ProcessSupervisor,
    SupervisorConfig,
    Win32JobObject,
    _discover_voice_python,
    _resolve_voice_pythonpath,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGING = REPO_ROOT / "packaging"


class _FakePopen:
    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        self.kwargs = kwargs
        self.pid = 51234
        self._handle = 9912
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.terminated = True
        return 0


class DesktopD5Tests(unittest.TestCase):
    def test_pyinstaller_spec_entry_and_version_info(self):
        entry = PACKAGING / "jarvis_entry.py"
        version_info = PACKAGING / "version_info.txt"
        spec = PACKAGING / "jarvis.spec"
        icon = PACKAGING / "assets" / "jarvis.ico"
        for path in (entry, version_info, spec, icon):
            self.assertTrue(path.is_file(), f"Missing packaging artifact: {path}")

        ast.parse(entry.read_text(encoding="utf-8"))
        ast.parse(spec.read_text(encoding="utf-8"))

        spec_text = spec.read_text(encoding="utf-8")
        self.assertIn("COLLECT(", spec_text)
        self.assertIn("exclude_binaries=True", spec_text)
        self.assertIn("console=False", spec_text)
        self.assertIn('name="JARVIS"', spec_text)
        self.assertIn("jarvis.ico", spec_text)
        self.assertIn("version_info.txt", spec_text)

        for asset_name in (
            "index.html",
            "app.js",
            "style.css",
            "live-chat.js",
            "jarvis-ui.css",
            "jarvis-ui.js",
            "jarvis-face.js",
            "jarvis-splash.css",
            "jarvis-icon.svg",
        ):
            self.assertIn(asset_name, spec_text)
        self.assertNotIn("development.js", spec_text)

        for excluded in ("boto3", "botocore", "openai", "anthropic"):
            self.assertIn(f'"{excluded}"', spec_text)

        ver_text = version_info.read_text(encoding="utf-8")
        self.assertIn("JARVIS.exe", ver_text)
        self.assertIn("2.0.0", ver_text)

    def test_powershell_scripts_syntax_and_guardrails(self):
        build_ps1 = PACKAGING / "build_exe.ps1"
        voice_ps1 = PACKAGING / "package_voice_runtime.ps1"
        self.assertTrue(build_ps1.is_file())
        self.assertTrue(voice_ps1.is_file())

        build_text = build_ps1.read_text(encoding="utf-8")
        self.assertIn("personal_dev_agent.cost_audit", build_text)
        self.assertIn("UV_PROJECT_ENVIRONMENT", build_text)
        self.assertIn("SHA256SUMS.txt", build_text)
        self.assertIn("build-manifest.json", build_text)

        voice_text = voice_ps1.read_text(encoding="utf-8")
        self.assertIn("-Optional", voice_text)
        self.assertIn("voice-runtime-manifest.json", voice_text)

        if os.name == "nt":
            for ps1 in (build_ps1, voice_ps1):
                check_cmd = (
                    "$errs = $null; "
                    f"[System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errs) | Out-Null; "
                    "if ($errs.Count -gt 0) { $errs | ForEach-Object { Write-Error $_.ToString() }; exit 1 }"
                )
                res = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", check_cmd],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_inno_setup_installer_and_packaging_docs(self):
        iss = PACKAGING / "jarvis_installer.iss"
        doc = REPO_ROOT / "docs" / "windows-packaging.md"
        self.assertTrue(iss.is_file())
        self.assertTrue(doc.is_file())

        iss_text = iss.read_text(encoding="utf-8")
        self.assertIn("PrivilegesRequired=lowest", iss_text)
        self.assertIn("JARVIS-Setup-{#MyAppVersion}", iss_text)
        self.assertIn("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", iss_text)
        self.assertIn('Name: "autostart";', iss_text)
        self.assertIn("Flags: unchecked", iss_text)
        self.assertIn(r"Software\Microsoft\Windows\CurrentVersion\Run", iss_text)
        self.assertIn(r"{localappdata}\JARVIS", iss_text)
        self.assertIn("MB_DEFBUTTON2", iss_text)

        doc_text = doc.read_text(encoding="utf-8")
        self.assertIn("voice-runtime", doc_text)
        self.assertIn("New-SelfSignedCertificate", doc_text)
        self.assertIn("Set-AuthenticodeSignature", doc_text)
        self.assertIn("SmartScreen", doc_text)
        self.assertRegex(doc_text, r"Get-FileHash.*SHA256")

    def test_frozen_voice_runtime_discovery_and_launch_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe_dir = root / "dist_jarvis"
            bundle_dir = root / "meipass"
            voice_py = exe_dir / "voice-runtime" / "Scripts" / "python.exe"
            app_dir = exe_dir / "voice-runtime" / "app"
            voice_py.parent.mkdir(parents=True)
            app_dir.mkdir(parents=True)
            voice_py.write_bytes(b"")

            found = _discover_voice_python(bundle_dir, exe_dir=exe_dir)
            self.assertEqual(found, voice_py)
            pythonpath = _resolve_voice_pythonpath(found, bundle_dir)
            self.assertEqual(pythonpath.split(os.pathsep)[0], str(app_dir))

            # Verify ProcessSupervisor passes --core-url + AGENT_OWNER_SECRET when starting voice sidecar
            local_voice_py = bundle_dir / "voice-runtime" / "Scripts" / "python.exe"
            local_app_dir = bundle_dir / "voice-runtime" / "app"
            local_voice_py.parent.mkdir(parents=True)
            local_app_dir.mkdir(parents=True)
            local_voice_py.write_bytes(b"")

            spawned: list[_FakePopen] = []
            import personal_dev_agent.desktop.lifecycle as lifecycle_mod
            orig_bundle_root = lifecycle_mod.bundle_root
            lifecycle_mod.bundle_root = lambda: bundle_dir
            try:
                sup = ProcessSupervisor(
                    SupervisorConfig(core_port=0, voice_port=8775, start_ollama=False, start_voice=True, data_root=root / "data"),
                    settings=Settings(workspace=root, model_provider="mock", model_name="offline-mock"),
                    environ={},
                    job_object=Win32JobObject(
                        create_job_fn=lambda _sa, _n: 123,
                        set_info_fn=lambda *_a: True,
                        assign_fn=lambda *_a: True,
                        close_handle_fn=lambda *_a: None,
                        is_windows=True,
                    ),
                    popen_fn=lambda cmd, **kw: spawned.append(_FakePopen(cmd, **kw)) or spawned[-1],
                    probe_fn=lambda *_a, **_kw: False,
                )
                try:
                    sup.start()
                    self.assertEqual(len(spawned), 1)
                    self.assertEqual(spawned[0].cmd[0], str(local_voice_py))
                    self.assertIn("--core-url", spawned[0].cmd)
                    self.assertIn(sup.core_url, spawned[0].cmd)
                    self.assertIn("AGENT_OWNER_SECRET", spawned[0].kwargs["env"])
                    self.assertIn(str(local_app_dir), spawned[0].kwargs["env"]["PYTHONPATH"])
                finally:
                    sup.shutdown()
            finally:
                lifecycle_mod.bundle_root = orig_bundle_root


if __name__ == "__main__":
    unittest.main()
