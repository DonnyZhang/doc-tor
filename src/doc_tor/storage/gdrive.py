"""Google Drive storage sync for source repositories and minimal SQLite/ontology snapshots.

Uses the authenticated ``gdrive`` CLI to archive clean repository snapshots, manifests,
and WAL-safe SQLite / JSON ontology backups under ``doc-tor-code-kb/`` on Google Drive.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FOLDER_MIME = "application/vnd.google-apps.folder"
DEFAULT_DRIVE_ROOT = "doc-tor-code-kb"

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
        ".idea",
        ".vscode",
    }
)

IGNORED_SUFFIXES: frozenset[str] = frozenset(
    {".pyc", ".pyo", ".pyd", ".so", ".dylib", ".dll", ".exe", ".bin"}
)

IGNORED_NAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db"})

EXT_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".md": "markdown",
    ".sql": "sql",
    ".sh": "shell",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".html": "html",
    ".css": "css",
    ".rules": "firestore-rules",
}

_CREATED_ID_RE = re.compile(r"\(ID:\s*([A-Za-z0-9_-]+)\)")


class DriveSyncError(RuntimeError):
    """Raised when a Google Drive CLI sync operation fails."""


CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _git_info(repo_path: Path) -> dict[str, str]:
    info = {"commit_sha": "", "branch": "", "remote_url": ""}
    if not (repo_path / ".git").exists():
        return info
    queries = {
        "commit_sha": ["git", "-C", str(repo_path), "rev-parse", "--short", "HEAD"],
        "branch": ["git", "-C", str(repo_path), "rev-parse", "--abbrev-ref", "HEAD"],
        "remote_url": ["git", "-C", str(repo_path), "config", "--get", "remote.origin.url"],
    }
    for key, cmd in queries.items():
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            info[key] = proc.stdout.strip()
    return info


def collect_repo_files(repo_path: Path) -> list[Path]:
    """Return sorted clean source files inside ``repo_path`` (skipping ignored/build paths)."""
    root = repo_path.resolve()
    candidates: list[Path] = []

    if (root / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                rel = line.strip()
                if not rel:
                    continue
                fp = root / rel
                if fp.is_file():
                    candidates.append(fp)

    if not candidates:
        for fp in root.rglob("*"):
            if fp.is_file():
                candidates.append(fp)

    cleaned: list[Path] = []
    seen: set[Path] = set()
    for fp in sorted(candidates):
        if fp in seen:
            continue
        seen.add(fp)
        rel_parts = fp.relative_to(root).parts
        if any(part in IGNORED_DIRS or part.endswith(".egg-info") for part in rel_parts[:-1]):
            continue
        if fp.name in IGNORED_NAMES or fp.suffix.lower() in IGNORED_SUFFIXES:
            continue
        cleaned.append(fp)
    return cleaned


def pack_repository(
    repo_path: Path,
    output_tar: Path,
    repo_name: str | None = None,
) -> dict[str, Any]:
    """Pack a clean repository source tarball and return its structured manifest."""
    root = repo_path.resolve()
    name = (repo_name or root.name).strip()
    if not name:
        raise ValueError("repo_name must not be empty")

    files = collect_repo_files(root)
    git_meta = _git_info(root)
    lang_counts: Counter[str] = Counter()
    file_entries: list[dict[str, Any]] = []
    total_lines = 0
    total_bytes = 0

    output_tar.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output_tar, "w:gz") as tar:
        for fp in files:
            rel_posix = fp.relative_to(root).as_posix()
            raw = fp.read_bytes()
            size = len(raw)
            sha256 = hashlib.sha256(raw).hexdigest()
            lang = EXT_TO_LANGUAGE.get(fp.suffix.lower(), "other")
            lines = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)

            lang_counts[lang] += 1
            total_lines += lines
            total_bytes += size
            file_entries.append(
                {
                    "rel_path": rel_posix,
                    "language": lang,
                    "lines": lines,
                    "size_bytes": size,
                    "sha256": sha256,
                }
            )
            tar.add(fp, arcname=f"{name}/{rel_posix}")

    return {
        "repo_name": name,
        "commit_sha": git_meta["commit_sha"],
        "branch": git_meta["branch"],
        "remote_url": git_meta["remote_url"],
        "packed_at": datetime.now(UTC).isoformat(),
        "total_files": len(file_entries),
        "total_lines": total_lines,
        "total_bytes": total_bytes,
        "languages": dict(sorted(lang_counts.items())),
        "files": file_entries,
    }


def safe_extract_tar(tar_path: Path, dest_dir: Path) -> Path:
    """Safely extract a gzip tarball into ``dest_dir``, rejecting path traversal."""
    dest = dest_dir.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            member_path = (dest / member.name).resolve()
            if not str(member_path).startswith(str(dest)):
                raise DriveSyncError(f"Unsafe tar member path: {member.name}")
            if member.issym() or member.islnk():
                raise DriveSyncError(f"Refusing symlink in archive: {member.name}")
        tar.extractall(path=dest, members=members, filter="data")
    return dest


class GoogleDriveCodeStore:
    """Thin Python client syncing code repos and SQLite/ontology snapshots with Google Drive."""

    def __init__(
        self,
        root_folder_name: str = DEFAULT_DRIVE_ROOT,
        gdrive_bin: str = "gdrive",
        runner: CommandRunner | None = None,
        max_retries: int = 4,
    ) -> None:
        self.root_folder_name = root_folder_name
        self.gdrive_bin = gdrive_bin
        self._run: CommandRunner = runner or _default_runner
        self._max_retries = max(1, max_retries)
        self._base_layout: dict[str, str] | None = None

    def _exec(self, args: list[str]) -> str:
        cmd = [self.gdrive_bin, *args]
        last_err = ""
        for attempt in range(1, self._max_retries + 1):
            proc = self._run(cmd)
            if proc.returncode == 0:
                return proc.stdout
            last_err = (proc.stderr or proc.stdout or "").strip()
            transient = any(
                marker in last_err
                for marker in ("RATE_LIMIT_EXCEEDED", "rateLimitExceeded", "Error 429", "Error 503")
            )
            if not transient or attempt >= self._max_retries:
                break
            if self._run is _default_runner:
                time.sleep(min(20.0, 4.0 * attempt))
        raise DriveSyncError(f"gdrive command failed ({' '.join(args)}): {last_err}")

    def _exec_json(self, args: list[str]) -> Any:
        out = self._exec([*args, "--json"])
        text = out.strip()
        return json.loads(text) if text else []

    def is_available(self) -> bool:
        """Return True if the gdrive CLI exists and is authenticated."""
        if self._run is _default_runner and shutil.which(self.gdrive_bin) is None:
            return False
        proc = self._run([self.gdrive_bin, "auth", "status"])
        return proc.returncode == 0 and "Logged in" in (proc.stdout or "")

    def list_children(self, folder_id: str) -> list[dict[str, Any]]:
        data = self._exec_json(["readonly", "ls", folder_id])
        return data if isinstance(data, list) else []

    def find_child(
        self, parent_id: str, name: str, *, folder_only: bool = False
    ) -> dict[str, Any] | None:
        for item in self.list_children(parent_id):
            if item.get("name") != name:
                continue
            if folder_only and item.get("mimeType") != FOLDER_MIME:
                continue
            return item
        return None

    def ensure_root_folder(self) -> str:
        results = self._exec_json(["readonly", "search", "--name-exact", self.root_folder_name])
        if isinstance(results, list):
            for item in results:
                if item.get("mimeType") == FOLDER_MIME and item.get("id"):
                    return str(item["id"])
        out = self._exec(["mutate", "mkdir", self.root_folder_name])
        match = _CREATED_ID_RE.search(out)
        if match:
            return match.group(1)
        results = self._exec_json(["readonly", "search", "--name-exact", self.root_folder_name])
        for item in results:
            if item.get("mimeType") == FOLDER_MIME and item.get("id"):
                return str(item["id"])
        raise DriveSyncError(f"Could not resolve created Drive folder '{self.root_folder_name}'")

    def ensure_subfolder(self, parent_id: str, name: str) -> str:
        existing = self.find_child(parent_id, name, folder_only=True)
        if existing and existing.get("id"):
            return str(existing["id"])
        out = self._exec(["mutate", "mkdir", name, "--parent", parent_id])
        match = _CREATED_ID_RE.search(out)
        if match:
            return match.group(1)
        created = self.find_child(parent_id, name, folder_only=True)
        if created and created.get("id"):
            return str(created["id"])
        raise DriveSyncError(f"Could not resolve subfolder '{name}' under {parent_id}")

    def ensure_layout(self, repo_name: str | None = None) -> dict[str, str]:
        if self._base_layout is None:
            root_id = self.ensure_root_folder()
            repos_id = self.ensure_subfolder(root_id, "repos")
            snapshots_id = self.ensure_subfolder(root_id, "snapshots")
            self._base_layout = {
                "root_id": root_id,
                "root_url": f"https://drive.google.com/drive/folders/{root_id}",
                "repos_id": repos_id,
                "snapshots_id": snapshots_id,
            }
        layout = dict(self._base_layout)
        if repo_name:
            repo_id = self.ensure_subfolder(layout["repos_id"], repo_name)
            layout["repo_id"] = repo_id
            layout["repo_url"] = f"https://drive.google.com/drive/folders/{repo_id}"
        return layout

    def upload_or_update(
        self,
        local_path: Path,
        parent_id: str,
        *,
        mime_type: str | None = None,
    ) -> dict[str, Any]:
        """Upload ``local_path`` into ``parent_id`` or update it in-place if same name exists."""
        filename = local_path.name
        existing = self.find_child(parent_id, filename, folder_only=False)
        if existing and existing.get("id"):
            file_id = str(existing["id"])
            args = ["mutate", "update", file_id, str(local_path)]
            if mime_type:
                args.extend(["--mime-type", mime_type])
            self._exec(args)
            return {
                "action": "updated",
                "id": file_id,
                "name": filename,
                "url": f"https://drive.google.com/file/d/{file_id}/view",
            }

        args = ["mutate", "upload", str(local_path), "--parent", parent_id]
        if mime_type:
            args.extend(["--mime-type", mime_type])
        out = self._exec(args)
        match = _CREATED_ID_RE.search(out)
        file_id = match.group(1) if match else ""
        if not file_id:
            uploaded = self.find_child(parent_id, filename, folder_only=False)
            file_id = str(uploaded["id"]) if uploaded and uploaded.get("id") else ""
        return {
            "action": "uploaded",
            "id": file_id,
            "name": filename,
            "url": f"https://drive.google.com/file/d/{file_id}/view" if file_id else "",
        }

    def push_repository(
        self,
        repo_path: Path,
        repo_name: str | None = None,
    ) -> dict[str, Any]:
        """Pack a clean repository source archive + manifest and sync it to Google Drive."""
        root = repo_path.resolve()
        name = (repo_name or root.name).strip()
        layout = self.ensure_layout(repo_name=name)
        repo_folder_id = layout["repo_id"]

        with tempfile.TemporaryDirectory(prefix="doc-tor-drive-") as tmp:
            tmp_dir = Path(tmp)
            tar_path = tmp_dir / f"{name}-source.tar.gz"
            manifest_path = tmp_dir / "manifest.json"
            manifest = pack_repository(root, tar_path, repo_name=name)
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            uploaded: dict[str, Any] = {
                "archive": self.upload_or_update(
                    tar_path, repo_folder_id, mime_type="application/gzip"
                ),
                "manifest": self.upload_or_update(
                    manifest_path, repo_folder_id, mime_type="application/json"
                ),
            }
            for preview_name in ("README.md", "pyproject.toml"):
                candidate = root / preview_name
                if candidate.is_file():
                    uploaded[preview_name] = self.upload_or_update(
                        candidate, repo_folder_id, mime_type="text/plain"
                    )

        return {
            "repo_name": name,
            "drive_root_id": layout["root_id"],
            "drive_root_url": layout["root_url"],
            "repo_folder_id": repo_folder_id,
            "repo_folder_url": layout["repo_url"],
            "total_files": manifest["total_files"],
            "total_lines": manifest["total_lines"],
            "total_bytes": manifest["total_bytes"],
            "commit_sha": manifest["commit_sha"],
            "languages": manifest["languages"],
            "files": uploaded,
        }

    def pull_repository(self, repo_name: str, dest_dir: Path) -> Path:
        """Download and safely extract ``<repo_name>-source.tar.gz`` from Google Drive."""
        layout = self.ensure_layout()
        repo_folder = self.find_child(layout["repos_id"], repo_name, folder_only=True)
        if not repo_folder or not repo_folder.get("id"):
            raise DriveSyncError(f"Repository '{repo_name}' not found on Google Drive")

        archive_name = f"{repo_name}-source.tar.gz"
        archive_item = self.find_child(str(repo_folder["id"]), archive_name, folder_only=False)
        if not archive_item or not archive_item.get("id"):
            raise DriveSyncError(f"Archive '{archive_name}' not found in Drive repo '{repo_name}'")

        with tempfile.TemporaryDirectory(prefix="doc-tor-pull-") as tmp:
            tar_path = Path(tmp) / archive_name
            self._exec(["readonly", "download", str(archive_item["id"]), "--out", str(tar_path)])
            safe_extract_tar(tar_path, dest_dir)
        extracted = dest_dir / repo_name
        return extracted if extracted.is_dir() else dest_dir

    def push_snapshot(
        self,
        db_path: Path,
        ontology_export: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically back up SQLite DB and optional code-ontology JSON to Drive snapshots/."""
        layout = self.ensure_layout()
        snap_id = layout["snapshots_id"]
        uploaded: dict[str, Any] = {}

        with tempfile.TemporaryDirectory(prefix="doc-tor-snap-") as tmp:
            tmp_dir = Path(tmp)
            if db_path.is_file():
                clean_db = tmp_dir / "knowledge.db"
                src = sqlite3.connect(str(db_path))
                dst = sqlite3.connect(str(clean_db))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
                uploaded["knowledge.db"] = self.upload_or_update(
                    clean_db, snap_id, mime_type="application/vnd.sqlite3"
                )
            if ontology_export is not None:
                ont_path = tmp_dir / "code-ontology.json"
                ont_path.write_text(
                    json.dumps(ontology_export, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                uploaded["code-ontology.json"] = self.upload_or_update(
                    ont_path, snap_id, mime_type="application/json"
                )

        return {
            "snapshots_folder_id": snap_id,
            "snapshots_folder_url": f"https://drive.google.com/drive/folders/{snap_id}",
            "files": uploaded,
        }

    def pull_snapshot(self, dest_db_path: Path) -> Path:
        """Download the latest ``snapshots/knowledge.db`` backup from Google Drive."""
        layout = self.ensure_layout()
        snap_item = self.find_child(layout["snapshots_id"], "knowledge.db", folder_only=False)
        if not snap_item or not snap_item.get("id"):
            raise DriveSyncError("No 'knowledge.db' snapshot found on Google Drive")
        dest_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._exec(["readonly", "download", str(snap_item["id"]), "--out", str(dest_db_path)])
        return dest_db_path

    def list_repositories(self) -> list[dict[str, Any]]:
        """List archived repositories stored under ``doc-tor-code-kb/repos/``."""
        layout = self.ensure_layout()
        return [
            item
            for item in self.list_children(layout["repos_id"])
            if item.get("mimeType") == FOLDER_MIME
        ]
