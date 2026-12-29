"""Unit tests for multi-tier cross-document entity resolution and merge governance."""

from __future__ import annotations

import pytest

from doc_tor.models.ontology import EntityInstance
from doc_tor.ontology.resolution import (
    TRADITIONAL_TO_SIMPLIFIED_COUNT,
    are_types_compatible,
    canonicalize_entity_key,
    character_ngram_similarity,
    cosine_similarity,
    entity_stem_keys,
    fold_cjk_variants,
    has_numeric_period_conflict,
    preferred_entity_type,
    resolve_matching_entity,
    suggest_duplicate_entities,
)


def _ent(
    entity_id: str,
    name: str,
    entity_type: str = "Concept",
    *,
    aliases: list[str] | None = None,
    doc_ids: list[str] | None = None,
    props: dict[str, str] | None = None,
    scope: str = "global",
) -> EntityInstance:
    return EntityInstance(
        id=entity_id,
        name=name,
        entity_type=entity_type,
        scope=scope,
        aliases=list(aliases or []),
        properties=dict(props or {}),
        source_doc_ids=list(doc_ids or []),
    )


def test_fold_cjk_variants_table_coverage_and_determinism() -> None:
    assert TRADITIONAL_TO_SIMPLIFIED_COUNT >= 350

    expected_pairs = {
        "滙": "汇",
        "匯": "汇",
        "豐": "丰",
        "銀": "银",
        "業": "业",
        "條": "条",
        "賬": "账",
        "帳": "账",
        "報": "报",
        "財": "财",
        "務": "务",
        "機": "机",
        "構": "构",
        "處": "处",
        "置": "置",
        "證": "证",
        "監": "监",
        "管": "管",
        "會": "会",
        "資": "资",
        "產": "产",
        "負": "负",
        "債": "债",
        "東": "东",
        "佔": "占",
        "潤": "润",
        "淨": "净",
        "額": "额",
        "風": "风",
        "險": "险",
        "緩": "缓",
        "衝": "冲",
        "槓": "杠",
        "桿": "杆",
        "穩": "稳",
        "動": "动",
        "覆": "覆",
        "蓋": "盖",
        "虧": "亏",
        "損": "损",
        "總": "总",
        "體": "体",
        "實": "实",
        "際": "际",
        "遲": "迟",
        "斷": "断",
        "庫": "库",
        "網": "网",
        "關": "关",
        "規": "规",
        "範": "范",
        "協": "协",
        "議": "议",
        "據": "据",
        "數": "数",
        "國": "国",
        "準": "准",
        "則": "则",
        "貸": "贷",
        "款": "款",
        "撥": "拨",
        "備": "备",
        "權": "权",
        "益": "益",
        "股": "股",
        "價": "价",
        "值": "值",
        "長": "长",
        "開": "开",
        "發": "发",
        "運": "运",
        "營": "营",
        "維": "维",
        "護": "护",
        "連": "连",
        "接": "接",
        "點": "点",
        "線": "线",
        "級": "级",
        "類": "类",
        "項": "项",
        "專": "专",
        "門": "门",
        "亞": "亚",
        "洲": "洲",
        "澳": "澳",
        "歐": "欧",
        "灣": "湾",
        "區": "区",
        "滬": "沪",
        "粵": "粤",
        "港": "港",
    }
    for trad, simp in expected_pairs.items():
        assert fold_cjk_variants(trad) == simp, f"Expected {trad!r} -> {simp!r}"

    sample = "香港上海滙豐銀行有限公司：流動性覆蓋比率、最低槓桿比率規定及除稅前利潤"
    folded = fold_cjk_variants(sample)
    assert folded == "香港上海汇丰银行有限公司:流动性覆盖比率、最低杠杆比率规定及除税前利润"
    # Idempotence
    assert fold_cjk_variants(folded) == folded


