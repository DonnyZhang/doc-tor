"""RAG synthesis engine combining hybrid retrieval, ontology context, and citations."""

from __future__ import annotations

import inspect
import re
from collections.abc import Iterator
from typing import Any

from doc_tor.llm.base import LLMProvider
from doc_tor.models.ontology import EntityInstance
from doc_tor.models.retrieval import (
    Citation,
    RAGResponse,
    RetrievalHit,
    RetrievalQuery,
    SearchMode,
)
from doc_tor.retrieval.hybrid import HybridRetriever
from doc_tor.storage.graph import OntologyGraphStore

_SYSTEM_PROMPT_EN = (
    "You are doc-tor, a grounded hybrid knowledge base assistant. "
    "Answer concisely using only the provided numbered sources and ontology context. "
    "Cite supporting sources inline as [1], [2], etc."
)

_SYSTEM_PROMPT_ZH = (
    "你是 doc-tor，一个基于本地混合知识库的严谨助手。"
    "请仅依据提供的编号来源与本体上下文简洁作答，"
    "并使用 [1]、[2] 等形式在句内标注引用来源。"
    "若来源中没有足够依据，请如实说明。"
)

_ABSTENTION_EN = (
    "I could not find enough relevant evidence in the knowledge base to answer this question."
)
_ABSTENTION_ZH = "在当前知识库中未检索到足够的相关依据来回答该问题。"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_FENCED_CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_CITATION_RE = re.compile(r"\[(\d{1,2})\](?!\()")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?])\s+|\n+")


def is_cjk_query(text: str) -> bool:
    """Return True if text contains CJK Unified Ideographs."""
    return bool(_CJK_RE.search(text))


def validate_citations(answer: str, num_citations: int) -> list[int]:
    """Return sorted unique out-of-range positive citation numbers in answer.

    Ignores fenced code blocks, inline code spans, markdown links, and `[0]`.
    """
    cleaned = _FENCED_CODE_RE.sub(" ", answer)
    cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
    invalid: set[int] = set()
    for match in _CITATION_RE.finditer(cleaned):
        idx = int(match.group(1))
        if idx == 0:
            continue
        if idx < 1 or idx > num_citations:
            invalid.add(idx)
    return sorted(invalid)


def _select_system_prompt(question: str) -> str:
    return _SYSTEM_PROMPT_ZH if is_cjk_query(question) else _SYSTEM_PROMPT_EN


def _abstention_message(question: str) -> str:
    return _ABSTENTION_ZH if is_cjk_query(question) else _ABSTENTION_EN


def _chunk_text(text: str, max_chunk_size: int = 80) -> list[str]:
    """Split a complete answer into clean sentence/chunk deltas for SSE fallback."""
    if not text:
        return []
    parts = [p for p in _SENTENCE_SPLIT_RE.split(text) if p]
    if not parts:
        return [text]
    deltas: list[str] = []
    for part in parts:
        if len(part) <= max_chunk_size:
            deltas.append(part)
        else:
            for i in range(0, len(part), max_chunk_size):
                deltas.append(part[i : i + max_chunk_size])
    return deltas


def _retriever_supports_rerank(retriever: Any) -> bool:
    """Return True if retriever.search accepts a `rerank` keyword argument."""
    try:
        params = inspect.signature(retriever.search).parameters
    except (TypeError, ValueError):
        return False
    return "rerank" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _format_history(
    history: list[dict[str, str]] | None,
    *,
    max_turns: int = 6,
    max_chars: int = 2000,
) -> str:
    """Format up to the last `max_turns` valid user/assistant turns within `max_chars`."""
    if not history:
        return ""
    valid_lines: list[str] = []
    for item in history:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", "")).strip().lower()
        if role not in {"user", "assistant"}:
            continue
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        label = "User" if role == "user" else "Assistant"
        valid_lines.append(f"{label}: {content}")

    selected: list[str] = []
    used = 0
    for line in reversed(valid_lines[-max_turns:]):
        cost = len(line) + (1 if selected else 0)
        if selected and used + cost > max_chars:
            break
        if len(line) > max_chars:
            selected.append(line[-max_chars:])
            break
        selected.append(line)
        used += cost

    if not selected:
        return ""
    selected.reverse()
    return "Conversation History:\n" + "\n".join(selected)


