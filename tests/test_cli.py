"""Typer CLI command tests."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from doc_tor.cli.main import app

runner = CliRunner()


def test_cli_full_workflow(tmp_path: Path) -> None:
    data_dir = str(tmp_path / "kb")
    sample = tmp_path / "doc.md"
    sample.write_text(
        "# CLI Doc\n\n`doc-tor` indexes documents and builds an [[Ontology]] wiki.",
        encoding="utf-8",
    )

    res = runner.invoke(app, ["init", "--data-dir", data_dir])
    assert res.exit_code == 0, res.output
    assert "Initialized doc-tor" in res.output

    res = runner.invoke(app, ["ingest", str(sample), "--data-dir", data_dir])
    assert res.exit_code == 0, res.output
    assert "Ingested 'CLI Doc'" in res.output

    res = runner.invoke(app, ["search", "Ontology", "--data-dir", data_dir])
    assert res.exit_code == 0, res.output
    assert "CLI Doc" in res.output

    res = runner.invoke(app, ["ask", "What does doc-tor do?", "--data-dir", data_dir])
    assert res.exit_code == 0, res.output
    assert "Citations:" in res.output

    res = runner.invoke(app, ["ontology", "types", "--data-dir", data_dir])
    assert res.exit_code == 0, res.output
    assert "Concept" in res.output

    res = runner.invoke(
        app,
        ["ontology", "add-entity", "Neo4j", "--type", "Technology", "--data-dir", data_dir],
    )
    assert res.exit_code == 0, res.output
    assert "Neo4j" in res.output

    res = runner.invoke(app, ["wiki", "build", "--data-dir", data_dir])
    assert res.exit_code == 0, res.output

    res = runner.invoke(app, ["wiki", "list", "--data-dir", data_dir])
    assert res.exit_code == 0, res.output
    assert "sources/cli-doc" in res.output

    res = runner.invoke(app, ["wiki", "lint", "--data-dir", data_dir])
    assert res.exit_code == 0, res.output


def test_cli_wiki_lint_strict_and_stamp(tmp_path: Path) -> None:
    data_dir = str(tmp_path / "kb")
    wiki_dir = tmp_path / "custom-docs"
    sample = tmp_path / "doc.md"
    sample.write_text("# Sample\n\nUses [[Graph]].", encoding="utf-8")

    assert (
        runner.invoke(app, ["init", "--data-dir", data_dir, "--wiki-dir", str(wiki_dir)]).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app, ["ingest", str(sample), "--data-dir", data_dir, "--wiki-dir", str(wiki_dir)]
        ).exit_code
        == 0
    )
    clean_res = runner.invoke(
        app,
        ["wiki", "lint", "--strict", "--data-dir", data_dir, "--wiki-dir", str(wiki_dir)],
    )
    assert clean_res.exit_code == 0, clean_res.output
    assert "Wiki lint passed" in clean_res.output

    # Edit source page directly to trigger CHG002
    src_page = wiki_dir / "sources" / "sample.md"
    src_page.write_text(
        src_page.read_text(encoding="utf-8") + "\nDirect unlogged edit.\n",
        encoding="utf-8",
    )
    fail_res = runner.invoke(
        app,
        ["wiki", "lint", "--strict", "--data-dir", data_dir, "--wiki-dir", str(wiki_dir)],
    )
    assert fail_res.exit_code == 1
    assert "CHG002" in fail_res.output

    # Recover via wiki stamp
    stamp_res = runner.invoke(
        app,
        [
            "wiki",
            "stamp",
            "sources/sample",
            "--note",
            "record direct edit",
            "--data-dir",
            data_dir,
            "--wiki-dir",
            str(wiki_dir),
        ],
    )
    assert stamp_res.exit_code == 0, stamp_res.output
    assert "revision 2" in stamp_res.output

    recovered = runner.invoke(
        app,
        ["wiki", "lint", "--strict", "--data-dir", data_dir, "--wiki-dir", str(wiki_dir)],
    )
    assert recovered.exit_code == 0, recovered.output
