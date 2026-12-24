"""Deterministic local/offline LLM and embedding fallback providers."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Any

import numpy as np

_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_CONTEXT_BLOCK_RE = re.compile(r"\[(\d+)\]\s+([^\n]+)\n(.*?)(?=\n\[\d+\]\s|\Z)", re.DOTALL)
_SENTENCE_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")


def tokenize_multilingual(text: str) -> list[str]:
    """Tokenize English words and CJK unigrams/bigrams for lightweight matching."""
    lowered = text.lower()
    tokens: list[str] = _WORD_RE.findall(lowered)
    for run in _CJK_RUN_RE.findall(lowered):
        tokens.extend(list(run))
        if len(run) >= 2:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


class HashingEmbeddingProvider:
    """Offline feature-hashing bag-of-ngrams L2-normalized embedding provider."""

    def __init__(self, dimension: int = 256) -> None:
        if dimension < 16:
            raise ValueError("dimension must be >= 16")
        self.dimension = dimension

    def _embed_one(self, text: str) -> list[float]:
        vec = np.zeros(self.dimension, dtype=np.float32)
        tokens = tokenize_multilingual(text)
        if not tokens:
            return vec.tolist()
        for tok in tokens:
            digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
            hashed = int.from_bytes(digest, "little")
            idx = hashed % self.dimension
            sign = 1.0 if ((hashed >> 1) & 1) == 0 else -1.0
            vec[idx] += sign
        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec /= norm
        return vec.tolist()

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


class HeuristicLLMProvider:
    """Deterministic local fallback for RAG answer synthesis and JSON extraction."""

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        # Extract numbered context blocks `[1] Title\n...` and the question line if present.
        question_match = re.search(r"Question:\s*(.+)", prompt)
        question = question_match.group(1).strip() if question_match else ""
        q_tokens = set(tokenize_multilingual(question))

        blocks = _CONTEXT_BLOCK_RE.findall(prompt)
        if not blocks:
            return (
                "No relevant context was found in the local knowledge base. "
                "Ingest documents first or configure an OpenAI-compatible LLM provider."
            )

        scored_sentences: list[tuple[float, int, str]] = []
        for idx_str, _header, body in blocks:
            idx = int(idx_str)
            clean_body = re.sub(r"^\[[^\]]+\]\s*", "", body.strip())
            for sent in _SENTENCE_RE.split(clean_body):
                s = sent.strip()
                if len(s) < 8:
                    continue
                s_tokens = set(tokenize_multilingual(s))
                overlap = len(q_tokens & s_tokens) if q_tokens else 1
                score = overlap / max(1, len(q_tokens)) if q_tokens else 1.0 / idx
                scored_sentences.append((score, idx, s))

        scored_sentences.sort(key=lambda item: (-item[0], item[1]))
        selected: list[str] = []
        seen: set[str] = set()
        for _, idx, sent in scored_sentences:
            norm = sent.lower()
            if norm in seen:
                continue
            seen.add(norm)
            selected.append(f"{sent} [{idx}]")
            if len(selected) >= 3:
                break

        if not selected:
            first_idx, first_header, first_body = int(blocks[0][0]), blocks[0][1], blocks[0][2]
            excerpt = first_body.strip().replace("\n", " ")[:220]
            return f"Based on {first_header}: {excerpt} [{first_idx}]"

        return " ".join(selected)

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
    ) -> dict[str, Any]:
        # Signals OntologyExtractor to use its deterministic heuristic extractor.
        return {"entities": [], "links": []}
