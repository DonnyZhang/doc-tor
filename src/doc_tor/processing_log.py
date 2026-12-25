"""Per-document processing run and structured event log collector."""

from __future__ import annotations

import time
from typing import Any

from doc_tor.storage.database import Database

MAX_LOG_ITEMS = 200


def cap_log_items(items: list[Any], limit: int = MAX_LOG_ITEMS) -> tuple[list[Any], int]:
    """Return at most ``limit`` items along with the count of truncated trailing items."""
    if len(items) <= limit:
        return items, 0
    return items[:limit], len(items) - limit


class ProcessingLogCollector:
    """Records lifecycle events for a single document processing run in SQLite."""

    def __init__(
        self,
        db: Database,
        *,
        source_label: str,
        trigger: str = "ingest",
        document_id: str | None = None,
    ) -> None:
        self.db = db
        self.source_label = source_label
        self.trigger = trigger
        self.document_id = document_id
        self._start_mono = time.monotonic()
        self.warnings = 0
        self.errors = 0
        run = db.create_processing_run(
            source_label=source_label,
            trigger=trigger,
            document_id=document_id,
        )
        self.run_id: str = run["id"]

    def bind_document(self, document_id: str) -> None:
        """Attach a resolved document ID to this run and any earlier logs."""
        self.document_id = document_id
        self.db.bind_processing_run_document(self.run_id, document_id)

    def log(
        self,
        stage: str,
        level: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append a structured log entry to the current run."""
        norm_level = level.strip().lower()
        if norm_level == "warning":
            self.warnings += 1
        elif norm_level == "error":
            self.errors += 1
        return self.db.append_processing_log(
            run_id=self.run_id,
            stage=stage,
            level=norm_level,
            message=message,
            details=details,
            document_id=self.document_id,
        )

    def event_logger(self, stage: str, level: str, message: str, details: dict[str, Any]) -> None:
        """Callback matching OntologyExtractor / OntologyManager event_logger signature."""
        self.log(stage, level, message, details)

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self._start_mono) * 1000)

    def finish(
        self,
        status: str = "completed",
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        merged_summary = dict(summary or {})
        merged_summary.setdefault("duration_ms", self.elapsed_ms())
        merged_summary.setdefault("warnings", self.warnings)
        merged_summary.setdefault("errors", self.errors)
        return self.db.finish_processing_run(
            self.run_id,
            status=status,
            summary=merged_summary,
        )
