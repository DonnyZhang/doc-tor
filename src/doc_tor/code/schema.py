"""Code Ontology schema definitions and reusable semantic capability taxonomy."""

from __future__ import annotations

from dataclasses import dataclass

from doc_tor.models.ontology import OntologyType, PropertySpec

CODE_RELATIONS: tuple[str, ...] = (
    "CONTAINS",
    "IMPORTS",
    "INHERITS",
    "CALLS",
    "USES_TYPE",
    "EXPOSES",
    "USES_DEP",
    "TESTED_BY",
    "PROVIDES_CAPABILITY",
    "EVOLVED_FROM",
    "SIMILAR_TO",
)

CODE_ENTITY_TYPES: tuple[str, ...] = (
    "Repository",
    "CodeModule",
    "CodeClass",
    "CodeFunction",
    "CodeMethod",
    "DataSchema",
    "ApiEndpoint",
    "ExternalDep",
    "Capability",
)

CODE_ONTOLOGY_TYPES: list[OntologyType] = [
    OntologyType(
        name="Repository",
        description="Versioned source code repository tracked in the code knowledge base.",
        properties=[
            PropertySpec(name="repo", value_type="string", description="Repository name."),
            PropertySpec(
                name="commit_sha", value_type="string", description="Short git commit SHA."
            ),
            PropertySpec(name="branch", value_type="string", description="Git branch name."),
            PropertySpec(name="file_count", value_type="int", description="Indexed Python files."),
            PropertySpec(name="symbol_count", value_type="int", description="Extracted symbols."),
        ],
        allowed_relations=["CONTAINS", "USES_DEP", "EVOLVED_FROM"],
    ),
    OntologyType(
        name="CodeModule",
        description="Python source file / module containing classes, functions, and schemas.",
        properties=[
            PropertySpec(name="repo", value_type="string"),
            PropertySpec(name="rel_path", value_type="string"),
            PropertySpec(name="module_name", value_type="string"),
            PropertySpec(name="loc", value_type="int"),
            PropertySpec(name="is_test", value_type="bool"),
            PropertySpec(name="maturity_score", value_type="float"),
        ],
        allowed_relations=[
            "CONTAINS",
            "IMPORTS",
            "USES_DEP",
            "TESTED_BY",
            "PROVIDES_CAPABILITY",
        ],
    ),
    OntologyType(
        name="CodeClass",
        description="Python class or Protocol defining behavior and encapsulated state.",
        properties=[
            PropertySpec(name="repo", value_type="string"),
            PropertySpec(name="rel_path", value_type="string"),
            PropertySpec(name="fqn", value_type="string"),
            PropertySpec(name="bases", value_type="list"),
            PropertySpec(name="start_line", value_type="int"),
            PropertySpec(name="end_line", value_type="int"),
            PropertySpec(name="maturity_score", value_type="float"),
        ],
        allowed_relations=[
            "CONTAINS",
            "INHERITS",
            "CALLS",
            "USES_TYPE",
            "IMPORTS",
            "TESTED_BY",
            "PROVIDES_CAPABILITY",
            "SIMILAR_TO",
        ],
    ),
    OntologyType(
        name="CodeFunction",
        description="Top-level Python function.",
        properties=[
            PropertySpec(name="repo", value_type="string"),
            PropertySpec(name="rel_path", value_type="string"),
            PropertySpec(name="fqn", value_type="string"),
            PropertySpec(name="signature", value_type="string"),
            PropertySpec(name="start_line", value_type="int"),
            PropertySpec(name="end_line", value_type="int"),
            PropertySpec(name="complexity", value_type="int"),
            PropertySpec(name="maturity_score", value_type="float"),
        ],
        allowed_relations=[
            "CALLS",
            "USES_TYPE",
            "EXPOSES",
            "TESTED_BY",
            "PROVIDES_CAPABILITY",
            "SIMILAR_TO",
        ],
    ),
    OntologyType(
        name="CodeMethod",
        description="Method defined on a Python class.",
        properties=[
            PropertySpec(name="repo", value_type="string"),
            PropertySpec(name="rel_path", value_type="string"),
            PropertySpec(name="fqn", value_type="string"),
            PropertySpec(name="parent_class", value_type="string"),
            PropertySpec(name="signature", value_type="string"),
            PropertySpec(name="start_line", value_type="int"),
            PropertySpec(name="end_line", value_type="int"),
            PropertySpec(name="complexity", value_type="int"),
            PropertySpec(name="maturity_score", value_type="float"),
        ],
        allowed_relations=["CALLS", "USES_TYPE", "EXPOSES", "TESTED_BY", "PROVIDES_CAPABILITY"],
    ),
    OntologyType(
        name="DataSchema",
        description="Structured data contract (Pydantic BaseModel, BaseSettings, dataclass, Enum).",
        properties=[
            PropertySpec(name="repo", value_type="string"),
            PropertySpec(name="rel_path", value_type="string"),
            PropertySpec(name="fqn", value_type="string"),
            PropertySpec(name="schema_kind", value_type="string"),
            PropertySpec(name="fields", value_type="list"),
            PropertySpec(name="start_line", value_type="int"),
            PropertySpec(name="end_line", value_type="int"),
        ],
        allowed_relations=["INHERITS", "USES_TYPE", "TESTED_BY", "PROVIDES_CAPABILITY"],
    ),
    OntologyType(
        name="ApiEndpoint",
        description="External entrypoint exposed via FastAPI HTTP route or Typer CLI command.",
        properties=[
            PropertySpec(name="repo", value_type="string"),
            PropertySpec(name="rel_path", value_type="string"),
            PropertySpec(name="kind", value_type="string"),
            PropertySpec(name="method", value_type="string"),
            PropertySpec(name="path", value_type="string"),
            PropertySpec(name="start_line", value_type="int"),
        ],
        allowed_relations=["EXPOSES", "CALLS"],
    ),
    OntologyType(
        name="ExternalDep",
        description=(
            "Third-party package dependency declared in pyproject.toml or imported by code."
        ),
        properties=[
            PropertySpec(name="package", value_type="string"),
            PropertySpec(name="spec", value_type="string"),
        ],
        allowed_relations=["USES_DEP"],
    ),
    OntologyType(
        name="Capability",
        description=(
            "Reusable technical or domain capability bridging implementations across repos."
        ),
        properties=[
            PropertySpec(name="category", value_type="string"),
            PropertySpec(name="zh_label", value_type="string"),
            PropertySpec(name="keywords", value_type="list"),
        ],
        allowed_relations=["PROVIDES_CAPABILITY", "RELATES_TO"],
    ),
]


