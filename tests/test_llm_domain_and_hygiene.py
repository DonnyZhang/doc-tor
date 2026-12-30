"""Regression tests for LLM-powered BusinessDomain naming and ontology extraction hygiene."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from doc_tor.config import Settings
from doc_tor.models.ontology import BusinessDomain, DocumentDomainLink
from doc_tor.pipeline import KnowledgeBase

SCREENPLAY_MD = """# 剧本创作逻辑 · 人工介入与评估/分镜位置（修订版）

> 四类节点贯穿全图：【人工填写】【人工审阅】【人工确认及修改】【AI 顺次生成】。

## 一、总原则：先参数、再顺次、后闸门

- **参数先行**：集数 / 单集时长 / 总时长 / 题材 / 受众 / 形态，在生成前由人工填完并锁定。
- **一集一确认**：主路径为逐集生成，不提供「一键全部生成」作为默认入口。
- **人工闸门三层闭环**：人工填写 → 人工审阅 → 人工确认及修改 → 锁定。

## 二、阶段 0 · 项目参数定义【人工填写 · 生成前置】

### 必填项（缺一项不允许点生成，做前置校验）

- 集数（如 12 集）
- 单集时长（1 分钟 / 10 分钟以上）

### 约束与禁止

- 禁止：先一键生成、再回头手动改集数 / 时长 / 受众。

## 四、阶段 2 · 结构层（大纲）

### 2.1 整体结构：一句话故事 → 全剧/季弧线 → 段落划分

- 长片 / 电影：三幕结构
- 12 集番剧：季弧线 + 集内节拍 + 集间断点链

### 2.2 分集大纲：按单集时长分层，不能只有一句话

### 2.3 评估位置 ① · 结构评估（大纲后、正文前）

## 六、阶段 4 · 定稿与分镜制作

### 6.1 【人工确认】剧本定稿：全本锁定版本号，作为分镜唯一输入

