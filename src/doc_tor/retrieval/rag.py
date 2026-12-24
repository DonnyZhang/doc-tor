"""RAG synthesis engine combining hybrid retrieval, ontology context, and citations."""

from __future__ import annotations

from doc_tor.llm.base import LLMProvider
from doc_tor.models.ontology import EntityInstance
from doc_tor.models.retrieval import Citation, RAGResponse, RetrievalQuery, SearchMode
from doc_tor.retrieval.hybrid import HybridRetriever
from doc_tor.storage.graph import OntologyGraphStore

_SYSTEM_PROMPT = (
    "You are doc-tor, a grounded hybrid knowledge base assistant. "
    "Answer concisely using only the provided numbered sources and ontology context. "
    "Cite supporting sources inline as [1], [2], etc."
)


class RAGEngine:
    """Grounded Retrieval-Augmented Generation over documents and ontology graph."""

    def __init__(
        self,
        retriever: HybridRetriever,
        llm: LLMProvider,
        graph_store: OntologyGraphStore,
    ) -> None:
        self.retriever = retriever
        self.llm = llm
        self.graph_store = graph_store

    def ask(
        self,
        question: str,
        top_k: int = 5,
        mode: SearchMode = SearchMode.HYBRID,
        doc_ids: list[str] | None = None,
    ) -> RAGResponse:
        hits = self.retriever.search(
            RetrievalQuery(query=question, mode=mode, top_k=top_k, doc_ids=doc_ids)
        )
        related_entities: list[EntityInstance] = self.graph_store.find_matching_entities(
            question, limit=6
        )

        # Also pull entities explicitly matched inside retrieved chunks.
        seen_ent_ids = {e.id for e in related_entities}
        for hit in hits:
            for name in hit.matched_entities:
                ent = self.graph_store.get_entity_by_name(name)
                if ent and ent.id not in seen_ent_ids:
                    seen_ent_ids.add(ent.id)
                    related_entities.append(ent)

        citations: list[Citation] = []
        context_parts: list[str] = []
        for idx, hit in enumerate(hits, start=1):
            excerpt = hit.content.replace("\n", " ")[:240]
            citations.append(
                Citation(
                    index=idx,
                    document_id=hit.document_id,
                    document_title=hit.document_title,
                    chunk_id=hit.chunk_id,
                    excerpt=excerpt,
                )
            )
            heading = " > ".join(hit.heading_path)
            label = f"{hit.document_title} ({heading})" if heading else hit.document_title
            context_parts.append(f"[{idx}] {label}\n{hit.content}")

        ontology_lines: list[str] = []
        for ent in related_entities[:8]:
            props = ", ".join(f"{k}={v}" for k, v in ent.properties.items())
            line = f"- {ent.name} [{ent.entity_type}]"
            if props:
                line += f": {props}"
            ontology_lines.append(line)

        prompt_sections: list[str] = []
        if context_parts:
            prompt_sections.append("Sources:\n" + "\n\n".join(context_parts))
        if ontology_lines:
            prompt_sections.append("Related Ontology Entities:\n" + "\n".join(ontology_lines))
        prompt_sections.append(f"Question: {question}")
        prompt = "\n\n".join(prompt_sections)

        answer = self.llm.complete(prompt, system=_SYSTEM_PROMPT, temperature=0.0)
        return RAGResponse(
            question=question,
            answer=answer,
            citations=citations,
            hits=hits,
            related_entities=related_entities,
        )
