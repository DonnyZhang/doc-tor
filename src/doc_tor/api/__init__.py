"""FastAPI service package for doc-tor."""

from doc_tor.api.app import app, create_app

__all__ = ["app", "create_app"]
