"""Ontology schema, entity instance, neighbor traversal, and link routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from doc_tor.models.ontology import EntityInstance, LinkStatus, OntologyType, RelationLink
from doc_tor.pipeline import KnowledgeBase, LinkMLDriveOnlyError

router = APIRouter(prefix="/ontology", tags=["ontology"])


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


class AddEntityRequest(BaseModel):
    name: str
    entity_type: str = "Concept"
    aliases: list[str] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    source_doc_ids: list[str] = Field(default_factory=list)
    source_chunk_ids: list[str] = Field(default_factory=list)


class UpdateEntityRequest(BaseModel):
    name: str | None = None
    entity_type: str | None = None
    aliases: list[str] | None = None
    properties: dict[str, Any] | None = None
    summary: str | None = None


class AddLinkRequest(BaseModel):
    source_entity_id: str
    relation_type: str
    target_entity_id: str
    status: str = LinkStatus.ACTIVE.value
    condition: str = ""
    evidence_excerpt: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)
    weight: float = 1.0
    evidence_chunk_id: str | None = None


class NeighborsResponse(BaseModel):
    entity: EntityInstance
    neighbors: list[EntityInstance]
    links: list[RelationLink]


@router.get("/types", response_model=list[OntologyType])
def list_types(request: Request) -> list[OntologyType]:
    return _kb(request).ontology.list_types()


@router.post("/types", response_model=OntologyType)
def register_type(payload: OntologyType, request: Request) -> OntologyType:
    return _kb(request).ontology.register_type(payload)


@router.get("/entities", response_model=list[EntityInstance])
def list_entities(
    request: Request,
    entity_type: str | None = Query(default=None),
) -> list[EntityInstance]:
    return _kb(request).ontology.list_entities(entity_type=entity_type)


@router.post("/entities", response_model=EntityInstance)
def add_entity(payload: AddEntityRequest, request: Request) -> EntityInstance:
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Entity name must not be empty")
    return _kb(request).ontology.add_entity(
        name=payload.name,
        entity_type=payload.entity_type,
        aliases=payload.aliases,
        properties=payload.properties,
        summary=payload.summary,
        source_doc_ids=payload.source_doc_ids,
        source_chunk_ids=payload.source_chunk_ids,
    )


@router.get("/entities/{entity_id}", response_model=EntityInstance)
def get_entity(entity_id: str, request: Request) -> EntityInstance:
    entity = _kb(request).ontology.get_entity(entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return entity


@router.patch("/entities/{entity_id}", response_model=EntityInstance)
def update_entity(
    entity_id: str,
    payload: UpdateEntityRequest,
    request: Request,
) -> EntityInstance:
    if payload.name is not None and not payload.name.strip():
        raise HTTPException(status_code=400, detail="Entity name must not be empty")
    try:
        updated = _kb(request).ontology.update_entity(
            entity_id,
            name=payload.name,
            entity_type=payload.entity_type,
            aliases=payload.aliases,
            properties=payload.properties,
            summary=payload.summary,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return updated


@router.delete("/entities/{entity_id}")
def delete_entity(entity_id: str, request: Request) -> dict[str, Any]:
    deleted = _kb(request).ontology.delete_entity(entity_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Entity not found")
    return {"deleted": True, "entity_id": entity_id}


@router.get("/entities/{entity_id}/neighbors", response_model=NeighborsResponse)
def get_neighbors(
    entity_id: str,
    request: Request,
    depth: int = Query(default=1, ge=1, le=4),
) -> NeighborsResponse:
    kb = _kb(request)
    entity = kb.ontology.get_entity(entity_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    neighbors, links = kb.ontology.get_neighbors(entity_id, depth=depth)
    return NeighborsResponse(entity=entity, neighbors=neighbors, links=links)


@router.get("/links", response_model=list[RelationLink])
def list_links(
    request: Request,
    entity_id: str | None = Query(default=None),
) -> list[RelationLink]:
    return _kb(request).ontology.list_links(entity_id=entity_id)


@router.post("/links", response_model=RelationLink)
def add_link(payload: AddLinkRequest, request: Request) -> RelationLink:
    kb = _kb(request)
    if payload.source_entity_id == payload.target_entity_id:
        raise HTTPException(
            status_code=400,
            detail="Source and target entity IDs must be different",
        )
    if kb.ontology.get_entity(payload.source_entity_id) is None:
        raise HTTPException(status_code=404, detail="Source entity not found")
    if kb.ontology.get_entity(payload.target_entity_id) is None:
        raise HTTPException(status_code=404, detail="Target entity not found")
    return kb.ontology.add_link(
        source_entity_id=payload.source_entity_id,
        relation_type=payload.relation_type,
        target_entity_id=payload.target_entity_id,
        properties=payload.properties,
        weight=payload.weight,
        evidence_chunk_id=payload.evidence_chunk_id,
        status=payload.status,
        condition=payload.condition,
        evidence_excerpt=payload.evidence_excerpt,
    )


@router.delete("/links/{link_id}")
def delete_link(link_id: str, request: Request) -> dict[str, Any]:
    deleted = _kb(request).ontology.delete_link(link_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Link not found")
    return {"deleted": True, "link_id": link_id}


@router.get("/evaluate")
def evaluate_ontology_compliance(
    request: Request,
    document_id: str | None = Query(default=None),
    domain: str | None = Query(default=None),
    warning_headroom_pct: float = Query(default=10.0, ge=0.0, le=100.0),
) -> dict[str, Any]:
    """Evaluate ontology constraints across the entire knowledge base, a domain, or one document."""
    report = _kb(request).evaluate_compliance(
        document_id=document_id,
        domain=domain,
        warning_headroom_pct=warning_headroom_pct,
    )
    if report is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return report.model_dump(mode="json")


@router.get("/diff")
def diff_ontology_documents(
    request: Request,
    base_doc_id: str = Query(..., description="Baseline / earlier period document ID"),
    target_doc_id: str = Query(..., description="Target / newer period document ID"),
) -> dict[str, Any]:
    """Compare dissected entities, link states, rules, and constraints of two documents."""
    report = _kb(request).diff_documents(base_doc_id, target_doc_id)
    if report is None:
        raise HTTPException(status_code=404, detail="One or both documents not found")
    return report.model_dump(mode="json")


@router.get("/linkml")
def export_ontology_linkml(
    request: Request,
    download: str | None = Query(
        default=None,
        description="Set 'schema' or 'data' to download raw YAML directly.",
    ),
) -> Any:
    """Export the entire knowledge base ontology as a LinkML schema + data instances list."""
    from fastapi.responses import Response

    try:
        built = _kb(request).export_kb_linkml()
    except LinkMLDriveOnlyError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "linkml_drive_only_mode", "message": str(exc)},
        ) from exc
    if download == "schema":
        return Response(
            content=built.yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{built.schema_name}.linkml.yaml"'
            },
        )
    if download == "data":
        return Response(
            content=built.data_yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{built.schema_name}.data.yaml"'
            },
        )
    return built.model_dump(mode="json")
