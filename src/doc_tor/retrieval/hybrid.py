"""Hybrid retriever fusing SQLite FTS5, vector similarity, and ontology graph via RRF."""

from __future__ import annotations

from collections import defaultdict

from doc_tor.llm.base import EmbeddingProvider
from doc_tor.models.retrieval import RetrievalHit, RetrievalQuery, SearchMode
from doc_tor.retrieval.reranker import NoOpReranker, Reranker
from doc_tor.storage.database import Database
from doc_tor.storage.fts import SQLiteFTSIndex
from doc_tor.storage.graph import OntologyGraphStore
from doc_tor.storage.vector import VectorStore

DEFAULT_RRF_K = 60
DEFAULT_WEIGHTS: dict[str, float] = {
    "fulltext": 1.0,
    "vector": 1.0,
    "graph": 0.8,
}


class HybridRetriever:
    """Multi-channel retriever combining BM25, vector cosine, and 1-hop ontology graph."""

    def __init__(
        self,
        db: Database,
        fts: SQLiteFTSIndex,
        vector_store: VectorStore,
        embedder: EmbeddingProvider,
        graph_store: OntologyGraphStore,
        rrf_k: int = DEFAULT_RRF_K,
        weights: dict[str, float] | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        self.db = db
        self.fts = fts
        self.vector_store = vector_store
        self.embedder = embedder
        self.graph_store = graph_store
        self.rrf_k = rrf_k
        self.weights = dict(weights or DEFAULT_WEIGHTS)
        self.reranker = reranker

    def _graph_search(
        self,
        query: str,
        top_k: int,
        doc_ids: list[str] | None = None,
    ) -> tuple[list[tuple[str, float]], dict[str, list[str]]]:
        """Rank chunks linked to matching ontology entities and their 1-hop neighbors."""
        matched = self.graph_store.find_matching_entities(query, limit=10)
        if not matched:
            return [], {}

        chunk_scores: dict[str, float] = defaultdict(float)
        chunk_entities: dict[str, set[str]] = defaultdict(set)
        doc_filter = set(doc_ids) if doc_ids else None

        def doc_allowed(chunk_id: str) -> bool:
            if doc_filter is None:
                return True
            doc_id = chunk_id.split(":chunk:", 1)[0]
            return doc_id in doc_filter

        for entity in matched:
            for cid in entity.source_chunk_ids:
                if doc_allowed(cid):
                    chunk_scores[cid] += 1.0
                    chunk_entities[cid].add(entity.name)

            neighbors, links = self.graph_store.get_neighbors(entity.id, depth=1)
            for link in links:
                if link.evidence_chunk_id and doc_allowed(link.evidence_chunk_id):
                    chunk_scores[link.evidence_chunk_id] += 0.6 * max(0.5, link.weight)
                    chunk_entities[link.evidence_chunk_id].add(entity.name)
            for neighbor in neighbors[:10]:
                for cid in neighbor.source_chunk_ids:
                    if doc_allowed(cid):
                        chunk_scores[cid] += 0.4
                        chunk_entities[cid].add(neighbor.name)

        if not chunk_scores:
            return [], {}

        max_score = max(chunk_scores.values())
        ranked = sorted(chunk_scores.items(), key=lambda item: -item[1])[:top_k]
        normalized = [(cid, score / max_score) for cid, score in ranked]
        entity_map = {cid: sorted(names) for cid, names in chunk_entities.items()}
        return normalized, entity_map

    def search(self, query: RetrievalQuery, rerank: bool = True) -> list[RetrievalHit]:
        candidate_k = max(query.top_k * 3, 15)
        channels: dict[str, list[tuple[str, float]]] = {}
        entity_map: dict[str, list[str]] = {}

        if query.mode in {SearchMode.FULLTEXT, SearchMode.HYBRID}:
            channels["fulltext"] = self.fts.search(
                query.query, top_k=candidate_k, doc_ids=query.doc_ids
            )

        if query.mode in {SearchMode.VECTOR, SearchMode.HYBRID}:
            q_vecs = self.embedder.embed([query.query])
            if q_vecs:
                channels["vector"] = self.vector_store.search(
                    q_vecs[0], top_k=candidate_k, doc_ids=query.doc_ids
                )

        if query.mode in {SearchMode.GRAPH, SearchMode.HYBRID}:
            graph_hits, entity_map = self._graph_search(
                query.query, top_k=candidate_k, doc_ids=query.doc_ids
            )
            channels["graph"] = graph_hits

        # Collect per-channel raw scores and compute fused score.
        per_channel_scores: dict[str, dict[str, float]] = defaultdict(dict)
        fused_scores: dict[str, float] = defaultdict(float)

        if query.mode == SearchMode.HYBRID:
            for ch_name, ranked_list in channels.items():
                weight = self.weights.get(ch_name, 1.0)
                for rank_idx, (chunk_id, raw_score) in enumerate(ranked_list, start=1):
                    per_channel_scores[chunk_id][ch_name] = round(raw_score, 4)
                    fused_scores[chunk_id] += weight / (self.rrf_k + rank_idx)
        else:
            only_name = query.mode.value
            for chunk_id, raw_score in channels.get(only_name, []):
                per_channel_scores[chunk_id][only_name] = round(raw_score, 4)
                fused_scores[chunk_id] = raw_score

        if not fused_scores:
            return []

        should_rerank = (
            rerank and self.reranker is not None and not isinstance(self.reranker, NoOpReranker)
        )
        ranked_chunk_ids = [
            cid for cid, _ in sorted(fused_scores.items(), key=lambda item: -item[1])
        ]
        selected_chunk_ids = ranked_chunk_ids if should_rerank else ranked_chunk_ids[: query.top_k]
        chunk_records = self.db.get_chunks_by_ids(selected_chunk_ids)

        hits: list[RetrievalHit] = []
        for cid in selected_chunk_ids:
            record = chunk_records.get(cid)
            if record is None:
                continue
            chunk, doc_title = record
            extra = chunk.metadata.extra or {}
            location = (
                {
                    k: extra[k]
                    for k in (
                        "repo",
                        "rel_path",
                        "language",
                        "symbol_fqn",
                        "symbol_kind",
                        "start_line",
                        "end_line",
                        "commit_sha",
                        "maturity_score",
                    )
                    if k in extra
                }
                if ("symbol_fqn" in extra or "rel_path" in extra)
                else None
            )
            hits.append(
                RetrievalHit(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_title=doc_title,
                    content=chunk.content,
                    score=round(fused_scores[cid], 6),
                    scores_by_channel=per_channel_scores[cid],
                    heading_path=chunk.metadata.heading_path,
                    matched_entities=entity_map.get(cid, []),
                    location=location,
                )
            )
        if should_rerank and self.reranker is not None:
            return self.reranker.rerank(query.query, hits, top_k=query.top_k)
        return hits[: query.top_k]
