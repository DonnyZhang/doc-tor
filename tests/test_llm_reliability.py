"""Reliability tests for OpenAICompatibleLLM and OpenAICompatibleEmbedding."""

from __future__ import annotations

import json
import time

import httpx
import pytest

from doc_tor.llm.openai_compat import OpenAICompatibleEmbedding, OpenAICompatibleLLM


def _chat_response(content: str, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code,
        json={"choices": [{"message": {"content": content}}]},
    )


def _embedding_response(vectors: list[list[float]], *, reverse: bool = False) -> httpx.Response:
    data = [{"index": i, "embedding": vec} for i, vec in enumerate(vectors)]
    if reverse:
        data.reverse()
    return httpx.Response(200, json={"data": data})


def test_llm_retries_429_with_retry_after_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "1.25"})
        if calls == 2:
            # Large Retry-After values must be capped at 10s
            return httpx.Response(429, headers={"Retry-After": "99"})
        return _chat_response("ok")

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        api_key="sk-test",
        max_retries=2,
        retry_backoff=0.1,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert llm.complete("hello") == "ok"
    finally:
        llm.close()

    assert calls == 3
    assert sleeps == [1.25, 10.0]


def test_llm_retries_503_with_exponential_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 2:
            return httpx.Response(503, headers={"Retry-After": "not-a-number"})
        return _chat_response("recovered")

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        max_retries=2,
        retry_backoff=0.5,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert llm.complete("ping") == "recovered"
    finally:
        llm.close()

    assert calls == 3
    assert sleeps == [0.5, 1.0]


@pytest.mark.parametrize("status_code", [400, 401, 403, 404])
def test_llm_does_not_retry_client_errors(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, json={"error": "fatal"})

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        max_retries=3,
        retry_backoff=0.1,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            llm.complete("hi")
    finally:
        llm.close()

    assert exc_info.value.response.status_code == status_code
    assert calls == 1
    assert sleeps == []


def test_llm_transport_error_exhausts_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("connection dropped", request=request)

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        max_retries=2,
        retry_backoff=0.25,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(httpx.ConnectError):
            llm.complete("hi")
    finally:
        llm.close()

    assert calls == 3
    assert sleeps == [0.25, 0.5]


def test_llm_max_tokens_default_and_override() -> None:
    payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return _chat_response("done")

    llm_default = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    llm_with_limit = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        max_tokens=128,
        transport=httpx.MockTransport(handler),
    )
    try:
        llm_default.complete("no limit")
        llm_default.complete("override", max_tokens=64)
        llm_with_limit.complete("uses init default")
        llm_with_limit.complete("overrides init default", max_tokens=256)
    finally:
        llm_default.close()
        llm_with_limit.close()

    assert "max_tokens" not in payloads[0]
    assert payloads[1]["max_tokens"] == 64
    assert payloads[2]["max_tokens"] == 128
    assert payloads[3]["max_tokens"] == 256


def test_llm_reuses_client_and_recreates_after_close() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_response("ok")

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    # Safe no-op before any request
    llm.close()

    assert llm.complete("first") == "ok"
    first_client = llm._client
    assert first_client is not None
    assert not first_client.is_closed

    assert llm.complete("second") == "ok"
    assert llm._client is first_client

    llm.close()
    assert first_client.is_closed
    assert llm._client is None
    # Idempotent close
    llm.close()

    assert llm.complete("third") == "ok"
    recreated = llm._client
    assert recreated is not None
    assert recreated is not first_client
    assert not recreated.is_closed
    llm.close()


def test_embedding_batches_preserve_order_and_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    batches_seen: list[list[str]] = []
    flaky_attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal flaky_attempts
        body = json.loads(request.content)
        batch: list[str] = body["input"]
        batches_seen.append(batch)

        if len(batches_seen) == 2 and flaky_attempts == 0:
            flaky_attempts += 1
            return httpx.Response(503)

        vectors = [[float(int(item.removeprefix("t"))), 0.5] for item in batch]
        return _embedding_response(vectors, reverse=True)

    emb = OpenAICompatibleEmbedding(
        base_url="https://api.example.com/v1",
        model="embed-model",
        batch_size=3,
        max_retries=2,
        retry_backoff=0.2,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert emb.embed([]) == []
        texts = [f"t{i}" for i in range(7)]
        vectors = emb.embed(texts)
    finally:
        emb.close()

    assert batches_seen == [
        ["t0", "t1", "t2"],
        ["t3", "t4", "t5"],
        ["t3", "t4", "t5"],
        ["t6"],
    ]
    assert vectors == [[float(i), 0.5] for i in range(7)]
    assert emb.dimension == 2
    assert sleeps == [0.2]


def test_embedding_close_recreates_and_rejects_bad_batch_size() -> None:
    with pytest.raises(ValueError, match="batch_size"):
        OpenAICompatibleEmbedding(
            base_url="https://api.example.com/v1",
            model="embed-model",
            batch_size=0,
        )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        return _embedding_response([[1.0, 2.0] for _ in body["input"]])

    emb = OpenAICompatibleEmbedding(
        base_url="https://api.example.com/v1",
        model="embed-model",
        transport=httpx.MockTransport(handler),
    )
    assert emb.embed(["a"]) == [[1.0, 2.0]]
    first_client = emb._client
    assert first_client is not None
    emb.close()
    assert first_client.is_closed

    assert emb.embed(["b"]) == [[1.0, 2.0]]
    assert emb._client is not None
    assert emb._client is not first_client
    emb.close()


def test_embedding_does_not_retry_401(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401)

    emb = OpenAICompatibleEmbedding(
        base_url="https://api.example.com/v1",
        model="embed-model",
        max_retries=2,
        retry_backoff=0.1,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            emb.embed(["a"])
    finally:
        emb.close()

    assert exc_info.value.response.status_code == 401
    assert calls == 1
    assert sleeps == []


def test_llm_does_not_retry_read_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        max_retries=2,
        retry_backoff=0.1,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(httpx.ReadTimeout):
            llm.complete("slow prompt")
    finally:
        llm.close()

    assert calls == 1
    assert sleeps == []


def test_llm_stream_parses_openai_sse_deltas() -> None:
    captured_payload: dict[str, object] = {}
    sse_body = (
        'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"你好"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"，世界"}}]}\n\n'
        "data: not-json\n\n"
        "data: [DONE]\n\n"
        'data: {"choices":[{"delta":{"content":"ignored"}}]}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payload.update(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            content=sse_body.encode("utf-8"),
        )

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    try:
        chunks = list(llm.stream("say hi", system="be brief"))
    finally:
        llm.close()

    assert captured_payload["stream"] is True
    assert chunks == ["你好", "，世界"]


def test_llm_fails_over_to_fallback_model_on_422() -> None:
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_models.append(body["model"])
        if body["model"] == "quota-exceeded-model":
            return httpx.Response(422, json={"error": "daily limit exceeded"})
        return _chat_response('{"ok": true}')

    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="quota-exceeded-model, healthy-fallback-model",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )
    try:
        res = llm.complete_json("ping")
    finally:
        llm.close()

    assert res == {"ok": True}
    assert seen_models == ["quota-exceeded-model", "healthy-fallback-model"]
    assert llm.model == "healthy-fallback-model"

