"""Document-driven Dynamic Ontology Evolution Engine (Palantir-inspired, dynamically updated).

Whenever documents are ingested, updated, or deleted in the knowledge base, this engine:
1. Classifies documents into one or more BusinessDomains (hybrid heuristic + optional LLM,
   respecting manual overrides and domain locks).
2. Dynamically creates or evolves first-class ObjectTypes (properties, inferred types/units,
   numeric/enum constraint bounds, domain memberships, version numbers).
3. Dynamically creates or evolves first-class LinkTypes (source/target ObjectTypes,
   observed lifecycle statuses, inferred cardinality, domain memberships).
4. Records immutable OntologyEvolutionEvents and bumps the monotonic global ontology revision.
"""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

from doc_tor.llm.base import LLMProvider
from doc_tor.llm.local import HeuristicLLMProvider
from doc_tor.models.document import Document
from doc_tor.models.ontology import (
    BusinessDomain,
    DocumentDomainLink,
    EntityInstance,
    ExtractionResult,
    LinkStatus,
    LinkTypeDefinition,
    OntologyConstraint,
    OntologyEvolutionEvent,
    OntologyType,
    PropertySpec,
    RelationLink,
)
from doc_tor.ontology.linkml import (
    _infer_slot_range_and_unit,
    _is_meaningful_property_name,
    _parse_enum_values,
    _parse_numeric_bounds,
    _to_snake_case,
)
from doc_tor.storage.graph import OntologyGraphStore, normalize_entity_name


@dataclass(frozen=True)
class _DomainProfile:
    api_name: str
    display_name: str
    description: str
    keywords: tuple[str, ...]
    entity_type_hints: tuple[str, ...] = ()
    relation_hints: tuple[str, ...] = ()


_DOMAIN_PROFILES: tuple[_DomainProfile, ...] = (
    _DomainProfile(
        api_name="financial_reporting",
        display_name="金融财报与财务披露",
        description="企业财报、中期/年度财务报表、盈利指标、资本结构、资产负债及分部经营业绩。",
        keywords=(
            "财报",
            "財報",
            "财务报告",
            "財務報告",
            "财务报表",
            "財務報表",
            "中期报告",
            "中期報告",
            "年报",
            "年報",
            "除税前利润",
            "除稅前利潤",
            "股东应占利润",
            "股東應佔利潤",
            "净利息收益率",
            "淨利息收益率",
            "成本效益比率",
            "营业收入",
            "營業收益",
            "资产负债",
            "資產負債",
            "hkfrs",
            "hkas",
            "ifrs",
            "interim financial",
            "annual report",
            "revenue",
            "profit before tax",
            "ebitda",
            "balance sheet",
            "dividend",
            "億港元",
            "亿港元",
            "滙豐",
            "汇丰",
            "hsbc",
            "hbap",
        ),
        entity_type_hints=("Organization", "FinancialMetric"),
        relation_hints=("DISPOSED_TO", "SUBSIDIARY_OF", "INTEGRATED_INTO"),
    ),
    _DomainProfile(
        api_name="banking_regulation",
        display_name="银行监管与资本合规",
        description="巴塞尔协议 Pillar 3 披露、资本充足率、流动性覆盖率、杠杆率与监管合规红线。",
        keywords=(
            "pillar 3",
            "第三支柱",
            "巴塞尔",
            "巴塞爾",
            "basel",
            "hkma",
            "金管局",
            "cet1",
            "普通股权一级",
            "普通股權一級",
            "一级资本",
            "一級資本",
            "总资本比率",
            "總資本比率",
            "流动性覆盖比率",
            "流動性覆蓋比率",
            "lcr",
            "nsfr",
            "稳定资金",
            "穩定資金",
            "杠杆比率",
            "槓桿比率",
            "吸收亏损能力",
            "吸收虧損能力",
            "逆周期缓冲",
            "逆周期緩衝",
            "银行业条例",
            "銀行業條例",
            "银行监管",
            "監管披露",
            "capital adequacy",
            "liquidity coverage",
        ),
        entity_type_hints=("Regulation", "Organization"),
        relation_hints=("GOVERNED_BY", "COMPLIES_WITH", "REGULATED_BY"),
    ),
    _DomainProfile(
        api_name="service_architecture",
        display_name="服务治理与系统架构",
        description="微服务架构、SLA 可用性、响应延迟、熔断限流、接口依赖与数据存储边界。",
        keywords=(
            "sla",
            "可用性",
            "延迟",
            "延遲",
            "latency",
            "熔断",
            "限流",
            "微服务",
            "网关",
            "gateway",
            "service",
            "microservice",
            "component",
            "kubernetes",
            "k8s",
            "api",
            "rpc",
            "grpc",
            "database",
            "redis",
            "kafka",
            "architecture",
            "系统架构",
            "服务治理",
            "高可用",
            "p99",
            "qps",
            "tps",
            "uptime",
            "failover",
        ),
        entity_type_hints=("Service", "Component", "Technology"),
        relation_hints=("DEPENDS_ON", "ACCESSES", "CALLS", "DEPLOYED_ON"),
    ),
    _DomainProfile(
        api_name="product_operations",
        display_name="业务运营与交易风控",
        description="订单履约、支付清算、审批工作流、风控规则、客户运营与核心业务 KPI。",
        keywords=(
            "订单",
            "訂單",
            "order",
            "支付",
            "payment",
            "风控",
            "風控",
            "risk",
            "审批",
            "審批",
            "approval",
            "退款",
            "settlement",
            "交易",
            "单笔金额",
            "單筆金額",
            "工作流",
            "workflow",
            "履约",
            "运营",
            "运營",
            "kpi",
            "gmv",
            "用户增长",
            "customer",
        ),
        entity_type_hints=("Service", "Event", "Person"),
        relation_hints=("APPROVED_BY", "TRIGGERS", "OWNED_BY"),
    ),
    _DomainProfile(
        api_name="legal_compliance",
        display_name="法务契约与制度规范",
        description="合同条款、授权许可、数据隐私保护、责任边界、违约条款及内部管理制度。",
        keywords=(
            "合同",
            "合約",
            "协议",
            "協議",
            "条款",
            "條款",
            "违约",
            "違約",
            "保密",
            "隐私",
            "gdpr",
            "合规",
            "合規",
            "仲裁",
            "诉讼",
            "授权",
            "免责",
            "contract",
            "agreement",
            "policy",
            "compliance",
            "privacy",
            "liability",
            "indemnity",
            "clause",
            "regulation",
        ),
        entity_type_hints=("Policy", "Contract", "Organization"),
        relation_hints=("GOVERNED_BY", "PROHIBITS", "REQUIRES"),
    ),
    _DomainProfile(
        api_name="software_engineering",
        display_name="软件工程与代码本体",
        description="源码模块、类与函数依赖图谱、接口实现、测试与持续集成架构。",
        keywords=(
            "python",
            "typescript",
            "ast",
            "module",
            "class",
            "function",
            "pytest",
            "ruff",
            "github",
            "repository",
            "源码",
            "代码",
            "模块",
            "函数",
            "编译器",
            "sdk",
            "cli",
            "ci/cd",
            "fastapi",
            "sqlite",
        ),
        entity_type_hints=("CodeRepository", "CodeModule", "CodeClass", "CodeFunction"),
        relation_hints=("IMPORTS", "CALLS", "INHERITS_FROM", "DEFINES", "IMPLEMENTS"),
    ),
    _DomainProfile(
        api_name="research_knowledge",
        display_name="知识工程与科研文献",
        description="本体建模、知识图谱、LinkML 元模型、RAG 检索、论文研究与方法论。",
        keywords=(
            "ontology",
            "本体",
            "知识图谱",
            "知識圖譜",
            "linkml",
            "palantir",
            "foundry",
            "rag",
            "embedding",
            "vector",
            "wiki",
            "论文",
            "論文",
            "benchmark",
            "semantic",
            "knowledge graph",
            "metamodel",
        ),
        entity_type_hints=("Concept", "Document"),
        relation_hints=("RELATES_TO", "MENTIONS", "AUTHORED_BY"),
    ),
)

