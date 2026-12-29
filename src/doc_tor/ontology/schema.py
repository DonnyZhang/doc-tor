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
        api_name="concept",
        display_name="概念与主题",
        description="Abstract idea, methodology, architecture pattern, or domain concept.",
        properties=[
            PropertySpec(name="domain", value_type="string", description="Knowledge domain."),
            PropertySpec(name="definition", value_type="string", description="Short definition."),
        ],
        allowed_relations=list(DEFAULT_RELATIONS),
    ),
    OntologyType(
        name="Person",
        api_name="person",
        display_name="人员与角色",
        description="Individual author, contributor, researcher, or stakeholder.",
        properties=[
            PropertySpec(name="role", value_type="string", description="Role or title."),
            PropertySpec(name="affiliation", value_type="string", description="Organization."),
        ],
        allowed_relations=["AUTHORED_BY", "RELATES_TO", "PART_OF", "USES", "MENTIONS"],
    ),
    OntologyType(
        name="Organization",
        api_name="organization",
        display_name="机构与企业",
        description="Company, bank, regulator, team, open-source group, or institution.",
        properties=[
            PropertySpec(name="industry", value_type="string", description="Industry or sector."),
            PropertySpec(name="url", value_type="string", description="Website URL."),
        ],
        allowed_relations=[
            "RELATES_TO",
            "USES",
            "PART_OF",
            "IMPLEMENTS",
            "DEPENDS_ON",
            "GOVERNED_BY",
            "SUBSIDIARY_OF",
            "DISPOSED_TO",
            "INTEGRATED_INTO",
        ],
    ),
    OntologyType(
        name="Technology",
        api_name="technology",
        display_name="技术与工具",
        description="Software library, framework, database, protocol, or technical tool.",
        properties=[
            PropertySpec(name="category", value_type="string", description="Tool category."),
            PropertySpec(name="version", value_type="string", description="Version if known."),
        ],
        allowed_relations=["USES", "DEPENDS_ON", "IMPLEMENTS", "PART_OF", "RELATES_TO"],
    ),
    OntologyType(
        name="Document",
        api_name="document",
        display_name="文档与知识源",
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
        api_name="event",
        display_name="事件与里程碑",
        description="Release, milestone, incident, or scheduled event.",
        properties=[
            PropertySpec(name="date", value_type="string", description="Event date."),
            PropertySpec(name="outcome", value_type="string", description="Summary outcome."),
        ],
        allowed_relations=["RELATES_TO", "MENTIONS", "PART_OF"],
    ),
    OntologyType(
        name="Claim",
        api_name="claim",
        display_name="声明与断言",
        description="Verifiable factual assertion, disclosure statement, or audit claim.",
        properties=[
            PropertySpec(name="statement", value_type="string", description="Claim text."),
            PropertySpec(name="status", value_type="string", description="Verification status."),
        ],
        allowed_relations=["RELATES_TO", "MENTIONS", "PART_OF", "AUTHORED_BY"],
    ),
    OntologyType(
        name="Regulation",
        api_name="regulation",
        display_name="法规与监管准则",
        description=(
            "Laws, ordinances, regulatory regimes, accounting standards, and compliance "
            "norms (e.g. Basel III, Pillar 3, HKFRS, HKAS, GDPR, 銀行業條例)."
        ),
        properties=[
            PropertySpec(
                name="jurisdiction",
                value_type="string",
                description="Applicable jurisdiction or regulatory authority.",
            ),
            PropertySpec(
                name="code",
                value_type="string",
                description="Statute, ordinance, or accounting standard code.",
            ),
            PropertySpec(
                name="effective_date",
                value_type="string",
                description="Effective date or reporting period.",
            ),
        ],
        allowed_relations=["RELATES_TO", "REPLACED_BY", "GOVERNED_BY", "PART_OF", "MENTIONS"],
    ),
    OntologyType(
        name="Service",
        api_name="service",
        display_name="服务与系统组件",
        description="Microservices, gateways, engines, workers, and runtime APIs.",
        properties=[
            PropertySpec(name="owner", value_type="string", description="Service owner."),
            PropertySpec(name="version", value_type="string", description="Service version."),
            PropertySpec(name="sla", value_type="string", description="Availability/latency SLA."),
        ],
        allowed_relations=[
            "DEPENDS_ON",
            "USES",
            "ACCESSES",
            "REPLACED_BY",
            "APPROVED_BY",
            "IMPLEMENTS",
            "PART_OF",
            "RELATES_TO",
        ],
    ),
    OntologyType(
        name="DataStore",
        api_name="data_store",
        display_name="数据存储与账本",
        description="Databases, ledgers, data vaults, caches, and stateful storage systems.",
        properties=[
            PropertySpec(
                name="engine", value_type="string", description="Database/storage engine."
            ),
            PropertySpec(
                name="tier", value_type="string", description="Storage tier or security."
            ),
        ],
        allowed_relations=["PART_OF", "RELATES_TO", "DEPENDS_ON", "REPLACED_BY", "USES"],
    ),
    OntologyType(
        name="FinancialReport",
        api_name="financial_report",
        display_name="财务与监管报告",
        description="Referenced external filings, annual reports, and interim financial reports.",
        properties=[
            PropertySpec(name="period", value_type="string", description="Reporting period."),
            PropertySpec(name="issuer", value_type="string", description="Reporting issuer."),
        ],
        allowed_relations=["AUTHORED_BY", "MENTIONS", "RELATES_TO", "PART_OF", "GOVERNED_BY"],
    ),
    OntologyType(
        name="Product",
        api_name="product",
        display_name="业务产品与业务线",
        description="Banking, financial, or commercial products and business lines.",
        properties=[
            PropertySpec(name="category", value_type="string", description="Product category."),
            PropertySpec(name="status", value_type="string", description="Lifecycle status."),
        ],
        allowed_relations=[
            "PART_OF",
            "RELATES_TO",
            "USES",
            "DEPENDS_ON",
            "DISPOSED_TO",
            "INTEGRATED_INTO",
        ],
    ),
]

