"""Shared pytest fixtures for doc-tor test suite."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from doc_tor.config import Settings
from doc_tor.pipeline import KnowledgeBase


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "kb",
        chunk_size=300,
        chunk_overlap=50,
        llm_provider="local",
        embedding_provider="local",
        embedding_dim=128,
    )


@pytest.fixture
def kb(settings: Settings) -> Iterator[KnowledgeBase]:
    instance = KnowledgeBase(settings)
    instance.initialize()
    try:
        yield instance
    finally:
        instance.close()
