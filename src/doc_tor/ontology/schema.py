"""Default starter ontology schema definitions."""

from doc_tor.models.ontology import OntologyType, PropertySpec

DEFAULT_RELATIONS: tuple[str, ...] = (
    "RELATES_TO",
    "USES",
    "PART_OF",
    "AUTHORED_BY",
    "MENTIONS",
    "DEPENDS_ON",
    "IMPLEMENTS",
)

DEFAULT_ONTOLOGY_TYPES: list[OntologyType] = [
    OntologyType(
        name="Concept",
        description="Abstract idea, methodology, architecture pattern, or domain concept.",
        properties=[
            PropertySpec(name="domain", value_type="string", description="Knowledge domain."),
            PropertySpec(name="definition", value_type="string", description="Short definition."),
        ],
        allowed_relations=list(DEFAULT_RELATIONS),
    ),
    OntologyType(
        name="Person",
        description="Individual author, contributor, researcher, or stakeholder.",
        properties=[
            PropertySpec(name="role", value_type="string", description="Role or title."),
            PropertySpec(name="affiliation", value_type="string", description="Organization."),
        ],
        allowed_relations=["AUTHORED_BY", "RELATES_TO", "PART_OF", "USES", "MENTIONS"],
    ),
    OntologyType(
        name="Organization",
        description="Company, team, open-source group, or institution.",
        properties=[
            PropertySpec(name="industry", value_type="string", description="Industry or sector."),
            PropertySpec(name="url", value_type="string", description="Website URL."),
        ],
        allowed_relations=["RELATES_TO", "USES", "PART_OF", "IMPLEMENTS", "DEPENDS_ON"],
    ),
    OntologyType(
        name="Technology",
        description="Software library, framework, database, protocol, or technical tool.",
        properties=[
            PropertySpec(name="category", value_type="string", description="Tool category."),
            PropertySpec(name="version", value_type="string", description="Version if known."),
        ],
        allowed_relations=["USES", "DEPENDS_ON", "IMPLEMENTS", "PART_OF", "RELATES_TO"],
    ),
    OntologyType(
        name="Document",
        description="Ingested document, article, specification, or reference note.",
        properties=[
            PropertySpec(name="format", value_type="string", description="Source format."),
            PropertySpec(name="author", value_type="string", description="Primary author."),
            PropertySpec(name="tags", value_type="list", description="Topic tags."),
        ],
        allowed_relations=["MENTIONS", "AUTHORED_BY", "RELATES_TO", "PART_OF"],
    ),
    OntologyType(
        name="Event",
        description="Release, milestone, incident, or scheduled event.",
        properties=[
            PropertySpec(name="date", value_type="string", description="Event date."),
            PropertySpec(name="outcome", value_type="string", description="Summary outcome."),
        ],
        allowed_relations=["RELATES_TO", "MENTIONS", "PART_OF"],
    ),
]