class RAGEngine:
    """Grounded Retrieval-Augmented Generation over documents and ontology graph."""

    def __init__(
        self,
        retriever: HybridRetriever,
        llm: LLMProvider,
        graph_store: OntologyGraphStore,
    ) -> None:
        self.retriever = retriever
        self.llm = llm
        self.graph_store = graph_store

    def _prepare_context(
        self,
        question: str,
        top_k: int,
        mode: SearchMode,
        doc_ids: list[str] | None,
        rerank: bool = True,
        history: list[dict[str, str]] | None = None,
    ) -> tuple[list[RetrievalHit], list[Citation], list[EntityInstance], str, str]:
        if doc_ids is not None and len(doc_ids) == 0:
            hits: list[RetrievalHit] = []
        else:
            query = RetrievalQuery(query=question, mode=mode, top_k=top_k, doc_ids=doc_ids)
            if _retriever_supports_rerank(self.retriever):
                hits = self.retriever.search(query, rerank=rerank)
            else:
                hits = self.retriever.search(query)
        related_entities: list[EntityInstance] = (
            [] if not hits else self.graph_store.find_matching_entities(question, limit=6)
        )

        # Also pull entities explicitly matched inside retrieved chunks.
        seen_ent_ids = {e.id for e in related_entities}
        for hit in hits:
            for name in hit.matched_entities:
                ent = self.graph_store.get_entity_by_name(name)
                if ent and ent.id not in seen_ent_ids:
                    seen_ent_ids.add(ent.id)
                    related_entities.append(ent)

        citations: list[Citation] = []
        context_parts: list[str] = []
        for idx, hit in enumerate(hits, start=1):
            excerpt = hit.content.replace("\n", " ")[:240]
            citations.append(
                Citation(
                    index=idx,
                    document_id=hit.document_id,
                    document_title=hit.document_title,
                    chunk_id=hit.chunk_id,
                    excerpt=excerpt,
                )
            )
            heading = " > ".join(hit.heading_path)
            label = f"{hit.document_title} ({heading})" if heading else hit.document_title
            context_parts.append(f"[{idx}] {label}\n{hit.content}")

        ontology_lines: list[str] = []
        for ent in related_entities[:8]:
            props = ", ".join(f"{k}={v}" for k, v in ent.properties.items())
            line = f"- {ent.name} [{ent.entity_type}]"
            if props:
                line += f": {props}"
            ontology_lines.append(line)

        prompt_sections: list[str] = []
        if context_parts:
            prompt_sections.append("Sources:\n" + "\n\n".join(context_parts))
        if ontology_lines:
            prompt_sections.append("Related Ontology Entities:\n" + "\n".join(ontology_lines))
        history_block = _format_history(history)
        if history_block:
            prompt_sections.append(history_block)
        prompt_sections.append(f"Question: {question}")
        prompt = "\n\n".join(prompt_sections)
        system_prompt = _select_system_prompt(question)
        return hits, citations, related_entities, prompt, system_prompt

    def ask(
        self,
        question: str,
        top_k: int = 5,
        mode: SearchMode = SearchMode.HYBRID,
        doc_ids: list[str] | None = None,
        rerank: bool = True,
        history: list[dict[str, str]] | None = None,
    ) -> RAGResponse:
        hits, citations, related_entities, prompt, system_prompt = self._prepare_context(
            question=question,
            top_k=top_k,
            mode=mode,
            doc_ids=doc_ids,
            rerank=rerank,
            history=history,
        )
        if not hits:
            return RAGResponse(
                question=question,
                answer=_abstention_message(question),
                citations=[],
                hits=[],
                related_entities=related_entities,
                grounded=False,
                invalid_citations=[],
                abstained=True,
            )

        answer = self.llm.complete(prompt, system=system_prompt, temperature=0.0)
        invalid_citations = validate_citations(answer, len(citations))
        return RAGResponse(
            question=question,
            answer=answer,
            citations=citations,
            hits=hits,
            related_entities=related_entities,
            grounded=len(invalid_citations) == 0,
            invalid_citations=invalid_citations,
            abstained=False,
        )

    def stream_ask(
        self,
        question: str,
        top_k: int = 5,
        mode: SearchMode = SearchMode.HYBRID,
        doc_ids: list[str] | None = None,
        rerank: bool = True,
        history: list[dict[str, str]] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield structured events (`citations`, `delta`, `done`) for SSE streaming."""
        hits, citations, related_entities, prompt, system_prompt = self._prepare_context(
            question=question,
            top_k=top_k,
            mode=mode,
            doc_ids=doc_ids,
            rerank=rerank,
            history=history,
        )
        yield {
            "event": "citations",
            "data": {
                "citations": [c.model_dump(mode="json") for c in citations],
                "hits": [h.model_dump(mode="json") for h in hits],
                "related_entities": [e.model_dump(mode="json") for e in related_entities],
            },
        }

        if not hits:
            answer = _abstention_message(question)
            yield {"event": "delta", "data": {"text": answer}}
            response = RAGResponse(
                question=question,
                answer=answer,
                citations=[],
                hits=[],
                related_entities=related_entities,
                grounded=False,
                invalid_citations=[],
                abstained=True,
            )
            yield {"event": "done", "data": response.model_dump(mode="json")}
            return

        stream_fn = getattr(self.llm, "stream", None)
        if callable(stream_fn):
            chunks: list[str] = []
            for delta in stream_fn(prompt, system=system_prompt, temperature=0.0):
                if delta:
                    chunks.append(delta)
                    yield {"event": "delta", "data": {"text": delta}}
            answer = "".join(chunks)
        else:
            answer = self.llm.complete(prompt, system=system_prompt, temperature=0.0)
            for delta in _chunk_text(answer):
                yield {"event": "delta", "data": {"text": delta}}

        invalid_citations = validate_citations(answer, len(citations))
        response = RAGResponse(
            question=question,
            answer=answer,
            citations=citations,
            hits=hits,
            related_entities=related_entities,
            grounded=len(invalid_citations) == 0,
            invalid_citations=invalid_citations,
            abstained=False,
        )
        yield {"event": "done", "data": response.model_dump(mode="json")}
