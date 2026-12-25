"""Evaluation harness for bilingual (zh/en) retrieval and RAG quality."""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from doc_tor.config import Settings
from doc_tor.models.document import DocumentFormat
from doc_tor.models.retrieval import SearchMode
from doc_tor.pipeline import KnowledgeBase
from doc_tor.retrieval.rag import (
    _CITATION_RE,
    _FENCED_CODE_RE,
    _INLINE_CODE_RE,
    validate_citations,
)

_FORMAT_MAP: dict[str, DocumentFormat] = {
    "md": DocumentFormat.MARKDOWN,
    "markdown": DocumentFormat.MARKDOWN,
    "txt": DocumentFormat.TEXT,
    "text": DocumentFormat.TEXT,
    "html": DocumentFormat.HTML,
}


class EvalDocument(BaseModel):
    """A corpus document indexed into an isolated KB during evaluation."""

    id: str
    title: str
    content: str
    format: str = "md"
    source_path: str | None = None


class EvalCase(BaseModel):
    """A single labeled retrieval/RAG evaluation query."""

    id: str
    query: str
    language: Literal["zh", "en"]
    mode: Literal["fulltext", "vector", "graph", "hybrid"] = "hybrid"
    relevant_doc_ids: list[str]
    expected_substrings: list[str] = Field(default_factory=list)
    is_multihop: bool = False
    expected_entities: list[str] = Field(default_factory=list)


class EvalDataset(BaseModel):
    """Collection of corpus documents and evaluation cases."""

    name: str
    documents: list[EvalDocument]
    cases: list[EvalCase]


class CaseResult(BaseModel):
    """Per-case evaluation metrics and retrieved document ranking."""

    id: str
    query: str
    language: Literal["zh", "en"]
    mode: Literal["fulltext", "vector", "graph", "hybrid"]
    is_multihop: bool = False
    relevant_doc_ids: list[str]
    retrieved_doc_ids: list[str]
    hit_at_k: float
    recall_at_k: float
    mrr: float
    ndcg_at_k: float
    citation_validity: float | None = None
    answer_keyword_coverage: float | None = None
    entity_coverage: float | None = None


class MetricBucket(BaseModel):
    """Aggregated mean metrics over a slice of evaluation cases."""

    count: int
    hit_at_k: float
    recall_at_k: float
    mrr: float
    ndcg_at_k: float
    citation_validity: float | None = None
    answer_keyword_coverage: float | None = None


class EvalSummary(BaseModel):
    """Full evaluation report with overall, language, and mode breakdowns."""

    dataset: str
    top_k: int
    run_rag: bool
    document_count: int
    case_count: int
    overall: MetricBucket
    by_language: dict[str, MetricBucket]
    by_mode: dict[str, MetricBucket]
    cases: list[CaseResult]


def validate_inline_citations(answer: str, num_citations: int) -> float:
    """Return fraction of inline ``[n]`` citations within ``1..num_citations``."""
    stripped = _INLINE_CODE_RE.sub(" ", _FENCED_CODE_RE.sub(" ", answer))
    markers = [int(m.group(1)) for m in _CITATION_RE.finditer(stripped) if int(m.group(1)) >= 1]
    if not markers:
        return 1.0
    invalid = set(validate_citations(answer, num_citations))
    valid = sum(1 for n in markers if n not in invalid)
    return valid / len(markers)


