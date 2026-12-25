"""Bilingual retrieval and RAG evaluation harness."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from doc_tor.evals.runner import (
        CaseResult,
        EvalCase,
        EvalDataset,
        EvalDocument,
        EvalSummary,
        MetricBucket,
        evaluate_dataset,
        load_dataset,
        validate_inline_citations,
    )

__all__ = [
    "CaseResult",
    "EvalCase",
    "EvalDataset",
    "EvalDocument",
    "EvalSummary",
    "MetricBucket",
    "evaluate_dataset",
    "load_dataset",
    "validate_inline_citations",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from doc_tor.evals import runner

        return getattr(runner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
