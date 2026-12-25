"""Tests for zero-dep incremental directory watcher helper and `doc-tor watch` CLI."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from doc_tor.cli.main import app as cli_app
from doc_tor.cli.main import sync_directory_once
from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase

runner = CliRunner()


def test_sync_directory_once_create_skip_modify_and_prune(
    settings: Settings, tmp_path: Path
) -> None:
    watch_dir = tmp_path / "notes"
    sub_dir = watch_dir / "sub"
    sub_dir.mkdir(parents=True)

    f1 = watch_dir / "alpha.md"
    f1.write_text("# Alpha\n\nInitial alpha body.", encoding="utf-8")
    f2 = sub_dir / "beta.txt"
    f2.write_text("Initial beta content.", encoding="utf-8")
    ignored = watch_dir / "ignored.bin"
    ignored.write_bytes(b"\x00\x01\x02")

    kb = KnowledgeBase(settings)
    kb.initialize()
    try:
        # Initial scan ingests supported files
        state, changes = sync_directory_once(kb, watch_dir, {}, recursive=True, compile_wiki=False)
        assert len(changes["added"]) == 2
        assert changes["modified"] == []
        assert changes["deleted"] == []
        assert len(state) == 2
        assert len(kb.db.list_documents()) == 2

        # Second scan with no changes skips everything
        state, changes = sync_directory_once(
            kb, watch_dir, state, recursive=True, compile_wiki=False
        )
        assert changes == {"added": [], "modified": [], "deleted": []}

        # Modify f1 with guaranteed content/size change
        f1.write_text("# Alpha\n\nUpdated alpha body with extra text!", encoding="utf-8")
        state, changes = sync_directory_once(
            kb, watch_dir, state, recursive=True, compile_wiki=False
        )
        assert changes["added"] == []
        assert changes["modified"] == [str(f1.resolve())]
        assert changes["deleted"] == []
        doc = kb.db.get_document_by_source_path(str(f1.resolve()))
        assert doc is not None
        assert "Updated alpha body" in doc.markdown

        # Remove f2 without prune -> DB doc kept
        f2.unlink()
        state_no_prune, changes = sync_directory_once(
            kb, watch_dir, state, recursive=True, compile_wiki=False, prune=False
        )
        assert changes["deleted"] == []
        assert len(kb.db.list_documents()) == 2

        # Cold/warm scan with prune=True -> DB doc removed
        state_pruned, changes = sync_directory_once(
            kb, watch_dir, state_no_prune, recursive=True, compile_wiki=False, prune=True
        )
        assert changes["deleted"] == [str(f2.resolve())]
        assert len(kb.db.list_documents()) == 1
        assert str(f2.resolve()) not in state_pruned
    finally:
        kb.close()


def test_sync_directory_once_respects_non_recursive_and_exclusions(
    settings: Settings, tmp_path: Path
) -> None:
    watch_dir = tmp_path / "workspace"
    (watch_dir / "nested").mkdir(parents=True)
    top_file = watch_dir / "top.md"
    top_file.write_text("# Top\n\nTop-level note.", encoding="utf-8")
    nested_file = watch_dir / "nested" / "deep.md"
    nested_file.write_text("# Deep\n\nNested note.", encoding="utf-8")

    # Configure wiki_dir and data_dir inside watch_dir to ensure they are skipped
    local_settings = settings.model_copy(
        update={
            "data_dir": watch_dir / ".doc-tor",
            "wiki_dir": watch_dir / "docs",
        }
    )
    kb = KnowledgeBase(local_settings)
    kb.initialize()
    try:
        (local_settings.wiki_dir / "sources").mkdir(parents=True, exist_ok=True)
        (local_settings.wiki_dir / "sources" / "skip.md").write_text("# Skip", encoding="utf-8")

        state, changes = sync_directory_once(kb, watch_dir, {}, recursive=False, compile_wiki=False)
        assert changes["added"] == [str(top_file.resolve())]
        assert str(nested_file.resolve()) not in state
        assert len(kb.db.list_documents()) == 1
    finally:
        kb.close()


def test_cli_watch_once_and_prune(tmp_path: Path) -> None:
    data_dir = str(tmp_path / "kb")
    wiki_dir = str(tmp_path / "docs")
    watch_dir = tmp_path / "incoming"
    watch_dir.mkdir()
    doc_path = watch_dir / "hello.md"
    doc_path.write_text("# Hello Watch\n\nWatched content.", encoding="utf-8")

    res = runner.invoke(
        cli_app,
        [
            "watch",
            str(watch_dir),
            "--once",
            "--no-wiki",
            "--data-dir",
            data_dir,
            "--wiki-dir",
            wiki_dir,
        ],
    )
    assert res.exit_code == 0, res.output
    assert "added=1" in res.output

    # Delete file and run --once --prune
    doc_path.unlink()
    prune_res = runner.invoke(
        cli_app,
        [
            "watch",
            str(watch_dir),
            "--once",
            "--prune",
            "--no-wiki",
            "--data-dir",
            data_dir,
            "--wiki-dir",
            wiki_dir,
        ],
    )
    assert prune_res.exit_code == 0, prune_res.output
    assert "deleted=1" in prune_res.output

    # Missing directory fails with exit code 1
    bad_res = runner.invoke(
        cli_app,
        ["watch", str(tmp_path / "missing"), "--once", "--data-dir", data_dir],
    )
    assert bad_res.exit_code == 1
    assert "directory not found" in bad_res.output.lower()
