"""Tests for P1 RAG enhancements: language prompts, citations, abstention, and SSE streaming."""

from __future__ import annotations

import json
from collections.abc import Iterator

from fastapi.testclient import TestClient

from doc_tor.api import create_app
from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase
from doc_tor.retrieval.rag import is_cjk_query, validate_citations


class _RecordingLLM:
    def __init__(self, answer: str = "Grounded answer [1].") -> None:
        self.answer = answer
        self.calls: list[tuple[str, str | None]] = []

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        self.calls.append((prompt, system))
        return self.answer

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> dict[str, object]:
        return {"entities": [], "links": []}


class _StreamingLLM:
    def __init__(self, deltas: list[str]) -> None:
        self.deltas = deltas
        self.stream_called = False
        self.complete_called = False

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        self.complete_called = True
        return "".join(self.deltas)

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> dict[str, object]:
        return {"entities": [], "links": []}

    def stream(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> Iterator[str]:
        self.stream_called = True
        yield from self.deltas


def _parse_sse(raw: str) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: ") :]
            elif line.startswith("data: "):
                data_line = line[len("data: ") :]
        if event_name and data_line:
            events.append((event_name, json.loads(data_line)))
    return events


def test_is_cjk_query_and_validate_citations() -> None:
    assert is_cjk_query("什么是混合检索？") is True
    assert is_cjk_query("hybrid search with 中文") is True
    assert is_cjk_query("What is hybrid search?") is False

    assert validate_citations("Valid [1] and [2].", 2) == []
    assert validate_citations("Bad [3] and [9] plus valid [1] and dup [3].", 2) == [3, 9]
    assert validate_citations("Zero index [0] ignored; valid [1].", 1) == []
    assert validate_citations(
        "Example ```python\narr[99]\n``` and inline `items[42]` plus link [7](https://example.com).",
        1,
    ) == []


def test_rag_language_adaptive_system_prompt(settings: Settings) -> None:
    llm = _RecordingLLM(answer="Answer based on [1].")
    kb = KnowledgeBase(settings=settings, llm=llm)
    kb.initialize()
    try:
        kb.ingest_text(
            title="Hybrid Guide",
            content="Hybrid search combines FTS5 BM25 and vector cosine similarity.",
            compile_wiki=False,
        )

        en_resp = kb.ask("What does hybrid search combine?")
        assert en_resp.grounded is True
        assert en_resp.abstained is False
        assert en_resp.invalid_citations == []
        en_system = llm.calls[-1][1] or ""
        assert "You are doc-tor" in en_system
        assert not is_cjk_query(en_system)

        zh_resp = kb.ask("混合检索结合了什么？")
        zh_system = llm.calls[-1][1] or ""
        assert is_cjk_query(zh_system)
        assert zh_resp.grounded is True
    finally:
        kb.close()


def test_rag_flags_invalid_citations_as_ungrounded(settings: Settings) -> None:
    llm = _RecordingLLM(answer="See [1] and hallucinated [5] and [9].")
    kb = KnowledgeBase(settings=settings, llm=llm)
    kb.initialize()
    try:
        kb.ingest_text(title="Single Doc", content="Only one source exists.", compile_wiki=False)
        resp = kb.ask("Tell me about the single source.")
        assert resp.abstained is False
        assert resp.grounded is False
        assert resp.invalid_citations == [5, 9]
    finally:
        kb.close()


def test_rag_abstains_on_empty_hits_without_calling_llm(settings: Settings) -> None:
    llm = _RecordingLLM(answer="Should never be returned.")
    kb = KnowledgeBase(settings=settings, llm=llm)
    kb.initialize()
    try:
        en_resp = kb.ask("What is quantum gravity?")
        assert en_resp.abstained is True
        assert en_resp.grounded is False
        assert en_resp.citations == []
        assert en_resp.invalid_citations == []
        assert not is_cjk_query(en_resp.answer)
        assert llm.calls == []

        zh_resp = kb.ask("什么是量子引力？")
        assert zh_resp.abstained is True
        assert zh_resp.grounded is False
        assert is_cjk_query(zh_resp.answer)
        assert llm.calls == []
    finally:
        kb.close()


def test_rag_detects_llm_abstention_with_hits(settings: Settings) -> None:
    llm = _RecordingLLM(answer="根据提供的信息，没有关于生产环境 GPU 显卡型号的直接信息。[1]")
    kb = KnowledgeBase(settings=settings, llm=llm)
    kb.initialize()
    try:
        kb.ingest_text(
            title="Platform",
            content="GPU cluster details are omitted.",
            compile_wiki=False,
        )
        resp = kb.ask("生产环境 GPU 显卡型号是什么？")
        assert resp.abstained is True
        assert resp.grounded is False
        assert resp.invalid_citations == []
    finally:
        kb.close()


def test_stream_ask_uses_custom_streaming_llm(settings: Settings) -> None:
    llm = _StreamingLLM(deltas=["First ", "part ", "citing [1]."])
    kb = KnowledgeBase(settings=settings, llm=llm)
    kb.initialize()
    try:
        kb.ingest_text(
            title="Stream Doc",
            content="Streaming tokens improves perceived RAG latency.",
            compile_wiki=False,
        )
        events = list(kb.rag.stream_ask("How does streaming help?"))
        assert llm.stream_called is True
        assert llm.complete_called is False
        assert events[0]["event"] == "citations"
        delta_texts = [e["data"]["text"] for e in events if e["event"] == "delta"]
        assert delta_texts == ["First ", "part ", "citing [1]."]
        assert events[-1]["event"] == "done"
        done = events[-1]["data"]
        assert done["answer"] == "First part citing [1]."
        assert done["grounded"] is True
        assert done["abstained"] is False
    finally:
        kb.close()


def test_api_rag_ask_stream_sse_and_error_event(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "SSE Guide",
                "content": "FastAPI StreamingResponse delivers Server-Sent Events.",
                "compile_wiki": False,
            },
        )
        resp = client.post(
            "/api/v1/rag/ask/stream",
            json={"question": "How does FastAPI deliver SSE?", "top_k": 3},
        )
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert resp.headers.get("cache-control") == "no-cache"
        assert resp.headers.get("x-accel-buffering") == "no"

        events = _parse_sse(resp.text)
        names = [name for name, _ in events]
        assert names[0] == "citations"
        assert "delta" in names
        assert names[-1] == "done"
        done_payload = events[-1][1]
        assert done_payload["grounded"] is True
        assert done_payload["abstained"] is False

        # Error propagation emits SSE error event
        kb: KnowledgeBase = app.state.kb

        def boom(**kwargs: object) -> Iterator[dict[str, object]]:
            raise RuntimeError("stream exploded")
            yield {}  # pragma: no cover

        orig_stream = kb.rag.stream_ask
        kb.rag.stream_ask = boom  # type: ignore[method-assign]
        try:
            err_resp = client.post(
                "/api/v1/rag/ask/stream",
                json={"question": "Trigger error"},
            )
            assert err_resp.status_code == 200
            err_events = _parse_sse(err_resp.text)
            assert err_events == [("error", {"detail": "stream exploded"})]
        finally:
            kb.rag.stream_ask = orig_stream  # type: ignore[method-assign]


def test_api_rag_ask_and_stream_forward_rerank_false(settings: Settings) -> None:
    rerank_settings = settings.model_copy(update={"reranker_provider": "lexical"})
    app = create_app(rerank_settings)
    with TestClient(app) as client:
        client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Rerank RAG Doc",
                "content": "Hybrid retrieval with optional reranker toggle.",
                "compile_wiki": False,
            },
        )

        ask_on = client.post(
            "/api/v1/rag/ask",
            json={"question": "optional reranker toggle", "rerank": True},
        )
        assert ask_on.status_code == 200
        assert "rerank" in ask_on.json()["hits"][0]["scores_by_channel"]

        ask_off = client.post(
            "/api/v1/rag/ask",
            json={"question": "optional reranker toggle", "rerank": False},
        )
        assert ask_off.status_code == 200
        assert all("rerank" not in h["scores_by_channel"] for h in ask_off.json()["hits"])

        stream_off = client.post(
            "/api/v1/rag/ask/stream",
            json={"question": "optional reranker toggle", "rerank": False},
        )
        assert stream_off.status_code == 200
        events = _parse_sse(stream_off.text)
        done_payload = events[-1][1]
        assert all("rerank" not in h["scores_by_channel"] for h in done_payload["hits"])
