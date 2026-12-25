"""Tests for document tags/metadata editing and tag-scoped multi-turn RAG."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from doc_tor.api import create_app
from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase


class _CaptureLLM:
    def __init__(self, answer: str = "Answer grounded in [1].") -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        self.prompts.append(prompt)
        return self.answer

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        return {"entities": [], "links": []}


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.strip().split("\n\n"):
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


def test_document_upload_tags_filter_counts_and_patch(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        up1 = client.post(
            "/api/v1/documents/upload",
            files={"file": ("arch.txt", b"System architecture overview.", "text/plain")},
            data={"tags": "Backend, arch, backend,  "},
        )
        assert up1.status_code == 200, up1.text
        doc1_id = up1.json()["document_id"]

        up2 = client.post(
            "/api/v1/documents/upload",
            files={"file": ("guide.txt", b"Frontend design tokens guide.", "text/plain")},
            data={"tags": "frontend, ARCH"},
        )
        assert up2.status_code == 200, up2.text
        doc2_id = up2.json()["document_id"]

        # GET /documents/tags returns counts desc then tag asc
        tags_resp = client.get("/api/v1/documents/tags")
        assert tags_resp.status_code == 200
        tags = tags_resp.json()
        assert tags[0]["tag"].lower() == "arch"
        assert tags[0]["count"] == 2
        assert {t["tag"].lower() for t in tags} == {"arch", "backend", "frontend"}

        # GET /documents?tag=... filters case-insensitively
        backend_docs = client.get("/api/v1/documents?tag=BACKEND").json()
        assert [d["id"] for d in backend_docs] == [doc1_id]

        # PATCH /documents/{id} updates title, tags, and merges metadata
        patch_resp = client.patch(
            f"/api/v1/documents/{doc2_id}",
            json={
                "title": "UI Design Tokens",
                "tags": ["design", "Design", "ui"],
                "metadata": {"owner": "alice"},
            },
        )
        assert patch_resp.status_code == 200, patch_resp.text
        patched = patch_resp.json()
        assert patched["title"] == "UI Design Tokens"
        assert patched["metadata"]["tags"] == ["design", "ui"]
        assert patched["metadata"]["owner"] == "alice"

        assert [d["id"] for d in client.get("/api/v1/documents?tag=design").json()] == [doc2_id]
        assert client.get("/api/v1/documents?tag=frontend").json() == []

        # Missing doc -> 404
        missing_resp = client.patch("/api/v1/documents/missing-id", json={"title": "Nope"})
        assert missing_resp.status_code == 404


def test_tag_scoped_search_and_rag(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        d1 = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Finance Policy",
                "content": "Annual budget approval deadline is October 15.",
                "metadata": {"tags": ["finance"]},
                "compile_wiki": False,
            },
        ).json()["document_id"]
        d2 = client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Engineering Policy",
                "content": "Annual budget for cloud clusters uses reserved instances.",
                "metadata": {"tags": ["engineering"]},
                "compile_wiki": False,
            },
        ).json()["document_id"]

        fin_hits = client.post(
            "/api/v1/search",
            json={"query": "Annual budget", "tags": ["FINANCE"], "top_k": 5},
        ).json()
        assert fin_hits
        assert {h["document_id"] for h in fin_hits} == {d1}

        # Intersection with doc_ids
        inter_hits = client.post(
            "/api/v1/search",
            json={"query": "Annual budget", "tags": ["finance"], "doc_ids": [d2]},
        ).json()
        assert inter_hits == []

        # Non-matching tag -> empty search & grounded RAG abstention
        empty_hits = client.post(
            "/api/v1/search",
            json={"query": "Annual budget", "tags": ["legal"]},
        ).json()
        assert empty_hits == []

        abstain_resp = client.post(
            "/api/v1/rag/ask",
            json={"question": "When is the annual budget deadline?", "tags": ["legal"]},
        ).json()
        assert abstain_resp["abstained"] is True
        assert abstain_resp["grounded"] is False
        assert abstain_resp["citations"] == []

        scoped_rag = client.post(
            "/api/v1/rag/ask",
            json={"question": "Annual budget", "tags": ["engineering"]},
        ).json()
        assert scoped_rag["abstained"] is False
        assert {h["document_id"] for h in scoped_rag["hits"]} == {d2}


def test_rag_history_injection_and_conversation_persistence(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        kb: KnowledgeBase = app.state.kb
        capture_llm = _CaptureLLM(answer="Follow-up answer [1].")
        kb.rag.llm = capture_llm

        client.post(
            "/api/v1/documents/ingest",
            json={
                "title": "Hybrid Notes",
                "content": "doc-tor uses SQLite FTS5 and vector search for hybrid retrieval.",
                "compile_wiki": False,
            },
        )

        # Explicit history injected into prompt (capped to last 6 turns)
        explicit_history = [
            {"role": "user", "content": f"old turn {i}"} for i in range(8)
        ] + [{"role": "assistant", "content": "Previous answer about FTS5"}]
        resp = client.post(
            "/api/v1/rag/ask",
            json={"question": "Tell me more about SQLite FTS5", "history": explicit_history},
        )
        assert resp.status_code == 200
        prompt = capture_llm.prompts[-1]
        assert "Conversation History:" in prompt
        assert "Assistant: Previous answer about FTS5" in prompt
        assert "old turn 0" not in prompt
        assert prompt.index("Conversation History:") < prompt.index(
            "Question: Tell me more about SQLite FTS5"
        )

        # Missing conversation_id -> 404 on both /ask and /ask/stream
        assert (
            client.post(
                "/api/v1/rag/ask",
                json={"question": "Hi", "conversation_id": "nonexistent"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/rag/ask/stream",
                json={"question": "Hi", "conversation_id": "nonexistent"},
            ).status_code
            == 404
        )

        # Create conversation and run /rag/ask + /rag/ask/stream
        conv = kb.db.create_conversation(title="Workspace Chat")
        conv_id = conv["id"]

        r1 = client.post(
            "/api/v1/rag/ask",
            json={"question": "What does doc-tor use?", "conversation_id": conv_id},
        )
        assert r1.status_code == 200

        r2 = client.post(
            "/api/v1/rag/ask/stream",
            json={
                "question": "Explain SQLite FTS5 hybrid retrieval further",
                "conversation_id": conv_id,
            },
        )
        assert r2.status_code == 200
        sse_events = _parse_sse(r2.text)
        assert sse_events[-1][0] == "done"

        # Second turn prompt should have automatically loaded turn 1 from SQLite
        second_prompt = capture_llm.prompts[-1]
        assert "User: What does doc-tor use?" in second_prompt
        assert "Assistant: Follow-up answer [1]." in second_prompt

        stored = kb.db.get_conversation(conv_id)
        assert stored is not None
        msgs = stored["messages"]
        assert len(msgs) == 4
        assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
        assert msgs[1]["meta"]["grounded"] is True
        assert msgs[3]["meta"]["abstained"] is False
        assert len(msgs[3]["citations"]) >= 1
