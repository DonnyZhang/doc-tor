"""Tests for the bilingual retrieval and RAG evaluation harness."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from doc_tor.evals import (
    EvalCase,
    EvalDataset,
    EvalDocument,
    evaluate_dataset,
    load_dataset,
    validate_inline_citations,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DATASET = REPO_ROOT / "evals" / "sample_dataset.json"


def test_sample_dataset_schema_and_balance() -> None:
    dataset = load_dataset(SAMPLE_DATASET)
    assert len(dataset.documents) == 8
    assert len(dataset.cases) == 24

    zh_cases = [c for c in dataset.cases if c.language == "zh"]
    en_cases = [c for c in dataset.cases if c.language == "en"]
    assert len(zh_cases) == 12
    assert len(en_cases) == 12

    modes = {c.mode for c in dataset.cases}
    assert modes == {"fulltext", "vector", "graph", "hybrid"}

    doc_ids = {d.id for d in dataset.documents}
    for case in dataset.cases:
        assert case.relevant_doc_ids
        assert set(case.relevant_doc_ids).issubset(doc_ids)


def test_evaluate_sample_dataset_metrics_and_rag() -> None:
    dataset = load_dataset(SAMPLE_DATASET)
    summary = evaluate_dataset(dataset, top_k=5, run_rag=True)

    assert summary.document_count == 8
    assert summary.case_count == 24
    assert summary.run_rag is True

    ov = summary.overall
    for value in (ov.hit_at_k, ov.recall_at_k, ov.mrr, ov.ndcg_at_k):
        assert 0.0 <= value <= 1.0
    assert ov.citation_validity == 1.0
    assert ov.answer_keyword_coverage is not None
    assert 0.0 <= ov.answer_keyword_coverage <= 1.0

    assert ov.hit_at_k >= 0.75
    assert ov.mrr >= 0.6

    assert set(summary.by_language.keys()) == {"en", "zh"}
    assert set(summary.by_mode.keys()) == {"fulltext", "graph", "hybrid", "vector"}
    for bucket in (*summary.by_language.values(), *summary.by_mode.values()):
        assert 0.0 <= bucket.hit_at_k <= 1.0
        assert 0.0 <= bucket.recall_at_k <= 1.0
        assert 0.0 <= bucket.mrr <= 1.0
        assert 0.0 <= bucket.ndcg_at_k <= 1.0


def test_validate_inline_citations() -> None:
    assert validate_inline_citations("No citations here.", 2) == 1.0
    assert validate_inline_citations("Fact one [1] and two [2].", 2) == 1.0
    assert validate_inline_citations("Valid [1] and invalid [5].", 2) == 0.5
    assert validate_inline_citations("Valid [1], bad [5], bad [5].", 2) == 1 / 3
    assert validate_inline_citations("```python\narr[99]\n```\nValid [1].", 1) == 1.0
    assert validate_inline_citations("~~~\narr[99]\n~~~\nValid [1].", 1) == 1.0
    assert validate_inline_citations("Ignore `arr[99]`, [0], and [9](https://x.io) [1].", 1) == 1.0


def test_eval_cli_json_and_thresholds(tmp_path: Path) -> None:
    proc_ok = subprocess.run(
        [
            sys.executable,
            "-m",
            "doc_tor.evals.runner",
            "--dataset",
            str(SAMPLE_DATASET),
            "--top-k",
            "5",
            "--json",
            "--min-mrr",
            "0.6",
            "--min-hit",
            "0.75",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_ok.returncode == 0, proc_ok.stderr
    assert "RuntimeWarning" not in proc_ok.stderr
    assert "found in sys.modules" not in proc_ok.stderr
    payload = json.loads(proc_ok.stdout)
    assert payload["overall"]["mrr"] >= 0.6
    assert payload["overall"]["hit_at_k"] >= 0.75

    # Impossible threshold should exit non-zero.
    tiny = EvalDataset(
        name="tiny-fail",
        documents=[EvalDocument(id="d1", title="Alpha", content="Completely unrelated topic.")],
        cases=[
            EvalCase(
                id="c1",
                query="zzzznonexistentterm",
                language="en",
                mode="fulltext",
                relevant_doc_ids=["d1"],
            )
        ],
    )
    tiny_path = tmp_path / "tiny.json"
    tiny_path.write_text(tiny.model_dump_json(), encoding="utf-8")

    proc_fail = subprocess.run(
        [
            sys.executable,
            "-m",
            "doc_tor.evals.runner",
            "--dataset",
            str(tiny_path),
            "--top-k",
            "5",
            "--min-mrr",
            "0.9",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_fail.returncode == 1
