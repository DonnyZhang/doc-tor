"""Standard Model Context Protocol (MCP) server for doc-tor Dynamic Ontology queries."""

from doc_tor.mcp.server import OntologyMCPServer, run_stdio_mcp_server

__all__ = ["OntologyMCPServer", "run_stdio_mcp_server"]
