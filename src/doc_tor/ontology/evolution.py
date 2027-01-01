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
import logging
import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Any

import numpy as np

from doc_tor.llm.base import LLMProvider
from doc_tor.llm.local import HeuristicLLMProvider
from doc_tor.models.document import Document
from doc_tor.models.ontology import (
    BusinessDomain,
    DocumentDomainLink,
    DomainLink,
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
)
from doc_tor.ontology.resolution import cosine_similarity, fold_cjk_variants
from doc_tor.ontology.schema import DEFAULT_ONTOLOGY_TYPES
from doc_tor.storage.graph import OntologyGraphStore, normalize_entity_name

logger = logging.getLogger(__name__)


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
_NON_DOMAIN_TAGS = frozenset(
    {
        "pdf",
        "md",
        "markdown",
        "txt",
        "html",
        "docx",
        "url",
        "upload",
        "gdrive",
        "drive",
        "drive_sync",
        "google-drive",
        "google_drive",
        "google_drive_rest",
        "inbox",
        "imported",
        "sync",
        "file",
        "web",
        "auto",
        "x-post",
        "x-article",
        "wechat",
        "wechat-article",
        "wechat_article",
        "weixin",
        "shared",
    }
)
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{1,30}")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]{2,24}")
_HEADING_LINE_RE = re.compile(r"^\s*#{1,3}\s+(.+?)\s*$", re.MULTILINE)
_CJK_PARTICLE_SPLIT_RE = re.compile(
    r"[的与及和或在对于中下上为是将把被由从到至以按据并且而但等之其须应需已未不无可能、"
    r"，。！？；：（）()【】「」《》\s/]+"
)

_EN_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "that", "this", "these", "those", "are", "was",
        "were", "been", "being", "have", "has", "had", "having", "not", "but", "can", "could",
        "will", "would", "shall", "should", "may", "might", "must", "into", "onto", "over",
        "under", "between", "within", "without", "through", "during", "before", "after",
        "above", "below", "about", "against", "across", "along", "around", "behind", "beyond",
        "near", "since", "until", "upon", "also", "only", "such", "more", "most", "less",
        "least", "other", "another", "some", "any", "each", "every", "both", "all", "none",
        "same", "different", "various", "several", "many", "much", "few", "new", "old",
        "first", "second", "third", "last", "next", "prior", "previous", "current", "latest",
        "used", "using", "use", "uses", "based", "via", "per", "than", "then", "when", "where",
        "which", "while", "who", "whom", "whose", "what", "how", "why", "whether", "either",
        "neither", "however", "therefore", "thus", "hence", "furthermore", "moreover",
        "document", "documents", "report", "reports", "specification", "specifications",
        "spec", "specs", "overview", "summary", "introduction", "background", "conclusion",
        "appendix", "reference", "references", "section", "chapter", "page", "table", "figure",
        "note", "notes", "memo", "scratch", "draft", "untitled", "todo", "test", "testing",
        "example", "sample", "hello", "world", "item", "items", "entry", "entries", "record",
        "records", "value", "values", "total", "average", "mean", "median", "ratio", "rate",
        "percentage", "percent", "number", "count", "amount", "level", "high", "low", "max",
        "min", "maximum", "minimum", "target", "threshold", "limit", "range", "status",
        "state", "active", "inactive", "enabled", "disabled", "true", "false", "yes", "no",
        "type", "types", "kind", "category", "group", "list", "set", "map", "key", "name",
        "title", "description", "detail", "details", "info", "information", "data", "system",
        "systems", "process", "processes", "method", "methods", "approach", "management",
        "control", "analysis", "optimization", "evaluation", "assessment", "review", "guide",
        "guidelines", "manual", "handbook", "standard", "standards", "rule", "rules",
        "requirement", "requirements", "general", "common", "basic", "core", "main", "major",
        "primary", "secondary", "phase", "stage", "step", "steps", "part", "version",
        "update", "updated", "change", "changes", "time", "date", "year", "years", "month",
        "months", "week", "weeks", "day", "days", "hour", "hours", "minute", "minutes",
        "seconds", "quarter", "quarterly", "annual", "interim", "daily", "weekly",
        "check", "checked", "ensure", "ensures", "include", "includes", "including", "provide",
        "provides", "provided", "support", "supports", "require", "requires", "required",
        "allow", "allows", "allowed", "prohibit", "prohibited",
    }
)

_ZH_STOPWORDS = frozenset(
    {
        "文档", "文件", "报告", "规范", "指南", "手册", "方案", "白皮书", "概述", "简介",
        "总结", "摘要", "背景", "目录", "附录", "章节", "说明", "备忘", "笔记", "测试",
        "草稿", "示例", "未命名", "要求", "规定", "准则", "标准", "规则", "流程", "管理",
        "控制", "分析", "优化", "评估", "研究", "系统", "平台", "方法", "技术",
        "相关", "主要", "目前", "当前", "包括", "其中", "以及", "或者", "因此", "此外",
        "同时", "如果", "倘若", "一旦", "必须", "不得", "严禁", "禁止", "应当", "需要",
        "可以", "能够", "通过", "进行", "实现", "完成", "使用", "采用", "基于", "根据",
        "按照", "对于", "关于", "情况", "部分", "内容", "信息", "数据", "指标", "比率",
        "比例", "数量", "数值", "上限", "下限", "最高", "最低", "平均", "总计", "合计",
        "状态", "版本", "时间", "日期", "年度", "季度", "中期", "月份", "通用", "其他",
        "基本", "核心", "重要", "关键", "阶段", "步骤", "结果", "影响", "问题", "处理",
    }
)

_ZH_GENERIC_SUFFIXES: tuple[str, ...] = (
    "管理规范", "控制规范", "技术规范", "操作指南", "研究报告", "分析报告", "评估报告",
    "实施方案", "优化方案", "白皮书", "说明书",
    "规范", "报告", "指南", "手册", "方案", "管理", "控制", "分析", "优化", "评估",
    "研究", "标准", "流程", "指标", "监控", "检测",
)

# Bilingual Chinese domain stem -> hash-free English slug tokens
_ZH_DOMAIN_STEM_TO_EN: tuple[tuple[str, str], ...] = (
    ("半导体", "semiconductor"),
    ("极紫外", "euv"),
    ("光刻胶", "photoresist"),
    ("光刻", "lithography"),
    ("晶圆", "wafer"),
    ("光罩", "photomask"),
    ("掩模", "reticle"),
    ("良率", "yield"),
    ("制程", "process_node"),
    ("刻蚀", "etching"),
    ("蚀刻", "etching"),
    ("芯片", "chip"),
    ("封装", "packaging"),
    ("薄膜沉积", "deposition"),
    ("临床试验", "clinical_trial"),
    ("临床", "clinical"),
    ("肿瘤", "oncology"),
    ("癌症", "cancer"),
    ("免疫治疗", "immunotherapy"),
    ("化疗", "chemotherapy"),
    ("生物标志物", "biomarker"),
    ("靶向", "targeted_therapy"),
    ("药代动力学", "pharmacokinetics"),
    ("患者", "patient"),
    ("医药", "pharma"),
    ("医疗", "medical"),
    ("药物", "drug"),
    ("基因", "genomics"),
    ("蛋白质", "proteomics"),
    ("集装箱", "container"),
    ("海运", "maritime"),
    ("航运", "shipping"),
    ("远洋", "ocean_shipping"),
    ("港口", "port"),
    ("泊位", "berth"),
    ("滞期费", "demurrage"),
    ("提单", "bill_of_lading"),
    ("船舶", "vessel"),
    ("货轮", "cargo_vessel"),
    ("物流", "logistics"),
    ("供应链", "supply_chain"),
    ("仓储", "warehouse"),
    ("冷链", "cold_chain"),
    ("光伏", "photovoltaic"),
    ("储能", "energy_storage"),
    ("锂电", "lithium_battery"),
    ("电池", "battery"),
    ("风电", "wind_power"),
    ("电网", "power_grid"),
    ("新能源", "clean_energy"),
    ("碳中和", "carbon_neutral"),
    ("航天", "aerospace"),
    ("卫星", "satellite"),
    ("航空", "aviation"),
    ("轨道", "orbit"),
    ("推进", "propulsion"),
    ("遥测", "telemetry"),
    ("自动驾驶", "autonomous_driving"),
    ("智能驾驶", "autonomous_driving"),
    ("汽车", "automotive"),
    ("机器人", "robotics"),
    ("量子", "quantum"),
    ("超导", "superconducting"),
    ("材料", "materials"),
    ("化工", "chemical"),
    ("冶金", "metallurgy"),
    ("矿业", "mining"),
    ("地质", "geology"),
    ("农业", "agriculture"),
    ("灌溉", "irrigation"),
    ("咖啡", "coffee"),
    ("烘焙", "roasting"),
    ("食品", "food"),
    ("零售", "retail"),
    ("电商", "ecommerce"),
    ("教育", "education"),
    ("保险", "insurance"),
    ("证券", "securities"),
    ("投资", "investment"),
    ("税务", "tax"),
    ("审计", "audit"),
    ("地产", "real_estate"),
    ("建筑", "construction"),
    ("通信", "telecom"),
    ("陶瓷", "ceramics"),
    ("考古", "archaeology"),
    ("天文", "astronomy"),
    ("气象", "meteorology"),
    ("海洋", "oceanography"),
    ("制造", "manufacturing"),
    ("工业", "industrial"),
)


@dataclass(frozen=True)
class _SemanticAnchor:
    api_name: str
    en_display: str
    zh_display: str
    anchor_keywords: tuple[str, ...]
    triggers: frozenset[str]


