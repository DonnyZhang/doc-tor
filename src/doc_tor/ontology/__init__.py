"""Ontology schema, extraction, and management exports."""

from doc_tor.ontology.extractor import OntologyExtractor
from doc_tor.ontology.manager import OntologyManager
from doc_tor.ontology.schema import DEFAULT_ONTOLOGY_TYPES, DEFAULT_RELATIONS

__all__ = [
    "DEFAULT_ONTOLOGY_TYPES",
    "DEFAULT_RELATIONS",
    "OntologyExtractor",
    "OntologyManager",
]
