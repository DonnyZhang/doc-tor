"""Palantir OSDK v2-inspired Unified Dynamic Ontology REST API (`/api/v2/ontologies`).

Provides standardized queries over the dynamically evolved document ontology:
- Unified Business Domain Query & Governance (curate, lock, merge, assign document)
- Unified ObjectType & LinkType Metamodel Catalog + Schema Evolution Timeline
- Unified Object / ObjectSet Query (`where` filter AST, unit-aware comparisons, aggregations)
- Unified Stateful Link Query & Multi-hop `searchAround` & Shortest Path Query
- Unified Business Rules & Live-Evaluated Constraints Queries
- Domain-scoped LinkML Schema + Typed Data Instances Export
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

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

router = APIRouter(prefix="/ontologies", tags=["ontologies-v2"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


# -- Governance request payloads --


class UpdateDomainRequest(BaseModel):
    display_name: str | None = None
    description: str | None = None
    keywords: list[str] | None = None
    locked: bool | None = None


class MergeDomainsRequest(BaseModel):
    source_domain: str
    target_domain: str


class AssignDocumentDomainRequest(BaseModel):
    display_name: str | None = None
    description: str = ""
    replace: bool = True
    locked: bool = True


class UpdateObjectTypeRequest(BaseModel):
    display_name: str | None = None
    description: str | None = None
    status: str | None = None
    locked: bool | None = None


class RebuildOntologyRequest(BaseModel):
    use_llm: bool = False


class QuickObjectFilterParams(BaseModel):
    domain: str | None = None
    object_types: list[str] = Field(default_factory=list)
    query: str | None = None


# ---------------------------------------------------------------------------
# 0. Global Dynamic Ontology Overview & Schema Evolution
# ---------------------------------------------------------------------------


@router.get("/summary")
def get_ontology_summary(request: Request) -> dict[str, Any]:
    """Return live dynamic ontology overview (revision, counts, active business domains)."""
    return _kb(request).ontology_query.summary()


@router.get("/evolution")
def list_ontology_evolution(
    request: Request,
    domain: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
) -> dict[str, Any]:
    """Return dynamic schema evolution audit events triggered by document changes."""
    kb = _kb(request)
    events = kb.graph_store.list_evolution_events(
        domain=domain,
        document_id=document_id,
        limit=limit,
    )
    return {
        "ontology_revision": kb.graph_store.get_ontology_revision(),
        "total_count": len(events),
        "data": [e.model_dump(mode="json") for e in events],
    }


@router.post("/rebuild")
def rebuild_dynamic_ontology(
    request: Request,
    payload: RebuildOntologyRequest | None = None,
) -> dict[str, Any]:
    """Reconcile all BusinessDomains, ObjectTypes, and LinkTypes from stored KB documents."""
    use_llm = payload.use_llm if payload else False
    return _kb(request).rebuild_dynamic_ontology(use_llm=use_llm)


# ---------------------------------------------------------------------------
# 1. Unified Business Domain Query & Governance
# ---------------------------------------------------------------------------


@router.get("/domains")
def list_domains(
    request: Request,
    q: str | None = Query(default=None, description="Keyword filter over domain name/keywords"),
    include_schema: bool = Query(default=False),
) -> dict[str, Any]:
    """List dynamically discovered BusinessDomains with live object/link/rule counts."""
    return _kb(request).ontology_query.query_domains(
        DomainQueryRequest(query=q, include_schema=include_schema, page_size=200)
    )


@router.post("/domains/query")
def query_domains(payload: DomainQueryRequest, request: Request) -> dict[str, Any]:
    """Unified Business Domain query supporting filters, schema embedding, and aggregations."""
    return _kb(request).ontology_query.query_domains(payload)


@router.get("/domains/{domain_api_name}")
def get_domain_detail(domain_api_name: str, request: Request) -> dict[str, Any]:
    """Inspect a single BusinessDomain including its ObjectTypes, LinkTypes, and documents."""
    res = _kb(request).ontology_query.query_domains(
        DomainQueryRequest(domains=[domain_api_name], include_schema=True, page_size=1)
    )
    if not res["data"]:
        raise HTTPException(status_code=404, detail=f"Domain '{domain_api_name}' not found")
    return res["data"][0]


@router.patch("/domains/{domain_api_name}")
def update_domain(
    domain_api_name: str,
    payload: UpdateDomainRequest,
    request: Request,
) -> dict[str, Any]:
    """Curate or lock a BusinessDomain so automatic evolution preserves manual edits."""
    updated = _kb(request).ontology_evolution.update_domain(
        domain_api_name,
        display_name=payload.display_name,
        description=payload.description,
        keywords=payload.keywords,
        locked=payload.locked,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Domain '{domain_api_name}' not found")
    return updated.model_dump(mode="json")


@router.post("/domains/merge")
def merge_domains(payload: MergeDomainsRequest, request: Request) -> dict[str, Any]:
    """Merge source_domain into target_domain and migrate all document & type references."""
    try:
        merged = _kb(request).ontology_evolution.merge_domains(
            payload.source_domain, payload.target_domain
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return merged.model_dump(mode="json")


@router.post("/domains/{domain_api_name}/documents/{doc_id}")
def assign_document_to_domain(
    domain_api_name: str,
    doc_id: str,
    request: Request,
    payload: AssignDocumentDomainRequest | None = None,
) -> dict[str, Any]:
    """Manually assign (and lock) a document to a BusinessDomain."""
    kb = _kb(request)
    doc = kb.db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    body = payload or AssignDocumentDomainRequest()
    dom = kb.ontology_evolution.assign_document_domain(
        doc,
        domain_api_name,
        display_name=body.display_name,
        description=body.description,
        replace=body.replace,
        locked=body.locked,
    )
    return dom.model_dump(mode="json")


# ---------------------------------------------------------------------------
# 2. Dynamic Metamodel Catalog (ObjectTypes & LinkTypes)
# ---------------------------------------------------------------------------


@router.get("/objectTypes")
def list_object_types(
    request: Request,
    domain: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    """List dynamically evolved Palantir-style ObjectTypes with live instance counts."""
    kb = _kb(request)
    items = kb.ontology_query.list_object_types(domain=domain, query=q)
    return {
        "ontology_revision": kb.graph_store.get_ontology_revision(),
        "total_count": len(items),
        "data": items,
    }


@router.get("/objectTypes/{api_name}")
def get_object_type(api_name: str, request: Request) -> dict[str, Any]:
    items = _kb(request).ontology_query.list_object_types()
    for item in items:
        if item["name"] == api_name or item.get("api_name") == api_name:
            return item
    raise HTTPException(status_code=404, detail=f"ObjectType '{api_name}' not found")


@router.patch("/objectTypes/{api_name}")
def update_object_type(
    api_name: str,
    payload: UpdateObjectTypeRequest,
    request: Request,
) -> dict[str, Any]:
    """Curate or lock a dynamically evolved ObjectType."""
    updated = _kb(request).ontology_evolution.update_object_type(
        api_name,
        display_name=payload.display_name,
        description=payload.description,
        status=payload.status,
        locked=payload.locked,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"ObjectType '{api_name}' not found")
    return updated.model_dump(mode="json")


@router.get("/linkTypes")
def list_link_types(
    request: Request,
    domain: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    """List dynamically evolved first-class LinkTypes with cardinality & status distribution."""
    kb = _kb(request)
    items = kb.ontology_query.list_link_types(
        domain=domain,
        source_type=source_type,
        target_type=target_type,
        status=status,
    )
    return {
        "ontology_revision": kb.graph_store.get_ontology_revision(),
        "total_count": len(items),
        "data": items,
    }


# ---------------------------------------------------------------------------
# 3. Unified Object / Link / SearchAround / Path / Rule / Constraint Queries
# ---------------------------------------------------------------------------


@router.post("/objects/query")
def query_objects(payload: ObjectQueryRequest, request: Request) -> dict[str, Any]:
    """Unified Entity / ObjectSet query with `where` DSL, sorting, paging, and aggregations."""
    return _kb(request).ontology_query.query_objects(payload)


@router.post("/objects/searchAround")
def search_around_objects(payload: SearchAroundRequest, request: Request) -> dict[str, Any]:
    """Palantir-style multi-hop ObjectSet traversal along filtered LinkTypes and LinkStatuses."""
    return _kb(request).ontology_query.search_around(payload)


@router.post("/links/query")
def query_links(payload: LinkQueryRequest, request: Request) -> dict[str, Any]:
    """Unified stateful Relationship Edge query with domain, type, status, and evidence filters."""
    return _kb(request).ontology_query.query_links(payload)


@router.post("/paths/query")
def query_paths(payload: PathQueryRequest, request: Request) -> dict[str, Any]:
    """Find shortest or constrained relationship paths between two ontology objects."""
    return _kb(request).ontology_query.query_paths(payload)


@router.post("/rules/query")
def query_rules(payload: RuleQueryRequest, request: Request) -> dict[str, Any]:
    """Unified query across extracted business/policy/regulatory rules."""
    return _kb(request).ontology_query.query_rules(payload)


@router.post("/constraints/query")
def query_constraints(payload: ConstraintQueryRequest, request: Request) -> dict[str, Any]:
    """Unified query across constraints joined with live ConstraintEvaluator compliance status."""
    return _kb(request).ontology_query.query_constraints(payload)


# ---------------------------------------------------------------------------
# 4. Domain-scoped OSDK Convenience Endpoints
# ---------------------------------------------------------------------------


@router.post("/domains/{domain_api_name}/objects/query")
def query_domain_objects(
    domain_api_name: str,
    payload: ObjectQueryRequest,
    request: Request,
) -> dict[str, Any]:
    """Query ObjectSet scoped to a specific BusinessDomain."""
    scoped = payload.model_copy(update={"domain": domain_api_name})
    return _kb(request).ontology_query.query_objects(scoped)


@router.post("/domains/{domain_api_name}/links/query")
def query_domain_links(
    domain_api_name: str,
    payload: LinkQueryRequest,
    request: Request,
) -> dict[str, Any]:
    """Query stateful relationship links scoped to a specific BusinessDomain."""
    scoped = payload.model_copy(update={"domain": domain_api_name})
    return _kb(request).ontology_query.query_links(scoped)


@router.get("/domains/{domain_api_name}/linkml")
def export_domain_linkml(
    domain_api_name: str,
    request: Request,
    download: str | None = Query(
        default=None,
        description="Set 'schema' or 'data' to download raw YAML directly.",
    ),
) -> Any:
    """Export a single BusinessDomain's ontology as LinkML YAML schema + typed data instances."""
    built = _kb(request).ontology_query.export_domain_linkml(domain_api_name)
    if built is None:
        raise HTTPException(status_code=404, detail=f"Domain '{domain_api_name}' not found")
    if download == "schema":
        return Response(
            content=built.yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{domain_api_name}.linkml.yaml"'
            },
        )
    if download == "data":
        return Response(
            content=built.data_yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{domain_api_name}.data.yaml"'
            },
        )
    return built.model_dump(mode="json")
