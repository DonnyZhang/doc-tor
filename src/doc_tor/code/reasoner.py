"""Deterministic Code Ontology reasoning engine (locate, trace, impact, closure, insights)."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from typing import Any

import networkx as nx

from doc_tor.code.schema import CAPABILITY_BY_SLUG, CAPABILITY_RULES
from doc_tor.models.ontology import EntityInstance, RelationLink
from doc_tor.models.retrieval import RetrievalQuery, SearchMode
from doc_tor.retrieval.hybrid import HybridRetriever
from doc_tor.storage.database import Database
from doc_tor.storage.fts import split_code_identifier
from doc_tor.storage.graph import OntologyGraphStore

_SYMBOL_TYPES: frozenset[str] = frozenset(
    {"CodeClass", "CodeFunction", "CodeMethod", "DataSchema", "CodeModule"}
)
_FLOW_RELATIONS: frozenset[str] = frozenset({"CALLS", "IMPORTS", "INHERITS", "EXPOSES"})
_IMPACT_RELATIONS: frozenset[str] = frozenset(
    {"CALLS", "IMPORTS", "INHERITS", "USES_TYPE", "EXPOSES", "TESTED_BY"}
)
_BOUNDARY_PATH_HINTS: tuple[str, ...] = (
    "config.py",
    "database.py",
    "llm/",
    "api/",
    "cli/",
    "gdrive.py",
)
_CAPABILITY_STOP_TOKENS: frozenset[str] = frozenset(
    {
        "python",
        "code",
        "module",
        "modules",
        "data",
        "file",
        "files",
        "test",
        "tests",
        "build",
        "system",
        "service",
        "tool",
        "tools",
        "app",
        "core",
        "base",
        "text",
        "document",
        "documents",
        "from",
        "state",
        "link",
        "构建",
        "支持",
        "独立",
        "模块",
        "功能",
        "系统",
        "一个",
        "开发",
        "服务",
        "工具",
        "源码",
        "代码",
        "检索",
    }
)
_ENTRYPOINT_QUERY_HINTS: tuple[str, ...] = (
    "cli",
    "typer",
    "command",
    "api",
    "fastapi",
    "rest",
    "http",
    "router",
    "endpoint",
    "接口",
    "路由",
    "命令",
)
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]{2,}")


def _query_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(text):
        if "\u4e00" <= raw[0] <= "\u9fff":
            tokens.append(raw)
            if len(raw) > 2:
                tokens.extend(raw[i : i + 2] for i in range(len(raw) - 1))
        else:
            low = raw.lower()
            tokens.append(low)
            for sub in split_code_identifier(raw):
                if sub != low and len(sub) >= 2:
                    tokens.append(sub)
    return list(dict.fromkeys(tokens))


def _entity_brief(ent: EntityInstance) -> dict[str, Any]:
    props = ent.properties
    return {
        "id": ent.id,
        "name": ent.name,
        "entity_type": ent.entity_type,
        "fqn": props.get("fqn") or ent.canonical_key,
        "repo": props.get("repo") or ent.scope,
        "rel_path": props.get("rel_path", ""),
        "module_name": props.get("module_name", ""),
        "start_line": props.get("start_line"),
        "end_line": props.get("end_line"),
        "signature": props.get("signature", ""),
        "summary": ent.summary,
        "maturity_score": float(props.get("maturity_score", 0.0)),
        "test_count": int(props.get("test_count", 0)),
        "in_degree": int(props.get("in_degree", 0)),
        "capabilities": list(props.get("capabilities", [])),
    }


class CodeReasoner:
    """Graph + hybrid semantic reasoning over Python Code Ontology instances."""

    def __init__(
        self,
        db: Database,
        graph_store: OntologyGraphStore,
        retriever: HybridRetriever,
    ) -> None:
        self.db = db
        self.graph_store = graph_store
        self.retriever = retriever

    def resolve_symbol(self, identifier: str, *, repo: str | None = None) -> EntityInstance | None:
        """Resolve an FQN, entity ID, dotted alias, or short symbol name to an entity."""
        needle = identifier.strip()
        if not needle:
            return None

        by_id = self.graph_store.get_entity(needle)
        if by_id is not None:
            return by_id

        by_key = self.graph_store.get_entity_by_canonical_key(needle)
        if by_key is not None and (repo is None or by_key.scope == repo):
            return by_key

        needle_l = needle.lower()
        entities = (
            self.graph_store.list_entities(scope=repo) if repo else self.graph_store.list_entities()
        )
        exact_matches: list[EntityInstance] = []
        suffix_matches: list[EntityInstance] = []

        for ent in entities:
            if ent.entity_type not in _SYMBOL_TYPES and ent.entity_type != "ApiEndpoint":
                continue
            fqn_l = str(ent.properties.get("fqn", ent.canonical_key)).lower()
            name_l = ent.name.lower()
            aliases_l = [a.lower() for a in ent.aliases]
            if needle_l in {fqn_l, name_l, *aliases_l}:
                exact_matches.append(ent)
            elif fqn_l.endswith(f"::{needle_l}") or fqn_l.endswith(f".{needle_l}"):
                suffix_matches.append(ent)

        pool = exact_matches or suffix_matches
        if not pool:
            return None
        pool.sort(
            key=lambda e: (
                0 if e.entity_type in {"CodeClass", "CodeFunction", "DataSchema"} else 1,
                -float(e.properties.get("maturity_score", 0.0)),
                -int(e.properties.get("in_degree", 0)),
            )
        )
        return pool[0]

    def _match_capabilities_from_query(self, query: str) -> list[str]:
        q_l = query.lower()
        q_toks = {
            t for t in _query_tokens(query) if len(t) >= 2 and t not in _CAPABILITY_STOP_TOKENS
        }
        matched: list[str] = []
        for rule in CAPABILITY_RULES:
            zh_l = rule.zh_label.lower()
            rule_en_tokens: set[str] = set()
            for raw in (*rule.symbol_hints, *rule.path_hints, *rule.slug.split("-")):
                clean = raw.strip("/").lower()
                if clean:
                    rule_en_tokens.add(clean)
                    rule_en_tokens.update(split_code_identifier(clean))
            zh_hit = any(tok in zh_l for tok in q_toks if "\u4e00" <= tok[0] <= "\u9fff")
            en_hit = bool(q_toks & rule_en_tokens)
            if rule.slug in q_l or zh_hit or en_hit:
                matched.append(rule.slug)
        return matched

    def locate(
        self,
        query: str,
        *,
        repo: str | None = None,
        entity_type: str | None = None,
        capability: str | None = None,
        min_maturity: float = 0.0,
        top_k: int = 10,
        include_methods: bool = True,
    ) -> list[dict[str, Any]]:
        """Semantically and structurally locate code symbols with exact file/line provenance."""
        q_clean = query.strip()
        q_tokens = [t for t in _query_tokens(q_clean) if t not in _CAPABILITY_STOP_TOKENS]
        if not q_tokens:
            q_tokens = _query_tokens(q_clean)
        inferred_caps = set(self._match_capabilities_from_query(q_clean))
        if capability:
            inferred_caps.add(capability.strip().lower())

        # Channel 1: Hybrid retrieval (FTS5 identifier + CJK + Vector + Graph RRF)
        hits = self.retriever.search(
            RetrievalQuery(query=q_clean, mode=SearchMode.HYBRID, top_k=max(top_k * 4, 25)),
            rerank=False,
        )
        chunk_score_by_fqn: dict[str, float] = {}
        chunk_evidence_by_fqn: dict[str, float] = {}
        snippet_by_fqn: dict[str, str] = {}
        max_hit_score = max((h.score for h in hits), default=1.0) or 1.0
        for hit in hits:
            loc = hit.location or {}
            fqn = loc.get("symbol_fqn")
            if not fqn:
                continue
            content_l = hit.content.lower()
            channels = hit.scores_by_channel or {}
            has_fts = float(channels.get("fulltext", 0.0)) > 0.0
            vec_raw = float(channels.get("vector", 0.0))
            chunk_lex = (
                sum(1 for t in q_tokens if t in content_l) / max(1, len(q_tokens))
                if q_tokens
                else 0.0
            )
            # Suppress pure hashing-vector noise when neither FTS nor query tokens match
            if not has_fts and chunk_lex == 0.0 and vec_raw < 0.55:
                continue
            norm_s = hit.score / max_hit_score
            # Dampen weak single-token incidental matches (e.g. "bucket" -> MetricBucket)
            grounded_factor = (
                min(1.0, 0.25 + 0.90 * chunk_lex)
                if chunk_lex > 0.0
                else (0.45 if has_fts else min(0.75, vec_raw))
            )
            calibrated = norm_s * grounded_factor
            if calibrated > chunk_score_by_fqn.get(fqn, 0.0):
                chunk_score_by_fqn[fqn] = calibrated
                chunk_evidence_by_fqn[fqn] = chunk_lex
                snippet_by_fqn[fqn] = hit.content[:320]

        # Channel 2: Code Ontology entity & bilingual capability matching
        allowed_types = (
            {entity_type}
            if entity_type
            else (
                {"CodeClass", "CodeFunction", "CodeMethod", "DataSchema", "CodeModule"}
                if include_methods
                else {"CodeClass", "CodeFunction", "DataSchema", "CodeModule"}
            )
        )
        all_entities = (
            self.graph_store.list_entities(scope=repo) if repo else self.graph_store.list_entities()
        )
        scored_rows: list[dict[str, Any]] = []

        for ent in all_entities:
            if ent.entity_type not in allowed_types:
                continue
            props = ent.properties
            if props.get("is_test"):
                continue
            maturity = float(props.get("maturity_score", 0.0))
            if maturity < min_maturity:
                continue
            ent_caps = [str(c).lower() for c in props.get("capabilities", [])]
            if capability and capability.strip().lower() not in ent_caps:
                continue

            fqn = str(props.get("fqn") or ent.canonical_key)
            retrieval_s = chunk_score_by_fqn.get(fqn, 0.0)
            chunk_lex_s = chunk_evidence_by_fqn.get(fqn, 0.0)

            # Enrich haystack with bilingual Capability labels (bridges CN -> EN code)
            cap_labels = " ".join(
                CAPABILITY_BY_SLUG[c].zh_label for c in ent_caps if c in CAPABILITY_BY_SLUG
            )
            hay = (
                f"{ent.name} {fqn} {props.get('rel_path', '')} "
                f"{props.get('signature', '')} {ent.summary} {' '.join(ent_caps)} {cap_labels}"
            ).lower()
            name_l = ent.name.lower()
            lex_s = 0.0
            if q_clean.lower() == name_l or q_clean.lower() == fqn.lower():
                lex_s = 1.0
            elif q_tokens:
                hits_cnt = sum(1 for t in q_tokens if t in hay)
                lex_s = min(1.0, hits_cnt / max(1, len(q_tokens)))
                if any(t in name_l for t in q_tokens) and hits_cnt >= min(2, len(q_tokens)):
                    lex_s = min(1.0, lex_s + 0.25)

            cap_overlap = len(inferred_caps & set(ent_caps))
            cap_denom = max(1, min(len(inferred_caps), 2))
            cap_s = min(1.0, cap_overlap / cap_denom) if inferred_caps else 0.0

            structural_s = 0.50 * lex_s + 0.50 * cap_s
            relevance = max(retrieval_s, structural_s)
            if retrieval_s > 0.0 and structural_s > 0.0:
                relevance = min(1.0, 0.55 * retrieval_s + 0.45 * structural_s + 0.15)
            elif cap_s >= 0.5 and lex_s >= 0.2:
                relevance = min(1.0, structural_s + 0.15)

            # Require meaningful grounded relevance to prevent out-of-domain false positives
            if relevance < 0.28:
                continue

            combined = round(0.68 * relevance + 0.32 * maturity, 4)
            row = _entity_brief(ent)
            row.update(
                {
                    "relevance_score": round(relevance, 4),
                    "term_coverage": round(max(lex_s, chunk_lex_s), 3),
                    "combined_score": combined,
                    "maturity_breakdown": props.get("maturity_breakdown", {}),
                    "snippet": snippet_by_fqn.get(fqn, ent.summary),
                }
            )
            scored_rows.append(row)

        scored_rows.sort(
            key=lambda r: (
                -r["combined_score"],
                0 if r["entity_type"] in {"CodeClass", "CodeFunction", "DataSchema"} else 1,
                -r["maturity_score"],
                r["fqn"],
            )
        )
        return scored_rows[:top_k]

    def locate_with_confidence(
        self,
        query: str,
        *,
        repo: str | None = None,
        entity_type: str | None = None,
        capability: str | None = None,
        min_maturity: float = 0.0,
        top_k: int = 10,
        include_methods: bool = True,
    ) -> dict[str, Any]:
        """Locate code symbols and report calibrated hit confidence for GitHub fallback gating."""
        q_clean = query.strip()
        inferred_caps = self._match_capabilities_from_query(q_clean)
        rows = self.locate(
            q_clean,
            repo=repo,
            entity_type=entity_type,
            capability=capability,
            min_maturity=min_maturity,
            top_k=top_k,
            include_methods=include_methods,
        )
        top_rel = max((float(r["relevance_score"]) for r in rows), default=0.0)
        top_cov = max((float(r.get("term_coverage", 0.0)) for r in rows), default=0.0)
        if not rows or top_rel < 0.38:
            confidence = "miss"
        elif top_rel < 0.55 and top_cov < 0.45 and not inferred_caps:
            confidence = "low"
        elif top_rel < 0.72:
            confidence = "medium"
        else:
            confidence = "high"
        return {
            "query": q_clean,
            "confidence": confidence,
            "top_relevance": round(top_rel, 4),
            "top_term_coverage": round(top_cov, 3),
            "should_fallback_github": confidence in {"miss", "low"},
            "inferred_capabilities": inferred_caps,
            "results": rows,
        }

    def trace_call_chain(
        self,
        source: str,
        target: str,
        *,
        max_depth: int = 6,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Find directed paths between two symbols along CALLS/IMPORTS/INHERITS/EXPOSES."""
        src_ent = self.resolve_symbol(source, repo=repo)
        tgt_ent = self.resolve_symbol(target, repo=repo)
        if src_ent is None or tgt_ent is None:
            return {
                "found": False,
                "source": source,
                "target": target,
                "error": "Could not resolve source or target symbol.",
                "paths": [],
            }

        graph = self.graph_store.build_networkx_graph()
        sub = nx.DiGraph()
        for u, v, data in graph.edges(data=True):
            rel = data.get("relation_type", "")
            if rel in _FLOW_RELATIONS or rel == "CONTAINS":
                if not sub.has_edge(u, v):
                    sub.add_edge(u, v, links=[data["link"]])
                else:
                    sub[u][v]["links"].append(data["link"])

        if src_ent.id not in sub or tgt_ent.id not in sub:
            return {
                "found": False,
                "source": _entity_brief(src_ent),
                "target": _entity_brief(tgt_ent),
                "paths": [],
            }

        raw_paths: list[list[str]] = []
        try:
            for path in nx.all_simple_paths(sub, src_ent.id, tgt_ent.id, cutoff=max_depth):
                raw_paths.append(path)
                if len(raw_paths) >= 5:
                    break
        except nx.NetworkXNoPath:
            raw_paths = []

        formatted_paths: list[dict[str, Any]] = []
        for path in raw_paths:
            steps: list[dict[str, Any]] = []
            for a, b in zip(path, path[1:], strict=False):
                edge_links: list[RelationLink] = sub[a][b]["links"]
                primary = edge_links[0]
                a_ent: EntityInstance = graph.nodes[a]["entity"]
                b_ent: EntityInstance = graph.nodes[b]["entity"]
                steps.append(
                    {
                        "from": a_ent.properties.get("fqn") or a_ent.name,
                        "relation": primary.relation_type,
                        "to": b_ent.properties.get("fqn") or b_ent.name,
                        "evidence_file": primary.properties.get("evidence_file", ""),
                        "evidence_line": primary.properties.get("evidence_line"),
                    }
                )
            formatted_paths.append({"hops": len(steps), "steps": steps})

        return {
            "found": bool(formatted_paths),
            "source": _entity_brief(src_ent),
            "target": _entity_brief(tgt_ent),
            "paths": formatted_paths,
        }

    def impact_analysis(
        self,
        symbol: str,
        *,
        max_depth: int = 4,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Compute callers, affected endpoints, and tests if ``symbol`` changes."""
        target = self.resolve_symbol(symbol, repo=repo)
        if target is None:
            return {"found": False, "symbol": symbol, "error": f"Symbol not found: {symbol}"}

        graph = self.graph_store.build_networkx_graph()
        if target.id not in graph:
            return {"found": False, "symbol": symbol, "error": "Symbol missing from graph"}

        visited_depth: dict[str, int] = {target.id: 0}
        queue: deque[tuple[str, int]] = deque([(target.id, 0)])
        direct_callers: list[dict[str, Any]] = []
        transitive_callers: list[dict[str, Any]] = []
        affected_endpoints: list[dict[str, Any]] = []
        covering_tests: list[dict[str, Any]] = []
        seen_tests: set[str] = set()
        seen_eps: set[str] = set()

        def collect_tests_and_endpoints(node_id: str) -> None:
            for _, nxt, data in graph.out_edges(node_id, data=True):
                rel = data.get("relation_type")
                nxt_ent: EntityInstance = graph.nodes[nxt]["entity"]
                if rel == "TESTED_BY" and nxt not in seen_tests:
                    seen_tests.add(nxt)
                    covering_tests.append(_entity_brief(nxt_ent))
                elif rel == "EXPOSES" and nxt not in seen_eps:
                    seen_eps.add(nxt)
                    affected_endpoints.append(_entity_brief(nxt_ent))

        collect_tests_and_endpoints(target.id)

        while queue:
            curr, depth = queue.popleft()
            if depth >= max_depth:
                continue
            for pred, _, data in graph.in_edges(curr, data=True):
                rel = data.get("relation_type", "")
                if rel not in _IMPACT_RELATIONS:
                    continue
                if pred in visited_depth:
                    continue
                visited_depth[pred] = depth + 1
                pred_ent: EntityInstance = graph.nodes[pred]["entity"]
                info = _entity_brief(pred_ent)
                info["via_relation"] = rel
                info["depth"] = depth + 1
                if depth == 0:
                    direct_callers.append(info)
                else:
                    transitive_callers.append(info)
                collect_tests_and_endpoints(pred)
                queue.append((pred, depth + 1))

        total_impacted = len(direct_callers) + len(transitive_callers)
        risk = (
            "high"
            if total_impacted >= 10 or len(affected_endpoints) >= 3
            else ("medium" if total_impacted >= 3 or len(affected_endpoints) >= 1 else "low")
        )
        return {
            "found": True,
            "symbol": _entity_brief(target),
            "risk_level": risk,
            "direct_callers": direct_callers,
            "transitive_callers": transitive_callers,
            "affected_endpoints": affected_endpoints,
            "covering_tests": covering_tests,
            "summary": {
                "direct_count": len(direct_callers),
                "transitive_count": len(transitive_callers),
                "endpoint_count": len(affected_endpoints),
                "test_count": len(covering_tests),
            },
        }

    def dependency_closure(
        self,
        entries: list[str],
        *,
        max_depth: int = 8,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Compute minimal self-contained dependency closure for extracting symbols."""
        graph = self.graph_store.build_networkx_graph()
        resolved_entries: list[EntityInstance] = []
        unresolved: list[str] = []

        for raw in entries:
            ent = self.resolve_symbol(raw, repo=repo)
            if ent is None or ent.id not in graph:
                unresolved.append(raw)
            else:
                resolved_entries.append(ent)

        if not resolved_entries:
            return {
                "entries": [],
                "unresolved": unresolved,
                "internal_symbols": [],
                "internal_modules": [],
                "external_packages": [],
                "boundary_couplings": [],
                "supporting_tests": [],
            }

        # Map symbol -> containing module & parent class
        owner_module: dict[str, str] = {}
        parent_class: dict[str, str] = {}
        for u, v, data in graph.edges(data=True):
            if data.get("relation_type") != "CONTAINS":
                continue
            u_ent: EntityInstance = graph.nodes[u]["entity"]
            if u_ent.entity_type == "CodeModule":
                owner_module[v] = u
            elif u_ent.entity_type in {"CodeClass", "DataSchema"}:
                parent_class[v] = u

        def get_module_for(node_id: str) -> str | None:
            ent: EntityInstance = graph.nodes[node_id]["entity"]
            if ent.entity_type == "CodeModule":
                return node_id
            if node_id in owner_module:
                return owner_module[node_id]
            cls_id = parent_class.get(node_id)
            if cls_id and cls_id in owner_module:
                return owner_module[cls_id]
            return None

        entry_ids = {e.id for e in resolved_entries}
        visited_syms: set[str] = set()
        visited_mods: set[str] = set()
        ext_pkgs: dict[str, dict[str, Any]] = {}
        tests: dict[str, dict[str, Any]] = {}
        dep_edges: list[tuple[str, str]] = []

        queue: deque[tuple[str, int]] = deque((e.id, 0) for e in resolved_entries)
        for e in resolved_entries:
            visited_syms.add(e.id)
            # If an entry is a CodeMethod, include its parent class too
            if e.id in parent_class and parent_class[e.id] not in visited_syms:
                visited_syms.add(parent_class[e.id])
                queue.append((parent_class[e.id], 0))

        while queue:
            curr, depth = queue.popleft()
            curr_ent: EntityInstance = graph.nodes[curr]["entity"]

            mod_id = get_module_for(curr)
            if mod_id:
                visited_mods.add(mod_id)

            # Collect tests covering this symbol or its module
            for check_id in filter(None, (curr, mod_id)):
                for _, tgt, data in graph.out_edges(check_id, data=True):
                    rel = data.get("relation_type")
                    tgt_ent: EntityInstance = graph.nodes[tgt]["entity"]
                    if rel == "TESTED_BY":
                        tests[tgt] = _entity_brief(tgt_ent)
                    elif rel == "USES_DEP" and tgt_ent.entity_type == "ExternalDep":
                        ext_pkgs[tgt_ent.name] = {
                            "package": tgt_ent.name,
                            "spec": tgt_ent.properties.get("spec", tgt_ent.name),
                        }

            if depth >= max_depth:
                continue

            # If curr is a class, traverse outgoing calls from its contained methods as well
            method_ids: list[str] = []
            if curr_ent.entity_type in {"CodeClass", "DataSchema"}:
                for _, child, data in graph.out_edges(curr, data=True):
                    if data.get("relation_type") == "CONTAINS":
                        method_ids.append(child)

            for walker in (curr, *method_ids):
                for _, tgt, data in graph.out_edges(walker, data=True):
                    rel = data.get("relation_type")
                    tgt_ent = graph.nodes[tgt]["entity"]
                    if (
                        rel in {"CALLS", "INHERITS", "USES_TYPE"}
                        and tgt_ent.entity_type in _SYMBOL_TYPES
                    ):
                        dep_node = parent_class.get(tgt, tgt)
                        if dep_node != curr:
                            dep_edges.append((curr, dep_node))
                        if dep_node not in visited_syms:
                            visited_syms.add(dep_node)
                            queue.append((dep_node, depth + 1))

            # Also check module-level IMPORTS for data schemas / sibling modules (1 hop deeper)
            if mod_id and depth < min(max_depth, 3):
                for _, imp_mod, data in graph.out_edges(mod_id, data=True):
                    if data.get("relation_type") == "IMPORTS":
                        imp_ent: EntityInstance = graph.nodes[imp_mod]["entity"]
                        if (
                            imp_ent.entity_type == "CodeModule"
                            and not imp_ent.properties.get("is_test")
                            and imp_mod not in visited_mods
                        ):
                            visited_mods.add(imp_mod)
                            # Include external deps of directly imported modules
                            for _, dep_id, ddata in graph.out_edges(imp_mod, data=True):
                                if ddata.get("relation_type") == "USES_DEP":
                                    dent: EntityInstance = graph.nodes[dep_id]["entity"]
                                    ext_pkgs[dent.name] = {
                                        "package": dent.name,
                                        "spec": dent.properties.get("spec", dent.name),
                                    }

        # Topological sort of internal symbols (dependencies first, entries last)
        topo_graph = nx.DiGraph()
        for sid in visited_syms:
            topo_graph.add_node(sid)
        for src_id, dst_id in dep_edges:
            if src_id in visited_syms and dst_id in visited_syms and src_id != dst_id:
                # dst must come BEFORE src
                topo_graph.add_edge(dst_id, src_id)

        try:
            ordered_ids = list(nx.topological_sort(topo_graph))
        except nx.NetworkXUnfeasible:
            # Break cycles deterministically by placing entries last
            ordered_ids = sorted(visited_syms, key=lambda s: (1 if s in entry_ids else 0, s))

        internal_symbols = []
        boundary_couplings = []
        for sid in ordered_ids:
            ent = graph.nodes[sid]["entity"]
            brief = _entity_brief(ent)
            brief["is_entry"] = sid in entry_ids
            internal_symbols.append(brief)
            rel_path = brief["rel_path"]
            if sid not in entry_ids and any(h in rel_path for h in _BOUNDARY_PATH_HINTS):
                boundary_couplings.append(
                    {
                        "fqn": brief["fqn"],
                        "rel_path": rel_path,
                        "reason": "Crosses infrastructure/IO boundary — inject or provide adapter.",
                    }
                )

        internal_modules = [
            _entity_brief(graph.nodes[mid]["entity"])
            for mid in sorted(
                visited_mods, key=lambda m: graph.nodes[m]["entity"].properties.get("rel_path", "")
            )
        ]

        return {
            "entries": [_entity_brief(e) for e in resolved_entries],
            "unresolved": unresolved,
            "internal_symbols": internal_symbols,
            "internal_modules": internal_modules,
            "external_packages": sorted(ext_pkgs.values(), key=lambda x: x["package"]),
            "boundary_couplings": boundary_couplings,
            "supporting_tests": sorted(tests.values(), key=lambda x: x["rel_path"]),
        }

    def select_mature_candidates(
        self,
        requirement: str,
        *,
        capability: str | None = None,
        repo: str | None = None,
        min_maturity: float = 0.45,
        top_k: int = 6,
    ) -> list[dict[str, Any]]:
        """Select proven, cohesive production building blocks matching ``requirement``."""
        req_l = requirement.lower()
        wants_entrypoint = any(h in req_l for h in _ENTRYPOINT_QUERY_HINTS)
        candidates = self.locate(
            requirement,
            repo=repo,
            capability=capability,
            min_maturity=min_maturity,
            top_k=max(top_k * 4, 24),
            include_methods=False,
        )
        concrete = [
            c
            for c in candidates
            if c["entity_type"] in {"CodeClass", "CodeFunction", "DataSchema"}
            and not c["name"].startswith("_")
        ]
        pool = concrete or [c for c in candidates if not c["name"].startswith("_")] or candidates

        ranked: list[dict[str, Any]] = []
        for item in pool:
            rel_path_l = item["rel_path"].lower()
            name_l = item["name"].lower()
            explicitly_named = name_l in req_l

            kind_bonus = (
                0.10
                if item["entity_type"] == "CodeClass"
                else (0.06 if item["entity_type"] in {"CodeFunction", "DataSchema"} else 0.0)
            )
            penalty = 0.0
            is_entrypoint = (
                "/cli/" in rel_path_l
                or "/api/" in rel_path_l
                or rel_path_l.startswith(("cli/", "api/"))
            )
            if is_entrypoint and not wants_entrypoint and not explicitly_named:
                penalty += 0.35

            start_ln = int(item.get("start_line") or 1)
            end_ln = int(item.get("end_line") or start_ln)
            loc_span = max(1, end_ln - start_ln + 1)
            if (loc_span > 350 or rel_path_l.endswith("pipeline.py")) and not explicitly_named:
                penalty += 0.30

            raw_score = (
                0.62 * item["relevance_score"]
                + 0.38 * item["maturity_score"]
                + kind_bonus
                - penalty
            )
            selection_score = round(max(0.0, min(1.0, raw_score)), 4)

            reasons: list[str] = []
            if item["test_count"] > 0:
                reasons.append(f"covered by {item['test_count']} test module(s)")
            if item["in_degree"] > 0:
                reasons.append(f"reused by {item['in_degree']} internal caller(s)")
            if item["capabilities"]:
                reasons.append(f"capabilities: {', '.join(item['capabilities'])}")
            ranked.append(
                {
                    **item,
                    "selection_score": selection_score,
                    "rationale": "; ".join(reasons)
                    if reasons
                    else "matches semantic query & maturity threshold",
                }
            )
        ranked.sort(key=lambda r: (-r["selection_score"], -r["maturity_score"], r["fqn"]))
        strong = [r for r in ranked if r["selection_score"] >= 0.42]
        return (strong or ranked)[:top_k]

    def architecture_insights(self, *, repo: str | None = None) -> dict[str, Any]:
        """Compute circular imports, mature reusable hubs, hotspots, and capability inventory."""
        graph = self.graph_store.build_networkx_graph()
        entities = (
            self.graph_store.list_entities(scope=repo) if repo else self.graph_store.list_entities()
        )
        ent_ids = {e.id for e in entities}

        # Module import cycle detection
        mod_graph = nx.DiGraph()
        for ent in entities:
            if ent.entity_type == "CodeModule" and not ent.properties.get("is_test"):
                mod_graph.add_node(
                    ent.id, name=ent.name, rel_path=ent.properties.get("rel_path", "")
                )
        for u, v, data in graph.edges(data=True):
            if data.get("relation_type") == "IMPORTS" and u in mod_graph and v in mod_graph:
                mod_graph.add_edge(u, v)

        cycles = [
            [mod_graph.nodes[nid]["rel_path"] or mod_graph.nodes[nid]["name"] for nid in cyc]
            for cyc in list(nx.simple_cycles(mod_graph))[:10]
        ]

        # Mature reusable hubs (public symbols preferred)
        prod_symbols = [
            e
            for e in entities
            if e.entity_type in {"CodeClass", "CodeFunction", "DataSchema"}
            and not e.properties.get("is_test")
        ]
        public_symbols = [e for e in prod_symbols if not e.name.startswith("_")] or prod_symbols
        hubs = sorted(
            public_symbols,
            key=lambda e: (
                -(
                    float(e.properties.get("maturity_score", 0.0))
                    * (1 + int(e.properties.get("in_degree", 0)))
                ),
                e.name,
            ),
        )[:10]

        # Untested / complex hotspots
        hotspots = [
            _entity_brief(e)
            for e in sorted(
                prod_symbols,
                key=lambda e: (
                    int(e.properties.get("test_count", 0)),
                    -int(e.properties.get("complexity", 1)),
                    float(e.properties.get("maturity_score", 0.0)),
                ),
            )
            if int(e.properties.get("complexity", 1)) >= 8
            or int(e.properties.get("test_count", 0)) == 0
        ][:10]

        # Capability map
        cap_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for u, v, data in graph.edges(data=True):
            if data.get("relation_type") != "PROVIDES_CAPABILITY":
                continue
            if repo and u not in ent_ids:
                continue
            src_ent: EntityInstance = graph.nodes[u]["entity"]
            cap_ent: EntityInstance = graph.nodes[v]["entity"]
            if src_ent.entity_type in {"CodeClass", "CodeFunction", "DataSchema"}:
                cap_map[cap_ent.name].append(_entity_brief(src_ent))

        capabilities_summary = [
            {
                "capability": cap_name,
                "count": len(items),
                "top_implementations": sorted(items, key=lambda x: -x["maturity_score"])[:3],
            }
            for cap_name, items in sorted(cap_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        ]

        return {
            "scope": repo or "all",
            "total_entities": len(entities),
            "production_symbols": len(prod_symbols),
            "circular_module_imports": cycles,
            "reusable_mature_hubs": [_entity_brief(e) for e in hubs],
            "hotspots": hotspots,
            "capabilities": capabilities_summary,
        }