@dataclass(frozen=True)
class CapabilityRule:
    """Deterministic mapping rule from code path/symbol/doc cues to a reusable Capability."""

    slug: str
    category: str
    zh_label: str
    description: str
    path_hints: tuple[str, ...]
    symbol_hints: tuple[str, ...]


CAPABILITY_RULES: tuple[CapabilityRule, ...] = (
    CapabilityRule(
        slug="fulltext-search",
        category="retrieval",
        zh_label="全文检索 / 中文分词 FTS5",
        description=(
            "BM25 full-text search, CJK unigram/bigram segmentation, and identifier matching."
        ),
        path_hints=("fts", "fulltext"),
        symbol_hints=("fts", "fts5", "bm25", "segment_for_fts", "fulltext"),
    ),
    CapabilityRule(
        slug="vector-store",
        category="retrieval",
        zh_label="向量存储与相似度检索",
        description=(
            "Embedding vector storage and cosine similarity search (SQLite/NumPy or LanceDB)."
        ),
        path_hints=("vector", "lancedb"),
        symbol_hints=("vectorstore", "embedding", "cosine", "lancedb"),
    ),
    CapabilityRule(
        slug="hybrid-retrieval",
        category="retrieval",
        zh_label="多通道混合检索与召回 (RRF)",
        description=(
            "Reciprocal Rank Fusion combining full-text, vector similarity, and graph signals."
        ),
        path_hints=("hybrid",),
        symbol_hints=("hybridretriever", "hybrid", "rrf", "reciprocal"),
    ),
    CapabilityRule(
        slug="reranker",
        category="retrieval",
        zh_label="检索结果重排 (Reranker)",
        description="Lexical or HTTP cross-encoder reranking of retrieval hits.",
        path_hints=("rerank",),
        symbol_hints=("rerank", "reranker"),
    ),
    CapabilityRule(
        slug="rag-synthesis",
        category="ai",
        zh_label="溯源问答与流式 RAG",
        description=(
            "Grounded RAG synthesis with inline citation validation, abstention, and SSE streaming."
        ),
        path_hints=("rag",),
        symbol_hints=("ragengine", "rag", "validate_citations", "abstention", "ask_stream"),
    ),
    CapabilityRule(
        slug="ontology-graph",
        category="knowledge-graph",
        zh_label="本体建模与知识图谱",
        description=(
            "Typed ontology schema, entity deduplication, directed links, and NetworkX traversal."
        ),
        path_hints=("ontology", "graph"),
        symbol_hints=("ontology", "graphstore", "entity", "relationlink", "neighbors"),
    ),
    CapabilityRule(
        slug="document-ingestion",
        category="ingestion",
        zh_label="多格式文档解析与切块",
        description=(
            "Format conversion (Markdown/HTML/JSON/CSV/PDF/Office), URL loading, and chunking."
        ),
        path_hints=("ingestion", "converter", "chunker", "parser", "url_loader"),
        symbol_hints=("converter", "chunker", "parser", "markitdown", "jina"),
    ),
    CapabilityRule(
        slug="sqlite-storage",
        category="storage",
        zh_label="嵌入式 SQLite 持久化与迁移",
        description="Thread-safe SQLite WAL database with PRAGMA user_version schema migrations.",
        path_hints=("database",),
        symbol_hints=("database", "migrate", "sqlite", "backup_to"),
    ),
    CapabilityRule(
        slug="cloud-storage-sync",
        category="storage",
        zh_label="Google Drive 云盘源码与快照同步",
        description=(
            "Clean repository tarball archiving, manifest generation, and Drive backup sync."
        ),
        path_hints=("gdrive", "drive"),
        symbol_hints=("googledrive", "pack_repository", "push_snapshot", "pull_repository"),
    ),
    CapabilityRule(
        slug="llm-provider",
        category="ai",
        zh_label="多厂商 LLM 与 Embedding 适配",
        description=(
            "OpenAI-compatible LLM/embedding clients, presets, retries, and local fallback."
        ),
        path_hints=("llm/", "openai_compat", "presets"),
        symbol_hints=("llmprovider", "embeddingprovider", "preset", "openai"),
    ),
    CapabilityRule(
        slug="wiki-compiler",
        category="knowledge-management",
        zh_label="Markdown LLM Wiki 编译与校验",
        description=(
            "Compiled Markdown Wiki store, frontmatter provenance stamping, and strict linter."
        ),
        path_hints=("wiki",),
        symbol_hints=("wiki", "linter", "compiler", "frontmatter"),
    ),
    CapabilityRule(
        slug="processing-audit-log",
        category="observability",
        zh_label="处理流水线全链路日志追踪",
        description="Structured stage-by-stage ingestion and ontology extraction audit logs.",
        path_hints=("processing_log",),
        symbol_hints=("processinglog", "logcollector", "processing_run"),
    ),
    CapabilityRule(
        slug="api-server",
        category="interface",
        zh_label="FastAPI REST / SSE 接口服务",
        description=(
            "FastAPI application factory, bearer token middleware, and versioned REST routes."
        ),
        path_hints=("api/", "routes/"),
        symbol_hints=("create_app", "router", "fastapi", "endpoint"),
    ),
    CapabilityRule(
        slug="cli-interface",
        category="interface",
        zh_label="Typer 命令行工具",
        description=(
            "Structured CLI subcommands for ingestion, search, ontology, wiki, and code ops."
        ),
        path_hints=("cli/",),
        symbol_hints=("typer", "command"),
    ),
    CapabilityRule(
        slug="config-management",
        category="core",
        zh_label="Pydantic 强类型配置管理",
        description="Environment-variable-driven Pydantic BaseSettings configuration.",
        path_hints=("config.py",),
        symbol_hints=("settings", "basesettings"),
    ),
    CapabilityRule(
        slug="evaluation-benchmark",
        category="quality",
        zh_label="检索与问答评估基准",
        description="Offline retrieval Recall@K / MRR and groundedness evaluation runner.",
        path_hints=("evals",),
        symbol_hints=("eval", "benchmark", "mrr", "recall"),
    ),
    CapabilityRule(
        slug="code-ast-analysis",
        category="code-intelligence",
        zh_label="Python AST 静态分析与代码本体抽取",
        description="Deterministic Python AST symbol, call-graph, schema, and maturity extraction.",
        path_hints=("code/analyzer", "code/schema"),
        symbol_hints=("codeanalyzer", "ast", "maturity", "symbol"),
    ),
    CapabilityRule(
        slug="code-reasoning",
        category="code-intelligence",
        zh_label="代码图谱推理（调用链/影响面/依赖闭包）",
        description=(
            "Directed graph reasoning for call traces, impact analysis, and dependency closure."
        ),
        path_hints=("code/reasoner",),
        symbol_hints=("codereasoner", "dependency_closure", "impact_analysis", "trace_call_chain"),
    ),
    CapabilityRule(
        slug="code-recomposition",
        category="code-intelligence",
        zh_label="成熟代码筛选与依赖闭包重组拼接",
        description=(
            "Selecting mature code slices, resolving boundaries, "
            "and generating assembly blueprints."
        ),
        path_hints=("code/recomposer",),
        symbol_hints=("coderecomposer", "recompose", "blueprint"),
    ),
    CapabilityRule(
        slug="document-dissection",
        category="ontology",
        zh_label="文档剖析（实体属性/Link状态/规则与约束）",
        description=(
            "Dissects uploaded text into entity properties, link lifecycle states, "
            "business rules, and formal constraints."
        ),
        path_hints=("dissector",),
        symbol_hints=(
            "dissector",
            "dissect",
            "ontologyrule",
            "ontologyconstraint",
            "linkstatus",
            "constraints",
            "rules",
        ),
    ),
    CapabilityRule(
        slug="compliance-evaluation",
        category="ontology",
        zh_label="本体合规校验与安全垫预警引擎",
        description=(
            "Evaluates dissected constraints against observed entity properties with unit "
            "normalization, safety margins, compliance scoring, and red-line alerts."
        ),
        path_hints=("evaluator",),
        symbol_hints=(
            "constraintevaluator",
            "evaluate_compliance",
            "compliancereport",
            "constraintcheckresult",
            "parse_quantity",
            "format_compliance_markdown",
        ),
    ),
    CapabilityRule(
        slug="ontology-diff",
        category="ontology",
        zh_label="跨期本体 Diff 与趋势预警引擎",
        description=(
            "Compares dissected entity properties, link lifecycle transitions, rules, "
            "and constraints across document periods with automatic downward trend alerts."
        ),
        path_hints=("ontology/diff",),
        symbol_hints=(
            "ontologydiffengine",
            "diff_documents",
            "ontologydiffreport",
            "propertydelta",
            "linkstatechange",
            "format_diff_markdown",
        ),
    ),
    CapabilityRule(
        slug="data-modeling",
        category="core",
        zh_label="Pydantic 领域数据模型",
        description="Strongly typed Pydantic domain models and enums.",
        path_hints=("models/",),
        symbol_hints=("basemodel", "strenum", "dataschema"),
    ),
)

CAPABILITY_BY_SLUG: dict[str, CapabilityRule] = {rule.slug: rule for rule in CAPABILITY_RULES}

IMPORT_TO_PACKAGE: dict[str, str] = {
    "yaml": "pyyaml",
    "bs4": "beautifulsoup4",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "PIL": "pillow",
    "sklearn": "scikit-learn",
    "cv2": "opencv-python",
    "pydantic_settings": "pydantic-settings",
    "multipart": "python-multipart",
}
