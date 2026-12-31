"""Google Drive watched folder synchronization and automated ontology processing."""

from doc_tor.drive.protocol import is_agent_handoff_artifact
from doc_tor.drive.service import DriveSyncService

__all__ = [
    "DriveSyncService",
    "is_agent_handoff_artifact",
]
