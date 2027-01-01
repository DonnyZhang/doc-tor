"""Local temporary file staging helpers for Google Drive REST API uploads."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import tempfile
from pathlib import Path

_ILLEGAL_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|\r\n\x00]+')
_HARD_MAX_FILENAME_BYTES = 200
_MAX_INFERRED_EXT_BYTES = 20


def _truncate_utf8(text: str, budget_bytes: int) -> str:
    """Truncate ``text`` cleanly on a UTF-8 character boundary within ``budget_bytes``."""
    if budget_bytes <= 0:
        return ""
    if len(text.encode("utf-8")) <= budget_bytes:
        return text
    out_chars: list[str] = []
    used = 0
    for ch in text:
        ch_len = len(ch.encode("utf-8"))
        if used + ch_len > budget_bytes:
            break
        out_chars.append(ch)
        used += ch_len
    return "".join(out_chars)


def sanitize_utf8_filename(
    title_or_name: str,
    ext: str = ".md",
    max_bytes: int = 180,
) -> str:
    """Return a filesystem-safe filename bounded cleanly on UTF-8 byte length.

    Strips path separators and illegal characters, preserves or appends ``ext``,
    and truncates the stem on a valid UTF-8 character boundary so the total filename
    never exceeds 200 UTF-8 bytes (safely under Linux's 255-byte ``NAME_MAX`` limit
    even for long CJK titles).
    """
    raw = (title_or_name or "").strip()
    cleaned = _ILLEGAL_FILENAME_CHARS_RE.sub("_", raw).strip(" ._")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = "document"

    clean_ext = (ext or "").strip()
    if clean_ext:
        clean_ext = _ILLEGAL_FILENAME_CHARS_RE.sub("", clean_ext).strip()
        if clean_ext and not clean_ext.startswith("."):
            clean_ext = f".{clean_ext}"

    stem: str
    suffix: str
    if clean_ext:
        if cleaned.lower().endswith(clean_ext.lower()):
            stem = cleaned[: -len(clean_ext)].rstrip(" ._") or "document"
            suffix = clean_ext
        else:
            stem = cleaned
            suffix = clean_ext
    else:
        candidate_suffix = Path(cleaned).suffix
        candidate_stem = cleaned[: -len(candidate_suffix)] if candidate_suffix else cleaned
        if (
            candidate_suffix
            and " " not in candidate_suffix
            and len(candidate_suffix.encode("utf-8")) <= _MAX_INFERRED_EXT_BYTES
            and candidate_stem.strip(" ._")
        ):
            stem = candidate_stem.rstrip(" ._")
            suffix = candidate_suffix
        else:
            stem = cleaned
            suffix = ""

    suffix_bytes = len(suffix.encode("utf-8"))
    total_cap = _HARD_MAX_FILENAME_BYTES
    stem_budget = max(1, min(int(max_bytes), total_cap - suffix_bytes))
    truncated_stem = _truncate_utf8(stem, stem_budget).rstrip(" ._")
    if not truncated_stem or truncated_stem in {".", ".."}:
        truncated_stem = _truncate_utf8("document", stem_budget) or "doc"

    result = f"{truncated_stem}{suffix}"
    if len(result.encode("utf-8")) > total_cap:
        result = _truncate_utf8(result, total_cap).rstrip(" ._") or "document"
    return result


def stage_bytes_to_temp_file(
    filename: str,
    data: bytes,
    *,
    temp_base_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Stage ``data`` into an isolated ``0o700`` local temp directory and fsync to disk.

    Returns ``(stage_dir, staged_path)``. Callers must always remove the staged file
    and directory with ``cleanup_staged_temp_file(stage_dir, staged_path)``.
    """
    clean_name = sanitize_utf8_filename(filename, ext="")
    base_dir_arg: str | None = None
    if temp_base_dir is not None:
        base_path = Path(temp_base_dir)
        base_path.mkdir(parents=True, exist_ok=True)
        base_dir_arg = str(base_path)

    stage_dir = Path(tempfile.mkdtemp(prefix="doc-tor-drive-stage-", dir=base_dir_arg))
    os.chmod(stage_dir, 0o700)
    staged_path = stage_dir / clean_name

    if staged_path.resolve().parent != stage_dir.resolve():
        cleanup_staged_temp_file(stage_dir, staged_path)
        raise ValueError(f"Unsafe staged filename resolved outside temp directory: '{filename}'")

    try:
        with staged_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        cleanup_staged_temp_file(stage_dir, staged_path)
        raise

    return stage_dir, staged_path


def cleanup_staged_temp_file(stage_dir: Path, staged_path: Path) -> None:
    """Unconditionally remove a staged local temp file and its isolated temp directory."""
    with contextlib.suppress(OSError):
        staged_path.unlink(missing_ok=True)
    shutil.rmtree(stage_dir, ignore_errors=True)