def test_canonicalize_entity_key_pdf_whitespace_and_brackets() -> None:
    # PDF internal whitespace layout glitches + Traditional/Simplified folding
    k1 = canonicalize_entity_key("2025年報及 賬目")
    k2 = canonicalize_entity_key("2025年報及賬目")
    k3 = canonicalize_entity_key("2025年报及账目")
    k4 = canonicalize_entity_key("  2025 年報 及\u3000帳目\u200b ")
    assert k1 == k2 == k3 == k4 == "2025年报及账目"

    # Surrounding quotes/guillemets stripped while internal balanced brackets are preserved
    assert canonicalize_entity_key("《銀行業（資本）規則》") == "银行业(资本)规则"
    assert canonicalize_entity_key("「银行业 ( 资本 ) 规则」") == "银行业(资本)规则"
    assert canonicalize_entity_key("香港上海滙豐銀行（中國）") == "香港上海汇丰银行(中国)"
    assert canonicalize_entity_key("【訂單服務】") == "订单服务"
    assert canonicalize_entity_key('"CET1 比率(%)"') == "cet1比率(%)"

    # English word spacing is preserved while CJK-adjacent spaces collapse
    assert canonicalize_entity_key("Q3   2026  Pillar 3") == "q3 2026 pillar 3"
    assert canonicalize_entity_key("Q3 2026 Pillar 3 監管披露") == "q3 2026 pillar 3监管披露"


def test_entity_stem_keys_hsbc_and_corporate_suffixes() -> None:
    hsbc_trad = entity_stem_keys("香港上海滙豐銀行有限公司")
    hsbc_simp = entity_stem_keys("香港上海汇丰银行")
    hsbc_en = entity_stem_keys("The Hongkong and Shanghai Banking Corporation Limited")
    hsbc_hbap = entity_stem_keys("HBAP")
    hsbc_hk = entity_stem_keys("HSBC HK")

    assert "香港上海汇丰银行" in hsbc_trad
    assert "香港上海汇丰银行" in hsbc_simp
    assert hsbc_trad & hsbc_simp
    assert hsbc_trad & hsbc_en
    assert hsbc_trad & hsbc_hbap
    assert hsbc_trad & hsbc_hk

    # HSBC Holdings plc (汇丰控股) MUST stay distinct from HBAP (香港上海汇丰银行)
    holdings_keys = entity_stem_keys("滙豐控股有限公司")
    assert "汇丰控股" in holdings_keys
    assert not (holdings_keys & hsbc_trad)

    # Conservative length guard: short 2-CJK-char stem is NOT produced by stripping 集团
    short_group = entity_stem_keys("滙豐集團")
    assert "汇丰集团" in short_group
    assert "汇丰" not in short_group

    # Long >= 4 CJK char stem IS produced
    long_group = entity_stem_keys("阿里巴巴集團有限公司")
    assert "阿里巴巴" in long_group

    # Standard code spacing normalization
    assert entity_stem_keys("HKFRS 18") & entity_stem_keys("HKFRS18")
    assert not (entity_stem_keys("HKFRS 18") & entity_stem_keys("HKFRS 17"))


@pytest.mark.parametrize(
    "domain_type",
    [
        "Organization",
        "Regulation",
        "Service",
        "DataStore",
        "Technology",
        "FinancialReport",
        "Product",
        "Person",
        "Event",
        "Claim",
    ],
)
def test_type_compatibility_and_concept_promotion(domain_type: str) -> None:
    assert are_types_compatible("Concept", domain_type)
    assert are_types_compatible(domain_type, "Concept")
    assert preferred_entity_type("Concept", domain_type) == domain_type
    assert preferred_entity_type(domain_type, "Concept") == domain_type


def test_technology_subtype_promotion_and_incompatible_concrete_types() -> None:
    # Technology <-> Service / DataStore upgrades to concrete subtype
    assert are_types_compatible("Technology", "Service")
    assert are_types_compatible("Service", "Technology")
    assert preferred_entity_type("Technology", "Service") == "Service"
    assert preferred_entity_type("Service", "Technology") == "Service"

    assert are_types_compatible("Technology", "DataStore")
    assert preferred_entity_type("Technology", "DataStore") == "DataStore"
    assert preferred_entity_type("DataStore", "Technology") == "DataStore"

    # Incompatible concrete types never merge
    assert not are_types_compatible("Person", "Regulation")
    assert not are_types_compatible("Organization", "DataStore")
    assert not are_types_compatible("Service", "DataStore")
    assert not are_types_compatible("Organization", "FinancialReport")
    assert not are_types_compatible("Product", "Event")


