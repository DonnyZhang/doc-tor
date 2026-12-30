"""doc-tor: Document-driven Dynamic Ontology Engine (Palantir OSDK v2-inspired)."""

from doc_tor.config import Settings

__version__ = "0.5.0"

__all__ = ["KnowledgeBase", "Settings", "__version__"]


def __getattr__(name: str):
    if name == "KnowledgeBase":
        from doc_tor.pipeline import KnowledgeBase

        return KnowledgeBase
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
