"""Frozen PyInstaller entry point for JARVIS.exe."""
from __future__ import annotations

import multiprocessing

from personal_dev_agent.desktop.launcher import main


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