def _compute_ranking_metrics(
    retrieved_doc_ids: list[str],
    relevant_doc_ids: list[str],
    top_k: int,
) -> tuple[float, float, float, float]:
    """Compute (hit@k, recall@k, mrr, ndcg@k) for binary relevance."""
    relevant = set(relevant_doc_ids)
    ranked = retrieved_doc_ids[:top_k]
    if not relevant:
        return 1.0, 1.0, 1.0, 1.0

    matched = [doc_id for doc_id in ranked if doc_id in relevant]
    hit_at_k = 1.0 if matched else 0.0
    recall_at_k = len(set(matched)) / len(relevant)

    mrr = 0.0
    dcg = 0.0
    for rank, doc_id in enumerate(ranked, start=1):
        if doc_id in relevant:
            if mrr == 0.0:
                mrr = 1.0 / rank
            dcg += 1.0 / math.log2(rank + 1)

    ideal_hits = min(len(relevant), top_k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    ndcg_at_k = dcg / idcg if idcg > 0 else 0.0
    return hit_at_k, recall_at_k, mrr, ndcg_at_k


def _aggregate_bucket(results: list[CaseResult]) -> MetricBucket:
    if not results:
        return MetricBucket(count=0, hit_at_k=0.0, recall_at_k=0.0, mrr=0.0, ndcg_at_k=0.0)
    n = len(results)
    cit_vals = [r.citation_validity for r in results if r.citation_validity is not None]
    kw_vals = [r.answer_keyword_coverage for r in results if r.answer_keyword_coverage is not None]
    return MetricBucket(
        count=n,
        hit_at_k=sum(r.hit_at_k for r in results) / n,
        recall_at_k=sum(r.recall_at_k for r in results) / n,
        mrr=sum(r.mrr for r in results) / n,
        ndcg_at_k=sum(r.ndcg_at_k for r in results) / n,
        citation_validity=(sum(cit_vals) / len(cit_vals)) if cit_vals else None,
        answer_keyword_coverage=(sum(kw_vals) / len(kw_vals)) if kw_vals else None,
    )


def _default_kb_factory(base_dir: Path) -> KnowledgeBase:
    settings = Settings(
        data_dir=base_dir / "data",
        wiki_dir=base_dir / "wiki",
        llm_provider="local",
        embedding_provider="local",
        embedding_dim=256,
    )
    kb = KnowledgeBase(settings=settings)
    kb.initialize()
    return kb


def load_dataset(path: Path) -> EvalDataset:
    """Load and validate an EvalDataset JSON file."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return EvalDataset.model_validate(raw)


def evaluate_dataset(
    dataset: EvalDataset,
    top_k: int = 5,
    run_rag: bool = False,
    kb_factory: Callable[[Path], KnowledgeBase] | None = None,
) -> EvalSummary:
    """Evaluate retrieval (and optionally RAG) metrics over an isolated KnowledgeBase."""
    if top_k < 1:
        raise ValueError("top_k must be >= 1")

    factory = kb_factory or _default_kb_factory
    with tempfile.TemporaryDirectory(prefix="doc_tor_eval_") as tmp:
        kb = factory(Path(tmp))
        try:
            kb_id_to_eval_id: dict[str, str] = {}
            for doc in dataset.documents:
                fmt = _FORMAT_MAP.get(doc.format.lower(), DocumentFormat.MARKDOWN)
                result = kb.ingest_text(
                    content=doc.content,
                    title=doc.title,
                    fmt=fmt,
                    compile_wiki=False,
                )
                kb_id_to_eval_id[str(result["document_id"])] = doc.id

            case_results: list[CaseResult] = []
            for case in dataset.cases:
                mode = SearchMode(case.mode)
                hits = kb.search(case.query, mode=mode, top_k=top_k)

                retrieved_ids: list[str] = []
                seen: set[str] = set()
                for hit in hits:
                    eval_id = kb_id_to_eval_id.get(hit.document_id, hit.document_id)
                    if eval_id not in seen:
                        seen.add(eval_id)
                        retrieved_ids.append(eval_id)

                hit_k, recall_k, mrr, ndcg_k = _compute_ranking_metrics(
                    retrieved_ids,
                    case.relevant_doc_ids,
                    top_k,
                )

                cit_val: float | None = None
                kw_cov: float | None = None
                ent_cov: float | None = None
                if run_rag:
                    response = kb.ask(case.query, mode=mode, top_k=top_k)
                    cit_val = validate_inline_citations(response.answer, len(response.citations))
                    if case.expected_substrings:
                        answer_lower = response.answer.lower()
                        matched_kw = sum(
                            1 for kw in case.expected_substrings if kw.lower() in answer_lower
                        )
                        kw_cov = matched_kw / len(case.expected_substrings)
                    else:
                        kw_cov = 1.0
                    if case.expected_entities:
                        rel_names = {e.name.lower() for e in response.related_entities}
                        matched_ent = sum(
                            1
                            for name in case.expected_entities
                            if any(name.lower() in rn for rn in rel_names)
                        )
                        ent_cov = matched_ent / len(case.expected_entities)

                case_results.append(
                    CaseResult(
                        id=case.id,
                        query=case.query,
                        language=case.language,
                        mode=case.mode,
                        is_multihop=case.is_multihop,
                        relevant_doc_ids=case.relevant_doc_ids,
                        retrieved_doc_ids=retrieved_ids,
                        hit_at_k=hit_k,
                        recall_at_k=recall_k,
                        mrr=mrr,
                        ndcg_at_k=ndcg_k,
                        citation_validity=cit_val,
                        answer_keyword_coverage=kw_cov,
                        entity_coverage=ent_cov,
                    )
                )
        finally:
            kb.close()

    by_lang: dict[str, MetricBucket] = {}
    for lang in sorted({c.language for c in case_results}):
        by_lang[lang] = _aggregate_bucket([c for c in case_results if c.language == lang])

    by_mode: dict[str, MetricBucket] = {}
    for mode_name in sorted({c.mode for c in case_results}):
        by_mode[mode_name] = _aggregate_bucket([c for c in case_results if c.mode == mode_name])

    return EvalSummary(
        dataset=dataset.name,
        top_k=top_k,
        run_rag=run_rag,
        document_count=len(dataset.documents),
        case_count=len(dataset.cases),
        overall=_aggregate_bucket(case_results),
        by_language=by_lang,
        by_mode=by_mode,
        cases=case_results,
    )


def _format_summary(summary: EvalSummary) -> str:
    ov = summary.overall
    lines = [
        f"Dataset: {summary.dataset} ({summary.document_count} docs, {summary.case_count} cases)",
        f"Top-K: {summary.top_k} | RAG: {summary.run_rag}",
        (
            f"Overall: hit@{summary.top_k}={ov.hit_at_k:.3f} "
            f"recall@{summary.top_k}={ov.recall_at_k:.3f} "
            f"mrr={ov.mrr:.3f} ndcg@{summary.top_k}={ov.ndcg_at_k:.3f}"
        ),
    ]
    if ov.citation_validity is not None:
        lines.append(
            f"  citation_validity={ov.citation_validity:.3f} "
            f"answer_keyword_coverage={ov.answer_keyword_coverage or 0.0:.3f}"
        )
    lines.append("By language:")
    for lang, b in summary.by_language.items():
        lines.append(
            f"  {lang} (n={b.count}): hit={b.hit_at_k:.3f} recall={b.recall_at_k:.3f} "
            f"mrr={b.mrr:.3f} ndcg={b.ndcg_at_k:.3f}"
        )
    lines.append("By mode:")
    for mode_name, b in summary.by_mode.items():
        lines.append(
            f"  {mode_name} (n={b.count}): hit={b.hit_at_k:.3f} recall={b.recall_at_k:.3f} "
            f"mrr={b.mrr:.3f} ndcg={b.ndcg_at_k:.3f}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run doc-tor bilingual retrieval/RAG evaluation.")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("evals/sample_dataset.json"),
        help="Path to evaluation dataset JSON.",
    )
    parser.add_argument("--top-k", type=int, default=5, help="Top-K cutoff for retrieval metrics.")
    parser.add_argument("--run-rag", action="store_true", help="Also evaluate RAG answers.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON summary.")
    parser.add_argument("--min-mrr", type=float, default=None, help="Fail if overall MRR < value.")
    parser.add_argument(
        "--min-hit", type=float, default=None, help="Fail if overall hit@K < value."
    )
    args = parser.parse_args(argv)

    dataset = load_dataset(args.dataset)
    summary = evaluate_dataset(dataset, top_k=args.top_k, run_rag=args.run_rag)

    if args.as_json:
        print(summary.model_dump_json(indent=2))
    else:
        print(_format_summary(summary))

    if args.min_mrr is not None and summary.overall.mrr < args.min_mrr:
        print(
            f"FAIL: overall MRR {summary.overall.mrr:.3f} < --min-mrr {args.min_mrr:.3f}",
            file=sys.stderr,
        )
        return 1
    if args.min_hit is not None and summary.overall.hit_at_k < args.min_hit:
        print(
            f"FAIL: overall hit@{args.top_k} {summary.overall.hit_at_k:.3f} "
            f"< --min-hit {args.min_hit:.3f}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