### 6.3 下游（超出剧本工具范围）
"""


class _StrictLLMProvider:
    """Implements ONLY the LLMProvider protocol (complete + complete_json, NO .generate())."""

    model = "mock-llm-pro"

    def __init__(self, *, fail_domain: bool = False) -> None:
        self.fail_domain = fail_domain
        self.calls: list[str] = []

    def complete(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        return "{}"

    def complete_json(
        self,
        prompt: str,
        system: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(prompt)
        if "Palantir-style Business Domains" in prompt:
            if self.fail_domain:
                raise RuntimeError("Upstream 503")
            # Ensure bogus 'gdrive' domain is filtered out of the catalog sent to LLM
            assert '"api_name": "gdrive"' not in prompt
            assert "Document outline:" in prompt
            assert "剧本定稿" in prompt
            return {
                "domains": [
                    {
                        "api_name": "screenplay_production",
                        "display_name": "剧本创作与影视制作",
                        "description": "涵盖项目参数、故事圣经、分集大纲、正文审阅与分镜定稿流程。",
                        "keywords": ["剧本创作", "分集大纲", "分镜制作", "人工闸门", "结构评估"],
                        "confidence": 0.94,
                    }
                ]
            }
        return {
            "new_types": [
                {
                    "name": "WorkflowStage",
                    "display_name": "创作阶段",
                    "description": "剧本创作主流程中的有序阶段。",
                },
                {
                    "name": "ReviewGate",
                    "display_name": "人工闸门",
                    "description": "需要人工审阅确认并锁定版本的控制节点。",
                },
            ],
            "entities": [
                {
                    "name": "项目参数定义",
                    "type": "WorkflowStage",
                    "aliases": ["阶段 0"],
                    "properties": {"input_mode": "人工填写"},
                    "summary": "生成前锁定集数、时长、题材与受众。",
                },
                {
                    "name": "剧本定稿闸门",
                    "type": "ReviewGate",
                    "aliases": [],
                    "properties": {"unlocks": "分镜制作"},
                    "summary": "锁定全本版本号作为分镜唯一输入。",
                },
                {
                    "name": "gdrive",
                    "type": "Concept",
                    "properties": {},
                },
            ],
            "links": [
                {
                    "source": "项目参数定义",
                    "relation": "PRECEDES",
                    "target": "剧本定稿闸门",
                }
            ],
        }


def _make_kb(tmp_path: Path, llm: Any = None) -> KnowledgeBase:
    kb = KnowledgeBase(
        Settings(
            data_dir=tmp_path / "data",
            wiki_dir=tmp_path / "wiki",
            llm_provider="local",
            embedding_provider="local",
            enable_wiki=False,
        ),
        llm=llm,
    )
    kb.initialize()
    return kb


def test_offline_heuristic_ignores_gdrive_tag_and_filters_noisy_headings(tmp_path: Path) -> None:
    kb = _make_kb(tmp_path)
    try:
        res = kb.ingest_text(
            title="剧本创作逻辑 · 人工介入与评估/分镜位置（修订版）",
            content=SCREENPLAY_MD,
            metadata={"tags": ["gdrive", "md"]},
            compile_wiki=False,
        )
        assert "gdrive" not in res["domains"]
        domains = kb.graph_store.list_domains()
        assert all(d.api_name != "gdrive" for d in domains)
        for d in domains:
            assert "gdrive" not in [k.lower() for k in d.keywords]
            assert "工填" not in d.keywords

        ent_names = {e.name for e in kb.graph_store.list_entities()}
        assert "gdrive" not in ent_names
        assert "2.1 整体结构：一句话故事 → 全剧/季弧线 → 段落划分" not in ent_names
        assert "一、总原则：先参数、再顺次、后闸门" not in ent_names
        assert "6.1 【人工确认】剧本定稿：全本锁定版本号，作为分镜唯一输入" not in ent_names

        concept_type = kb.graph_store.get_type("Concept")
        assert concept_type is not None
        prop_names = {p.name for p in concept_type.properties}
        assert "人工闸门三层闭环" not in prop_names
        assert "一集一确认" not in prop_names

        rebuild_res = kb.rebuild_dynamic_ontology(use_llm=True)
        assert rebuild_res["llm_available"] is False
        assert rebuild_res["llm_used"] is False
    finally:
        kb.close()


def test_llm_domain_naming_dynamic_types_and_stale_gdrive_prune(tmp_path: Path) -> None:
    llm = _StrictLLMProvider()
    kb = _make_kb(tmp_path, llm=llm)
    try:
        res = kb.ingest_text(
            title="剧本创作逻辑 · 人工介入与评估/分镜位置（修订版）",
            content=SCREENPLAY_MD,
            metadata={"tags": ["gdrive"]},
            compile_wiki=False,
        )
        doc_id = res["document_id"]
        assert res["domains"] == ["screenplay_production"]
        dom = kb.graph_store.get_domain("screenplay_production")
        assert dom is not None
        assert dom.display_name == "剧本创作与影视制作"
        assert "gdrive" not in dom.keywords
        assert "剧本创作" in dom.keywords

        # Dynamic ObjectTypes induced by LLM carry Chinese display_name & description
        wf_type = kb.graph_store.get_type("WorkflowStage")
        gate_type = kb.graph_store.get_type("ReviewGate")
        assert wf_type is not None and wf_type.display_name == "创作阶段"
        assert gate_type is not None and gate_type.display_name == "人工闸门"
        ent_names = {e.name for e in kb.graph_store.list_entities()}
        assert "项目参数定义" in ent_names
        assert "剧本定稿闸门" in ent_names
        assert "gdrive" not in ent_names

        # Simulate stale legacy 'gdrive' domain; verify rebuild prunes it.
        kb.graph_store.upsert_domain(
            BusinessDomain(
                api_name="gdrive",
                display_name="gdrive",
                description="legacy",
                source_doc_ids=[doc_id],
            )
        )
        kb.graph_store.set_document_domains(
            doc_id,
            [
                DocumentDomainLink(
                    document_id=doc_id,
                    domain_api_name="gdrive",
                    confidence=0.75,
                    assigned_by="auto_heuristic",
                )
            ],
            replace_unlocked_only=False,
        )
        rebuild = kb.rebuild_dynamic_ontology(use_llm=True, reextract=True)
        assert rebuild["llm_available"] is True
        assert rebuild["llm_used"] is True
        assert rebuild["reextracted_docs"] == 1
        assert rebuild["llm_error"] is None
        assert kb.graph_store.get_domain("gdrive") is None
        assert kb.graph_store.get_domain("screenplay_production") is not None
    finally:
        kb.close()


def test_llm_domain_error_is_logged_and_reported(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    llm = _StrictLLMProvider(fail_domain=True)
    kb = _make_kb(tmp_path, llm=llm)
    try:
        kb.ingest_text(
            title="剧本创作逻辑",
            content=SCREENPLAY_MD,
            metadata={"tags": ["gdrive"]},
            compile_wiki=False,
        )
        with caplog.at_level(logging.WARNING):
            rebuild = kb.rebuild_dynamic_ontology(use_llm=True)
        assert rebuild["llm_available"] is True
        assert rebuild["llm_used"] is False
        assert rebuild["llm_error"] is not None
        assert "Upstream 503" in rebuild["llm_error"]
        assert any("LLM domain classification failed" in r.message for r in caplog.records)
        assert kb.graph_store.get_domain("gdrive") is None
    finally:
        kb.close()