def test_resolve_matching_entity_tiers_1_2_3_and_type_preference() -> None:
    # Tier 1: Exact canonical key match prefers exact type over wildcard Concept
    cand_concept = _ent("c-concept", "2025年報及賬目", "Concept")
    cand_report = _ent("c-report", "2025年报及账目", "FinancialReport")
    incoming_pdf = _ent("in-1", "2025年報及 賬目", "FinancialReport")
    matched = resolve_matching_entity(incoming_pdf, [cand_concept, cand_report])
    assert matched is not None
    assert matched.id == "c-report"

    # Tier 1 with Concept promotion when only Concept exists
    incoming_reg = _ent("in-reg", "《銀行業（資本）規則》", "Regulation")
    cand_reg_concept = _ent("c-reg", "银行业(资本)规则", "Concept")
    matched_reg = resolve_matching_entity(incoming_reg, [cand_reg_concept])
    assert matched_reg is not None
    assert matched_reg.id == "c-reg"
    assert preferred_entity_type(matched_reg.entity_type, incoming_reg.entity_type) == "Regulation"

    # Tier 2: Traditional/Simplified HSBC corporate stem & acronym matching
    hsbc_org = _ent("hsbc-1", "香港上海滙豐銀行有限公司", "Organization")
    incoming_simp = _ent("in-hsbc", "香港上海汇丰银行", "Organization")
    incoming_hbap = _ent("in-hbap", "HBAP", "Concept")
    assert resolve_matching_entity(incoming_simp, [hsbc_org]) == hsbc_org
    assert resolve_matching_entity(incoming_hbap, [hsbc_org]) == hsbc_org

    # Tier 3: Character 2-gram/3-gram Dice fuzzy matching (>= 0.88) for names >= 5 chars
    dept_cand = _ent("dept-1", "香港上海滙豐銀行國際業務部", "Organization")
    dept_in = _ent("dept-in", "香港上海汇丰银行国际业务部门", "Organization")
    assert character_ngram_similarity(dept_cand.name, dept_in.name) >= 0.88
    assert resolve_matching_entity(dept_in, [dept_cand]) == dept_cand


@pytest.mark.parametrize(
    ("name_a", "name_b"),
    [
        ("2025年中期報告", "2026年中期報告"),
        ("2025年報", "2026年報"),
        ("2025年年度報告", "2025年中期報告"),
        ("2025年上半年業績報告", "2025年下半年業績報告"),
        ("Q2 2026 Pillar 3", "Q3 2026 Pillar 3"),
        ("Q2 2026 Pillar 3", "Q3 2026 Pillar 2"),
        ("Q3 2026 Pillar 3", "2026 Pillar 3"),
        ("OrderService v1", "OrderService v2"),
        ("OrderService v2.1", "OrderService v2.2"),
        ("Tier 1 Capital Buffer", "Tier 2 Capital Buffer"),
        ("第一支柱資本規定", "第三支柱資本規定"),
        ("普通股權一級資本", "二級資本"),
        ("Basel II Capital Accord", "Basel III Capital Accord"),
        ("HKFRS 17", "HKFRS 18"),
    ],
)
def test_numeric_and_period_non_collision_guard(name_a: str, name_b: str) -> None:
    assert has_numeric_period_conflict(name_a, name_b)

    cand = _ent("cand-1", name_a, "FinancialReport")
    incoming = _ent("in-1", name_b, "FinancialReport")

    # Even with permissive fuzzy_threshold and near-identical 0.999 cosine vectors, MUST NOT merge!
    near_identical_vecs = {
        "cand-1": [0.8, 0.6, 0.0, 0.1],
    }
    in_vec = [0.8001, 0.5999, 0.0, 0.1]
    assert cosine_similarity(near_identical_vecs["cand-1"], in_vec) > 0.99

    matched = resolve_matching_entity(
        incoming,
        [cand],
        incoming_vector=in_vec,
        candidate_vectors=near_identical_vecs,
        fuzzy_threshold=0.70,
        vector_threshold=0.80,
    )
    assert matched is None