_SEMANTIC_ANCHORS: tuple[_SemanticAnchor, ...] = (
    _SemanticAnchor(
        api_name="semiconductor_manufacturing",
        en_display="Semiconductor & Wafer Manufacturing",
        zh_display="半导体与晶圆制造",
        anchor_keywords=("semiconductor", "wafer", "fab", "yield"),
        triggers=frozenset(
            {
                "semiconductor", "wafer", "wafers", "lithography", "euv", "duv", "photomask",
                "pellicle", "photoresist", "reticle", "etching", "deposition", "cleanroom",
                "asml", "tsmc", "foundry", "die", "metrology", "overlay", "nanometer",
                "半导体", "晶圆", "光刻", "极紫外", "光罩", "掩模", "光刻胶", "良率",
                "裸片", "洁净室", "刻蚀", "蚀刻", "制程", "台积电", "套刻",
            }
        ),
    ),
    _SemanticAnchor(
        api_name="clinical_oncology",
        en_display="Clinical Oncology & Trials",
        zh_display="临床肿瘤与医学试验",
        anchor_keywords=("clinical", "oncology", "trial", "tumor"),
        triggers=frozenset(
            {
                "oncology", "tumor", "tumour", "carcinoma", "chemotherapy", "immunotherapy",
                "biomarker", "biomarkers", "recist", "metastasis", "biopsy", "clinical",
                "cohort", "placebo", "dosage", "remission", "survival",
                "肿瘤", "癌症", "临床试验", "临床", "化疗", "免疫治疗", "生物标志物",
                "无进展生存期", "患者队列", "靶向治疗", "病灶",
            }
        ),
    ),
    _SemanticAnchor(
        api_name="maritime_shipping",
        en_display="Maritime Container & Port Logistics",
        zh_display="海运集装箱与港口物流",
        anchor_keywords=("maritime", "shipping", "container", "vessel"),
        triggers=frozenset(
            {
                "maritime", "vessel", "vessels", "container", "containers", "teu", "shipping",
                "port", "berth", "demurrage", "freight", "charterparty", "bunker", "cargo",
                "seafreight", "stevedore",
                "海运", "航运", "远洋", "集装箱", "港口", "泊位", "滞期费", "提单",
                "货轮", "船舶", "船期", "吞吐量",
            }
        ),
    ),
    _SemanticAnchor(
        api_name="clean_energy_storage",
        en_display="Clean Energy & Battery Storage",
        zh_display="新能源与储能系统",
        anchor_keywords=("energy", "battery", "solar", "storage"),
        triggers=frozenset(
            {
                "photovoltaic", "solar", "battery", "lithium", "cathode", "anode",
                "electrolyte", "inverter", "microgrid", "bms", "turbine",
                "光伏", "储能", "锂电池", "锂电", "正极", "负极", "电解液", "逆变器", "风电",
            }
        ),
    ),
    _SemanticAnchor(
        api_name="aerospace_systems",
        en_display="Aerospace & Satellite Systems",
        zh_display="航空航天与卫星系统",
        anchor_keywords=("aerospace", "satellite", "orbit", "propulsion"),
        triggers=frozenset(
            {
                "aerospace", "satellite", "orbit", "orbital", "propulsion", "telemetry",
                "avionics", "spacecraft", "thruster", "apogee", "perigee",
                "航天", "卫星", "轨道", "推进器", "遥测", "载荷", "火箭",
            }
        ),
    ),
)


@dataclass(frozen=True)
class _TopicSignature:
    api_name: str
    display_name: str
    description: str
    keywords: list[str]
    stems: set[str]
    is_trivial: bool = False


def _stem_english_token(tok: str) -> str:
    """Lightweight deterministic stemmer for domain clustering overlap."""
    w = tok.lower().strip("-")
    if len(w) <= 4:
        return w
    suffixes = (
        "izations",
        "ization",
        "ologies",
        "ology",
        "ographies",
        "ography",
        "ments",
        "ment",
        "tions",
        "tion",
        "ings",
        "ing",
        "ities",
        "ity",
        "ical",
        "ics",
        "ies",
        "ers",
        "ed",
    )
    for suffix in suffixes:
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            base = w[: -len(suffix)]
            if len(base) >= 4 and base[-1] == base[-2] and base[-1] not in "lsz":
                base = base[:-1]
            return base + ("y" if suffix == "ies" else "")
    if w.endswith("es") and len(w) >= 6:
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) >= 5:
        return w[:-1]
    return w


def _cjk_roman_fallback(text: str) -> list[str]:
    """Deterministic hash-free syllable tokens for rare pure-CJK terms outside stem glossary."""
    syllables = (
        "an", "bai", "ban", "bao", "bei", "ben", "bi", "bian", "biao", "bin", "bo", "bu",
        "cai", "can", "cang", "cao", "ce", "cen", "cha", "chai", "chan", "chang", "chao",
        "che", "chen", "cheng", "chi", "chong", "chou", "chu", "chuan", "chuang", "chun",
        "ci", "cong", "cu", "cuan", "cui", "cun", "cuo", "da", "dai", "dan", "dang", "dao",
        "de", "deng", "di", "dian", "diao", "die", "ding", "dong", "dou", "du", "duan",
        "dui", "dun", "duo", "en", "er", "fa", "fan", "fang", "fei", "fen", "feng", "fu",
        "gai", "gan", "gang", "gao", "ge", "gen", "geng", "gong", "gou", "gu", "gua",
        "guai", "guan", "guang", "gui", "gun", "guo", "ha", "hai", "han", "hang", "hao",
        "he", "hei", "hen", "heng", "hong", "hou", "hu", "hua", "huai", "huan", "huang",
        "hui", "hun", "huo", "ji", "jia", "jian", "jiang", "jiao", "jie", "jin", "jing",
        "jiong", "jiu", "ju", "juan", "jue", "jun", "ka", "kai", "kan", "kang", "kao",
        "ke", "ken", "keng", "kong", "kou", "ku", "kua", "kuai", "kuan", "kuang", "kui",
        "kun", "kuo", "la", "lai", "lan", "lang", "lao", "le", "lei", "leng", "li", "lian",
        "liang", "liao", "lie", "lin", "ling", "liu", "long", "lou", "lu", "luan", "lun",
        "luo", "ma", "mai", "man", "mang", "mao", "mei", "men", "meng", "mi", "mian",
        "miao", "mie", "min", "ming", "miu", "mo", "mou", "mu", "na", "nai", "nan", "nang",
        "nao", "nei", "nen", "neng", "ni", "nian", "niang", "niao", "nie", "nin", "ning",
        "niu", "nong", "nu", "nuan", "nuo", "ou", "pa", "pai", "pan", "pang", "pao", "pei",
        "pen", "peng", "pi", "pian", "piao", "pie", "pin", "ping", "po", "pou", "pu", "qi",
        "qia", "qian", "qiang", "qiao", "qie", "qin", "qing", "qiong", "qiu", "qu", "quan",
        "que", "qun", "ran", "rang", "rao", "re", "ren", "reng", "ri", "rong", "rou", "ru",
        "ruan", "rui", "run", "ruo", "sa", "sai", "san", "sang", "sao", "se", "sen", "sha",
        "shai", "shan", "shang", "shao", "she", "shen", "sheng", "shi", "shou", "shu",
        "shua", "shuai", "shuan", "shuang", "shui", "shun", "shuo", "si", "song", "sou",
        "su", "suan", "sui", "sun", "suo", "ta", "tai", "tan", "tang", "tao", "te", "teng",
        "ti", "tian", "tiao", "tie", "ting", "tong", "tou", "tu", "tuan", "tui", "tun",
        "tuo", "wa", "wai", "wan", "wang", "wei", "wen", "weng", "wo", "wu", "xi", "xia",
        "xian", "xiang", "xiao", "xie", "xin", "xing", "xiong", "xiu", "xu", "xuan", "xue",
        "xun", "ya", "yan", "yang", "yao", "ye", "yi", "yin", "ying", "yong", "you", "yu",
        "yuan", "yue", "yun", "za", "zai", "zan", "zang", "zao", "ze", "zei", "zen",
        "zeng", "zha", "zhai", "zhan", "zhang", "zhao", "zhe", "zhen", "zheng", "zhi",
        "zhong", "zhou", "zhu", "zhua", "zhuai", "zhuan", "zhuang", "zhui", "zhun", "zhuo",
        "zi", "zong", "zou", "zu", "zuan", "zui", "zun", "zuo",
    )
    out: list[str] = []
    for ch in fold_cjk_variants(text):
        if "\u4e00" <= ch <= "\u9fff":
            out.append(syllables[(ord(ch) - 0x4E00) % len(syllables)])
        if len(out) >= 4:
            break
    return out


def _build_clean_domain_slug(raw: str, extra_terms: list[str] | None = None) -> str:
    """Build a readable, strictly hash-free snake_case BusinessDomain api_name."""
    folded = fold_cjk_variants(unicodedata.normalize("NFKC", raw or "")).strip().lower()
    tokens: list[str] = []

    def _push(word: str) -> None:
        for part in word.split("_"):
            p = re.sub(r"[^a-z0-9]+", "", part)
            if p and len(p) >= 2 and p not in _EN_STOPWORDS and p not in tokens:
                tokens.append(p)

    # 1. Translate known CJK domain stems first
    folded_extras = [fold_cjk_variants(t).lower() for t in (extra_terms or [])]
    combined_source = " ".join([folded, *folded_extras])
    for zh_stem, en_slug in _ZH_DOMAIN_STEM_TO_EN:
        if zh_stem in folded:
            _push(en_slug)

    # 2. Extract meaningful English tokens from raw string
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", unicodedata.normalize("NFKC", raw or ""))
    for m in _ASCII_TOKEN_RE.finditer(spaced):
        w = m.group(0).lower().replace("-", "_")
        if not w.isdigit():
            _push(w)

    # 3. Supplement from extra_terms if needed
    if len(tokens) < 2 and extra_terms:
        for zh_stem, en_slug in _ZH_DOMAIN_STEM_TO_EN:
            if zh_stem in combined_source:
                _push(en_slug)
            if len(tokens) >= 3:
                break
        for term in extra_terms:
            for m in _ASCII_TOKEN_RE.finditer(term):
                w = m.group(0).lower().replace("-", "_")
                if not w.isdigit():
                    _push(w)
            if len(tokens) >= 3:
                break

    # 4. Pure-CJK fallback outside glossary: deterministic romanized syllables (no hex hashes)
    if not tokens:
        cjk_sylls = _cjk_roman_fallback(combined_source)
        if cjk_sylls:
            tokens.extend(cjk_sylls[:3])
            tokens.append("domain")

    if not tokens:
        return "general"
    slug = "_".join(tokens[:3])
    slug = _DOMAIN_SLUG_RE.sub("_", slug).strip("_")
    if slug and slug[0].isdigit():
        slug = f"domain_{slug}"
    return slug[:48] or "general"


def normalize_domain_api_name(raw: str) -> str:
    """Normalize any domain label into a clean, hash-free snake_case api_name."""
    norm = unicodedata.normalize("NFKC", raw or "").strip().lower()
    if not norm:
        return "general"
    if norm in _PROFILE_BY_NAME or norm == "general":
        return norm
    # Preserve clean snake_case identifiers directly when already ASCII snake_case
    if re.fullmatch(r"[a-z][a-z0-9_]{1,47}", norm):
        return norm
    return _build_clean_domain_slug(raw)


