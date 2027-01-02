"""Shared Google Drive constants, error type, and CLI runner primitives."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable

FOLDER_MIME = "application/vnd.google-apps.folder"

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".doc-tor",
        "node_modules",
        "dist",
        "build",
        "assets",
        ".idea",
        ".vscode",
    }
)

IGNORED_SUFFIXES: frozenset[str] = frozenset(
    {".pyc", ".pyo", ".pyd", ".so", ".dylib", ".dll", ".exe", ".bin"}
)

IGNORED_NAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db"})

_CREATED_ID_RE = re.compile(r"\(ID:\s*([A-Za-z0-9_-]+)\)")


class DriveSyncError(RuntimeError):
    """Raised when a Google Drive sync operation fails."""


CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)