_PROFILE_BY_NAME: dict[str, _DomainProfile] = {p.api_name: p for p in _DOMAIN_PROFILES}
_GENERAL_DOMAIN = _DomainProfile(
    api_name="general",
    display_name="通用业务域",
    description="尚未细分到特定专业业务域的通用知识库文档与本体对象。",
    keywords=(),
)

_DOMAIN_SLUG_RE = re.compile(r"[^a-z0-9_]+")
_NON_DOMAIN_TAGS = frozenset({"pdf", "md", "markdown", "txt", "html", "docx", "url", "upload"})


def normalize_domain_api_name(raw: str) -> str:
    """Normalize any domain label into a clean snake_case api_name."""
    norm = unicodedata.normalize("NFKC", raw or "").strip().lower()
    if not norm:
        return "general"
    if norm in _PROFILE_BY_NAME:
        return norm
    slug = _to_snake_case(norm, prefix="domain")
    slug = _DOMAIN_SLUG_RE.sub("_", slug).strip("_")
    return slug[:48] or "general"


def _merge_unique(existing: list[str], additions: list[str]) -> list[str]:
    seen = set(existing)
    merged = list(existing)
    for item in additions:
        if item and item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


def _infer_cardinality(links: list[RelationLink]) -> str:
    """Infer Palantir LinkType cardinality from observed source/target multiplicities."""
    if not links:
        return "MANY_TO_MANY"
    src_to_tgts: dict[str, set[str]] = {}
    tgt_to_srcs: dict[str, set[str]] = {}
    for lk in links:
        src_to_tgts.setdefault(lk.source_entity_id, set()).add(lk.target_entity_id)
        tgt_to_srcs.setdefault(lk.target_entity_id, set()).add(lk.source_entity_id)
    max_out = max((len(v) for v in src_to_tgts.values()), default=1)
    max_in = max((len(v) for v in tgt_to_srcs.values()), default=1)
    if max_out <= 1 and max_in <= 1:
        return "ONE_TO_ONE"
    if max_out > 1 and max_in <= 1:
        return "ONE_TO_MANY"
    if max_out <= 1 and max_in > 1:
        return "MANY_TO_ONE"
    return "MANY_TO_MANY"


def _has_real_llm(llm: LLMProvider | None) -> bool:
    return llm is not None and not isinstance(llm, HeuristicLLMProvider)


