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
