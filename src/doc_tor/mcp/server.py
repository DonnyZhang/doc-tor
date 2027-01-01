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
                "Inspect dynamically evolved ObjectTypes (with LinkML is_a hierarchy), LinkTypes, "
                "Enums, and optional LinkML packages, or export a standard LinkML YAML schema "
                "(including zero-ABox merged TBox exports) for a domain or the whole KB."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "document_id": {"type": "string"},
                    "query": {"type": "string"},
                    "format": {
                        "type": "string",
                        "enum": ["catalog", "linkml"],
                        "default": "catalog",
                    },
                    "include_enums": {"type": "boolean", "default": True},
                    "include_hierarchy": {"type": "boolean", "default": True},
                    "include_packages": {"type": "boolean", "default": False},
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
                "Run an in-memory Kinetic What-If guardrail simulation (zero SQLite mutation) "
                "testing hypothetical property updates and link additions/removals against "
                "ontology constraints, prohibited/required links, and IF_THEN rules."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "entity": {"type": "string"},
                    "object_type": {"type": "string", "default": "Concept"},
                    "domain": {"type": "string"},
                    "set_properties": {"type": "object"},
                    "add_links": {"type": "array", "items": {"type": "object"}},
                    "remove_links": {"type": "array", "items": {"type": "object"}},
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
            "name": "ontology_query_tbox",
            "description": (
                "Query the merged LinkML TBox ontology schema (works even with 0 ABox entities): "
                "inspect ObjectTypes with is_a/mixins/ancestors/descendants/effective inherited "
                "slots, LinkTypes, Enums (with descriptions & CURIE meanings), Slots, and "
                "imported LinkML packages."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "document_id": {"type": "string"},
                    "object_type": {"type": "string"},
                    "query": {"type": "string"},
                    "kind": {
                        "type": "string",
                        "enum": [
                            "all",
                            "object_types",
                            "classes",
                            "link_types",
                            "enums",
                            "slots",
                            "packages",
                        ],
                        "default": "all",
                    },
                    "include_inherited": {"type": "boolean", "default": True},
                },
            },
        },
        {
            "name": "ontology_reason_paths",
            "description": (
                "Perform multi-hop LinkML TBox schema path reasoning between two ObjectTypes "
                "across LinkType edges and is_a inheritance (including inherited relations from "
                "superclasses), returning composed cardinalities and join explanations."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["source_type", "target_type"],
                "properties": {
                    "source_type": {"type": "string"},
                    "target_type": {"type": "string"},
                    "include_inheritance": {"type": "boolean", "default": True},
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
                "Run deterministic blast-radius and dependency impact analysis for any LinkML "
                "ObjectType, LinkType, Slot, or Enum (subclasses, referencing LinkTypes, using "
                "classes/slots, governing rules/constraints, provenance packages, and ABox counts)."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["target"],
                "properties": {
                    "target": {"type": "string"},
                    "target_kind": {
                        "type": "string",
                        "enum": ["auto", "object_type", "link_type", "slot", "enum"],
                        "default": "auto",
                    },
                    "domain": {"type": "string"},
                    "max_depth": {"type": "integer", "default": 3, "minimum": 1, "maximum": 8},
                },
            },
        },
        {
            "name": "ontology_reason_validate",
            "description": (
                "Zero-ABox TBox + constraint + rule validation: validate a candidate object's "
                "attributes (required, value_type, min/max, enum, pattern, multivalued) and "
                "proposed links (polymorphic is_a endpoints + cardinality) against imported "
                "LinkML schemas, inherited constraints, and conditional/invariant rules."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["object_type"],
                "properties": {
                    "object_type": {"type": "string"},
                    "properties": {"type": "object", "default": {}},
                    "links": {"type": "array", "items": {"type": "object"}, "default": []},
                    "domain": {"type": "string"},
                    "include_inherited": {"type": "boolean", "default": True},
                },
            },
        },
        {
            "name": "ontology_diagnose_schema",
            "description": (
                "Run deterministic LinkML ontology schema health and coverage diagnostics "
                "(TBox vs ABox counts, imported packages, domain coverage, orphan classes, "
                "uninstantiated classes, unused enums, missing descriptions, dangling refs, "
                "and cross-package conflicts)."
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
            "description": "Live revision, counts, and active BusinessDomains overview.",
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
            "uri": "ontology://tbox",
            "name": "Merged LinkML TBox Schema & Hierarchy",
            "description": (
                "Full merged LinkML TBox index including classes with is_a hierarchy, inherited "
                "slots, LinkTypes, Enums, and imported LinkML packages."
            ),
            "mimeType": "application/json",
        },
        {
            "uri": "ontology://diagnostics",
            "name": "Ontology Schema Diagnostics",
            "description": (
                "Deterministic schema health score, TBox/ABox coverage, orphan classes, "
                "unused enums, dangling references, and cross-package conflict report."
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
            query_str = str(args.get("query") or "").strip() or None
            include_enums = bool(args.get("include_enums", True))
            include_hierarchy = bool(args.get("include_hierarchy", True))
            include_packages = bool(args.get("include_packages", False))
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
            object_types = q.list_object_types(
                domain=domain,
                query=query_str,
                document_id=document_id,
            )
            if include_hierarchy:
                tbox_classes = {
                    c["name"]: c
                    for c in q.query_schema(
                        domain=domain,
                        document_id=document_id,
                        query=query_str,
                        kind="object_types",
                        include_inherited=True,
                    )["object_types"]
                }
                for ot in object_types:
                    tcls = tbox_classes.get(ot["name"])
                    if tcls is not None:
                        ot["is_a"] = tcls["is_a"]
                        ot["mixins"] = tcls["mixins"]
                        ot["abstract"] = tcls["abstract"]
                        ot["ancestors"] = tcls["ancestors"]
                        ot["descendants"] = tcls["descendants"]
                        ot["identifier_slots"] = tcls["identifier_slots"]
            resp: dict[str, Any] = {
                "ontology_revision": self.kb.graph_store.get_ontology_revision(),
                "domain": domain,
                "document_id": document_id,
                "object_types": object_types,
                "link_types": q.list_link_types(domain=domain, document_id=document_id),
            }
            if include_enums:
                resp["enums"] = q.list_enums(
                    domain=domain,
                    document_id=document_id,
                    query=query_str,
                )["data"]
            if include_packages:
                resp["packages"] = q.list_packages(
                    document_id=document_id,
                    domain=domain,
                )["data"]
            return resp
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
        if name == "ontology_query_tbox":
            return q.query_schema(
                domain=args.get("domain"),
                document_id=args.get("document_id"),
                object_type=args.get("object_type"),
                query=args.get("query"),
                kind=str(args.get("kind") or "all"),
                include_inherited=bool(args.get("include_inherited", True)),
            )
        if name == "ontology_reason_paths":
            src = str(args.get("source_type") or "").strip()
            tgt = str(args.get("target_type") or "").strip()
            if not src or not tgt:
                raise ValueError("Both 'source_type' and 'target_type' are required.")
            return q.reason_schema_paths(
                source_type=src,
                target_type=tgt,
                include_inheritance=bool(args.get("include_inheritance", True)),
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
        if name == "ontology_reason_validate":
            obj_type = str(args.get("object_type") or "").strip()
            if not obj_type:
                raise ValueError("Missing required parameter 'object_type'.")
            raw_props = args.get("properties")
            if raw_props is not None and not isinstance(raw_props, dict):
                raise ValueError("'properties' must be a JSON object.")
            raw_links = args.get("links")
            if raw_links is not None and not isinstance(raw_links, list):
                raise ValueError("'links' must be a JSON array.")
            return q.reason_validate_candidate(
                object_type=obj_type,
                properties=raw_props or {},
                links=raw_links or [],
                domain=args.get("domain"),
                include_inherited=bool(args.get("include_inherited", True)),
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
        if uri == "ontology://tbox":
            tbox = self.kb.ontology_query.query_schema(kind="all", include_inherited=True)
            hierarchy = self.kb.ontology_query.analyze_type_hierarchy()
            payload = {
                **tbox,
                "roots": hierarchy["roots"],
                "abstract_roots": hierarchy["abstract_roots"],
                "hierarchy_tree": hierarchy["tree"],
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
