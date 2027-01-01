"""Palantir OSDK v2-inspired Unified Dynamic Ontology REST API (`/api/v2/ontologies`).

Provides standardized queries over the dynamically evolved document ontology:
- Unified Business Domain Query & Governance (curate, lock, merge, assign document)
- Unified ObjectType, Interface, ValueType & LinkType Metamodel Catalog + Evolution Timeline
- Unified Object / ObjectSet Query (`where` filter AST, unit-aware comparisons, aggregations)
- Unified Stateful Link Query, Multi-hop `searchAround`, Shortest Path & Kinetic Simulation
- Unified Business Rules, Live-Evaluated Constraints & Polymorphic Path/Hierarchy/Impact Analysis
- Imported Google Drive LinkML Package Inspection
"""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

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
from doc_tor.ontology.reasoning import (
    ImpactAnalysisRequest,
    SchemaPathRequest,
    SchemaQueryRequest,
)
from doc_tor.pipeline import KnowledgeBase

router = APIRouter(prefix="/ontologies", tags=["ontologies-v2"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _raise_query_http_error(exc: ValueError) -> NoReturn:
    """Translate ontology query ValueErrors into 409 (stale snapshot revision) or 400."""
    msg = str(exc)
    low = msg.lower()
    is_token_parse_err = low.startswith(
        (
            "invalid page_token",
            "malformed page_token",
            "negative page_token",
            "page_token must",
        )
    )
    if not is_token_parse_err and (
        "ontology advanced from rev" in low or "stale" in low or "revision" in low
    ):
        raise HTTPException(status_code=409, detail=msg) from exc
    raise HTTPException(status_code=400, detail=msg) from exc


# -- Governance request payloads --


class UpdateDomainRequest(BaseModel):
    display_name: str | None = None
    description: str | None = None
    keywords: list[str] | None = None
    locked: bool | None = None


class MergeDomainsRequest(BaseModel):
    source_domain: str
    target_domain: str


class MergeEntitiesRequest(BaseModel):
    source_entity_id: str
    target_entity_id: str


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
    reextract: bool = False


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
    reextract = payload.reextract if payload else False
    return _kb(request).rebuild_dynamic_ontology(use_llm=use_llm, reextract=reextract)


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
    try:
        return _kb(request).ontology_query.query_domains(
            DomainQueryRequest(query=q, include_schema=include_schema, page_size=200)
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/domains/query")
def query_domains(payload: DomainQueryRequest, request: Request) -> dict[str, Any]:
    """Unified Business Domain query supporting filters, schema embedding, and aggregations."""
    try:
        return _kb(request).ontology_query.query_domains(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.get("/domains/hierarchy")
def get_domain_hierarchy(request: Request) -> dict[str, Any]:
    """返回多级多结果业务域树/DAG 层级结构及域间 SUB_DOMAIN_OF / RELATED_DOMAIN 关系。"""
    return _kb(request).ontology_query.get_domain_hierarchy()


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
    try:
        updated = _kb(request).ontology_evolution.update_domain(
            domain_api_name,
            display_name=payload.display_name,
            description=payload.description,
            keywords=payload.keywords,
            locked=payload.locked,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        msg = str(exc)
        status_code = 404 if "not found" in msg.lower() else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc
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
    include_subdomains: bool = Query(default=True),
    q: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """List dynamically evolved Palantir-style ObjectTypes with live instance counts."""
    kb = _kb(request)
    items = kb.ontology_query.list_object_types(
        domain=domain,
        include_subdomains=include_subdomains,
        query=q,
        document_id=document_id,
    )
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
    include_subdomains: bool = Query(default=True),
    source_type: str | None = Query(default=None),
    target_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """List dynamically evolved first-class LinkTypes with cardinality & status distribution."""
    kb = _kb(request)
    items = kb.ontology_query.list_link_types(
        domain=domain,
        include_subdomains=include_subdomains,
        source_type=source_type,
        target_type=target_type,
        status=status,
        document_id=document_id,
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
    try:
        return _kb(request).ontology_query.query_objects(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/objects/searchAround")
def search_around_objects(payload: SearchAroundRequest, request: Request) -> dict[str, Any]:
    """Palantir-style multi-hop ObjectSet traversal along filtered LinkTypes and LinkStatuses."""
    try:
        return _kb(request).ontology_query.search_around(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.get("/objects/{entity_id_or_name}/timeline")
def get_object_timeline(
    entity_id_or_name: str,
    request: Request,
    property_key: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return multi-period chronological property fact trajectories for an entity."""
    res = _kb(request).ontology_query.get_entity_timeline(
        entity_id_or_name,
        property_key=property_key,
    )
    if not res.get("found"):
        raise HTTPException(status_code=404, detail=f"Entity '{entity_id_or_name}' not found")
    return res


@router.post("/objectSets/query")
@router.post("/object-sets/query")
def query_object_set(payload: ObjectSetPipelineRequest, request: Request) -> dict[str, Any]:
    """Execute a composable multi-step Palantir ObjectSet algebraic & search_around pipeline."""
    try:
        return _kb(request).ontology_query.query_object_set(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/simulate")
def simulate_ontology_change(payload: SimulateChangeRequest, request: Request) -> dict[str, Any]:
    """Run unified Kinetic What-If simulation (existing_object edits & new_object validation)."""
    try:
        return _kb(request).ontology_query.simulate_change(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.get("/entities/duplicates")
def list_entity_duplicates(
    request: Request,
    min_score: float = Query(default=0.78, ge=0.0, le=1.0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """Return ranked cross-document duplicate entity merge suggestions."""
    kb = _kb(request)
    items = kb.suggest_entity_merges(min_score=min_score, limit=limit)
    return {
        "ontology_revision": kb.graph_store.get_ontology_revision(),
        "total_count": len(items),
        "data": items,
    }


@router.post("/entities/merge")
def merge_entities_endpoint(
    payload: MergeEntitiesRequest,
    request: Request,
) -> dict[str, Any]:
    """Merge duplicate source entity into canonical target entity and rewire facts/links."""
    try:
        merged = _kb(request).merge_entities(
            payload.source_entity_id,
            payload.target_entity_id,
        )
    except ValueError as exc:
        msg = str(exc)
        status_code = 404 if "not found" in msg.lower() else 400
        raise HTTPException(status_code=status_code, detail=msg) from exc
    return merged.model_dump(mode="json")


@router.post("/links/query")
def query_links(payload: LinkQueryRequest, request: Request) -> dict[str, Any]:
    """Unified stateful Relationship Edge query with domain, type, status, and evidence filters."""
    try:
        return _kb(request).ontology_query.query_links(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/paths/query")
def query_paths(payload: PathQueryRequest, request: Request) -> dict[str, Any]:
    """Find shortest or constrained relationship paths between two ontology objects."""
    try:
        return _kb(request).ontology_query.query_paths(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/rules/query")
def query_rules(payload: RuleQueryRequest, request: Request) -> dict[str, Any]:
    """Unified query across extracted business/policy/regulatory rules."""
    try:
        return _kb(request).ontology_query.query_rules(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/constraints/query")
def query_constraints(payload: ConstraintQueryRequest, request: Request) -> dict[str, Any]:
    """Unified query across constraints joined with live ConstraintEvaluator compliance status."""
    try:
        return _kb(request).ontology_query.query_constraints(payload)
    except ValueError as exc:
        _raise_query_http_error(exc)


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
    scoped = payload.model_copy(update={"domain": domain_api_name, "domains": []})
    try:
        return _kb(request).ontology_query.query_objects(scoped)
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/domains/{domain_api_name}/links/query")
def query_domain_links(
    domain_api_name: str,
    payload: LinkQueryRequest,
    request: Request,
) -> dict[str, Any]:
    """Query stateful relationship links scoped to a specific BusinessDomain."""
    scoped = payload.model_copy(update={"domain": domain_api_name, "domains": []})
    try:
        return _kb(request).ontology_query.query_links(scoped)
    except ValueError as exc:
        _raise_query_http_error(exc)


# ---------------------------------------------------------------------------
# 4b. Unified Palantir Ontology Schema, Interfaces, ValueTypes, Reasoning & Diagnostics
# ---------------------------------------------------------------------------


@router.get("/schema")
def get_ontology_schema(
    request: Request,
    domain: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    object_type: str | None = Query(default=None),
    interface: str | None = Query(default=None),
    value_type: str | None = Query(default=None),
    link_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    q: str | None = Query(default=None),
    kind: str = Query(default="all"),
    include_inherited: bool = Query(default=True),
    include_rules: bool = Query(default=False),
    include_constraints: bool = Query(default=False),
) -> dict[str, Any]:
    """Inspect unified Palantir Ontology schema (ObjectTypes, Interfaces, ValueTypes, LinkTypes)."""
    try:
        return _kb(request).ontology_query.get_schema(
            domain=domain,
            document_id=document_id,
            object_type=object_type,
            interface=interface,
            value_type=value_type,
            link_type=link_type,
            search=search,
            query=q,
            kind=kind,
            include_inherited=include_inherited,
            include_rules=include_rules,
            include_constraints=include_constraints,
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/schema/query")
def query_ontology_schema(payload: SchemaQueryRequest, request: Request) -> dict[str, Any]:
    """Query unified Palantir Ontology schema via structured POST payload."""
    try:
        return _kb(request).ontology_query.get_schema(
            domain=payload.domain,
            document_id=payload.document_id,
            object_type=payload.object_type,
            interface=payload.interface,
            value_type=payload.value_type,
            link_type=payload.link_type,
            search=payload.search,
            query=payload.query,
            kind=payload.kind,
            include_inherited=payload.include_inherited,
            include_rules=payload.include_rules,
            include_constraints=payload.include_constraints,
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.get("/interfaces")
def list_ontology_interfaces(
    request: Request,
    domain: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    """List materialized Palantir Interfaces with extensions and implementing ObjectTypes."""
    return _kb(request).ontology_query.list_interfaces(
        domain=domain,
        document_id=document_id,
        search=search,
        query=q,
    )


@router.get("/value-types")
def list_ontology_value_types(
    request: Request,
    domain: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    """List materialized Palantir Ontology ValueTypes with permissible values and bindings."""
    return _kb(request).ontology_query.list_value_types(
        domain=domain,
        document_id=document_id,
        search=search,
        query=q,
    )


@router.get("/packages")
def list_linkml_packages(
    request: Request,
    document_id: str | None = Query(default=None),
    domain: str | None = Query(default=None),
) -> dict[str, Any]:
    """List persisted imported LinkML interchange packages with provenance and element counts."""
    return _kb(request).ontology_query.list_packages(
        document_id=document_id,
        domain=domain,
    )


@router.get("/reasoning/paths")
def get_reason_schema_paths(
    request: Request,
    source_type: str = Query(...),
    target_type: str = Query(...),
    polymorphic: bool = Query(default=True),
    include_interface_bindings: bool = Query(default=True),
    include_inheritance: bool | None = Query(default=None),
    directed: bool = Query(default=False),
    max_depth: int = Query(default=5, ge=1, le=10),
    max_paths: int = Query(default=10, ge=1, le=50),
    domain: str | None = Query(default=None),
) -> dict[str, Any]:
    """Find multi-hop business LinkType paths with polymorphic Interface endpoint matching."""
    try:
        return _kb(request).ontology_query.reason_paths(
            source_type=source_type,
            target_type=target_type,
            polymorphic=polymorphic,
            include_interface_bindings=include_interface_bindings,
            include_inheritance=include_inheritance,
            directed=directed,
            max_depth=max_depth,
            max_paths=max_paths,
            domain=domain,
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/reasoning/paths")
def reason_schema_paths(payload: SchemaPathRequest, request: Request) -> dict[str, Any]:
    """Find multi-hop business LinkType paths with polymorphic Interface endpoint matching."""
    try:
        return _kb(request).ontology_query.reason_paths(
            source_type=payload.source_type,
            target_type=payload.target_type,
            polymorphic=payload.polymorphic,
            include_interface_bindings=payload.include_interface_bindings,
            include_inheritance=payload.include_inheritance,
            directed=payload.directed,
            max_depth=payload.max_depth,
            max_paths=payload.max_paths,
            domain=payload.domain,
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.get("/reasoning/hierarchy")
def analyze_schema_hierarchy(
    request: Request,
    object_type: str | None = Query(default=None),
    interface: str | None = Query(default=None),
    domain: str | None = Query(default=None),
) -> dict[str, Any]:
    """Inspect ObjectType & Interface contract hierarchy, bindings, and effective schemas."""
    return _kb(request).ontology_query.analyze_type_hierarchy(
        object_type=object_type,
        interface=interface,
        domain=domain,
    )


@router.get("/reasoning/impact")
def get_analyze_schema_impact(
    request: Request,
    target: str = Query(...),
    target_kind: str = Query(default="auto"),
    domain: str | None = Query(default=None),
    max_depth: int = Query(default=3, ge=1, le=8),
) -> dict[str, Any]:
    """Run blast-radius analysis for an ObjectType, Interface, LinkType, ValueType, or Property."""
    try:
        return _kb(request).ontology_query.analyze_impact(
            target=target,
            target_kind=target_kind,
            domain=domain,
            max_depth=max_depth,
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/reasoning/impact")
def analyze_schema_impact(payload: ImpactAnalysisRequest, request: Request) -> dict[str, Any]:
    """Run blast-radius analysis for an ObjectType, Interface, LinkType, ValueType, or Property."""
    try:
        return _kb(request).ontology_query.analyze_impact(
            target=payload.target,
            target_kind=payload.target_kind,
            domain=payload.domain,
            max_depth=payload.max_depth,
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.get("/diagnostics")
def get_ontology_diagnostics(
    request: Request,
    domain: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return Palantir Ontology Manager health, flat counts, coverage, and conflict diagnostics."""
    return _kb(request).ontology_query.diagnose_ontology(domain=domain)


@router.get("/tables")
def list_relational_tables(request: Request) -> dict[str, Any]:
    """列出本地 SQLite 中按 Palantir 范式物化的全部实体数据表（obj_*）与关系关联表（lnk_*）。"""
    return _kb(request).ontology_query.list_relational_tables()


@router.get("/tables/{table_or_type}/rows")
def query_relational_table_rows(
    table_or_type: str,
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    """按目录白名单读取指定 Palantir 实体数据表或关系关联表中的实例数据行。"""
    try:
        return _kb(request).ontology_query.query_relational_table_rows(
            table_or_type,
            limit=limit,
            offset=offset,
            search=q,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/action-types")
def list_action_types(
    request: Request,
    domain: str | None = Query(default=None),
    include_subdomains: bool = Query(default=True),
    document_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """列出 Palantir 动力学层的动作类型（ActionTypes）定义。"""
    return _kb(request).ontology_query.list_action_types(
        domain=domain,
        include_subdomains=include_subdomains,
        document_id=document_id,
    )


@router.get("/functions")
def list_functions(
    request: Request,
    domain: str | None = Query(default=None),
    include_subdomains: bool = Query(default=True),
    document_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """列出 Palantir 动力学层的计算函数（Functions）定义。"""
    return _kb(request).ontology_query.list_functions(
        domain=domain,
        include_subdomains=include_subdomains,
        document_id=document_id,
    )


# ---------------------------------------------------------------------------
# 5. Palantir OSDK v2 Direct Domain/ObjectType Resource Routes
#    (Registered last so literal routes like /summary, /domains, /objects,
#     /objectSets, /entities, /simulate, /schema, /interfaces, /value-types,
#     /packages, /reasoning, /diagnostics, /tables, /action-types, /functions
#     are never shadowed.)
# ---------------------------------------------------------------------------


_RESERVED_DOMAIN_SEGMENTS: frozenset[str] = frozenset(
    {
        "summary",
        "evolution",
        "rebuild",
        "domains",
        "objecttypes",
        "linktypes",
        "interfaces",
        "value-types",
        "enums",
        "packages",
        "objects",
        "objectsets",
        "object-sets",
        "entities",
        "simulate",
        "links",
        "paths",
        "rules",
        "constraints",
        "schema",
        "reasoning",
        "diagnostics",
        "tables",
        "action-types",
        "functions",
    }
)


@router.get("/{domain_api_name}/schema")
def get_domain_ontology_schema(
    domain_api_name: str,
    request: Request,
    document_id: str | None = Query(default=None),
    object_type: str | None = Query(default=None),
    interface: str | None = Query(default=None),
    value_type: str | None = Query(default=None),
    link_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    q: str | None = Query(default=None),
    kind: str = Query(default="all"),
    include_inherited: bool = Query(default=True),
    include_rules: bool = Query(default=False),
    include_constraints: bool = Query(default=False),
) -> dict[str, Any]:
    """Inspect unified Palantir Ontology schema scoped to a specific BusinessDomain."""
    if domain_api_name.strip().lower() in _RESERVED_DOMAIN_SEGMENTS:
        raise HTTPException(
            status_code=404,
            detail=f"Route '/api/v2/ontologies/{domain_api_name}/schema' not found",
        )
    try:
        return _kb(request).ontology_query.get_schema(
            domain=domain_api_name,
            document_id=document_id,
            object_type=object_type,
            interface=interface,
            value_type=value_type,
            link_type=link_type,
            search=search,
            query=q,
            kind=kind,
            include_inherited=include_inherited,
            include_rules=include_rules,
            include_constraints=include_constraints,
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.get("/{domain_api_name}/objects/{object_type}")
def osdk_list_domain_objects_by_type(
    domain_api_name: str,
    object_type: str,
    request: Request,
    q: str | None = Query(default=None),
    period: str | None = Query(default=None),
    semantic: bool = Query(default=True),
    page_size: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    page_token: str | None = Query(default=None),
    strict_revision: bool = Query(default=False),
) -> dict[str, Any]:
    """Palantir OSDK v2 direct resource listing: GET /api/v2/ontologies/{domain}/objects/{type}."""
    try:
        return _kb(request).ontology_query.query_objects(
            ObjectQueryRequest(
                domain=domain_api_name,
                object_types=[object_type],
                query=q,
                period=period,
                semantic=semantic,
                page_size=page_size,
                offset=offset,
                page_token=page_token,
                strict_revision=strict_revision,
            )
        )
    except ValueError as exc:
        _raise_query_http_error(exc)


@router.post("/{domain_api_name}/objects/{object_type}/search")
def osdk_search_domain_objects_by_type(
    domain_api_name: str,
    object_type: str,
    request: Request,
    payload: ObjectQueryRequest | None = None,
) -> dict[str, Any]:
    """Palantir OSDK v2 direct resource search scoped to /{domain}/objects/{type}/search."""
    body = payload or ObjectQueryRequest()
    scoped = body.model_copy(
        update={
            "domain": domain_api_name,
            "domains": [],
            "object_types": [object_type],
        }
    )
    try:
        return _kb(request).ontology_query.query_objects(scoped)
    except ValueError as exc:
        _raise_query_http_error(exc)