def test_tier4_vector_similarity_matching_and_guards() -> None:
    # Bilingual regulatory concepts with matching period/numbers resolve via Tier 4 vectors
    cand_zh = _ent("p3-zh", "2026年第二季度第三支柱監管披露", "FinancialReport")
    incoming_en = _ent("p3-en", "Q2 2026 Pillar 3 Regulatory Disclosure", "FinancialReport")
    assert not has_numeric_period_conflict(cand_zh.name, incoming_en.name)

    vecs = {"p3-zh": [0.70, 0.70, 0.14, 0.0]}
    in_vec = [0.69, 0.71, 0.14, 0.01]
    assert cosine_similarity(vecs["p3-zh"], in_vec) >= 0.99

    matched = resolve_matching_entity(
        incoming_en,
        [cand_zh],
        incoming_vector=in_vec,
        candidate_vectors=vecs,
    )
    assert matched == cand_zh

    # Incompatible concrete types (Organization vs DataStore) are blocked even with identical vector
    org_cand = _ent("org-1", "Redis Labs", "Organization")
    ds_in = _ent("ds-1", "Redis Cluster", "DataStore")
    assert (
        resolve_matching_entity(
            ds_in,
            [org_cand],
            incoming_vector=[1.0, 0.0, 0.0],
            candidate_vectors={"org-1": [1.0, 0.0, 0.0]},
        )
        is None
    )

    # Antonym pairs (应收账款 vs 应付账款) are blocked even with >0.99 vector similarity
    ar_cand = _ent("ar-1", "應收賬款周轉指標", "Concept")
    ap_in = _ent("ap-1", "應付賬款周轉指標", "Concept")
    assert (
        resolve_matching_entity(
            ap_in,
            [ar_cand],
            incoming_vector=[0.9, 0.4, 0.1],
            candidate_vectors={"ar-1": [0.9, 0.4, 0.1]},
        )
        is None
    )


