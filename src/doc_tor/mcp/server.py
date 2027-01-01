"""Standard MCP (Model Context Protocol, JSON-RPC 2.0) server for Dynamic Ontology Queries.

Exposes doc-tor's Palantir-style dynamic ontology query layer as standard MCP Tools & Resources
over BOTH:
1. Stdio transport (`doc-tor mcp --data-dir ...`) for Claude Desktop, Cursor, Antigravity, etc.
2. HTTP JSON-RPC endpoint (`POST /mcp`) hosted directly inside the FastAPI app.
"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from doc_tor import __version__
from doc_tor.ontology.kinetic import (
    ObjectSetPipelineRequest,
    SimulateChangeRequest,
)
from doc_tor.ontology.query import (
    ConstraintQueryRequest,
    DomainQueryRequest,
    LinkQueryRequest,
    ObjectQueryRequest,
    PathQueryRequest,
    RuleQueryRequest,
    SearchAroundRequest,
)
from doc_tor.pipeline import KnowledgeBase

MCP_PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_MCP_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "ontology_query_domains",
            "description": (
                "Query dynamically discovered BusinessDomains in doc-tor's document ontology "
                "(returns document/object/link/rule/constraint counts and optional schema details)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keyword filter over domain names."},
                    "domains": {"type": "array", "items": {"type": "string"}},
                    "object_types": {"type": "array", "items": {"type": "string"}},
                    "link_types": {"type": "array", "items": {"type": "string"}},
                    "include_schema": {"type": "boolean", "default": False},
                    "page_size": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
                    "page_token": {"type": "string"},
                    "strict_revision": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "ontology_query_objects",
            "description": (
                "Unified Palantir-style Object / Entity query with domain scoping, ObjectType "
                "filters, 4-channel hybrid semantic + FTS5 search, multi-period fact overlay, "
                "recursive `where` filter tree (unit-aware numeric comparisons like "
                "cet1_ratio >= 15), snapshot cursor pagination, sorting, and aggregations."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "domains": {"type": "array", "items": {"type": "string"}},
                    "object_types": {"type": "array", "items": {"type": "string"}},
                    "query": {"type": "string"},
                    "semantic": {"type": "boolean", "default": True},
                    "period": {
                        "type": "string",
                        "description": "Effective reporting period overlay (e.g. '2026-Q3').",
                    },
                    "where": {"type": "object"},
                    "include": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional enrichments: links, rules, constraints, facts, provenance."
                        ),
                    },
                    "order_by": {"type": "array", "items": {"type": "object"}},
                    "aggregations": {"type": "array", "items": {"type": "object"}},
                    "page_size": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
                    "page_token": {"type": "string"},
                    "strict_revision": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "ontology_query_links",
            "description": (
                "Unified query across directed stateful ontology relationship edges "
                "(filter by domain, link_types, statuses like required/conditional/prohibited, "
                "source/target ObjectTypes, and conditions)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "domains": {"type": "array", "items": {"type": "string"}},
                    "link_types": {"type": "array", "items": {"type": "string"}},
                    "statuses": {"type": "array", "items": {"type": "string"}},
                    "source_object_types": {"type": "array", "items": {"type": "string"}},
                    "target_object_types": {"type": "array", "items": {"type": "string"}},
                    "has_condition": {"type": "boolean"},
                    "query": {"type": "string"},
                    "aggregations": {"type": "array", "items": {"type": "object"}},
                    "page_size": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
                    "page_token": {"type": "string"},
                    "strict_revision": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "ontology_search_around",
            "description": (
                "Palantir-style multi-hop ObjectSet traversal (`searchAround`): start from "
                "source object IDs/names or a source_query and traverse 1-4 hops along filtered "
                "LinkTypes and LinkStatuses."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_object_ids": {"type": "array", "items": {"type": "string"}},
                    "source_query": {"type": "object"},
                    "link_types": {"type": "array", "items": {"type": "string"}},
                    "statuses": {"type": "array", "items": {"type": "string"}},
                    "direction": {
                        "type": "string",
                        "enum": ["outgoing", "incoming", "both"],
                        "default": "both",
                    },
                    "depth": {"type": "integer", "default": 1, "minimum": 1, "maximum": 4},
                    "target_object_types": {"type": "array", "items": {"type": "string"}},
                    "target_where": {"type": "object"},
                },
            },
        },
        {
            "name": "ontology_query_paths",
            "description": (
                "Find shortest or constrained relationship paths between two ontology objects "
                "(by object ID or entity name)."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["source", "target"],
                "properties": {
                    "source": {"type": "string"},
                    "target": {"type": "string"},
                    "link_types": {"type": "array", "items": {"type": "string"}},
                    "statuses": {"type": "array", "items": {"type": "string"}},
                    "max_depth": {"type": "integer", "default": 4},
                    "directed": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "ontology_query_rules",
            "description": (
                "Query business, regulatory, and workflow rules extracted from documents "
                "(filter by domain, modality MUST/SHOULD/FORBIDDEN/IF_THEN, subject entity)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "modalities": {"type": "array", "items": {"type": "string"}},
                    "statuses": {"type": "array", "items": {"type": "string"}},
                    "subject_entity": {"type": "string"},
                    "query": {"type": "string"},
                    "page_size": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
                    "page_token": {"type": "string"},
                    "strict_revision": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "ontology_query_constraints",
            "description": (
                "Query extracted quantitative/enum/policy constraints joined with live "
                "compliance evaluation status (pass, warning, breach, missing)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "severities": {"type": "array", "items": {"type": "string"}},
                    "evaluation_statuses": {"type": "array", "items": {"type": "string"}},
                    "target_entity": {"type": "string"},
                    "query": {"type": "string"},
                    "page_size": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
                    "page_token": {"type": "string"},
                    "strict_revision": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "ontology_get_schema",
            "description": (
                "Inspect the unified Palantir Ontology schema (ObjectTypes with implemented "
                "Interfaces and parent_type, Interfaces, ValueTypes, LinkTypes, properties, "
                "LinkML packages, and optional rules/constraints) or export a standard LinkML "
                "YAML schema (format='linkml') for a domain or the whole KB."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "document_id": {"type": "string"},
                    "object_type": {"type": "string"},
                    "interface": {"type": "string"},
                    "value_type": {"type": "string"},
                    "link_type": {"type": "string"},
                    "search": {
                        "type": "string",
                        "description": "Keyword filter across ontology schema elements.",
                    },
                    "kind": {
                        "type": "string",
                        "enum": [
                            "all",
                            "object_types",
                            "interfaces",
                            "value_types",
                            "link_types",
                            "properties",
                            "packages",
                            "rules",
                            "constraints",
                        ],
                        "default": "all",
                    },
                    "include_inherited": {"type": "boolean", "default": True},
                    "include_rules": {"type": "boolean", "default": False},
                    "include_constraints": {"type": "boolean", "default": False},
                    "format": {
                        "type": "string",
                        "enum": ["catalog", "linkml"],
                        "default": "catalog",
                    },
                },
            },
        },
        {
            "name": "ontology_get_evolution",
            "description": (
                "Inspect dynamic ontology schema evolution history showing how ingested, "
                "updated, or deleted documents automatically updated domains, ObjectTypes, "
                "and LinkTypes."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "document_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 30},
                },
            },
        },
        {
            "name": "ontology_query_object_set",
            "description": (
                "Execute a composable multi-step Palantir ObjectSet algebraic & graph traversal "
                "pipeline (base ObjectQuery followed by filter, search_around, union, intersect, "
                "or subtract steps)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "base": {"type": "object"},
                    "steps": {"type": "array", "items": {"type": "object"}},
                    "include": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional enrichments: links, rules, constraints, facts, provenance."
                        ),
                    },
                    "order_by": {"type": "array", "items": {"type": "object"}},
                    "aggregations": {"type": "array", "items": {"type": "object"}},
                    "page_size": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
                    "page_token": {"type": "string"},
                    "strict_revision": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "ontology_simulate_change",
            "description": (
                "Run unified in-memory Kinetic What-If guardrail simulation and hypothetical "
                "new-Object pre-validation (zero SQLite mutation). Supports BOTH existing-Object "
                "mutation (entity/entity_id + set_properties/add_links/remove_links) AND "
                "hypothetical new-Object pre-validation (object_type + properties/set_properties "
                "+ links/add_links + domain + include_inherited) against ObjectType/Interface "
                "property contracts, ValueTypes, LinkType endpoints & cardinality, quantitative "
                "and policy constraints, stateful links, and conditional/invariant rules."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "entity": {
                        "type": "string",
                        "description": "Existing Object name or ID for existing_object mode.",
                    },
                    "entity_id": {
                        "type": "string",
                        "description": "Alias for entity (existing Object ID).",
                    },
                    "object_type": {
                        "type": "string",
                        "description": (
                            "Target ObjectType for hypothetical new_object pre-validation."
                        ),
                    },
                    "domain": {"type": "string"},
                    "properties": {
                        "type": "object",
                        "description": (
                            "Candidate property payload for new_object pre-validation "
                            "(alias of set_properties)."
                        ),
                    },
                    "set_properties": {
                        "type": "object",
                        "description": "Property updates to simulate in memory.",
                    },
                    "links": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": (
                            "Proposed links for new_object pre-validation (alias of add_links)."
                        ),
                    },
                    "add_links": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Proposed links to add in memory.",
                    },
                    "remove_links": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Existing links to remove in memory.",
                    },
                    "include_inherited": {"type": "boolean", "default": True},
                },
            },
        },
        {
            "name": "ontology_get_entity_timeline",
            "description": (
                "Retrieve multi-period chronological property fact trajectories, step deltas, "
                "and provenance for an ontology entity (by ID or name)."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["entity"],
                "properties": {
                    "entity": {"type": "string"},
                    "property_key": {"type": "string"},
                },
            },
        },
        {
            "name": "ontology_manage_entity_duplicates",
            "description": (
                "Suggest ranked duplicate ontology entity pairs across documents or merge a "
                "duplicate source entity into a canonical target entity."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["suggest", "merge"],
                        "default": "suggest",
                    },
                    "min_score": {
                        "type": "number",
                        "default": 0.78,
                        "minimum": 0.0,
                        "maximum": 1.0,
                    },
                    "limit": {
                        "type": "integer",
                        "default": 50,
                        "minimum": 1,
                        "maximum": 200,
                    },
                    "source_entity_id": {"type": "string"},
                    "target_entity_id": {"type": "string"},
                },
            },
        },
        {
            "name": "ontology_reason_paths",
            "description": (
                "Perform multi-hop business LinkType path reasoning between two ObjectTypes or "
                "Interfaces using Interface-polymorphic LinkType endpoint matching, returning "
                "endpoint contracts, interface bindings, composed cardinalities, and join "
                "explanations."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["source_type", "target_type"],
                "properties": {
                    "source_type": {"type": "string"},
                    "target_type": {"type": "string"},
                    "polymorphic": {"type": "boolean", "default": True},
                    "include_interface_bindings": {"type": "boolean", "default": True},
                    "directed": {"type": "boolean", "default": False},
                    "max_depth": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
                    "max_paths": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
                    "domain": {"type": "string"},
                },
            },
        },
        {
            "name": "ontology_analyze_impact",
            "description": (
                "Run deterministic blast-radius and dependency impact analysis for any Palantir "
                "ObjectType, Interface, LinkType, ValueType, or Property (implementing "
                "ObjectTypes, child types, referencing LinkTypes, using properties, governing "
                "rules/constraints, provenance packages, and affected Objects)."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["target"],
                "properties": {
                    "target": {"type": "string"},
                    "target_kind": {
                        "type": "string",
                        "enum": [
                            "auto",
                            "object_type",
                            "interface",
                            "link_type",
                            "value_type",
                            "property",
                        ],
                        "default": "auto",
                    },
                    "domain": {"type": "string"},
                    "max_depth": {"type": "integer", "default": 3, "minimum": 1, "maximum": 8},
                },
            },
        },
        {
            "name": "ontology_diagnose_schema",
            "description": (
                "Run deterministic Palantir Ontology Manager health diagnostics: flat ontology "
                "counts (object_types, link_types, interfaces, value_types, rules, constraints, "
                "objects, links, domains, linkml_packages, documents), domain coverage, "
                "unpopulated_object_types, unlinked_object_types, unregistered_object_types, "
                "unused_value_types, missing descriptions, dangling references, and cross-package "
                "conflicts."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                },
            },
        },
        {
            "name": "drive_list_watches",
            "description": (
                "List configured Google Drive watched sync directories together with global "
                "pending_new / pending_updated / processed / failed counts and active job state."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "enabled_only": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "drive_scan_pending",
            "description": (
                "Scan configured Google Drive watched folder(s) to discover newly synced or "
                "modified documents and optionally auto-import LinkML YAML artifacts. Honors "
                "explicit args, X-DocTor-Drive-* HTTP headers, or configured watches."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "watch_id": {"type": "string"},
                    "folder_id": {"type": "string"},
                    "folder_name": {"type": "string"},
                    "access_token": {"type": "string"},
                    "auto_import_linkml": {"type": "boolean", "default": True},
                    "status": {
                        "type": "string",
                        "default": "pending",
                        "description": (
                            "Filter returned items: pending, pending_new, pending_updated, all."
                        ),
                    },
                    "limit": {"type": "integer", "default": 100},
                },
            },
        },
        {
            "name": "drive_process_pending",
            "description": (
                "Trigger automated download, ingestion, and dynamic ontology extraction for "
                "unprocessed (pending_new / pending_updated) or selected Google Drive documents. "
                "Honors explicit args, X-DocTor-Drive-* HTTP headers, or configured watches."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "watch_id": {"type": "string"},
                    "folder_id": {"type": "string"},
                    "folder_name": {"type": "string"},
                    "access_token": {"type": "string"},
                    "item_ids": {"type": "array", "items": {"type": "string"}},
                    "include_updated": {"type": "boolean", "default": True},
                    "retry_failed": {"type": "boolean", "default": False},
                    "wait": {"type": "boolean", "default": True},
                },
            },
        },
        {
            "name": "drive_sync_linkml",
            "description": (
                "Pull and deterministically import LinkML .yaml/.yml ontology files (both paired "
                "and standalone schema/bundle files) via Google Drive API from the user's "
                "configured sync folder, or list discovered LinkML files (action='list')."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["sync", "list"],
                        "default": "sync",
                    },
                    "folder_id": {"type": "string"},
                    "folder_name": {"type": "string"},
                    "watch_id": {"type": "string"},
                    "file_ids": {"type": "array", "items": {"type": "string"}},
                    "include_subfolders": {"type": "boolean", "default": True},
                    "force_reimport": {"type": "boolean", "default": False},
                    "access_token": {"type": "string"},
                },
            },
        },
        {
            "name": "import_linkml_package",
            "description": (
                "Validate and idempotently import a LinkML schema YAML (schema-only, single-file "
                "bundle, or paired with optional data YAML) into doc-tor's dynamic ontology."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["schema_yaml"],
                "properties": {
                    "schema_yaml": {
                        "type": "string",
                        "description": "LinkML schema or bundle YAML string.",
                    },
                    "data_yaml": {
                        "type": "string",
                        "description": (
                            "Optional paired LinkML data YAML string; omit for schema-only "
                            "or embedded bundle YAMLs."
                        ),
                    },
                    "document_id": {
                        "type": "string",
                        "description": "Optional target document ID.",
                    },
                    "document_title": {
                        "type": "string",
                        "description": "Optional human-readable document title.",
                    },
                    "source_url": {
                        "type": "string",
                        "description": "Optional original source URL.",
                    },
                    "source_markdown": {
                        "type": "string",
                        "description": (
                            "Optional full source Markdown to restore the document if missing "
                            "from local storage."
                        ),
                    },
                },
            },
        },
    ]


def _resource_definitions() -> list[dict[str, Any]]:
    return [
        {
            "uri": "ontology://summary",
            "name": "Dynamic Ontology Summary",
            "description": (
                "Live revision, ontology counts (including Interfaces and ValueTypes), "
                "and active BusinessDomains overview."
            ),
            "mimeType": "application/json",
        },
        {
            "uri": "ontology://domains",
            "name": "Business Domains Catalog",
            "description": "All dynamically discovered BusinessDomains with embedded schemas.",
            "mimeType": "application/json",
        },
        {
            "uri": "ontology://linkml",
            "name": "Knowledge Base LinkML Schema",
            "description": "Standards-compliant LinkML YAML compiled from the dynamic ontology.",
            "mimeType": "application/yaml",
        },
        {
            "uri": "ontology://schema",
            "name": "Unified Palantir Ontology Schema",
            "description": (
                "Unified Ontology schema including ObjectTypes, Interfaces, ValueTypes, "
                "LinkTypes, properties, LinkML packages, and type/interface hierarchies."
            ),
            "mimeType": "application/json",
        },
        {
            "uri": "ontology://diagnostics",
            "name": "Ontology Manager Diagnostics",
            "description": (
                "Deterministic Ontology Manager health score, flat counts, domain coverage, "
                "unpopulated/unlinked/unregistered ObjectTypes, unused ValueTypes, dangling "
                "references, and cross-package conflict report."
            ),
            "mimeType": "application/json",
        },
        {
            "uri": "drive://inbox",
            "name": "Google Drive Sync Inbox",
            "description": "Configured Google Drive sync folders and pending unprocessed docs.",
            "mimeType": "application/json",
        },
    ]


class OntologyMCPServer:
    """Protocol-compliant JSON-RPC 2.0 MCP Server bound to a doc-tor KnowledgeBase."""

    def __init__(self, kb: KnowledgeBase) -> None:
        self.kb = kb

    def handle_request(
        self,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 MCP message and return response dict (or None)."""
        if not isinstance(payload, dict):
            return self._error(None, -32600, "Invalid Request: expected JSON object")

        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") or {}

        # Notifications have no id and expect no reply
        if method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                requested_version = str(params.get("protocolVersion") or "").strip()
                negotiated_version = (
                    requested_version
                    if requested_version in SUPPORTED_MCP_PROTOCOL_VERSIONS
                    else MCP_PROTOCOL_VERSION
                )
                result: Any = {
                    "protocolVersion": negotiated_version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {
                        "name": "doc-tor-ontology-mcp",
                        "version": __version__,
                    },
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": _tool_definitions()}
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                arguments = params.get("arguments") or {}
                tool_output = self._call_tool(tool_name, arguments, context=context)
                result = {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(tool_output, ensure_ascii=False, indent=2),
                        }
                    ],
                    "structuredContent": tool_output,
                    "isError": False,
                }
            elif method == "resources/list":
                result = {"resources": _resource_definitions()}
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                result = self._read_resource(uri, context=context)
            else:
                return self._error(req_id, -32601, f"Method not found: {method}")

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except ValueError as exc:
            return self._error(req_id, -32602, str(exc))
        except Exception as exc:  # pragma: no cover - defensive runtime guard
            return self._error(req_id, -32603, f"Internal error: {exc}")

    def _resolve_drive_params(
        self,
        args: dict[str, Any],
        context: dict[str, Any] | None,
    ) -> tuple[str | None, str, str, str | None]:
        """Resolve Drive credentials: explicit tool arg > HTTP context > configured settings."""
        ctx = context or {}
        arg_token = str(args.get("access_token") or "").strip()
        ctx_token = str(ctx.get("drive_token") or "").strip()
        env_token = str(getattr(self.kb.settings, "drive_access_token", None) or "").strip()
        access_token = arg_token or ctx_token or env_token or None

        folder_id = (
            str(args.get("folder_id") or "").strip()
            or str(ctx.get("drive_folder_id") or "").strip()
        )
        folder_name = (
            str(args.get("folder_name") or "").strip()
            or str(ctx.get("drive_folder_name") or "").strip()
        )
        watch_id = str(args.get("watch_id") or "").strip() or None
        return access_token, folder_id, folder_name, watch_id

    def _call_tool(
        self,
        name: str,
        args: dict[str, Any],
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        q = self.kb.ontology_query
        if name == "ontology_query_domains":
            return q.query_domains(DomainQueryRequest.model_validate(args))
        if name == "ontology_query_objects":
            return q.query_objects(ObjectQueryRequest.model_validate(args))
        if name == "ontology_query_links":
            return q.query_links(LinkQueryRequest.model_validate(args))
        if name == "ontology_search_around":
            return q.search_around(SearchAroundRequest.model_validate(args))
        if name == "ontology_query_paths":
            return q.query_paths(PathQueryRequest.model_validate(args))
        if name == "ontology_query_rules":
            return q.query_rules(RuleQueryRequest.model_validate(args))
        if name == "ontology_query_constraints":
            return q.query_constraints(ConstraintQueryRequest.model_validate(args))
        if name == "ontology_get_schema":
            domain = args.get("domain")
            document_id = str(args.get("document_id") or "").strip() or None
            fmt = str(args.get("format") or "catalog").lower()
            if fmt == "linkml":
                built = (
                    q.export_domain_linkml(str(domain))
                    if domain
                    else self.kb.export_kb_linkml()
                )
                if built is None:
                    raise ValueError(f"Domain '{domain}' not found")
                return built.model_dump(mode="json")
            return q.get_schema(
                domain=domain,
                document_id=document_id,
                object_type=str(args.get("object_type") or "").strip() or None,
                interface=str(args.get("interface") or "").strip() or None,
                value_type=str(args.get("value_type") or "").strip() or None,
                link_type=str(args.get("link_type") or "").strip() or None,
                search=str(args.get("search") or "").strip() or None,
                query=str(args.get("query") or "").strip() or None,
                kind=str(args.get("kind") or "all"),
                include_inherited=bool(args.get("include_inherited", True)),
                include_rules=bool(args.get("include_rules", False)),
                include_constraints=bool(args.get("include_constraints", False)),
            )
        if name == "ontology_get_evolution":
            events = self.kb.graph_store.list_evolution_events(
                domain=args.get("domain"),
                document_id=args.get("document_id"),
                limit=int(args.get("limit", 30)),
            )
            return {
                "ontology_revision": self.kb.graph_store.get_ontology_revision(),
                "total_count": len(events),
                "data": [e.model_dump(mode="json") for e in events],
            }
        if name == "ontology_query_object_set":
            return q.query_object_set(ObjectSetPipelineRequest.model_validate(args))
        if name == "ontology_simulate_change":
            return q.simulate_change(SimulateChangeRequest.model_validate(args))
        if name == "ontology_get_entity_timeline":
            entity_ref = str(args.get("entity") or "").strip()
            if not entity_ref:
                raise ValueError("Missing required parameter 'entity'")
            prop_key = args.get("property_key")
            return q.get_entity_timeline(
                entity_ref,
                property_key=str(prop_key) if prop_key is not None else None,
            )
        if name == "ontology_manage_entity_duplicates":
            action = str(args.get("action") or "suggest").strip().lower()
            if action == "suggest":
                min_score = float(args.get("min_score", 0.78))
                limit = int(args.get("limit", 50))
                items = self.kb.suggest_entity_merges(min_score=min_score, limit=limit)
                return {
                    "ontology_revision": self.kb.graph_store.get_ontology_revision(),
                    "action": "suggest",
                    "total_count": len(items),
                    "data": items,
                }
            if action == "merge":
                src_id = str(args.get("source_entity_id") or "").strip()
                tgt_id = str(args.get("target_entity_id") or "").strip()
                if not src_id or not tgt_id:
                    raise ValueError(
                        "Both 'source_entity_id' and 'target_entity_id' are required "
                        "when action='merge'"
                    )
                merged = self.kb.merge_entities(src_id, tgt_id)
                return {
                    "ontology_revision": self.kb.graph_store.get_ontology_revision(),
                    "action": "merge",
                    "merged_entity": merged.model_dump(mode="json"),
                }
            raise ValueError(f"Unsupported action '{action}'. Expected 'suggest' or 'merge'.")
        if name == "ontology_reason_paths":
            src = str(args.get("source_type") or "").strip()
            tgt = str(args.get("target_type") or "").strip()
            if not src or not tgt:
                raise ValueError("Both 'source_type' and 'target_type' are required.")
            inc_inh = args.get("include_inheritance")
            return q.reason_paths(
                source_type=src,
                target_type=tgt,
                polymorphic=bool(args.get("polymorphic", True)),
                include_interface_bindings=bool(args.get("include_interface_bindings", True)),
                include_inheritance=bool(inc_inh) if inc_inh is not None else None,
                directed=bool(args.get("directed", False)),
                max_depth=int(args.get("max_depth", 5)),
                max_paths=int(args.get("max_paths", 10)),
                domain=args.get("domain"),
            )
        if name == "ontology_analyze_impact":
            target = str(args.get("target") or "").strip()
            if not target:
                raise ValueError("Missing required parameter 'target'.")
            return q.analyze_impact(
                target=target,
                target_kind=str(args.get("target_kind") or "auto"),
                domain=args.get("domain"),
                max_depth=int(args.get("max_depth", 3)),
            )
        if name == "ontology_diagnose_schema":
            return q.diagnose_ontology(domain=args.get("domain"))
        if name == "drive_list_watches":
            _, folder_id, folder_name, _ = self._resolve_drive_params(args, context)
            if folder_id:
                self.kb.drive.ensure_watch_from_context(
                    folder_id=folder_id,
                    folder_name=folder_name,
                )
            enabled_only = bool(args.get("enabled_only", False))
            watches = self.kb.drive.list_watches(enabled_only=enabled_only)
            return {
                "status": self.kb.drive.get_status(),
                "watches": [w.model_dump(mode="json") for w in watches],
            }
        if name == "drive_scan_pending":
            access_token, folder_id, folder_name, watch_id = self._resolve_drive_params(
                args, context
            )
            if folder_id and not watch_id:
                restored = self.kb.drive.ensure_watch_from_context(
                    folder_id=folder_id,
                    folder_name=folder_name,
                )
                if restored is not None:
                    watch_id = restored.id
            status_filter = str(args.get("status") or "pending").strip()
            limit = int(args.get("limit", 100))
            auto_import_linkml = bool(args.get("auto_import_linkml", True))
            scan_summary = self.kb.drive.scan(
                watch_id=watch_id,
                trigger="mcp",
                auto_process=False,
                auto_import_linkml=auto_import_linkml,
                access_token=access_token,
            )
            items = self.kb.drive.list_items(
                watch_id=watch_id,
                status=status_filter,
                limit=limit,
            )
            return {
                "scan": scan_summary,
                "total_items": len(items),
                "items": [it.model_dump(mode="json") for it in items],
            }
        if name == "drive_process_pending":
            access_token, folder_id, folder_name, watch_id = self._resolve_drive_params(
                args, context
            )
            if folder_id and not watch_id:
                restored = self.kb.drive.ensure_watch_from_context(
                    folder_id=folder_id,
                    folder_name=folder_name,
                )
                if restored is not None:
                    watch_id = restored.id
            raw_ids = args.get("item_ids")
            item_ids = (
                [str(x) for x in raw_ids if str(x).strip()]
                if isinstance(raw_ids, list)
                else None
            )
            job = self.kb.drive.start_processing(
                watch_id=watch_id,
                item_ids=item_ids,
                include_updated=bool(args.get("include_updated", True)),
                retry_failed=bool(args.get("retry_failed", False)),
                trigger="mcp",
                wait=bool(args.get("wait", True)),
                access_token=access_token,
            )
            return job.model_dump(mode="json")
        if name == "drive_sync_linkml":
            access_token, folder_id, folder_name, watch_id = self._resolve_drive_params(
                args, context
            )
            if folder_id and not watch_id:
                restored = self.kb.drive.ensure_watch_from_context(
                    folder_id=folder_id,
                    folder_name=folder_name,
                )
                if restored is not None:
                    watch_id = restored.id
            action = str(args.get("action") or "sync").strip().lower()
            include_subfolders = bool(args.get("include_subfolders", True))
            if action == "list":
                return self.kb.drive.list_drive_linkml_files(
                    access_token=access_token,
                    folder_id=folder_id or None,
                    folder_name=folder_name,
                    watch_id=watch_id,
                    include_subfolders=include_subfolders,
                )
            if action != "sync":
                raise ValueError(f"Unsupported action '{action}'. Expected 'sync' or 'list'.")
            raw_file_ids = args.get("file_ids")
            file_ids = (
                [str(x).strip() for x in raw_file_ids if str(x).strip()]
                if isinstance(raw_file_ids, list)
                else None
            )
            return self.kb.drive.sync_linkml_from_drive(
                access_token=access_token,
                folder_id=folder_id or None,
                folder_name=folder_name,
                watch_id=watch_id,
                file_ids=file_ids,
                include_subfolders=include_subfolders,
                force_reimport=bool(args.get("force_reimport", False)),
            )
        if name == "import_linkml_package":
            schema_yaml = str(args.get("schema_yaml") or "")
            data_yaml = str(args.get("data_yaml") or "")
            if not schema_yaml.strip():
                raise ValueError("'schema_yaml' is required.")
            doc_id_arg = args.get("document_id")
            source_md_arg = args.get("source_markdown")
            return self.kb.import_linkml_package(
                schema_yaml=schema_yaml,
                data_yaml=data_yaml,
                document_id=str(doc_id_arg).strip() if doc_id_arg is not None else None,
                document_title=str(args.get("document_title") or ""),
                source_url=str(args.get("source_url") or ""),
                source_markdown=str(source_md_arg) if source_md_arg is not None else None,
                trigger="mcp_linkml_import",
            )
        raise ValueError(f"Unknown MCP tool: {name}")

    def _read_resource(
        self,
        uri: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if uri == "ontology://summary":
            text = json.dumps(self.kb.ontology_query.summary(), ensure_ascii=False, indent=2)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}
        if uri == "ontology://domains":
            res = self.kb.ontology_query.query_domains(
                DomainQueryRequest(include_schema=True, page_size=200)
            )
            text = json.dumps(res, ensure_ascii=False, indent=2)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}
        if uri == "ontology://linkml":
            built = self.kb.export_kb_linkml()
            return {
                "contents": [
                    {"uri": uri, "mimeType": "application/yaml", "text": built.yaml_text}
                ]
            }
        if uri == "ontology://schema":
            schema = self.kb.ontology_query.get_schema(kind="all", include_inherited=True)
            hierarchy = self.kb.ontology_query.analyze_type_hierarchy()
            payload = {
                **schema,
                "roots": hierarchy["roots"],
                "interface_roots": hierarchy["interface_roots"],
                "interface_bindings": hierarchy["interface_bindings"],
                "hierarchy_tree": hierarchy["tree"],
                "interface_tree": hierarchy["interface_tree"],
            }
            text = json.dumps(payload, ensure_ascii=False, indent=2)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}
        if uri == "ontology://diagnostics":
            diag = self.kb.ontology_query.diagnose_ontology()
            text = json.dumps(diag, ensure_ascii=False, indent=2)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}
        if uri == "drive://inbox":
            _, folder_id, folder_name, _ = self._resolve_drive_params({}, context)
            if folder_id:
                self.kb.drive.ensure_watch_from_context(
                    folder_id=folder_id,
                    folder_name=folder_name,
                )
            inbox = {
                "status": self.kb.drive.get_status(),
                "watches": [w.model_dump(mode="json") for w in self.kb.drive.list_watches()],
                "pending_items": [
                    it.model_dump(mode="json")
                    for it in self.kb.drive.list_items(status="pending", limit=200)
                ],
            }
            text = json.dumps(inbox, ensure_ascii=False, indent=2)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}
        raise ValueError(f"Unknown MCP resource URI: {uri}")

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        }


def run_stdio_mcp_server(
    kb: KnowledgeBase,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
) -> None:
    """Run line-delimited JSON-RPC 2.0 MCP server over stdio."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    server = OntologyMCPServer(kb)
    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = server._error(None, -32700, f"Parse error: {exc}")
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()
            continue
        response = server.handle_request(payload)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()