def _count_keyword_hits(text_lower: str, kw: str) -> int:
    """Count keyword occurrences using word boundaries for pure-ASCII tokens."""
    if not kw or not text_lower:
        return 0
    if kw.isascii():
        return len(re.findall(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", text_lower))
    return text_lower.count(kw)


def _extract_cjk_terms(text: str) -> list[str]:
    """Extract candidate 2..6-char CJK domain phrases after particle & suffix stripping."""
    folded = fold_cjk_variants(unicodedata.normalize("NFKC", text))
    terms: list[str] = []
    for chunk in _CJK_PARTICLE_SPLIT_RE.split(folded):
        for seq in _CJK_SEQ_RE.findall(chunk):
            cleaned = seq
            for suf in _ZH_GENERIC_SUFFIXES:
                if cleaned.endswith(suf) and len(cleaned) - len(suf) >= 2:
                    cleaned = cleaned[: -len(suf)]
                    break
            if 2 <= len(cleaned) <= 6 and cleaned not in _ZH_STOPWORDS:
                terms.append(cleaned)
            # Also emit known glossary stems and 2-char sub-roots inside longer CJK compounds
            for zh_stem, _ in _ZH_DOMAIN_STEM_TO_EN:
                if zh_stem in seq and zh_stem not in _ZH_STOPWORDS:
                    terms.append(zh_stem)
            if len(cleaned) > 6:
                for idx in range(0, len(cleaned) - 1):
                    bg = cleaned[idx : idx + 2]
                    if bg not in _ZH_STOPWORDS:
                        terms.append(bg)
    return terms


def _extract_en_terms(text: str, *, preserve_acronyms_from: str = "") -> list[str]:
    """Extract candidate English domain keywords and technical acronyms."""
    norm = unicodedata.normalize("NFKC", text).lower()
    out: list[str] = []
    for m in _ASCII_TOKEN_RE.finditer(norm):
        raw_tok = m.group(0).strip("-")
        parts = raw_tok.split("-") if "-" in raw_tok else [raw_tok]
        for tok in parts:
            if len(tok) < 3 or tok in _EN_STOPWORDS:
                continue
            if re.fullmatch(r"\d+[a-z]*|v\d+", tok):
                continue
            out.append(tok)
    if preserve_acronyms_from:
        for acr in re.findall(r"\b[A-Z][A-Z0-9\-]{1,9}\b", preserve_acronyms_from):
            low = acr.lower().strip("-")
            if "-" in low:
                continue
            if len(low) >= 2 and low not in _EN_STOPWORDS and not low.isdigit():
                out.append(low)
    return out


def _canonical_keyword_stems(terms: list[str]) -> set[str]:
    """Map each keyword to one canonical stem so Jaccard denominators are not double-counted."""
    stems: set[str] = set()
    zh_map = dict(_ZH_DOMAIN_STEM_TO_EN)
    for raw in terms:
        t = fold_cjk_variants(unicodedata.normalize("NFKC", raw)).strip().lower()
        if not t:
            continue
        if t.isascii():
            for part in re.split(r"[\s_\-]+", t):
                if len(part) >= 2 and part not in _EN_STOPWORDS:
                    stems.add(_stem_english_token(part))
        else:
            mapped = False
            for zh_k, en_v in zh_map.items():
                if zh_k in t:
                    for ep in en_v.split("_"):
                        stems.add(_stem_english_token(ep))
                    mapped = True
            if not mapped:
                stems.add(t)
    return stems


def _terms_to_stems(terms: list[str]) -> set[str]:
    """Project domain keywords/phrases into canonical comparison stems + bilingual roots."""
    stems: set[str] = set()
    zh_map = dict(_ZH_DOMAIN_STEM_TO_EN)
    for raw in terms:
        t = fold_cjk_variants(unicodedata.normalize("NFKC", raw)).strip().lower()
        if not t:
            continue
        stems.add(t)
        if t.isascii():
            for part in re.split(r"[\s_\-]+", t):
                if len(part) >= 2 and part not in _EN_STOPWORDS:
                    stems.add(part)
                    stems.add(_stem_english_token(part))
        else:
            for zh_k, en_v in zh_map.items():
                if zh_k in t:
                    stems.add(zh_k)
                    for ep in en_v.split("_"):
                        stems.add(ep)
                        stems.add(_stem_english_token(ep))
            if len(t) >= 3:
                for i in range(len(t) - 1):
                    bg = t[i : i + 2]
                    if bg not in _ZH_STOPWORDS:
                        stems.add(bg)
    for anchor in _SEMANTIC_ANCHORS:
        if len(stems & anchor.triggers) >= 2:
            stems.update(anchor.anchor_keywords)
            stems.add(anchor.api_name)
    return stems


def _extract_topic_signature(doc: Document, extraction: ExtractionResult) -> _TopicSignature:
    """Extract unsupervised domain keyphrases, display label, and hash-free slug for a document."""
    raw_title = (doc.title or "").strip()
    raw_md = (doc.markdown or "")[:12000]
    headings = [m.group(1).strip() for m in _HEADING_LINE_RE.finditer(raw_md)][:12]
    non_doc_entities = [
        e for e in extraction.entities if e.entity_type != "Document" and len(e.name.strip()) >= 2
    ]

    stem_scores: dict[str, float] = {}
    stem_first_pos: dict[str, int] = {}
    stem_surface_counts: dict[str, Counter[str]] = {}
    pos_counter = 0

    def _accumulate(term: str, weight: float) -> None:
        nonlocal pos_counter
        sk = _stem_english_token(term) if term.isascii() else term
        if not sk:
            return
        if sk not in stem_first_pos:
            stem_first_pos[sk] = pos_counter
            pos_counter += 1
        stem_scores[sk] = stem_scores.get(sk, 0.0) + weight
        stem_surface_counts.setdefault(sk, Counter())[term] += 1

    title_terms = _extract_en_terms(
        raw_title, preserve_acronyms_from=raw_title
    ) + _extract_cjk_terms(raw_title)
    heading_terms: list[str] = []
    for h in headings:
        heading_terms.extend(_extract_en_terms(h, preserve_acronyms_from=h))
        heading_terms.extend(_extract_cjk_terms(h))

    entity_terms: list[str] = []
    for ent in non_doc_entities[:40]:
        entity_terms.extend(_extract_en_terms(ent.name, preserve_acronyms_from=ent.name))
        entity_terms.extend(_extract_cjk_terms(ent.name))

    body_en = _extract_en_terms(raw_md, preserve_acronyms_from=raw_md)
    body_zh = _extract_cjk_terms(raw_md)
    body_freq: Counter[str] = Counter()
    body_order: list[str] = []
    for t in body_en + body_zh:
        if body_freq[t] == 0:
            body_order.append(t)
        body_freq[t] += 1

    for t in title_terms:
        _accumulate(t, 5.0)
    for t in heading_terms:
        _accumulate(t, 3.5)
    for t in entity_terms:
        _accumulate(t, 3.0)
    for t in body_order:
        cnt = body_freq[t]
        _accumulate(t, min(cnt, 8) * 1.1)

    if len(stem_scores) < 2:
        return _TopicSignature(
            api_name=_GENERAL_DOMAIN.api_name,
            display_name=_GENERAL_DOMAIN.display_name,
            description=_GENERAL_DOMAIN.description,
            keywords=[],
            stems=set(),
            is_trivial=True,
        )

    ranked_stems = sorted(
        stem_scores.keys(),
        key=lambda sk: (-stem_scores[sk], stem_first_pos[sk], sk),
    )
    ranked_terms = [
        stem_surface_counts[sk].most_common(1)[0][0] for sk in ranked_stems
    ]
    top_keywords = ranked_terms[:12]

    all_candidate_set = set(ranked_terms[:30]) | _terms_to_stems(top_keywords)
    matched_anchor: _SemanticAnchor | None = None
    best_anchor_hits = 0
    folded_title = fold_cjk_variants(raw_title)
    for anchor in _SEMANTIC_ANCHORS:
        hits = len(all_candidate_set & anchor.triggers)
        title_hit = any(
            tr in raw_title.lower() or tr in folded_title for tr in anchor.triggers
        )
        qualified = hits >= 2 or (hits >= 1 and title_hit and len(stem_scores) >= 3)
        if qualified and hits > best_anchor_hits:
            best_anchor_hits = hits
            matched_anchor = anchor

    has_cjk_majority = len(_CJK_SEQ_RE.findall(raw_title + " " + raw_md[:600])) >= 3

    if matched_anchor is not None:
        enriched_kw = _merge_unique(list(matched_anchor.anchor_keywords[:2]), top_keywords)[:12]
        api_name = matched_anchor.api_name
        display_name = matched_anchor.zh_display if has_cjk_majority else matched_anchor.en_display
    else:
        enriched_kw = top_keywords[:12]
        api_name = _build_clean_domain_slug(
            headings[0] if headings else raw_title,
            extra_terms=enriched_kw,
        )
        if api_name == "general":
            api_name = _build_clean_domain_slug(" ".join(enriched_kw[:4]), extra_terms=enriched_kw)
        if has_cjk_majority:
            cjk_picks = [k for k in enriched_kw if not k.isascii()][:2]
            display_name = (
                "与".join(cjk_picks) + "业务域"
                if cjk_picks
                else api_name.replace("_", " ").title()
            )
        else:
            en_picks = [
                (k.upper() if len(k) <= 3 else k.capitalize())
                for k in enriched_kw[:3]
                if k.isascii()
            ]
            display_name = " ".join(en_picks) if en_picks else api_name.replace("_", " ").title()

    stems = _terms_to_stems(enriched_kw + ranked_terms[:20])
    if matched_anchor is not None:
        stems.add(matched_anchor.api_name)
        stems.update(matched_anchor.anchor_keywords)

    ent_preview = "、".join(e.name for e in non_doc_entities[:5])
    kw_preview = ", ".join(enriched_kw[:6])
    if ent_preview:
        description = (
            f"自动聚类发现的「{display_name}」业务域，"
            f"涵盖主题：{kw_preview}；核心对象：{ent_preview}。"
        )
    else:
        description = f"自动聚类发现的「{display_name}」业务域，核心主题词：{kw_preview}。"

    return _TopicSignature(
        api_name=api_name,
        display_name=display_name,
        description=description,
        keywords=enriched_kw,
        stems=stems,
        is_trivial=False,
    )


def _get_seed_type_specs() -> tuple[
    dict[str, OntologyType],
    dict[str, set[str]],
    dict[str, set[str]],
]:
    """Return starter seed OntologyTypes, normalized seed property sets, and seed relations."""
    seed_types: dict[str, OntologyType] = {t.name: t for t in DEFAULT_ONTOLOGY_TYPES}

    seed_props: dict[str, set[str]] = {}
    seed_rels: dict[str, set[str]] = {}
    for t_name, otype in seed_types.items():
        p_norms: set[str] = set()
        for p in otype.properties:
            p_norms.add(normalize_entity_name(p.name))
            p_norms.add(normalize_entity_name(fold_cjk_variants(p.name)))
        p_norms.discard("")
        seed_props[t_name] = p_norms
        seed_rels[t_name] = {r.strip().upper() for r in otype.allowed_relations if r.strip()}
    return seed_types, seed_props, seed_rels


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
        self._pending_domain_keywords: dict[str, list[str]] = {}
        self.last_llm_error: str | None = None
        self.last_llm_domains_used: bool = False

    # -- Hybrid & Unsupervised Semantic Domain Classification --

    def _query_document_mean_vector(
        self,
        document_ids: list[str],
        *,
        explicit_vectors: list[list[float]] | None = None,
        target_dim: int | None = None,
    ) -> list[float] | None:
        """Compute L2-normalized mean embedding vector from explicit vectors or chunk_vectors."""
        if explicit_vectors:
            arrs = [np.asarray(v, dtype=np.float32) for v in explicit_vectors if v]
            if arrs:
                dim0 = arrs[0].size
                same_dim = [
                    a
                    for a in arrs
                    if a.ndim == 1
                    and a.size == dim0
                    and (target_dim is None or dim0 == target_dim)
                ]
                if same_dim:
                    mean_v = np.mean(np.vstack(same_dim), axis=0)
                    norm = float(np.linalg.norm(mean_v))
                    if norm > 1e-12:
                        return (mean_v / norm).tolist()
        valid_ids = [d for d in document_ids if d]
        if not valid_ids:
            return None
        placeholders = ",".join("?" for _ in valid_ids)
        params: list[Any] = list(valid_ids)
        dim_clause = ""
        if target_dim is not None:
            dim_clause = " AND dim = ?"
            params.append(int(target_dim))
        sql = (
            f"SELECT dim, vector FROM chunk_vectors "
            f"WHERE document_id IN ({placeholders}){dim_clause}"
        )
        with self.graph_store.db.lock:
            rows = self.graph_store.db.conn.execute(sql, tuple(params)).fetchall()
        if not rows:
            return None
        chosen_dim = target_dim if target_dim is not None else int(rows[0]["dim"])
        vecs = [
            np.frombuffer(r["vector"], dtype=np.float32)
            for r in rows
            if int(r["dim"]) == chosen_dim
        ]
        vecs = [v for v in vecs if v.size == chosen_dim]
        if not vecs:
            return None
        mean_vec = np.mean(np.vstack(vecs), axis=0)
        norm = float(np.linalg.norm(mean_vec))
        if norm <= 1e-12:
            return None
        return (mean_vec / norm).tolist()

    def classify_document_domains(
        self,
        doc: Document,
        extraction: ExtractionResult,
        *,
        use_llm: bool = True,
        doc_vectors: list[list[float]] | None = None,
    ) -> list[tuple[str, str, str, float, str]]:
        """Return list of (api_name, display_name, description, confidence, assigned_by)."""
        self._pending_domain_keywords = {}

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

        # 3. Deterministic heuristic + unsupervised semantic domain clustering
        return self._classify_domains_heuristic(doc, extraction, doc_vectors=doc_vectors)

    def _classify_domains_heuristic(
        self,
        doc: Document,
        extraction: ExtractionResult,
        *,
        doc_vectors: list[list[float]] | None = None,
    ) -> list[tuple[str, str, str, float, str]]:
        title_lower = (doc.title or "").lower()
        body_sample = (doc.markdown or "")[:8000].lower()
        tags = [
            str(t).strip().lower()
            for t in ((doc.metadata or {}).get("tags") or [])
            if isinstance(t, str) and str(t).strip()
        ]
        entity_types = {e.entity_type for e in extraction.entities}
        rel_types = {lk.relation_type.upper() for lk in extraction.links}
        entity_names_blob = " ".join(e.name.lower() for e in extraction.entities[:60])
        universal_rels = {"RELATES_TO", "MENTIONS", "PART_OF", "USES"}

        # Step A: Score against the built-in _DOMAIN_PROFILES (with word-boundary ASCII safety)
        scored_profiles: list[tuple[float, str, str, str]] = []
        for prof in _DOMAIN_PROFILES:
            existing_dom = self.graph_store.get_domain(prof.api_name)
            display = existing_dom.display_name if existing_dom else prof.display_name
            desc = (
                existing_dom.description
                if existing_dom and existing_dom.description
                else prof.description
            )
            keywords = (
                tuple(
                    _merge_unique(
                        list(prof.keywords),
                        [k.lower() for k in existing_dom.keywords],
                    )
                )
                if existing_dom
                else prof.keywords
            )
            kw_score = 0.0
            for kw in keywords:
                if not kw:
                    continue
                if _count_keyword_hits(title_lower, kw) > 0:
                    kw_score += 4.0
                if any(kw == tg or _count_keyword_hits(tg, kw) > 0 for tg in tags):
                    kw_score += 3.0
                hits = _count_keyword_hits(body_sample, kw)
                if hits > 0:
                    kw_score += min(hits, 6) * 1.1
                if _count_keyword_hits(entity_names_blob, kw) > 0:
                    kw_score += 1.5

            specific_rel_score = 0.0
            generic_rel_score = 0.0
            for rh in prof.relation_hints:
                if rh in rel_types:
                    if rh in universal_rels:
                        generic_rel_score += 1.0
                    else:
                        specific_rel_score += 2.0

            has_domain_signal = kw_score > 0.0 or specific_rel_score > 0.0
            if not has_domain_signal:
                continue

            type_score = 0.0
            for th in prof.entity_type_hints:
                if th in entity_types and th not in {"Concept", "Document", "Organization"}:
                    type_score += 2.5
                elif th in entity_types:
                    type_score += 0.6

            total_score = kw_score + specific_rel_score + generic_rel_score + type_score
            if total_score >= 3.0:
                scored_profiles.append((total_score, prof.api_name, display, desc))

        scored_profiles.sort(key=lambda item: (-item[0], item[1]))
        if scored_profiles:
            top_score = scored_profiles[0][0]
            picked: list[tuple[str, str, str, float, str]] = []
            for sc, api_name, display, desc in scored_profiles[:2]:
                if sc >= max(3.0, top_score * 0.55):
                    conf = round(min(0.96, 0.55 + (sc / (sc + 10.0)) * 0.41), 2)
                    picked.append((api_name, display, desc, conf, "auto_heuristic"))
            return picked

        # Step B: Meaningful explicit document tag override
        sig = _extract_topic_signature(doc, extraction)
        for tg in tags:
            if tg not in _NON_DOMAIN_TAGS and len(tg) >= 2:
                api_name = normalize_domain_api_name(tg)
                if api_name != "general":
                    if sig.keywords:
                        self._pending_domain_keywords[api_name] = sig.keywords[:12]
                    return [
                        (
                            api_name,
                            tg,
                            f"根据文档标签「{tg}」动态创建的业务域。",
                            0.75,
                            "auto_heuristic",
                        )
                    ]

        # Step C: Unsupervised Semantic Domain Discovery & Clustering
        if sig.is_trivial:
            return [
                (
                    _GENERAL_DOMAIN.api_name,
                    _GENERAL_DOMAIN.display_name,
                    _GENERAL_DOMAIN.description,
                    0.6,
                    "auto_heuristic",
                )
            ]

        custom_domains = [
            d
            for d in self.graph_store.list_domains()
            if d.api_name not in _PROFILE_BY_NAME and d.api_name != "general"
        ]
        if custom_domains:
            all_entities = self.graph_store.list_entities()
            doc_vec = self._query_document_mean_vector([doc.id], explicit_vectors=doc_vectors)
            doc_dim = len(doc_vec) if doc_vec else None
            doc_top12 = _canonical_keyword_stems(sig.keywords[:12])
            doc_top8 = _canonical_keyword_stems(sig.keywords[:8])

            best_match: tuple[float, BusinessDomain] | None = None
            for dom in custom_domains:
                dom_doc_set = set(dom.source_doc_ids)
                dom_ent_names = [
                    e.name
                    for e in all_entities
                    if e.entity_type != "Document" and dom_doc_set.intersection(e.source_doc_ids)
                ]
                dom_doc_terms: list[str] = []
                for did in dom.source_doc_ids[:3]:
                    prev_doc = self.graph_store.db.get_document(did)
                    if prev_doc is not None:
                        sample = f"{prev_doc.title}\n{prev_doc.markdown[:4000]}"
                        dom_doc_terms.extend(_extract_en_terms(sample))
                        dom_doc_terms.extend(_extract_cjk_terms(sample))
                dom_base_terms = (
                    list(dom.keywords)
                    + dom.api_name.split("_")
                    + [dom.display_name]
                    + dom_ent_names[:20]
                    + dom_doc_terms[:80]
                )
                dom_all_stems = _canonical_keyword_stems(dom_base_terms) | _terms_to_stems(
                    dom_base_terms
                )
                dom_top12 = _canonical_keyword_stems(
                    _merge_unique(list(dom.keywords[:12]), dom.api_name.split("_"))[:12]
                )
                dom_top8 = _canonical_keyword_stems(
                    _merge_unique(list(dom.keywords[:8]), dom.api_name.split("_"))[:8]
                )

                jaccard_12 = (
                    len(doc_top12 & dom_top12) / max(1, len(doc_top12 | dom_top12))
                    if (doc_top12 and dom_top12)
                    else 0.0
                )
                jaccard_8 = (
                    len(doc_top8 & dom_top8) / max(1, len(doc_top8 | dom_top8))
                    if (doc_top8 and dom_top8)
                    else 0.0
                )
                jaccard_top = max(jaccard_12, jaccard_8)
                containment = (
                    len(doc_top12 & dom_all_stems) / max(1, min(len(doc_top12), 10))
                    if doc_top12
                    else 0.0
                )
                shared_all = sig.stems & dom_all_stems
                kw_sim = max(jaccard_top, 0.55 * jaccard_top + 0.45 * containment)
                if dom.api_name == sig.api_name:
                    kw_sim = max(kw_sim, 0.88)
                elif len(doc_top12 & dom_all_stems) < 2 and len(shared_all) < 2:
                    kw_sim = min(kw_sim, 0.15)

                vec_cos = 0.0
                if doc_vec is not None and dom.source_doc_ids:
                    dom_vec = self._query_document_mean_vector(
                        dom.source_doc_ids, target_dim=doc_dim
                    )
                    if dom_vec is not None:
                        vec_cos = cosine_similarity(doc_vec, dom_vec)

                vec_qualified = (vec_cos >= 0.78 and len(shared_all) >= 1) or (vec_cos >= 0.88)
                if kw_sim >= 0.28 or vec_qualified:
                    combined_score = max(kw_sim, vec_cos if vec_qualified else 0.0)
                    if best_match is None or combined_score > best_match[0]:
                        best_match = (combined_score, dom)

            if best_match is not None:
                match_score, matched_dom = best_match
                self._pending_domain_keywords[matched_dom.api_name] = sig.keywords[:12]
                conf = round(min(0.95, max(0.72, 0.60 + match_score * 0.35)), 2)
                return [
                    (
                        matched_dom.api_name,
                        matched_dom.display_name,
                        matched_dom.description,
                        conf,
                        "auto_cluster",
                    )
                ]

        # Mint a brand-new learned BusinessDomain from extracted topic signature
        self._pending_domain_keywords[sig.api_name] = sig.keywords[:12]
        return [
            (
                sig.api_name,
                sig.display_name,
                sig.description,
                0.82,
                "auto_cluster",
            )
        ]

    @staticmethod
    def _build_domain_llm_excerpt(
        doc: Document, extraction: ExtractionResult
    ) -> tuple[str, str, list[str], list[str]]:
        """Build outline, balanced body excerpt, clean tags, and clean entities for domain LLM."""
        md = doc.markdown or ""
        headings = [
            re.sub(r"\s+", " ", m.group(1)).strip()
            for m in _HEADING_LINE_RE.finditer(md)
        ][:16]
        outline = "\n".join(f"- {h}" for h in headings) if headings else "(none)"

        max_excerpt = 5500
        if len(md) <= max_excerpt:
            excerpt = md
        else:
            head_len = 2400
            mid_len = 1550
            tail_len = 1550
            mid_start = max(head_len, (len(md) - mid_len) // 2)
            excerpt = (
                md[:head_len].rstrip()
                + "\n\n...[middle excerpt]...\n\n"
                + md[mid_start : mid_start + mid_len].strip()
                + "\n\n...[end excerpt]...\n\n"
                + md[-tail_len:].lstrip()
            )

        clean_tags = [
            str(t).strip()
            for t in ((doc.metadata or {}).get("tags") or [])
            if isinstance(t, str)
            and str(t).strip()
            and str(t).strip().lower() not in _NON_DOMAIN_TAGS
        ]
        clean_entities = [
            f"{e.name}({e.entity_type})"
            for e in extraction.entities
            if e.entity_type != "Document"
            and normalize_entity_name(e.name) not in _NON_DOMAIN_TAGS
            and len(e.name.strip()) <= 36
        ][:25]
        return outline, excerpt, clean_tags, clean_entities

    def _classify_domains_with_llm(
        self,
        doc: Document,
        extraction: ExtractionResult,
    ) -> list[tuple[str, str, str, float, str]]:
        assert self.llm is not None
        self.last_llm_error = None
        existing = self.graph_store.list_domains()
        existing_catalog = [
            {"api_name": d.api_name, "display_name": d.display_name, "description": d.description}
            for d in existing
            if d.api_name.lower() not in _NON_DOMAIN_TAGS
        ]
        outline, excerpt, clean_tags, entity_summary = self._build_domain_llm_excerpt(
            doc, extraction
        )
        ents_line = ", ".join(entity_summary) if entity_summary else "(none)"
        prompt = (
            "Analyze the document below and classify it into 1-2 real-world Palantir-style "
            "Business Domains.\n"
            "Rules:\n"
            "1. Prefer reusing an existing domain from the catalog only if it is a genuinely "
            "strong semantic fit; otherwise propose a clean new canonical Business Domain.\n"
            "2. NEVER name a domain after a storage/transport/format tag (such as gdrive, "
            "drive, upload, inbox, pdf, md, web).\n"
            "3. NEVER copy the raw document title, subtitle, version note (e.g. 修订版), or a "
            "numbered section heading (e.g. 2.1 ..., 一、...) as the domain display_name.\n"
            "4. Choose a concise, real-world industry/business capability name matching the "
            "document's primary language (e.g. for a Chinese screenplay workflow spec use "
            "'剧本创作与影视制作' with api_name 'screenplay_production'; for HSBC interim "
            "financials use '金融财报与财务披露' with api_name 'financial_reporting').\n"
            "5. Provide a crisp 1-sentence description and 5-10 real domain keywords "
            "(no broken substrings, no tags like 'gdrive').\n\n"
            f"Existing domains: {json.dumps(existing_catalog, ensure_ascii=False)}\n"
            f"Document title: {doc.title}\n"
            f"Clean tags: {', '.join(clean_tags) if clean_tags else '(none)'}\n"
            f"Document outline:\n{outline}\n"
            f"Representative entities: {ents_line}\n"
            f"Document excerpt:\n{excerpt}\n\n"
            'Return strict JSON: {"domains": [{"api_name": "snake_case", '
            '"display_name": "Real-World Domain Name", "description": "One-sentence scope", '
            '"keywords": ["kw1", "kw2"], "confidence": 0.9}]}'
        )
        try:
            parsed = self.llm.complete_json(
                prompt,
                system=(
                    "You are a Palantir Ontology Architect specializing in real-world "
                    "Business Domain taxonomy and semantic modeling. Output valid JSON only."
                ),
            )
            if not isinstance(parsed, dict):
                self.last_llm_error = "llm_returned_non_dict"
                return []
            out: list[tuple[str, str, str, float, str]] = []
            for item in (parsed.get("domains") or [])[:2]:
                if not isinstance(item, dict):
                    continue
                raw_api = str(item.get("api_name") or "").strip()
                api_name = normalize_domain_api_name(raw_api)
                if not raw_api or api_name.lower() in _NON_DOMAIN_TAGS:
                    continue
                display = str(item.get("display_name") or api_name).strip() or api_name
                if display.lower() in _NON_DOMAIN_TAGS:
                    continue
                desc = str(item.get("description") or "").strip()
                raw_kw = item.get("keywords")
                if isinstance(raw_kw, list):
                    clean_kw = [
                        str(k).strip()
                        for k in raw_kw
                        if isinstance(k, str)
                        and len(str(k).strip()) >= 2
                        and str(k).strip().lower() not in _NON_DOMAIN_TAGS
                    ][:12]
                    if clean_kw:
                        self._pending_domain_keywords[api_name] = clean_kw
                conf = float(item.get("confidence", 0.88))
                out.append((api_name, display, desc, max(0.1, min(conf, 1.0)), "auto_llm"))
            if out:
                self.last_llm_domains_used = True
            return out
        except Exception as exc:
            self.last_llm_error = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "LLM domain classification failed for %s (%s): %s; falling back to heuristic.",
                doc.id,
                type(exc).__name__,
                exc,
            )
            return []

    # -- Dynamic Evolution on Document Ingest / Update / Delete --

    def evolve_for_document(
        self,
        doc: Document,
        extraction: ExtractionResult,
        *,
        trigger: str = "ingest",
        use_llm: bool = True,
        doc_vectors: list[list[float]] | None = None,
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
            assigned_domains = self.classify_document_domains(
                doc, extraction, use_llm=use_llm, doc_vectors=doc_vectors
            )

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
            clustered_kw = self._pending_domain_keywords.get(api_name, [])
            doc_tags = [
                str(t).strip()
                for t in ((doc.metadata or {}).get("tags") or [])
                if isinstance(t, str)
                and str(t).strip()
                and str(t).strip().lower() not in _NON_DOMAIN_TAGS
            ]
            if assigned_by == "auto_llm" and clustered_kw:
                initial_kw = _merge_unique(clustered_kw, doc_tags)
            else:
                initial_kw = _merge_unique(_merge_unique(seed_kw, clustered_kw), doc_tags)
            if existing_dom is None:
                kw_cap = (
                    12
                    if assigned_by in {"auto_cluster", "auto_llm"} and not doc_tags
                    else 24
                )
                dom = BusinessDomain(
                    api_name=api_name,
                    display_name=display_name,
                    description=description,
                    keywords=initial_kw[:kw_cap],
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
                        "assigned_by": assigned_by,
                        "keywords": dom.keywords,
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
                cleaned_existing_kw = [
                    k for k in existing_dom.keywords if k.lower() not in _NON_DOMAIN_TAGS
                ]
                merged_kw = (
                    existing_dom.keywords
                    if existing_dom.locked
                    else (
                        _merge_unique(clustered_kw, doc_tags)[:24]
                        if (assigned_by == "auto_llm" and trigger == "rebuild" and clustered_kw)
                        else _merge_unique(
                            _merge_unique(cleaned_existing_kw, clustered_kw), doc_tags
                        )[:24]
                    )
                )
                added_kw = [k for k in merged_kw if k not in existing_dom.keywords]
                removed_kw = [k for k in existing_dom.keywords if k not in merged_kw]
                new_display = existing_dom.display_name
                new_desc = existing_dom.description
                if not existing_dom.locked and assigned_by == "auto_llm" and trigger == "rebuild":
                    if display_name and display_name != api_name:
                        new_display = display_name
                    if description:
                        new_desc = description
                meta_changed = (
                    new_display != existing_dom.display_name
                    or new_desc != existing_dom.description
                )
                changed = bool(
                    new_doc_added
                    or added_otypes
                    or added_ltypes
                    or added_kw
                    or removed_kw
                    or meta_changed
                )
                updated_dom = existing_dom.model_copy(
                    update={
                        "display_name": new_display,
                        "description": new_desc,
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
                            "added_keywords": added_kw,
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

        pruned_summary: dict[str, Any] | None = None
        if trigger == "update":
            pruned_summary = self.reconcile_pruned_schemas(
                trigger="update",
                bump_revision=pending_rev is None,
            )
            if pruned_summary.get("changed"):
                schema_changed = True

        return {
            "ontology_revision": self.graph_store.get_ontology_revision(),
            "schema_changed": schema_changed,
            "domains": domain_api_names,
            "evolved_object_types": evolved_object_types,
            "evolved_link_types": evolved_link_types,
            "pruned": pruned_summary,
            "events": [e.model_dump(mode="json") for e in events],
        }

    def _delete_ontology_type(self, name: str) -> bool:
        with self.graph_store.db.lock, self.graph_store.db.conn:
            cur = self.graph_store.db.conn.execute(
                "DELETE FROM ontology_types WHERE name = ?",
                (name,),
            )
            deleted = cur.rowcount > 0
            if deleted:
                self.graph_store._invalidate_cache()
        return deleted

    def reconcile_pruned_schemas(
        self,
        *,
        removed_doc_id: str | None = None,
        trigger: str = "reconcile",
        bump_revision: bool = True,
    ) -> dict[str, Any]:
        """Prune dead property slots, empty unlocked LinkTypes, ObjectTypes, and BusinessDomains."""
        if removed_doc_id:
            with self.graph_store.db.lock, self.graph_store.db.conn:
                self.graph_store.db.conn.execute(
                    "DELETE FROM document_domains WHERE document_id = ?",
                    (removed_doc_id,),
                )

        all_entities = self.graph_store.list_entities()
        ent_by_id = {e.id: e for e in all_entities}
        db_docs = [
            d for d in self.graph_store.db.list_documents() if d.id != removed_doc_id
        ]
        entity_doc_ids = {
            d for e in all_entities for d in e.source_doc_ids if d and d != removed_doc_id
        }
        live_doc_ids = ({d.id for d in db_docs} | entity_doc_ids) if db_docs else entity_doc_ids
        live_linkml_doc_ids = {
            pkg["document_id"]
            for pkg in self.graph_store.db.list_document_linkml_packages()
            if pkg["document_id"] in live_doc_ids and pkg["document_id"] != removed_doc_id
        }

        all_doc_domain_links = [
            dl
            for dl in self.graph_store.list_all_document_domains()
            if dl.document_id in live_doc_ids and dl.document_id != removed_doc_id
        ]
        domains_by_doc: dict[str, set[str]] = {}
        docs_by_domain_links: dict[str, list[str]] = {}
        for dl in all_doc_domain_links:
            domains_by_doc.setdefault(dl.document_id, set()).add(dl.domain_api_name)
            docs_by_domain_links.setdefault(dl.domain_api_name, []).append(dl.document_id)

        all_facts = [
            f
            for f in self.graph_store.list_property_facts()
            if f.source_doc_id != removed_doc_id
        ]
        all_links = [
            lk
            for lk in self.graph_store.list_links()
            if lk.source_doc_id != removed_doc_id
        ]
        all_constraints = [
            c
            for c in self.graph_store.list_constraints()
            if c.document_id != removed_doc_id
        ]

        removed_domains: list[str] = []
        updated_domains: list[str] = []
        pruned_link_types: list[str] = []
        updated_link_types: list[str] = []
        pruned_object_types: list[str] = []
        updated_object_types: list[str] = []
        pruned_properties: dict[str, list[str]] = {}

        # 1. Identify surviving BusinessDomains and prune unlocked domains with 0 surviving docs
        surviving_domains_map: dict[str, tuple[BusinessDomain, list[str]]] = {}
        for dom in self.graph_store.list_domains():
            linked_docs = docs_by_domain_links.get(dom.api_name, [])
            fallback_docs = [
                d
                for d in dom.source_doc_ids
                if d in live_doc_ids
                and d != removed_doc_id
                and (d not in domains_by_doc or dom.api_name in domains_by_doc[d])
            ]
            surviving_dom_docs = _merge_unique(linked_docs, fallback_docs)
            if not surviving_dom_docs and not dom.locked:
                self.graph_store.delete_domain(dom.api_name)
                removed_domains.append(dom.api_name)
            else:
                surviving_domains_map[dom.api_name] = (dom, surviving_dom_docs)

        surviving_domain_names = set(surviving_domains_map.keys())

        # 2. Reconcile unlocked LinkTypeDefinitions from surviving graph links & LinkML packages
        links_by_rel: dict[str, list[RelationLink]] = {}
        for lk in all_links:
            rel_key = lk.relation_type.strip().upper() or "RELATES_TO"
            links_by_rel.setdefault(rel_key, []).append(lk)

        surviving_link_types: set[str] = set()
        linkml_ltypes_by_doc: dict[str, set[str]] = {}
        for lt in self.graph_store.list_link_types():
            rel_key = lt.api_name.strip().upper()
            rel_links = links_by_rel.get(rel_key, [])
            linkml_lt_docs = [d for d in lt.source_doc_ids if d in live_linkml_doc_ids]
            if not lt.locked:
                if not rel_links and not linkml_lt_docs:
                    self.graph_store.delete_link_type(lt.api_name)
                    pruned_link_types.append(lt.api_name)
                    continue
                if not rel_links and linkml_lt_docs:
                    new_lt_docs = _merge_unique([], linkml_lt_docs)
                    inferred_doms: set[str] = set(lt.domain_api_names) & surviving_domain_names
                    for d_id in new_lt_docs:
                        inferred_doms.update(domains_by_doc.get(d_id, set()))
                    new_lt_doms = sorted(inferred_doms & surviving_domain_names)
                    if new_lt_docs != lt.source_doc_ids or new_lt_doms != lt.domain_api_names:
                        self.graph_store.upsert_link_type(
                            lt.model_copy(
                                update={
                                    "domain_api_names": new_lt_doms,
                                    "source_doc_ids": new_lt_docs,
                                    "version": lt.version + 1,
                                }
                            )
                        )
                        updated_link_types.append(lt.api_name)
                    surviving_link_types.add(lt.api_name)
                    for d_id in linkml_lt_docs:
                        linkml_ltypes_by_doc.setdefault(d_id, set()).add(lt.api_name)
                    continue
                obs_src_types = {
                    ent_by_id[lk.source_entity_id].entity_type
                    for lk in rel_links
                    if lk.source_entity_id in ent_by_id
                }
                obs_tgt_types = {
                    ent_by_id[lk.target_entity_id].entity_type
                    for lk in rel_links
                    if lk.target_entity_id in ent_by_id
                }
                src_types = sorted(
                    obs_src_types | (set(lt.source_object_types) if linkml_lt_docs else set())
                )
                tgt_types = sorted(
                    obs_tgt_types | (set(lt.target_object_types) if linkml_lt_docs else set())
                )
                statuses = sorted(
                    {(lk.status or LinkStatus.ACTIVE.value).lower() for lk in rel_links}
                    | (set(lt.allowed_statuses) if linkml_lt_docs else set())
                ) or [LinkStatus.ACTIVE.value]
                card = _infer_cardinality(rel_links)
                obs_link_docs = [
                    lk.source_doc_id
                    for lk in rel_links
                    if lk.source_doc_id and lk.source_doc_id in live_doc_ids
                ]
                kept_prev_docs = [
                    d
                    for d in lt.source_doc_ids
                    if d in live_doc_ids
                    and d != removed_doc_id
                    and (d in obs_link_docs or d in live_linkml_doc_ids)
                ]
                new_lt_docs = _merge_unique(
                    _merge_unique(kept_prev_docs, linkml_lt_docs), obs_link_docs
                )
                inferred_doms = set()
                if linkml_lt_docs:
                    inferred_doms.update(set(lt.domain_api_names) & surviving_domain_names)
                for d_id in new_lt_docs:
                    inferred_doms.update(domains_by_doc.get(d_id, set()))
                if not inferred_doms:
                    for lk in rel_links:
                        for ep_id in (lk.source_entity_id, lk.target_entity_id):
                            ep = ent_by_id.get(ep_id)
                            if ep:
                                for d_id in ep.source_doc_ids:
                                    inferred_doms.update(domains_by_doc.get(d_id, set()))
                new_lt_doms = sorted(inferred_doms & surviving_domain_names)
                if (
                    src_types != lt.source_object_types
                    or tgt_types != lt.target_object_types
                    or statuses != lt.allowed_statuses
                    or card != lt.cardinality
                    or new_lt_doms != lt.domain_api_names
                    or new_lt_docs != lt.source_doc_ids
                ):
                    self.graph_store.upsert_link_type(
                        lt.model_copy(
                            update={
                                "source_object_types": src_types,
                                "target_object_types": tgt_types,
                                "cardinality": card,
                                "allowed_statuses": statuses,
                                "domain_api_names": new_lt_doms,
                                "source_doc_ids": new_lt_docs,
                                "version": lt.version + 1,
                            }
                        )
                    )
                    updated_link_types.append(lt.api_name)
                surviving_link_types.add(lt.api_name)
                for d_id in linkml_lt_docs:
                    linkml_ltypes_by_doc.setdefault(d_id, set()).add(lt.api_name)
            else:
                surviving_link_types.add(lt.api_name)
                for d_id in linkml_lt_docs:
                    linkml_ltypes_by_doc.setdefault(d_id, set()).add(lt.api_name)
                new_lt_docs = [
                    d for d in lt.source_doc_ids if d in live_doc_ids and d != removed_doc_id
                ]
                new_lt_doms = [d for d in lt.domain_api_names if d in surviving_domain_names]
                if new_lt_docs != lt.source_doc_ids or new_lt_doms != lt.domain_api_names:
                    self.graph_store.upsert_link_type(
                        lt.model_copy(
                            update={
                                "source_doc_ids": new_lt_docs,
                                "domain_api_names": new_lt_doms,
                                "version": lt.version + 1,
                            }
                        )
                    )
                    updated_link_types.append(lt.api_name)

        # 3. Reconcile OntologyTypes and prune dead non-seed PropertySpec slots
        seed_types, seed_props_by_type, seed_rels_by_type = _get_seed_type_specs()
        entities_by_type: dict[str, list[EntityInstance]] = {}
        ent_by_norm: dict[str, EntityInstance] = {}
        for ent in all_entities:
            otype_name = ent.entity_type.strip() or "Concept"
            entities_by_type.setdefault(otype_name, []).append(ent)
            ent_by_norm[normalize_entity_name(ent.name)] = ent
            ent_by_norm[normalize_entity_name(fold_cjk_variants(ent.name))] = ent

        facts_by_entity: dict[str, list[Any]] = {}
        for f in all_facts:
            facts_by_entity.setdefault(f.entity_id, []).append(f)

        live_out_rels_by_type: dict[str, set[str]] = {}
        for lk in all_links:
            src_ent = ent_by_id.get(lk.source_entity_id)
            if src_ent:
                rel_name = lk.relation_type.strip().upper() or "RELATES_TO"
                live_out_rels_by_type.setdefault(src_ent.entity_type, set()).add(rel_name)

        constraints_by_type_prop: dict[tuple[str, str], list[OntologyConstraint]] = {}
        for con in all_constraints:
            target_cls = self._resolve_object_type_for_constraint(
                con, ent_by_norm, entities_by_type
            )
            prop_key = (con.target_property or "").strip()
            if target_cls and _is_meaningful_property_name(prop_key):
                folded_prop = normalize_entity_name(fold_cjk_variants(prop_key))
                constraints_by_type_prop.setdefault((target_cls, folded_prop), []).append(con)

        surviving_object_types: set[str] = set()
        linkml_otypes_by_doc: dict[str, set[str]] = {}
        for otype in self.graph_store.list_types():
            cls_entities = entities_by_type.get(otype.name, [])
            linkml_otype_docs = [d for d in otype.source_doc_ids if d in live_linkml_doc_ids]
            obs_otype_docs = [
                d
                for ent in cls_entities
                for d in ent.source_doc_ids
                if d in live_doc_ids and d != removed_doc_id
            ]
            new_otype_docs = _merge_unique(linkml_otype_docs, obs_otype_docs)
            inferred_otype_doms = {
                dom_name
                for d_id in new_otype_docs
                for dom_name in domains_by_doc.get(d_id, set())
                if dom_name in surviving_domain_names
            }
            if linkml_otype_docs:
                inferred_otype_doms.update(
                    d for d in otype.domain_api_names if d in surviving_domain_names
                )
            new_otype_doms = sorted(inferred_otype_doms)

            if otype.locked:
                surviving_object_types.add(otype.name)
                for d_id in linkml_otype_docs:
                    linkml_otypes_by_doc.setdefault(d_id, set()).add(otype.name)
                locked_docs = [
                    d for d in otype.source_doc_ids if d in live_doc_ids and d != removed_doc_id
                ]
                locked_doms = [d for d in otype.domain_api_names if d in surviving_domain_names]
                if locked_docs != otype.source_doc_ids or locked_doms != otype.domain_api_names:
                    self.graph_store.upsert_type(
                        otype.model_copy(
                            update={
                                "source_doc_ids": locked_docs,
                                "domain_api_names": locked_doms,
                                "version": otype.version + 1,
                            }
                        )
                    )
                    updated_object_types.append(otype.name)
                continue

            if otype.name not in seed_types and not cls_entities and not new_otype_docs:
                self._delete_ontology_type(otype.name)
                pruned_object_types.append(otype.name)
                continue

            surviving_object_types.add(otype.name)
            for d_id in linkml_otype_docs:
                linkml_otypes_by_doc.setdefault(d_id, set()).add(otype.name)

            live_vals_by_folded: dict[str, list[str]] = {}
            live_raw_by_folded: dict[str, str] = {}
            for ent in cls_entities:
                ent_facts = facts_by_entity.get(ent.id, [])
                covered_folded: set[str] = set()
                for fact in ent_facts:
                    raw_fk = fact.property_key.strip()
                    if not _is_meaningful_property_name(raw_fk):
                        continue
                    fn = normalize_entity_name(fold_cjk_variants(raw_fk))
                    if not fn:
                        continue
                    covered_folded.add(fn)
                    live_raw_by_folded.setdefault(fn, raw_fk)
                    live_vals_by_folded.setdefault(fn, []).append(
                        fact.text_value if fact.text_value != "" else str(fact.value)
                    )
                for k, v in (ent.properties or {}).items():
                    raw_k = str(k).strip()
                    if not _is_meaningful_property_name(raw_k):
                        continue
                    fn = normalize_entity_name(fold_cjk_variants(raw_k))
                    if fn and fn not in covered_folded:
                        live_raw_by_folded.setdefault(fn, raw_k)
                        live_vals_by_folded.setdefault(fn, []).append(str(v))

            seed_prop_norms = seed_props_by_type.get(otype.name, set())
            kept_props: list[PropertySpec] = []
            seen_folded: set[str] = set()
            removed_slots: list[str] = []
            props_mutated = False

            for p in otype.properties:
                p_norm = normalize_entity_name(p.name)
                p_folded = normalize_entity_name(fold_cjk_variants(p.name))
                vals = live_vals_by_folded.get(p_folded)
                is_seed_slot = (p_norm in seed_prop_norms) or (p_folded in seed_prop_norms)
                if vals:
                    seen_folded.add(p_folded)
                    inferred_range, ucum, display_unit = _infer_slot_range_and_unit(vals)
                    unit_str = ucum or display_unit or p.unit or ""
                    cons = constraints_by_type_prop.get((otype.name, p_folded), [])
                    min_v, max_v, enum_vals, req = self._extract_bounds(cons)
                    if linkml_otype_docs:
                        min_v = min_v if min_v is not None else p.min_value
                        max_v = max_v if max_v is not None else p.max_value
                        enum_vals = _merge_unique(p.enum_values, enum_vals)
                        req = p.required or req
                    new_vtype = (
                        inferred_range
                        if p.value_type == "string" and inferred_range != "string"
                        else p.value_type
                    )
                    new_spec = p.model_copy(
                        update={
                            "value_type": new_vtype,
                            "unit": unit_str,
                            "min_value": min_v,
                            "max_value": max_v,
                            "enum_values": enum_vals,
                            "required": req,
                            "observed_count": len(vals),
                        }
                    )
                    if new_spec != p:
                        props_mutated = True
                    kept_props.append(new_spec)
                elif linkml_otype_docs:
                    seen_folded.add(p_folded)
                    preserved_spec = (
                        p.model_copy(update={"observed_count": 0})
                        if p.observed_count != 0
                        else p
                    )
                    if preserved_spec != p:
                        props_mutated = True
                    kept_props.append(preserved_spec)
                elif is_seed_slot:
                    seen_folded.add(p_folded)
                    reset_spec = p.model_copy(
                        update={
                            "min_value": None,
                            "max_value": None,
                            "enum_values": [],
                            "observed_count": 0,
                        }
                    )
                    if reset_spec != p:
                        props_mutated = True
                    kept_props.append(reset_spec)
                else:
                    removed_slots.append(p.name)
                    props_mutated = True

            for fn, vals in live_vals_by_folded.items():
                if fn in seen_folded:
                    continue
                raw_k = live_raw_by_folded[fn]
                inferred_range, ucum, display_unit = _infer_slot_range_and_unit(vals)
                unit_str = ucum or display_unit or ""
                cons = constraints_by_type_prop.get((otype.name, fn), [])
                min_v, max_v, enum_vals, req = self._extract_bounds(cons)
                kept_props.append(
                    PropertySpec(
                        name=raw_k,
                        value_type=inferred_range,
                        description="由存续实体动态同步的属性",
                        required=req,
                        unit=unit_str,
                        min_value=min_v,
                        max_value=max_v,
                        enum_values=enum_vals,
                        observed_count=len(vals),
                    )
                )
                props_mutated = True

            if removed_slots:
                pruned_properties[otype.name] = removed_slots

            if props_mutated:
                kept_props = sorted(kept_props, key=lambda sp: sp.name.lower())

            base_rels = seed_rels_by_type.get(otype.name, set())
            live_rels = live_out_rels_by_type.get(otype.name, set()) & surviving_link_types
            linkml_rels = (
                set(otype.allowed_relations) & surviving_link_types
                if linkml_otype_docs
                else set()
            )
            unchanged_seed_rels = (
                otype.name in seed_types
                and not linkml_rels
                and live_rels.issubset(base_rels)
                and set(otype.allowed_relations) == base_rels
            )
            if unchanged_seed_rels:
                new_rels = list(otype.allowed_relations)
            else:
                new_rels = sorted(base_rels | live_rels | linkml_rels)

            if (
                props_mutated
                or new_rels != otype.allowed_relations
                or new_otype_doms != otype.domain_api_names
                or new_otype_docs != otype.source_doc_ids
            ):
                self.graph_store.upsert_type(
                    otype.model_copy(
                        update={
                            "properties": kept_props,
                            "allowed_relations": new_rels,
                            "domain_api_names": new_otype_doms,
                            "source_doc_ids": new_otype_docs,
                            "version": otype.version + 1,
                        }
                    )
                )
                updated_object_types.append(otype.name)

        # 4. Refresh surviving BusinessDomains' object_types and link_types
        for api_name, (dom, surviving_dom_docs) in surviving_domains_map.items():
            if not dom.locked:
                dom_doc_set = set(surviving_dom_docs)
                dom_entities = [
                    e for e in all_entities if dom_doc_set.intersection(e.source_doc_ids)
                ]
                dom_ent_ids = {e.id for e in dom_entities}
                dom_linkml_otypes = {
                    ot_name
                    for d_id in dom_doc_set
                    for ot_name in linkml_otypes_by_doc.get(d_id, set())
                }
                dom_linkml_ltypes = {
                    lt_name
                    for d_id in dom_doc_set
                    for lt_name in linkml_ltypes_by_doc.get(d_id, set())
                }
                live_dom_otypes = sorted(
                    (
                        {(e.entity_type.strip() or "Concept") for e in dom_entities}
                        | dom_linkml_otypes
                    )
                    & surviving_object_types
                )
                live_dom_ltypes = sorted(
                    (
                        {
                            (lk.relation_type.strip().upper() or "RELATES_TO")
                            for lk in all_links
                            if (lk.source_doc_id in dom_doc_set)
                            or (
                                not lk.source_doc_id
                                and lk.source_entity_id in dom_ent_ids
                                and lk.target_entity_id in dom_ent_ids
                            )
                        }
                        | dom_linkml_ltypes
                    )
                    & surviving_link_types
                )
                if (
                    surviving_dom_docs != dom.source_doc_ids
                    or live_dom_otypes != dom.object_types
                    or live_dom_ltypes != dom.link_types
                ):
                    self.graph_store.upsert_domain(
                        dom.model_copy(
                            update={
                                "source_doc_ids": surviving_dom_docs,
                                "object_types": live_dom_otypes,
                                "link_types": live_dom_ltypes,
                                "version": dom.version + 1,
                            }
                        )
                    )
                    updated_domains.append(api_name)
            else:
                if surviving_dom_docs != dom.source_doc_ids:
                    self.graph_store.upsert_domain(
                        dom.model_copy(
                            update={
                                "source_doc_ids": surviving_dom_docs,
                                "version": dom.version + 1,
                            }
                        )
                    )
                    updated_domains.append(api_name)

        any_changed = bool(
            removed_domains
            or updated_domains
            or pruned_link_types
            or updated_link_types
            or pruned_object_types
            or updated_object_types
        )
        if any_changed and bump_revision:
            rev = self.graph_store.bump_ontology_revision()
            if trigger not in {"delete", "update", "rebuild"}:
                pruned_slot_total = sum(len(v) for v in pruned_properties.values())
                self.graph_store.record_evolution_event(
                    OntologyEvolutionEvent(
                        id=str(uuid.uuid4()),
                        schema_version=rev,
                        trigger=trigger,
                        event_type="schema_pruned",
                        target_api_name="*",
                        summary=(
                            f"动态本体裁剪完成：清理空域 {len(removed_domains)} 个，"
                            f"对象类型 {len(pruned_object_types)} 个，"
                            f"关系类型 {len(pruned_link_types)} 个，"
                            f"废弃属性槽 {pruned_slot_total} 个。"
                        ),
                        diff={
                            "removed_domains": removed_domains,
                            "pruned_object_types": pruned_object_types,
                            "pruned_link_types": pruned_link_types,
                            "pruned_properties": pruned_properties,
                        },
                    )
                )

        return {
            "changed": any_changed,
            "removed_domains": removed_domains,
            "updated_domains": updated_domains,
            "pruned_object_types": pruned_object_types,
            "updated_object_types": updated_object_types,
            "pruned_properties": pruned_properties,
            "pruned_link_types": pruned_link_types,
            "updated_link_types": updated_link_types,
            "ontology_revision": self.graph_store.get_ontology_revision(),
        }

    def on_document_deleted(self, doc_id: str, doc_title: str = "") -> dict[str, Any]:
        """Reconcile domains, ObjectTypes, property slots, and LinkTypes after doc deletion."""
        affected_domains = [
            dom.api_name
            for dom in self.graph_store.list_domains()
            if doc_id in dom.source_doc_ids
        ]
        reconciled = self.reconcile_pruned_schemas(
            removed_doc_id=doc_id,
            trigger="delete",
            bump_revision=False,
        )
        removed_domains = reconciled["removed_domains"]

        if affected_domains or reconciled["changed"]:
            rev = self.graph_store.bump_ontology_revision()
            pruned_slot_count = sum(len(v) for v in reconciled["pruned_properties"].values())
            self.graph_store.record_evolution_event(
                OntologyEvolutionEvent(
                    id=str(uuid.uuid4()),
                    schema_version=rev,
                    trigger="delete",
                    document_id=doc_id,
                    document_title=doc_title,
                    domain_api_name=affected_domains[0] if affected_domains else "",
                    event_type="document_detached",
                    target_api_name=doc_id,
                    summary=(
                        f"文档《{doc_title or doc_id}》已移除，同步更新 "
                        f"{len(affected_domains)} 个业务域（清理空域 {len(removed_domains)} 个，"
                        f"裁剪属性槽 {pruned_slot_count} 个）。"
                    ),
                    diff={
                        "affected_domains": affected_domains,
                        "removed_domains": removed_domains,
                        "pruned_object_types": reconciled["pruned_object_types"],
                        "pruned_properties": reconciled["pruned_properties"],
                        "pruned_link_types": reconciled["pruned_link_types"],
                    },
                )
            )
        return {
            "affected_domains": affected_domains,
            "removed_domains": removed_domains,
            "pruned_object_types": reconciled["pruned_object_types"],
            "pruned_properties": reconciled["pruned_properties"],
            "pruned_link_types": reconciled["pruned_link_types"],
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
        if display_name is not None and not display_name.strip():
            raise ValueError("Domain display_name must not be empty.")
        field_updates: dict[str, Any] = {}
        if display_name is not None:
            cleaned_display = display_name.strip()
            if cleaned_display != existing.display_name:
                field_updates["display_name"] = cleaned_display
        if description is not None:
            cleaned_desc = description.strip()
            if cleaned_desc != existing.description:
                field_updates["description"] = cleaned_desc
        if keywords is not None:
            cleaned_keywords = [k.strip() for k in keywords if k.strip()]
            if cleaned_keywords != existing.keywords:
                field_updates["keywords"] = cleaned_keywords
        if locked is not None and locked != existing.locked:
            field_updates["locked"] = locked
        if not field_updates:
            return existing
        updates: dict[str, Any] = {"version": existing.version + 1, **field_updates}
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

        # 重写 Interface、ValueType、ActionType、Function 的业务域归属
        for iface in self.graph_store.list_interfaces():
            if source_api_name in iface.domain_api_names or iface.domain == source_api_name:
                rewritten = sorted(
                    _merge_unique(
                        [d for d in iface.domain_api_names if d != source_api_name],
                        [target_api_name],
                    )
                )
                self.graph_store.upsert_interface(
                    iface.model_copy(
                        update={
                            "domain": (
                                target_api_name
                                if iface.domain == source_api_name
                                else iface.domain
                            ),
                            "domain_api_names": rewritten,
                            "version": iface.version + 1,
                        }
                    )
                )
        for vt in self.graph_store.list_value_types():
            if source_api_name in vt.domain_api_names or vt.domain == source_api_name:
                rewritten = sorted(
                    _merge_unique(
                        [d for d in vt.domain_api_names if d != source_api_name],
                        [target_api_name],
                    )
                )
                self.graph_store.upsert_value_type(
                    vt.model_copy(
                        update={
                            "domain": (
                                target_api_name if vt.domain == source_api_name else vt.domain
                            ),
                            "domain_api_names": rewritten,
                            "version": vt.version + 1,
                        }
                    )
                )
        for act in self.graph_store.list_action_types():
            if source_api_name in act.domain_api_names:
                rewritten = sorted(
                    _merge_unique(
                        [d for d in act.domain_api_names if d != source_api_name],
                        [target_api_name],
                    )
                )
                self.graph_store.upsert_action_type(
                    act.model_copy(
                        update={"domain_api_names": rewritten, "version": act.version + 1}
                    )
                )
        for fn in self.graph_store.list_functions():
            if source_api_name in fn.domain_api_names:
                rewritten = sorted(
                    _merge_unique(
                        [d for d in fn.domain_api_names if d != source_api_name],
                        [target_api_name],
                    )
                )
                self.graph_store.upsert_function(
                    fn.model_copy(
                        update={"domain_api_names": rewritten, "version": fn.version + 1}
                    )
                )

        # 重挂源业务域的上下级与横向域关系（在删除源域触发级联删除前迁移）
        tgt_ancestors = set(
            self.graph_store.get_domain_ancestors(target_api_name, include_self=True)
        )
        tgt_descendants = self.graph_store.get_domain_descendants(
            target_api_name, include_self=True
        )
        for dl in self.graph_store.list_domain_links(domain_api_name=source_api_name):
            new_src = (
                target_api_name
                if dl.source_domain_api_name == source_api_name
                else dl.source_domain_api_name
            )
            new_tgt = (
                target_api_name
                if dl.target_domain_api_name == source_api_name
                else dl.target_domain_api_name
            )
            if not new_src or not new_tgt or new_src == new_tgt:
                continue
            # 防止重挂 SUB_DOMAIN_OF 引入环
            if dl.relation_type == "SUB_DOMAIN_OF":
                if new_src == target_api_name and new_tgt in tgt_descendants:
                    continue
                if new_tgt == target_api_name and new_src in tgt_ancestors:
                    continue
            self.graph_store.upsert_domain_link(
                DomainLink(
                    source_domain_api_name=new_src,
                    relation_type=dl.relation_type,
                    target_domain_api_name=new_tgt,
                    description=dl.description,
                    source_doc_ids=list(dl.source_doc_ids),
                )
            )

        # 重挂原属于源域的子域与层级路径
        all_doms = self.graph_store.list_domains()
        dom_display_by_api = {d.api_name: d.display_name for d in all_doms}
        dom_display_by_api[target_api_name] = merged.display_name
        tgt_path_prefix = list(merged.path_api_names or [target_api_name])
        for dom in all_doms:
            if dom.api_name in {source_api_name, target_api_name}:
                continue
            parent_changed = dom.parent_api_name == source_api_name
            path_changed = source_api_name in dom.path_api_names
            if not parent_changed and not path_changed:
                continue
            new_parent = target_api_name if parent_changed else dom.parent_api_name
            if new_parent == dom.api_name or new_parent in self.graph_store.get_domain_descendants(
                dom.api_name, include_self=True
            ):
                new_parent = ""
            if path_changed:
                idx = dom.path_api_names.index(source_api_name)
                tail = [p for p in dom.path_api_names[idx + 1 :] if p != target_api_name]
                new_path = _merge_unique(tgt_path_prefix, tail)
            else:
                new_path = _merge_unique(tgt_path_prefix, [dom.api_name])
            new_hpath = "-".join(dom_display_by_api.get(p, p) for p in new_path)
            self.graph_store.upsert_domain(
                dom.model_copy(
                    update={
                        "parent_api_name": new_parent,
                        "path_api_names": new_path,
                        "hierarchy_path": new_hpath,
                        "level": max(0, len(new_path) - 1),
                        "version": dom.version + 1,
                    }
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
        linkml_doc_ids = {
            pkg["document_id"] for pkg in self.graph_store.db.list_document_linkml_packages()
        }

        llm_available = _has_real_llm(self.llm)
        llm_used_any = False
        llm_errors: list[str] = []
        evolved_docs = 0
        for doc in documents:
            if doc.id in linkml_doc_ids:
                # Preserve LinkML-declared domains, ObjectTypes, LinkTypes, rules & constraints
                continue
            doc_entities = [e for e in all_entities if doc.id in e.source_doc_ids]
            doc_ent_ids = {e.id for e in doc_entities}
            doc_links = [
                lk
                for lk in all_links
                if (lk.source_doc_id == doc.id)
                or (
                    not lk.source_doc_id
                    and lk.source_entity_id in doc_ent_ids
                    and lk.target_entity_id in doc_ent_ids
                )
            ]
            doc_rules = [r for r in all_rules if r.document_id == doc.id]
            doc_constraints = [c for c in all_constraints if c.document_id == doc.id]
            extraction = ExtractionResult(
                entities=doc_entities,
                links=doc_links,
                rules=doc_rules,
                constraints=doc_constraints,
            )
            self.last_llm_domains_used = False
            self.last_llm_error = None
            self.evolve_for_document(doc, extraction, trigger="rebuild", use_llm=use_llm)
            if self.last_llm_domains_used:
                llm_used_any = True
            if self.last_llm_error:
                llm_errors.append(self.last_llm_error)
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

        self.reconcile_pruned_schemas(trigger="rebuild", bump_revision=False)

        first_error = llm_errors[0] if llm_errors else None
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
                    f"{len(self.graph_store.list_link_types())} 个关系类型"
                    f"（{'LLM 语义分析' if llm_used_any else '离线启发式'}）。"
                ),
                diff={
                    "documents": evolved_docs,
                    "domains": len(self.graph_store.list_domains()),
                    "object_types": len(self.graph_store.list_types()),
                    "link_types": len(self.graph_store.list_link_types()),
                    "llm_available": llm_available,
                    "llm_used": llm_used_any,
                    "llm_error": first_error,
                },
            )
        )
        return {
            "ontology_revision": rev,
            "documents_processed": evolved_docs,
            "domains": len(self.graph_store.list_domains()),
            "object_types": len(self.graph_store.list_types()),
            "link_types": len(self.graph_store.list_link_types()),
            "llm_available": llm_available,
            "llm_used": llm_used_any,
            "llm_error": first_error,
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
