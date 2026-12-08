# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir --noconsole specification for JARVIS.exe v2.0."""
from pathlib import Path
import re
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

REPO_ROOT = Path(SPECPATH).resolve().parent
WEB_DIR = REPO_ROOT / "personal_dev_agent" / "web"
ASSETS_DIR = REPO_ROOT / "packaging" / "assets"

WEB_ASSETS = (
    "index.html",
    "app.js",
    "style.css",
    "live-chat.js",
    "jarvis-ui.css",
    "jarvis-ui.js",
    "jarvis-face.js",
    "jarvis-splash.css",
    "jarvis-icon.svg",
)

STAGED_WEB_DIR = REPO_ROOT / "build" / "pyinstaller" / "staged_web"
STAGED_WEB_DIR.mkdir(parents=True, exist_ok=True)
_raw_index = (WEB_DIR / "index.html").read_text(encoding="utf-8")
_ALLOWED_SCRIPTS = ("/app.js", "/live-chat.js", "/jarvis-face.js", "/jarvis-ui.js")
_clean_index = re.sub(
    r'<script\s+src="([^"]+)"[^>]*></script>',
    lambda m: m.group(0) if m.group(1) in _ALLOWED_SCRIPTS else "",
    _raw_index,
)
(STAGED_WEB_DIR / "index.html").write_text(_clean_index, encoding="utf-8")

datas = [
    (
        str(STAGED_WEB_DIR / "index.html") if asset_name == "index.html" else str(WEB_DIR / asset_name),
        "personal_dev_agent/web",
    )
    for asset_name in WEB_ASSETS
] + [
    (str(ASSETS_DIR / "jarvis.ico"), "packaging/assets"),
]
binaries = []

def _safe_collect(pkg: str, *, filter_fn=None) -> list[str]:
    try:
        mods = collect_submodules(pkg)
        if filter_fn is not None:
            mods = [m for m in mods if filter_fn(m)]
        return mods
    except Exception:
        return []

def _safe_datas_bins(pkg: str) -> None:
    try:
        datas.extend(collect_data_files(pkg))
    except Exception:
        pass
    try:
        binaries.extend(collect_dynamic_libs(pkg))
    except Exception:
        pass

for _pkg in ("webview", "clr_loader", "pythonnet"):
    _safe_datas_bins(_pkg)

hiddenimports = (
    _safe_collect(
        "personal_dev_agent",
        filter_fn=lambda name: (
            not name.startswith("personal_dev_agent.live")
            and name != "personal_dev_agent.adapters.models.bedrock"
            and name != "personal_dev_agent.adapters.models.responses"
        ),
    )
    + _safe_collect("webview")
    + [
        "webview.platforms.edgechromium",
        "clr",
        "pythonnet",
        "bottle",
        "proxy_tools",
    ]
)

excludes = [
    "boto3",
    "botocore",
    "s3transfer",
    "jmespath",
    "openai",
    "anthropic",
    "pytest",
    "tkinter",
    "_tkinter",
]

a = Analysis(
    [str(REPO_ROOT / "packaging" / "jarvis_entry.py")],
    pathex=[str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JARVIS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ASSETS_DIR / "jarvis.ico"),
    version=str(REPO_ROOT / "packaging" / "version_info.txt"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="JARVIS",
)