def test_suggest_duplicate_entities_ranking_promotion_and_guards() -> None:
    entities = [
        # Pair 1: Traditional/Simplified HSBC corporate stem match
        _ent(
            "hsbc-formal",
            "香港上海滙豐銀行有限公司",
            "Organization",
            doc_ids=["doc-1", "doc-2"],
            props={"cet1_ratio": "17.0%"},
        ),
        _ent("hsbc-short", "香港上海汇丰银行", "Concept", doc_ids=["doc-3"]),
        # Pair 2: PDF internal whitespace match + Concept -> FinancialReport promotion
        _ent("rep-2025-a", "2025年報及 賬目", "Concept", doc_ids=["doc-1"]),
        _ent("rep-2025-b", "2025年報及賬目", "FinancialReport", doc_ids=["doc-2"]),
        # Pair 3: Technology -> DataStore promotion
        _ent("redis-tech", "Redis主集群", "Technology", doc_ids=["doc-4"]),
        _ent("redis-ds", "Redis 主集群", "DataStore", doc_ids=["doc-5"]),
        # Pair 4: Vector-matched bilingual regulation (Concept -> Regulation)
        _ent("lcr-en", "Liquidity Coverage Ratio Rule", "Concept", doc_ids=["doc-6"]),
        _ent("lcr-zh", "流動性覆蓋比率規定", "Regulation", doc_ids=["doc-7"]),
        # Distinct periods that MUST NOT be suggested as duplicates!
        _ent("interim-2025", "2025年中期報告", "FinancialReport", doc_ids=["doc-8"]),
        _ent("interim-2026", "2026年中期報告", "FinancialReport", doc_ids=["doc-9"]),
        _ent("p3-q2", "Q2 2026 Pillar 3", "FinancialReport", doc_ids=["doc-10"]),
        _ent("p3-q3", "Q3 2026 Pillar 3", "FinancialReport", doc_ids=["doc-11"]),
    ]

    vectors = {
        "lcr-en": [0.85, 0.50, 0.15],
        "lcr-zh": [0.86, 0.49, 0.14],
        # High cosine vectors for distinct periods to verify conflict guard blocks them
        "interim-2025": [0.5, 0.5, 0.7],
        "interim-2026": [0.5, 0.5, 0.7],
        "p3-q2": [0.6, 0.8, 0.0],
        "p3-q3": [0.6, 0.8, 0.0],
    }

    suggestions = suggest_duplicate_entities(
        entities,
        candidate_vectors=vectors,
        min_score=0.78,
        limit=50,
    )

    required_keys = {
        "source_id",
        "source_name",
        "source_type",
        "target_id",
        "target_name",
        "target_type",
        "recommended_type",
        "score",
        "reason",
    }
    assert len(suggestions) == 4
    scores = [item["score"] for item in suggestions]
    assert scores == sorted(scores, reverse=True)

    by_pair: dict[frozenset[str], dict[str, object]] = {}
    for item in suggestions:
        assert set(item.keys()) == required_keys
        pair = frozenset({str(item["source_id"]), str(item["target_id"])})
        by_pair[pair] = item

    # 1. HSBC pair selects Organization entity as target and recommends Organization
    hsbc_sug = by_pair[frozenset({"hsbc-formal", "hsbc-short"})]
    assert hsbc_sug["target_id"] == "hsbc-formal"
    assert hsbc_sug["source_id"] == "hsbc-short"
    assert hsbc_sug["recommended_type"] == "Organization"

    # 2. 2025 report PDF whitespace pair promotes Concept -> FinancialReport
    rep_sug = by_pair[frozenset({"rep-2025-a", "rep-2025-b"})]
    assert rep_sug["target_id"] == "rep-2025-b"
    assert rep_sug["recommended_type"] == "FinancialReport"

    # 3. Redis pair promotes Technology -> DataStore
    redis_sug = by_pair[frozenset({"redis-tech", "redis-ds"})]
    assert redis_sug["target_id"] == "redis-ds"
    assert redis_sug["recommended_type"] == "DataStore"

    # 4. LCR bilingual vector pair promotes Concept -> Regulation
    lcr_sug = by_pair[frozenset({"lcr-en", "lcr-zh"})]
    assert lcr_sug["target_id"] == "lcr-zh"
    assert lcr_sug["recommended_type"] == "Regulation"

    # 5. Period/year conflicting entities NEVER appear together
    assert frozenset({"interim-2025", "interim-2026"}) not in by_pair
    assert frozenset({"p3-q2", "p3-q3"}) not in by_pair


def test_corporate_suffix_edge_cases_and_scope_isolation() -> None:
    # Parenthesized (集團)股份有限公司 vs 集团
    pingan_formal = entity_stem_keys("中國平安保險（集團）股份有限公司")
    pingan_short = entity_stem_keys("中国平安保险集团")
    assert "中国平安保险" in pingan_formal
    assert pingan_formal & pingan_short

    # English corporate suffixes respect >= 5 ASCII letters guard
    assert "stripe" in entity_stem_keys("Stripe, Inc.")
    assert "abc" not in entity_stem_keys("ABC Ltd.")

    # Tier 3 alias fuzzy matching (>= 5 chars, no numeric conflict)
    cand_with_alias = _ent(
        "cand-alias",
        "IGH",
        "Organization",
        aliases=["香港上海滙豐銀行國際業務部"],
    )
    incoming_dept = _ent("in-dept", "香港上海汇丰银行国际业务部门", "Organization")
    assert resolve_matching_entity(incoming_dept, [cand_with_alias]) == cand_with_alias

    # Scope isolation: distinct repository scopes never cross-merge
    repo_a = _ent("ra-1", "PaymentService", "Service", scope="repo:alpha")
    repo_b = _ent("rb-1", "PaymentService", "Service", scope="repo:beta")
    assert resolve_matching_entity(repo_b, [repo_a]) is None
    assert suggest_duplicate_entities([repo_a, repo_b]) == []

