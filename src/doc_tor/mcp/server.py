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

MCP_PROTOCOL_VERSION = "2024-11-05"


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
                },
            },
        },
        {
            "name": "ontology_query_objects",
            "description": (
                "Unified Palantir-style Object / Entity query with domain scoping, ObjectType "
                "filters, full-text search, recursive `where` filter tree (unit-aware numeric "
                "comparisons like cet1_ratio >= 15), sorting, and aggregations."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
                    "domains": {"type": "array", "items": {"type": "string"}},
                    "object_types": {"type": "array", "items": {"type": "string"}},
                    "query": {"type": "string"},
                    "where": {"type": "object"},
                    "include": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional enrichments: links, rules, constraints.",
                    },
                    "order_by": {"type": "array", "items": {"type": "object"}},
                    "aggregations": {"type": "array", "items": {"type": "object"}},
                    "page_size": {"type": "integer", "default": 50},
                    "offset": {"type": "integer", "default": 0},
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
                },
            },
        },
        {
            "name": "ontology_get_schema",
            "description": (
                "Inspect dynamically evolved ObjectTypes, LinkTypes, or export a standard "
                "LinkML YAML schema + typed data instances list for a domain or the whole KB."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "domain": {"type": "string"},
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
    ]


class OntologyMCPServer:
    """Protocol-compliant JSON-RPC 2.0 MCP Server bound to a doc-tor KnowledgeBase."""

    def __init__(self, kb: KnowledgeBase) -> None:
        self.kb = kb

    def handle_request(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 MCP message and return response dict (or None)."""
        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") or {}

        # Notifications have no id and expect no reply
        if method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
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
                tool_output = self._call_tool(tool_name, arguments)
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
                result = self._read_resource(uri)
            else:
                return self._error(req_id, -32601, f"Method not found: {method}")

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except ValueError as exc:
            return self._error(req_id, -32602, str(exc))
        except Exception as exc:  # pragma: no cover - defensive runtime guard
            return self._error(req_id, -32603, f"Internal error: {exc}")

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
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
            return {
                "ontology_revision": self.kb.graph_store.get_ontology_revision(),
                "domain": domain,
                "object_types": q.list_object_types(domain=domain),
                "link_types": q.list_link_types(domain=domain),
            }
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
        raise ValueError(f"Unknown MCP tool: {name}")

    def _read_resource(self, uri: str) -> dict[str, Any]:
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