class DynamicOntologyEngine:
    """Evolves BusinessDomains, ObjectTypes, and LinkTypes dynamically from documents."""

    def __init__(
        self,
        graph_store: OntologyGraphStore,
        llm: LLMProvider | None = None,
    ) -> None:
        self.graph_store = graph_store
        self.llm = llm

    # -- Hybrid Domain Classification --

    def classify_document_domains(
        self,
        doc: Document,
        extraction: ExtractionResult,
        *,
        use_llm: bool = True,
    ) -> list[tuple[str, str, str, float, str]]:
        """Return list of (api_name, display_name, description, confidence, assigned_by)."""
        # 1. Explicit document metadata domain override (e.g. frontmatter or API tag)
        meta = doc.metadata or {}
        explicit_domains: list[str] = []
        if isinstance(meta.get("domain"), str) and meta["domain"].strip():
            explicit_domains.append(meta["domain"].strip())
        if isinstance(meta.get("domains"), list):
            for item in meta["domains"]:
                if isinstance(item, str) and item.strip():
                    explicit_domains.append(item.strip())
        if explicit_domains:
            out: list[tuple[str, str, str, float, str]] = []
            for raw in explicit_domains[:3]:
                api_name = normalize_domain_api_name(raw)
                prof = _PROFILE_BY_NAME.get(api_name)
                existing = self.graph_store.get_domain(api_name)
                display = (
                    existing.display_name
                    if existing
                    else (prof.display_name if prof else raw)
                )
                desc = (
                    existing.description
                    if existing
                    else (prof.description if prof else f"由文档元数据声明的业务域：{raw}")
                )
                out.append((api_name, display, desc, 0.98, "manual"))
            return out

        # 2. Optional LLM semantic classification (reuses existing domains when appropriate)
        if use_llm and _has_real_llm(self.llm):
            llm_domains = self._classify_domains_with_llm(doc, extraction)
            if llm_domains:
                return llm_domains

        # 3. Deterministic zero-config heuristic domain scoring
        return self._classify_domains_heuristic(doc, extraction)

    def _classify_domains_heuristic(
        self,
        doc: Document,
        extraction: ExtractionResult,
    ) -> list[tuple[str, str, str, float, str]]:
        title_lower = (doc.title or "").lower()
        body_sample = (doc.markdown or "")[:8000].lower()
        tags = [
            str(t).strip().lower()
            for t in (doc.metadata.get("tags") or [])
            if isinstance(t, str) and str(t).strip()
        ]
        entity_types = {e.entity_type for e in extraction.entities}
        rel_types = {lk.relation_type.upper() for lk in extraction.links}
        entity_names_blob = " ".join(e.name.lower() for e in extraction.entities[:60])

        # Score against both built-in profiles and any existing custom domains in DB
        existing_domains = self.graph_store.list_domains()
        candidates: dict[
            str, tuple[str, str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]
        ] = {}
        for prof in _DOMAIN_PROFILES:
            candidates[prof.api_name] = (
                prof.display_name,
                prof.description,
                prof.keywords,
                prof.entity_type_hints,
                prof.relation_hints,
            )
        for dom in existing_domains:
            if dom.api_name == "general":
                continue
            prev = candidates.get(dom.api_name)
            merged_kw = tuple(
                _merge_unique(list(prev[2]) if prev else [], [k.lower() for k in dom.keywords])
            )
            candidates[dom.api_name] = (
                dom.display_name,
                dom.description or (prev[1] if prev else ""),
                merged_kw,
                prev[3] if prev else tuple(dom.object_types),
                prev[4] if prev else tuple(dom.link_types),
            )

        scored: list[tuple[float, str, str, str]] = []
        for api_name, (display, desc, keywords, type_hints, rel_hints) in candidates.items():
            score = 0.0
            for kw in keywords:
                if not kw:
                    continue
                if kw in title_lower:
                    score += 4.0
                if any(kw == tg or kw in tg for tg in tags):
                    score += 3.0
                hits = body_sample.count(kw)
                if hits > 0:
                    score += min(hits, 6) * 1.1
                if kw in entity_names_blob:
                    score += 1.5
            for th in type_hints:
                if th in entity_types and th not in {"Concept", "Document", "Organization"}:
                    score += 2.5
                elif th in entity_types:
                    score += 0.6
            for rh in rel_hints:
                if rh in rel_types:
                    score += 2.0

            if score >= 3.0:
                scored.append((score, api_name, display, desc))

        scored.sort(key=lambda item: (-item[0], item[1]))
        if scored:
            top_score = scored[0][0]
            picked: list[tuple[str, str, str, float, str]] = []
            for sc, api_name, display, desc in scored[:2]:
                if sc >= max(3.0, top_score * 0.55):
                    conf = round(min(0.96, 0.55 + (sc / (sc + 10.0)) * 0.41), 2)
                    picked.append((api_name, display, desc, conf, "auto_heuristic"))
            return picked

        # 4. Dynamic domain minting from meaningful document tag if no taxonomy profile matched
        for tg in tags:
            if tg not in _NON_DOMAIN_TAGS and len(tg) >= 2:
                api_name = normalize_domain_api_name(tg)
                if api_name != "general":
                    return [
                        (
                            api_name,
                            tg,
                            f"根据文档标签「{tg}」动态创建的业务域。",
                            0.72,
                            "auto_heuristic",
                        )
                    ]

        return [
            (
                _GENERAL_DOMAIN.api_name,
                _GENERAL_DOMAIN.display_name,
                _GENERAL_DOMAIN.description,
                0.6,
                "auto_heuristic",
            )
        ]

    def _classify_domains_with_llm(
        self,
        doc: Document,
        extraction: ExtractionResult,
    ) -> list[tuple[str, str, str, float, str]]:
        assert self.llm is not None
        existing = self.graph_store.list_domains()
        existing_catalog = [
            {"api_name": d.api_name, "display_name": d.display_name, "description": d.description}
            for d in existing
        ]
        entity_summary = [
            f"{e.name}({e.entity_type})" for e in extraction.entities[:25]
        ]
        prompt = (
            "Classify the following document into 1-2 Palantir-style Business Domains. "
            "Prefer reusing an existing domain from the catalog if it fits well; otherwise "
            "propose a concise snake_case api_name and clear display_name.\n\n"
            f"Existing domains: {json.dumps(existing_catalog, ensure_ascii=False)}\n"
            f"Document title: {doc.title}\n"
            f"Extracted entities: {', '.join(entity_summary)}\n"
            f"Excerpt:\n{doc.markdown[:1800]}\n\n"
            'Return strict JSON: {"domains": [{"api_name": "snake_case", '
            '"display_name": "Human Name", "description": "Short summary", "confidence": 0.9}]}'
        )
        try:
            raw = self.llm.generate(
                prompt,
                system_prompt="You are a Palantir Ontology Architect. Output valid JSON only.",
                temperature=0.1,
            )
            match = re.search(r"\{[\s\S]*\}", raw)
            if not match:
                return []
            parsed = json.loads(match.group(0))
            out: list[tuple[str, str, str, float, str]] = []
            for item in (parsed.get("domains") or [])[:2]:
                if not isinstance(item, dict):
                    continue
                api_name = normalize_domain_api_name(str(item.get("api_name") or ""))
                display = str(item.get("display_name") or api_name).strip() or api_name
                desc = str(item.get("description") or "").strip()
                conf = float(item.get("confidence", 0.85))
                out.append((api_name, display, desc, max(0.1, min(conf, 1.0)), "auto_llm"))
            return out
        except Exception:
            return []

    # -- Dynamic Evolution on Document Ingest / Update / Delete --

    def evolve_for_document(
        self,
        doc: Document,
        extraction: ExtractionResult,
        *,
        trigger: str = "ingest",
        use_llm: bool = True,
    ) -> dict[str, Any]:
        """Dynamically evolve BusinessDomains, ObjectTypes, and LinkTypes for a document."""
        events: list[OntologyEvolutionEvent] = []
        schema_changed = False

        # Step 1: Resolve document -> BusinessDomains (respecting manually locked assignments)
        existing_links = self.graph_store.get_document_domains(doc.id)
        locked_links = [lk for lk in existing_links if lk.locked]
        if locked_links:
            assigned_domains = [
                (
                    lk.domain_api_name,
                    (self.graph_store.get_domain(lk.domain_api_name).display_name
                     if self.graph_store.get_domain(lk.domain_api_name)
                     else lk.domain_api_name),
                    (self.graph_store.get_domain(lk.domain_api_name).description
                     if self.graph_store.get_domain(lk.domain_api_name)
                     else ""),
                    lk.confidence,
                    lk.assigned_by,
                )
                for lk in locked_links
            ]
        else:
            assigned_domains = self.classify_document_domains(doc, extraction, use_llm=use_llm)

        domain_api_names: list[str] = []
        doc_domain_links: list[DocumentDomainLink] = []

        # Collect entity types & link types present in this document
        doc_object_types = sorted(
            {e.entity_type.strip() or "Concept" for e in extraction.entities}
        )
        doc_link_types = sorted(
            {lk.relation_type.strip().upper() or "RELATES_TO" for lk in extraction.links}
        )

        # Reserve next revision only when needed
        pending_rev: int | None = None

        def _ensure_rev() -> int:
            nonlocal pending_rev, schema_changed
            if pending_rev is None:
                pending_rev = self.graph_store.bump_ontology_revision()
            schema_changed = True
            return pending_rev

        def _emit(
            *,
            domain_api_name: str,
            event_type: str,
            target_api_name: str,
            summary: str,
            diff: dict[str, Any],
        ) -> None:
            ev = OntologyEvolutionEvent(
                id=str(uuid.uuid4()),
                schema_version=_ensure_rev(),
                trigger=trigger,
                document_id=doc.id,
                document_title=doc.title,
                domain_api_name=domain_api_name,
                event_type=event_type,
                target_api_name=target_api_name,
                summary=summary,
                diff=diff,
            )
            self.graph_store.record_evolution_event(ev)
            events.append(ev)

        # Step 2: Upsert/evolve BusinessDomains & persist document_domains mappings
        for api_name, display_name, description, confidence, assigned_by in assigned_domains:
            domain_api_names.append(api_name)
            existing_dom = self.graph_store.get_domain(api_name)
            prof = _PROFILE_BY_NAME.get(api_name)
            seed_kw = list(prof.keywords[:12]) if prof else []
            doc_tags = [
                str(t).strip()
                for t in (doc.metadata.get("tags") or [])
                if isinstance(t, str) and str(t).strip()
            ]
            if existing_dom is None:
                dom = BusinessDomain(
                    api_name=api_name,
                    display_name=display_name,
                    description=description,
                    keywords=_merge_unique(seed_kw, doc_tags)[:24],
                    source_doc_ids=[doc.id],
                    object_types=doc_object_types,
                    link_types=doc_link_types,
                    locked=False,
                    version=1,
                )
                self.graph_store.upsert_domain(dom)
                _emit(
                    domain_api_name=api_name,
                    event_type="domain_created",
                    target_api_name=api_name,
                    summary=f"自动发现业务域「{display_name}」({api_name})，纳入文档《{doc.title}》。",
                    diff={
                        "document_id": doc.id,
                        "object_types": doc_object_types,
                        "link_types": doc_link_types,
                    },
                )
            else:
                new_docs = _merge_unique(existing_dom.source_doc_ids, [doc.id])
                new_otypes = sorted(_merge_unique(existing_dom.object_types, doc_object_types))
                new_ltypes = sorted(_merge_unique(existing_dom.link_types, doc_link_types))
                added_otypes = [t for t in new_otypes if t not in existing_dom.object_types]
                added_ltypes = [t for t in new_ltypes if t not in existing_dom.link_types]
                new_doc_added = doc.id not in existing_dom.source_doc_ids
                changed = new_doc_added or bool(added_otypes) or bool(added_ltypes)
                merged_kw = (
                    existing_dom.keywords
                    if existing_dom.locked
                    else _merge_unique(existing_dom.keywords, doc_tags)[:24]
                )
                updated_dom = existing_dom.model_copy(
                    update={
                        "source_doc_ids": new_docs,
                        "object_types": new_otypes,
                        "link_types": new_ltypes,
                        "keywords": merged_kw,
                        "version": existing_dom.version + (1 if changed else 0),
                    }
                )
                self.graph_store.upsert_domain(updated_dom)
                if changed:
                    _emit(
                        domain_api_name=api_name,
                        event_type="domain_updated",
                        target_api_name=api_name,
                        summary=(
                            f"业务域「{existing_dom.display_name}」演进至 v{updated_dom.version}"
                            f"（+{len(added_otypes)} 对象类, +{len(added_ltypes)} 关系类）。"
                        ),
                        diff={
                            "added_document": doc.id if new_doc_added else None,
                            "added_object_types": added_otypes,
                            "added_link_types": added_ltypes,
                        },
                    )

            doc_domain_links.append(
                DocumentDomainLink(
                    document_id=doc.id,
                    domain_api_name=api_name,
                    confidence=confidence,
                    assigned_by=assigned_by,
                    locked=any(lk.domain_api_name == api_name and lk.locked for lk in locked_links),
                )
            )

        if not locked_links and doc_domain_links:
            self.graph_store.set_document_domains(
                doc.id, doc_domain_links, replace_unlocked_only=True
            )

        primary_domain = domain_api_names[0] if domain_api_names else "general"

        # Step 3: Dynamically evolve ObjectTypes from extracted entities + constraints + links
        ent_by_id: dict[str, EntityInstance] = {e.id: e for e in extraction.entities}
        ent_by_norm: dict[str, EntityInstance] = {
            normalize_entity_name(e.name): e for e in extraction.entities
        }
        entities_by_type: dict[str, list[EntityInstance]] = {}
        for ent in extraction.entities:
            otype_name = ent.entity_type.strip() or "Concept"
            entities_by_type.setdefault(otype_name, []).append(ent)

        # Gather constraints per (object_type, normalized_prop_name)
        constraints_by_type_prop: dict[tuple[str, str], list[OntologyConstraint]] = {}
        for con in extraction.constraints:
            target_cls = self._resolve_object_type_for_constraint(
                con, ent_by_norm, entities_by_type
            )
            prop_key = (con.target_property or "").strip()
            if target_cls and _is_meaningful_property_name(prop_key):
                constraints_by_type_prop.setdefault(
                    (target_cls, normalize_entity_name(prop_key)), []
                ).append(con)

        # Gather outgoing relation types per source object type
        rels_by_type: dict[str, set[str]] = {}
        for lk in extraction.links:
            src_ent = ent_by_id.get(lk.source_entity_id) or self.graph_store.get_entity(
                lk.source_entity_id
            )
            if src_ent:
                rels_by_type.setdefault(src_ent.entity_type, set()).add(
                    lk.relation_type.strip().upper() or "RELATES_TO"
                )

        evolved_object_types: list[str] = []
        for otype_name, cls_entities in sorted(entities_by_type.items()):
            existing_type = self.graph_store.get_type(otype_name)
            prop_values: dict[str, list[str]] = {}
            prop_raw_names: dict[str, str] = {}
            for ent in cls_entities:
                for k, v in (ent.properties or {}).items():
                    raw_k = str(k).strip()
                    if not _is_meaningful_property_name(raw_k):
                        continue
                    norm_k = normalize_entity_name(raw_k)
                    prop_raw_names.setdefault(norm_k, raw_k)
                    prop_values.setdefault(norm_k, []).append(str(v))

            existing_props_by_norm: dict[str, PropertySpec] = {}
            if existing_type is not None:
                for p in existing_type.properties:
                    existing_props_by_norm[normalize_entity_name(p.name)] = p

            added_props: list[str] = []
            updated_props: list[str] = []
            merged_props_map = dict(existing_props_by_norm)

            for norm_k, vals in prop_values.items():
                raw_k = prop_raw_names[norm_k]
                inferred_range, ucum, display_unit = _infer_slot_range_and_unit(vals)
                unit_str = ucum or display_unit or ""
                prev_spec = merged_props_map.get(norm_k)

                cons = constraints_by_type_prop.get((otype_name, norm_k), [])
                min_v, max_v, enum_vals, req = self._extract_bounds(cons)

                if prev_spec is None:
                    merged_props_map[norm_k] = PropertySpec(
                        name=raw_k,
                        value_type=inferred_range,
                        description=f"从文档《{doc.title}》动态发现的属性",
                        required=req,
                        unit=unit_str,
                        min_value=min_v,
                        max_value=max_v,
                        enum_values=enum_vals,
                        observed_count=len(vals),
                    )
                    added_props.append(raw_k)
                else:
                    new_unit = prev_spec.unit or unit_str
                    new_type = (
                        inferred_range
                        if prev_spec.value_type == "string" and inferred_range != "string"
                        else prev_spec.value_type
                    )
                    new_min = min_v if min_v is not None else prev_spec.min_value
                    new_max = max_v if max_v is not None else prev_spec.max_value
                    new_enum = _merge_unique(prev_spec.enum_values, enum_vals)
                    changed_spec = (
                        new_type != prev_spec.value_type
                        or new_unit != prev_spec.unit
                        or new_min != prev_spec.min_value
                        or new_max != prev_spec.max_value
                        or new_enum != prev_spec.enum_values
                    )
                    merged_props_map[norm_k] = prev_spec.model_copy(
                        update={
                            "value_type": new_type,
                            "unit": new_unit,
                            "min_value": new_min,
                            "max_value": new_max,
                            "enum_values": new_enum,
                            "required": prev_spec.required or req,
                            "observed_count": prev_spec.observed_count + len(vals),
                        }
                    )
                    if changed_spec:
                        updated_props.append(prev_spec.name)

            new_rels = sorted(
                _merge_unique(
                    existing_type.allowed_relations if existing_type else [],
                    sorted(rels_by_type.get(otype_name, set())),
                )
            )
            new_domains = sorted(
                _merge_unique(
                    existing_type.domain_api_names if existing_type else [],
                    domain_api_names,
                )
            )
            new_doc_ids = _merge_unique(
                existing_type.source_doc_ids if existing_type else [],
                [doc.id],
            )
            merged_props_list = sorted(merged_props_map.values(), key=lambda p: p.name.lower())

            if existing_type is None:
                otype = OntologyType(
                    name=otype_name,
                    api_name=otype_name,
                    display_name=otype_name,
                    description=f"由文档《{doc.title}》动态演化生成的本体对象类。",
                    properties=merged_props_list,
                    allowed_relations=new_rels,
                    domain_api_names=new_domains,
                    source_doc_ids=new_doc_ids,
                    status="active",
                    locked=False,
                    version=1,
                )
                self.graph_store.upsert_type(otype)
                evolved_object_types.append(otype_name)
                _emit(
                    domain_api_name=primary_domain,
                    event_type="object_type_created",
                    target_api_name=otype_name,
                    summary=(
                        f"动态创建对象类型 {otype_name}（{len(merged_props_list)} 个属性，"
                        f"归属业务域 {', '.join(new_domains)}）。"
                    ),
                    diff={
                        "added_properties": added_props,
                        "domains": new_domains,
                    },
                )
            else:
                added_domains = [d for d in new_domains if d not in existing_type.domain_api_names]
                added_rels = [r for r in new_rels if r not in existing_type.allowed_relations]
                struct_changed = bool(added_props or updated_props or added_domains or added_rels)
                updated_type = existing_type.model_copy(
                    update={
                        "properties": merged_props_list,
                        "allowed_relations": new_rels,
                        "domain_api_names": new_domains,
                        "source_doc_ids": new_doc_ids,
                        "version": existing_type.version + (1 if struct_changed else 0),
                    }
                )
                self.graph_store.upsert_type(updated_type)
                if struct_changed:
                    evolved_object_types.append(otype_name)
                    _emit(
                        domain_api_name=primary_domain,
                        event_type="object_type_evolved",
                        target_api_name=otype_name,
                        summary=(
                            f"对象类型 {otype_name} 演进至 v{updated_type.version}"
                            f"（+{len(added_props)} 属性, +{len(added_rels)} 关系, "
                            f"+{len(added_domains)} 业务域）。"
                        ),
                        diff={
                            "added_properties": added_props,
                            "updated_properties": updated_props,
                            "added_relations": added_rels,
                            "added_domains": added_domains,
                        },
                    )

        # Step 4: Dynamically evolve first-class LinkTypeDefinitions
        links_by_rel: dict[str, list[RelationLink]] = {}
        for lk in extraction.links:
            rel = lk.relation_type.strip().upper() or "RELATES_TO"
            links_by_rel.setdefault(rel, []).append(lk)

        all_graph_links = self.graph_store.list_links()
        graph_links_by_rel: dict[str, list[RelationLink]] = {}
        for lk in all_graph_links:
            graph_links_by_rel.setdefault(lk.relation_type.strip().upper(), []).append(lk)

        evolved_link_types: list[str] = []
        for rel_name, rel_links in sorted(links_by_rel.items()):
            src_types: set[str] = set()
            tgt_types: set[str] = set()
            statuses: set[str] = set()
            for lk in rel_links:
                src = ent_by_id.get(lk.source_entity_id) or self.graph_store.get_entity(
                    lk.source_entity_id
                )
                tgt = ent_by_id.get(lk.target_entity_id) or self.graph_store.get_entity(
                    lk.target_entity_id
                )
                if src:
                    src_types.add(src.entity_type)
                if tgt:
                    tgt_types.add(tgt.entity_type)
                statuses.add((lk.status or LinkStatus.ACTIVE.value).lower())

            inferred_card = _infer_cardinality(graph_links_by_rel.get(rel_name, rel_links))
            existing_lt = self.graph_store.get_link_type(rel_name)
            if existing_lt is None:
                lt = LinkTypeDefinition(
                    api_name=rel_name,
                    display_name=rel_name.replace("_", " ").title(),
                    description=f"从文档《{doc.title}》动态发现的本体关系类型 {rel_name}。",
                    source_object_types=sorted(src_types),
                    target_object_types=sorted(tgt_types),
                    cardinality=inferred_card,
                    allowed_statuses=sorted(statuses) or [LinkStatus.ACTIVE.value],
                    domain_api_names=sorted(domain_api_names),
                    source_doc_ids=[doc.id],
                    locked=False,
                    version=1,
                )
                self.graph_store.upsert_link_type(lt)
                evolved_link_types.append(rel_name)
                _emit(
                    domain_api_name=primary_domain,
                    event_type="link_type_created",
                    target_api_name=rel_name,
                    summary=(
                        f"动态创建关系类型 {rel_name} ({inferred_card}, "
                        f"{'/'.join(sorted(src_types)) or '*'} → "
                        f"{'/'.join(sorted(tgt_types)) or '*'})。"
                    ),
                    diff={
                        "source_object_types": sorted(src_types),
                        "target_object_types": sorted(tgt_types),
                        "statuses": sorted(statuses),
                        "cardinality": inferred_card,
                    },
                )
            else:
                new_src = sorted(_merge_unique(existing_lt.source_object_types, sorted(src_types)))
                new_tgt = sorted(_merge_unique(existing_lt.target_object_types, sorted(tgt_types)))
                new_st = sorted(_merge_unique(existing_lt.allowed_statuses, sorted(statuses)))
                new_doms = sorted(_merge_unique(existing_lt.domain_api_names, domain_api_names))
                new_docs = _merge_unique(existing_lt.source_doc_ids, [doc.id])
                lt_changed = (
                    new_src != existing_lt.source_object_types
                    or new_tgt != existing_lt.target_object_types
                    or new_st != existing_lt.allowed_statuses
                    or new_doms != existing_lt.domain_api_names
                    or (not existing_lt.locked and inferred_card != existing_lt.cardinality)
                )
                updated_lt = existing_lt.model_copy(
                    update={
                        "source_object_types": new_src,
                        "target_object_types": new_tgt,
                        "cardinality": (
                            existing_lt.cardinality if existing_lt.locked else inferred_card
                        ),
                        "allowed_statuses": new_st,
                        "domain_api_names": new_doms,
                        "source_doc_ids": new_docs,
                        "version": existing_lt.version + (1 if lt_changed else 0),
                    }
                )
                self.graph_store.upsert_link_type(updated_lt)
                if lt_changed:
                    evolved_link_types.append(rel_name)
                    _emit(
                        domain_api_name=primary_domain,
                        event_type="link_type_evolved",
                        target_api_name=rel_name,
                        summary=f"关系类型 {rel_name} 演进至 v{updated_lt.version}。",
                        diff={
                            "source_object_types": new_src,
                            "target_object_types": new_tgt,
                            "allowed_statuses": new_st,
                            "cardinality": updated_lt.cardinality,
                        },
                    )

        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "schema_changed": schema_changed,
            "domains": domain_api_names,
            "evolved_object_types": evolved_object_types,
            "evolved_link_types": evolved_link_types,
            "events": [e.model_dump(mode="json") for e in events],
        }

    def on_document_deleted(self, doc_id: str, doc_title: str = "") -> dict[str, Any]:
        """Reconcile domains, ObjectTypes, and LinkTypes after a source document is deleted."""
        affected_domains: list[str] = []
        removed_domains: list[str] = []

        for dom in self.graph_store.list_domains():
            if doc_id not in dom.source_doc_ids:
                continue
            affected_domains.append(dom.api_name)
            remaining_docs = [d for d in dom.source_doc_ids if d != doc_id]
            if not remaining_docs and not dom.locked:
                self.graph_store.delete_domain(dom.api_name)
                removed_domains.append(dom.api_name)
            else:
                self.graph_store.upsert_domain(
                    dom.model_copy(
                        update={
                            "source_doc_ids": remaining_docs,
                            "version": dom.version + 1,
                        }
                    )
                )

        for otype in self.graph_store.list_types():
            changed = False
            new_docs = [d for d in otype.source_doc_ids if d != doc_id]
            new_doms = [d for d in otype.domain_api_names if d not in removed_domains]
            if new_docs != otype.source_doc_ids or new_doms != otype.domain_api_names:
                changed = True
            if changed:
                self.graph_store.upsert_type(
                    otype.model_copy(
                        update={
                            "source_doc_ids": new_docs,
                            "domain_api_names": new_doms,
                            "version": otype.version + 1,
                        }
                    )
                )

        for lt in self.graph_store.list_link_types():
            new_docs = [d for d in lt.source_doc_ids if d != doc_id]
            new_doms = [d for d in lt.domain_api_names if d not in removed_domains]
            if not new_docs and not lt.locked:
                self.graph_store.delete_link_type(lt.api_name)
            elif new_docs != lt.source_doc_ids or new_doms != lt.domain_api_names:
                self.graph_store.upsert_link_type(
                    lt.model_copy(
                        update={
                            "source_doc_ids": new_docs,
                            "domain_api_names": new_doms,
                            "version": lt.version + 1,
                        }
                    )
                )

        if affected_domains:
            rev = self.graph_store.bump_ontology_revision()
            self.graph_store.record_evolution_event(
                OntologyEvolutionEvent(
                    id=str(uuid.uuid4()),
                    schema_version=rev,
                    trigger="delete",
                    document_id=doc_id,
                    document_title=doc_title,
                    domain_api_name=affected_domains[0],
                    event_type="document_detached",
                    target_api_name=doc_id,
                    summary=(
                        f"文档《{doc_title or doc_id}》已移除，同步更新 "
                        f"{len(affected_domains)} 个业务域（清理空域 {len(removed_domains)} 个）。"
                    ),
                    diff={
                        "affected_domains": affected_domains,
                        "removed_domains": removed_domains,
                    },
                )
            )
        return {
            "affected_domains": affected_domains,
            "removed_domains": removed_domains,
            "ontology_revision": self.graph_store.get_ontology_revision(),
        }

    # -- Manual Governance: Curate / Lock / Merge / Reassign / Rebuild --

    def update_domain(
        self,
        api_name: str,
        *,
        display_name: str | None = None,
        description: str | None = None,
        keywords: list[str] | None = None,
        locked: bool | None = None,
    ) -> BusinessDomain | None:
        existing = self.graph_store.get_domain(api_name)
        if existing is None:
            return None
        updates: dict[str, Any] = {"version": existing.version + 1}
        if display_name is not None and display_name.strip():
            updates["display_name"] = display_name.strip()
        if description is not None:
            updates["description"] = description.strip()
        if keywords is not None:
            updates["keywords"] = [k.strip() for k in keywords if k.strip()]
        if locked is not None:
            updates["locked"] = locked
        updated = self.graph_store.upsert_domain(existing.model_copy(update=updates))
        rev = self.graph_store.bump_ontology_revision()
        self.graph_store.record_evolution_event(
            OntologyEvolutionEvent(
                id=str(uuid.uuid4()),
                schema_version=rev,
                trigger="manual",
                domain_api_name=api_name,
                event_type="domain_updated",
                target_api_name=api_name,
                summary=f"人工治理更新业务域「{updated.display_name}」(locked={updated.locked})。",
                diff=updates,
            )
        )
        return updated

    def merge_domains(self, source_api_name: str, target_api_name: str) -> BusinessDomain:
        """Merge source BusinessDomain into target BusinessDomain atomically."""
        if source_api_name == target_api_name:
            raise ValueError("Source and target domains must be different.")
        src = self.graph_store.get_domain(source_api_name)
        tgt = self.graph_store.get_domain(target_api_name)
        if src is None:
            raise ValueError(f"Source domain '{source_api_name}' not found.")
        if tgt is None:
            raise ValueError(f"Target domain '{target_api_name}' not found.")

        moved_count = self.graph_store.reassign_domain_documents(source_api_name, target_api_name)
        merged = self.graph_store.upsert_domain(
            tgt.model_copy(
                update={
                    "keywords": _merge_unique(tgt.keywords, src.keywords)[:30],
                    "source_doc_ids": _merge_unique(tgt.source_doc_ids, src.source_doc_ids),
                    "object_types": sorted(_merge_unique(tgt.object_types, src.object_types)),
                    "link_types": sorted(_merge_unique(tgt.link_types, src.link_types)),
                    "version": tgt.version + 1,
                }
            )
        )

        # Rewrite ObjectType and LinkType domain references
        for otype in self.graph_store.list_types():
            if source_api_name in otype.domain_api_names:
                rewritten = sorted(
                    _merge_unique(
                        [d for d in otype.domain_api_names if d != source_api_name],
                        [target_api_name],
                    )
                )
                self.graph_store.upsert_type(
                    otype.model_copy(
                        update={"domain_api_names": rewritten, "version": otype.version + 1}
                    )
                )

        for lt in self.graph_store.list_link_types():
            if source_api_name in lt.domain_api_names:
                rewritten = sorted(
                    _merge_unique(
                        [d for d in lt.domain_api_names if d != source_api_name],
                        [target_api_name],
                    )
                )
                self.graph_store.upsert_link_type(
                    lt.model_copy(
                        update={"domain_api_names": rewritten, "version": lt.version + 1}
                    )
                )

        self.graph_store.delete_domain(source_api_name)
        rev = self.graph_store.bump_ontology_revision()
        self.graph_store.record_evolution_event(
            OntologyEvolutionEvent(
                id=str(uuid.uuid4()),
                schema_version=rev,
                trigger="merge",
                domain_api_name=target_api_name,
                event_type="domain_merged",
                target_api_name=target_api_name,
                summary=(
                    f"已将业务域 {source_api_name} 合并入 {target_api_name}"
                    f"（迁移 {moved_count} 份文档）。"
                ),
                diff={
                    "source_domain": source_api_name,
                    "target_domain": target_api_name,
                    "moved_documents": moved_count,
                },
            )
        )
        return merged

    def assign_document_domain(
        self,
        doc: Document,
        domain_api_name: str,
        *,
        display_name: str | None = None,
        description: str = "",
        replace: bool = True,
        locked: bool = True,
    ) -> BusinessDomain:
        """Manually assign (and optionally lock) a document to a BusinessDomain."""
        api_name = normalize_domain_api_name(domain_api_name)
        dom = self.graph_store.get_domain(api_name)
        if dom is None:
            prof = _PROFILE_BY_NAME.get(api_name)
            dom = self.graph_store.upsert_domain(
                BusinessDomain(
                    api_name=api_name,
                    display_name=(
                        display_name or (prof.display_name if prof else domain_api_name)
                    ),
                    description=description or (prof.description if prof else ""),
                    keywords=list(prof.keywords[:12]) if prof else [],
                    source_doc_ids=[doc.id],
                    locked=locked,
                    version=1,
                )
            )
        else:
            dom = self.graph_store.upsert_domain(
                dom.model_copy(
                    update={
                        "source_doc_ids": _merge_unique(dom.source_doc_ids, [doc.id]),
                        "version": dom.version + 1,
                    }
                )
            )

        if replace:
            # Remove doc from previously assigned domains
            for prev in self.graph_store.get_document_domains(doc.id):
                if prev.domain_api_name == api_name:
                    continue
                prev_dom = self.graph_store.get_domain(prev.domain_api_name)
                if prev_dom:
                    self.graph_store.upsert_domain(
                        prev_dom.model_copy(
                            update={
                                "source_doc_ids": [
                                    d for d in prev_dom.source_doc_ids if d != doc.id
                                ],
                                "version": prev_dom.version + 1,
                            }
                        )
                    )
            self.graph_store.set_document_domains(
                doc.id,
                [
                    DocumentDomainLink(
                        document_id=doc.id,
                        domain_api_name=api_name,
                        confidence=1.0,
                        assigned_by="manual",
                        locked=locked,
                    )
                ],
                replace_unlocked_only=False,
            )
        else:
            existing = self.graph_store.get_document_domains(doc.id)
            existing = [e for e in existing if e.domain_api_name != api_name]
            existing.append(
                DocumentDomainLink(
                    document_id=doc.id,
                    domain_api_name=api_name,
                    confidence=1.0,
                    assigned_by="manual",
                    locked=locked,
                )
            )
            self.graph_store.set_document_domains(
                doc.id, existing, replace_unlocked_only=False
            )

        rev = self.graph_store.bump_ontology_revision()
        self.graph_store.record_evolution_event(
            OntologyEvolutionEvent(
                id=str(uuid.uuid4()),
                schema_version=rev,
                trigger="manual",
                document_id=doc.id,
                document_title=doc.title,
                domain_api_name=api_name,
                event_type="domain_updated",
                target_api_name=api_name,
                summary=f"人工将文档《{doc.title}》归属至业务域「{dom.display_name}」。",
                diff={"document_id": doc.id, "domain_api_name": api_name, "locked": locked},
            )
        )
        return dom

    def update_object_type(
        self,
        name: str,
        *,
        display_name: str | None = None,
        description: str | None = None,
        status: str | None = None,
        locked: bool | None = None,
    ) -> OntologyType | None:
        existing = self.graph_store.get_type(name)
        if existing is None:
            return None
        updates: dict[str, Any] = {"version": existing.version + 1}
        if display_name is not None and display_name.strip():
            updates["display_name"] = display_name.strip()
        if description is not None:
            updates["description"] = description.strip()
        if status is not None and status in {"active", "experimental", "deprecated"}:
            updates["status"] = status
        if locked is not None:
            updates["locked"] = locked
        updated = self.graph_store.upsert_type(existing.model_copy(update=updates))
        rev = self.graph_store.bump_ontology_revision()
        self.graph_store.record_evolution_event(
            OntologyEvolutionEvent(
                id=str(uuid.uuid4()),
                schema_version=rev,
                trigger="manual",
                domain_api_name=(updated.domain_api_names[0] if updated.domain_api_names else ""),
                event_type="object_type_evolved",
                target_api_name=updated.api_name or updated.name,
                summary=f"人工治理更新对象类型 {updated.name} (locked={updated.locked})。",
                diff=updates,
            )
        )
        return updated

    def rebuild_from_kb(
        self, documents: list[Document], *, use_llm: bool = False
    ) -> dict[str, Any]:
        """Reconcile all BusinessDomains, ObjectTypes, and LinkTypes from existing KB contents."""
        all_entities = self.graph_store.list_entities()
        all_links = self.graph_store.list_links()
        all_rules = self.graph_store.list_rules()
        all_constraints = self.graph_store.list_constraints()

        evolved_docs = 0
        for doc in documents:
            doc_entities = [e for e in all_entities if doc.id in e.source_doc_ids]
            doc_ent_ids = {e.id for e in doc_entities}
            doc_links = [
                lk
                for lk in all_links
                if lk.source_entity_id in doc_ent_ids and lk.target_entity_id in doc_ent_ids
            ]
            doc_rules = [r for r in all_rules if r.document_id == doc.id]
            doc_constraints = [c for c in all_constraints if c.document_id == doc.id]
            extraction = ExtractionResult(
                entities=doc_entities,
                links=doc_links,
                rules=doc_rules,
                constraints=doc_constraints,
            )
            self.evolve_for_document(doc, extraction, trigger="rebuild", use_llm=use_llm)
            evolved_docs += 1

        # Also materialize any link types for manually added links not tied to a doc
        ent_by_id = {e.id: e for e in all_entities}
        by_rel: dict[str, list[RelationLink]] = {}
        for lk in all_links:
            by_rel.setdefault(lk.relation_type.strip().upper() or "RELATES_TO", []).append(lk)
        for rel_name, rel_links in by_rel.items():
            if self.graph_store.get_link_type(rel_name) is None:
                src_types = sorted(
                    {
                        ent_by_id[lk.source_entity_id].entity_type
                        for lk in rel_links
                        if lk.source_entity_id in ent_by_id
                    }
                )
                tgt_types = sorted(
                    {
                        ent_by_id[lk.target_entity_id].entity_type
                        for lk in rel_links
                        if lk.target_entity_id in ent_by_id
                    }
                )
                statuses = sorted({(lk.status or "active").lower() for lk in rel_links})
                self.graph_store.upsert_link_type(
                    LinkTypeDefinition(
                        api_name=rel_name,
                        display_name=rel_name.replace("_", " ").title(),
                        source_object_types=src_types,
                        target_object_types=tgt_types,
                        cardinality=_infer_cardinality(rel_links),
                        allowed_statuses=statuses or ["active"],
                        domain_api_names=["general"],
                    )
                )

        rev = self.graph_store.bump_ontology_revision()
        self.graph_store.record_evolution_event(
            OntologyEvolutionEvent(
                id=str(uuid.uuid4()),
                schema_version=rev,
                trigger="rebuild",
                event_type="ontology_rebuilt",
                target_api_name="*",
                summary=(
                    f"全库动态本体重建完成：扫描 {evolved_docs} 份文档，"
                    f"{len(self.graph_store.list_domains())} 个业务域，"
                    f"{len(self.graph_store.list_types())} 个对象类型，"
                    f"{len(self.graph_store.list_link_types())} 个关系类型。"
                ),
                diff={
                    "documents": evolved_docs,
                    "domains": len(self.graph_store.list_domains()),
                    "object_types": len(self.graph_store.list_types()),
                    "link_types": len(self.graph_store.list_link_types()),
                },
            )
        )
        return {
            "ontology_revision": rev,
            "documents_processed": evolved_docs,
            "domains": len(self.graph_store.list_domains()),
            "object_types": len(self.graph_store.list_types()),
            "link_types": len(self.graph_store.list_link_types()),
        }

    # -- Helpers --

    @staticmethod
    def _resolve_object_type_for_constraint(
        con: OntologyConstraint,
        ent_by_norm: dict[str, EntityInstance],
        entities_by_type: dict[str, list[EntityInstance]],
    ) -> str | None:
        if con.target_entity:
            norm = normalize_entity_name(con.target_entity)
            if norm in ent_by_norm:
                return ent_by_norm[norm].entity_type
            for ent_norm, ent in ent_by_norm.items():
                if norm and (norm in ent_norm or ent_norm in norm):
                    return ent.entity_type
        return next(iter(entities_by_type), None)

    @staticmethod
    def _extract_bounds(
        constraints: list[OntologyConstraint],
    ) -> tuple[float | None, float | None, list[str], bool]:
        min_v: float | None = None
        max_v: float | None = None
        enum_vals: list[str] = []
        required = False
        for con in constraints:
            op = (con.operator or "").strip().lower()
            if op == "required":
                required = True
            elif op == "in":
                enum_vals = _merge_unique(enum_vals, _parse_enum_values(con.value))
            else:
                lo, hi = _parse_numeric_bounds(op, con.value)
                if lo is not None:
                    min_v = lo if min_v is None else max(min_v, lo)
                if hi is not None:
                    max_v = hi if max_v is None else min(max_v, hi)
        return min_v, max_v, enum_vals, required
