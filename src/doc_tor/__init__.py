"""doc-tor: Hybrid document knowledge base with ontology and LLM Wiki."""

from doc_tor.config import Settings

__version__ = "0.1.0"

__all__ = ["KnowledgeBase", "Settings", "__version__"]


def __getattr__(name: str):
    if name == "KnowledgeBase":
        from doc_tor.pipeline import KnowledgeBase

        return KnowledgeBase
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
