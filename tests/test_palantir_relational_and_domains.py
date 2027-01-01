"""测试 Palantir 关系型实体/关联表物化、多级多结果业务域、LinkML 扩展兼容解析与 CLI OAuth 加载。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from doc_tor.api.app import create_app
from doc_tor.cli.main import _open_kb
from doc_tor.config import Settings
from doc_tor.drive.oauth import OAUTH_FILENAME
from doc_tor.mcp.server import OntologyMCPServer
from doc_tor.models.document import Document
from doc_tor.models.ontology import (
    EntityInstance,
    LinkTypeDefinition,
    OntologyType,
    PropertySpec,
    RelationLink,
)
from doc_tor.ontology.linkml_importer import LinkMLImporter
from doc_tor.ontology.query import (
    ConstraintQueryRequest,
    DomainQueryRequest,
    LinkQueryRequest,
    ObjectQueryRequest,
    OntologyQueryService,
    RuleQueryRequest,
)
from doc_tor.ontology.reasoning import OntologySchemaReasoner
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.database import SCHEMA_VERSION, Database
from doc_tor.storage.graph import OntologyGraphStore


def _make_doc(doc_id: str, title: str) -> Document:
    return Document(
        id=doc_id,
        title=title,
        source_path=f"{doc_id}.md",
        file_type="md",
        content_hash=f"hash-{doc_id}",
        markdown=f"# {title}\n\n测试文档正文。",
    )


def test_v12_to_v13_migration_and_relational_backfill(tmp_path: Path) -> None:
    """旧版 v12 数据库升级到 v13 时，应自动补齐目录表/业务域层级列并回填 obj_*/lnk_* 数据表。"""
    db_path = tmp_path / "legacy_v12.db"

    # 1. 先按当前 Schema 初始化，再人工降级为 v12 结构以模拟真实旧库升级路径
    db0 = Database(db_path)
    db0.initialize()
    store0 = OntologyGraphStore(db0)
    db0.upsert_document(_make_doc("doc-legacy", "遗留架构文档"))
    store0.upsert_type(
        OntologyType(
            name="DatabaseEngine",
            display_name="数据库引擎",
            primary_key="engine_code",
            title_property="display_title",
            properties=[
                PropertySpec(name="engine_code", value_type="string", required=True),
                PropertySpec(name="display_title", value_type="string"),
                PropertySpec(name="port", value_type="integer"),
            ],
            source_doc_ids=["doc-legacy"],
        )
    )
    store0.upsert_link_type(
        LinkTypeDefinition(
            api_name="EXTENDS_ENGINE",
            display_name="扩展引擎",
            source_object_types=["DatabaseEngine"],
            target_object_types=["DatabaseEngine"],
            source_doc_ids=["doc-legacy"],
        )
    )
    pg = store0.upsert_entity(
        EntityInstance(
            id="ent-pg",
            name="PostgreSQL",
            entity_type="DatabaseEngine",
            properties={
                "engine_code": "PG-16",
                "display_title": "PostgreSQL 16",
                "port": 5432,
            },
            source_doc_ids=["doc-legacy"],
        )
    )
    age = store0.upsert_entity(
        EntityInstance(
            id="ent-age",
            name="Apache AGE",
            entity_type="DatabaseEngine",
            properties={
                "engine_code": "AGE-1.5",
                "display_title": "Apache AGE 图扩展",
                "port": 5432,
            },
            source_doc_ids=["doc-legacy"],
        )
    )
    store0.add_link(
        RelationLink(
            id="lnk-age-pg",
            source_entity_id=age.id,
            relation_type="EXTENDS_ENGINE",
            target_entity_id=pg.id,
            status="active",
            source_doc_id="doc-legacy",
        )
    )
    db0.close()

    # 人工移除 v13 物理表与目录表，并重置 PRAGMA user_version = 12
    raw = sqlite3.connect(str(db_path))
    raw.execute("PRAGMA foreign_keys = OFF;")
    for tbl in (
        "obj_database_engine",
        "lnk_extends_engine",
        "ontology_object_tables",
        "ontology_link_tables",
        "ontology_domain_links",
        "ontology_action_types",
        "ontology_functions",
    ):
        raw.execute(f"DROP TABLE IF EXISTS {tbl}")
    # 重建不含 v13 列的旧版 v12 ontology_domains 表
    raw.execute("DROP TABLE IF EXISTS ontology_domains")
    raw.execute(
        """
        CREATE TABLE ontology_domains (
            api_name TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            keywords_json TEXT NOT NULL DEFAULT '[]',
            source_doc_ids_json TEXT NOT NULL DEFAULT '[]',
            object_types_json TEXT NOT NULL DEFAULT '[]',
            link_types_json TEXT NOT NULL DEFAULT '[]',
            locked INTEGER NOT NULL DEFAULT 0,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    raw.execute(
        """
        INSERT INTO ontology_domains (
            api_name, display_name, description, created_at, updated_at
        ) VALUES (
            'legacy_dom', '旧域', '迁移前已存在的域',
            '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
        )
        """
    )
    raw.execute("PRAGMA user_version = 12;")
    raw.commit()
    raw.close()

    # 2. 重新打开并执行 v12 -> v13 迁移
    db1 = Database(db_path)
    db1.initialize()
    try:
        assert db1.schema_version() == SCHEMA_VERSION == 13
        store1 = OntologyGraphStore(db1)

        # 验证 ontology_domains 新列存在且旧记录保留
        doms = store1.list_domains()
        assert any(d.api_name == "legacy_dom" and d.level == 0 for d in doms)

        # 验证 obj_database_engine 与 lnk_extends_engine 已被自动回填
        obj_spec = store1.relational.get_object_table("DatabaseEngine")
        assert obj_spec is not None
        assert obj_spec.table_name == "obj_database_engine"
        assert obj_spec.row_count == 2

        lnk_spec = store1.relational.get_link_table("EXTENDS_ENGINE")
        assert lnk_spec is not None
        assert lnk_spec.table_name == "lnk_extends_engine"
        assert lnk_spec.row_count == 1

        rows = store1.relational.query_table_rows("DatabaseEngine")
        assert rows["total_count"] == 2
        by_pk = {r["primary_key_value"]: r for r in rows["rows"]}
        assert by_pk["PG-16"]["port"] == 5432
        assert by_pk["AGE-1.5"]["title"] == "Apache AGE 图扩展"

        lrows = store1.relational.query_table_rows("EXTENDS_ENGINE")
        assert lrows["total_count"] == 1
        assert lrows["rows"][0]["source_table_name"] == "obj_database_engine"
        assert lrows["rows"][0]["target_table_name"] == "obj_database_engine"
    finally:
        db1.close()


def test_palantir_relational_table_lifecycle_alter_merge_retract_and_api(tmp_path: Path) -> None:
    """验证一实体一表、动态加列回填、类型变更、实体合并、文档撤回与 REST/MCP 表查询。"""
    settings = Settings(data_dir=tmp_path / ".doc-tor", wiki_dir=tmp_path / "docs")
    kb = KnowledgeBase(settings)
    kb.initialize()
    try:
        kb.db.upsert_document(_make_doc("doc-1", "微服务清单"))
        kb.db.upsert_document(_make_doc("doc-2", "临时测试服务"))

        # 1. 创建对象类型（仅含 region 列），插入带未声明属性 cpu_cores 的实体
        kb.graph_store.upsert_type(
            OntologyType(
                name="MicroService",
                display_name="微服务",
                properties=[PropertySpec(name="region", value_type="string")],
                source_doc_ids=["doc-1"],
            )
        )
        svc_a = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-svc-a",
                name="OrderService",
                entity_type="MicroService",
                properties={"region": "ap-east-1", "cpu_cores": 8},
                source_doc_ids=["doc-1"],
            )
        )
        svc_dup = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-svc-dup",
                name="Order Service Legacy",
                entity_type="MicroService",
                properties={"region": "ap-east-1"},
                source_doc_ids=["doc-1"],
            )
        )
        svc_tmp = kb.graph_store.upsert_entity(
            EntityInstance(
                id="ent-svc-tmp",
                name="TempBatchJob",
                entity_type="MicroService",
                properties={"region": "us-west-2"},
                source_doc_ids=["doc-2"],
            )
        )
        kb.graph_store.add_link(
            RelationLink(
                id="lnk-order-tmp",
                source_entity_id=svc_a.id,
                relation_type="CALLS_SERVICE",
                target_entity_id=svc_tmp.id,
                status="active",
                source_doc_id="doc-2",
            )
        )

        # 未声明属性应先落入 extra_properties_json
        before = kb.graph_store.relational.query_table_rows(
            "obj_micro_service", search="OrderService"
        )
        assert before["total_count"] == 1
        assert before["rows"][0]["extra_properties"]["cpu_cores"] == 8

        # 2. 演进 ObjectType：新增 cpu_cores 强类型整型列，应触发 ALTER TABLE 并自动回填历史行
        kb.graph_store.upsert_type(
            OntologyType(
                name="MicroService",
                display_name="微服务",
                properties=[
                    PropertySpec(name="region", value_type="string"),
                    PropertySpec(name="cpu_cores", value_type="integer"),
                ],
                source_doc_ids=["doc-1"],
                version=2,
            )
        )
        after = kb.graph_store.relational.query_table_rows(
            "MicroService", search="OrderService"
        )
        assert after["rows"][0]["cpu_cores"] == 8
        assert "cpu_cores" not in after["rows"][0]["extra_properties"]

        # 3. 实体合并：合并 svc_dup 到 svc_a，并切换类型为 CoreService，验证旧表行清理与新表行写入
        kb.graph_store.upsert_type(
            OntologyType(
                name="CoreService",
                display_name="核心服务",
                properties=[
                    PropertySpec(name="region", value_type="string"),
                    PropertySpec(name="cpu_cores", value_type="integer"),
                ],
                source_doc_ids=["doc-1"],
            )
        )
        merged = kb.ontology.merge_entities(svc_dup.id, svc_a.id)
        assert merged.id == svc_a.id
        retyped = kb.ontology.update_entity(svc_a.id, entity_type="CoreService")
        assert retyped is not None and retyped.entity_type == "CoreService"
        core_rows = kb.graph_store.relational.query_table_rows("CoreService")
        assert core_rows["total_count"] == 1
        assert core_rows["rows"][0]["object_id"] == svc_a.id
        # obj_micro_service 中应仅剩 svc_tmp（svc_a 已迁出，svc_dup 已删除）
        ms_rows = kb.graph_store.relational.query_table_rows("MicroService")
        assert ms_rows["total_count"] == 1
        assert ms_rows["rows"][0]["object_id"] == svc_tmp.id

        # 4. 文档撤回：移除 doc-2 后，孤立实体 svc_tmp 与关系 lnk-order-tmp 应级联清除并更新目录行数
        kb.graph_store.remove_document_references("doc-2")
        assert kb.graph_store.relational.get_object_table("MicroService").row_count == 0
        assert kb.graph_store.relational.get_link_table("CALLS_SERVICE").row_count == 0

        # 5. 验证 REST API v2 表目录与行查询端点
        app = create_app(settings)
        with TestClient(app) as client:
            resp_tables = client.get("/api/v2/ontologies/tables")
            assert resp_tables.status_code == 200
            tbl_payload = resp_tables.json()
            obj_names = {t["table_name"] for t in tbl_payload["object_tables"]}
            assert "obj_core_service" in obj_names
            assert "obj_micro_service" in obj_names

            resp_rows = client.get("/api/v2/ontologies/tables/CoreService/rows")
            assert resp_rows.status_code == 200
            assert resp_rows.json()["total_count"] == 1
            assert resp_rows.json()["rows"][0]["title"] == "OrderService"

        # 6. 验证 MCP 工具数量保持精确 20 个、资源 5 个，且支持 kind='tables'
        mcp = OntologyMCPServer(kb)
        tools_resp = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        res_resp = mcp.handle_request({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
        assert len(tools_resp["result"]["tools"]) == 20
        assert len(res_resp["result"]["resources"]) == 5
        call_resp = mcp.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "ontology_get_schema", "arguments": {"kind": "tables"}},
            }
        )
        schema_tables = call_resp["result"]["structuredContent"]
        assert schema_tables["counts"]["object_tables"] >= 2
        assert any(
            t["table_name"] == "obj_core_service"
            for t in schema_tables["relational_tables"]["object_tables"]
        )
    finally:
        kb.close()


def test_multilevel_multioutcome_business_domains_and_queries(tmp_path: Path) -> None:
    """验证多级多结果业务域（SUB_DOMAIN_OF / RELATED_DOMAIN）建模与按上级域穿透查询。"""
    db = Database(tmp_path / "domains.db")
    db.initialize()
    try:
        store = OntologyGraphStore(db)
        importer = LinkMLImporter(store)
        query_svc = OntologyQueryService(db, store)
        reasoning_svc = OntologySchemaReasoner(db, store)

        doc = _make_doc("doc-age", "Apache AGE 图扩展实践")
        db.upsert_document(doc)

        schema_yaml = """
id: https://example.org/it/apache-age
name: apache_age_architecture
title: Apache AGE 架构本体
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
annotations:
  business_domains:
    - "IT技术-大数据-存储技术-PG 数据库-Apache AGE"
    - "企业架构-数据治理-图数据库治理"
  domain_links:
    - source: "Apache AGE"
      target: "图数据库治理"
      relation_type: RELATED_DOMAIN
      description: "Apache AGE 引擎受图数据库治理域规范约束"
  ontology_rules:
    - name: "图查询必须使用参数化 Cypher"
      condition: "通过 Apache AGE 执行图查询"
      action: "必须使用参数化 Cypher 防止注入"
      modality: must
      subject_entities: ["GraphExtension"]
  ontology_constraints:
    - name: "PG 版本下限"
      target_entity: "DatabaseServer"
      target_property: "major_version"
      operator: ">="
      value: "14"
      severity: error
classes:
  DatabaseServer:
    description: "关系型数据库服务节点"
    annotations:
      primary_key: server_id
      title_property: hostname
    attributes:
      server_id:
        range: string
        required: true
      hostname:
        range: string
      major_version:
        range: integer
  GraphExtension:
    description: "数据库图计算扩展插件"
    attributes:
      plugin_version:
        range: string
      cypher_enabled:
        range: boolean
      installed_on:
        range: DatabaseServer
"""
        data_yaml = """
objects:
  - id: obj-pg16
    object_type: DatabaseServer
    title: "Prod-PG16-Primary"
    primary_key_value: "pg-prod-01"
    properties:
      server_id: "pg-prod-01"
      hostname: "Prod-PG16-Primary"
      major_version: 16
  - id: obj-age15
    object_type: GraphExtension
    title: "Apache AGE 1.5"
    properties:
      plugin_version: "1.5.0"
      cypher_enabled: true
link_instances:
  - source_object: "obj-age15"
    relation_type: "INSTALLED_ON"
    target_object: "obj-pg16"
    status: "active"
    evidence_excerpt: "Apache AGE 1.5 安装在 Prod-PG16-Primary 节点"
"""
        res = importer.import_package(
            document_id=doc.id,
            schema_yaml=schema_yaml,
            data_yaml=data_yaml,
        )
        assert res.entities_upserted == 2
        assert res.links_upserted == 1
        assert res.rules_upserted == 1
        assert res.constraints_upserted == 2  # 1 条显式阈值约束 + 1 条 required 属性约束
        assert any(
            c.name == "PG 版本下限" for c in store.list_constraints(document_id=doc.id)
        )
        assert res.domain_links_upserted >= 5  # 4 + 2 SUB_DOMAIN_OF + 1 RELATED_DOMAIN

        # 1. 验证 5 级链条：IT技术 -> 大数据 -> 存储技术 -> PG 数据库 -> Apache AGE
        doms = {d.api_name: d for d in store.list_domains()}
        assert "it_technology" in doms
        assert "big_data" in doms
        assert "storage_technology" in doms
        assert "pg_database" in doms
        assert "apache_age" in doms
        assert doms["it_technology"].level == 0
        assert doms["big_data"].parent_api_name == "it_technology"
        assert doms["big_data"].level == 1
        assert doms["apache_age"].parent_api_name == "pg_database"
        assert doms["apache_age"].level == 4
        assert doms["apache_age"].path_api_names == [
            "it_technology",
            "big_data",
            "storage_technology",
            "pg_database",
            "apache_age",
        ]

        # 2. 验证多结果域归属：文档同时属于两个叶域
        doc_doms = [d.domain_api_name for d in store.get_document_domains(doc.id)]
        assert "apache_age" in doc_doms
        assert len(doc_doms) >= 2

        # 3. 验证 SUB_DOMAIN_OF 与 RELATED_DOMAIN 关系
        all_dlinks = store.list_domain_links()
        assert any(
            lk.source_domain_api_name == "apache_age"
            and lk.relation_type == "SUB_DOMAIN_OF"
            and lk.target_domain_api_name == "pg_database"
            for lk in all_dlinks
        )
        assert any(
            lk.source_domain_api_name == "apache_age"
            and lk.relation_type == "RELATED_DOMAIN"
            for lk in all_dlinks
        )

        # 4. 验证按根域 it_technology 穿透查询对象、关系、规则、约束与 Schema
        objs_inc = query_svc.query_objects(
            ObjectQueryRequest(domains=["it_technology"], include_subdomains=True)
        )
        assert objs_inc["total_count"] == 2
        assert all(o["backing_table"].startswith("obj_") for o in objs_inc["data"])

        objs_exact = query_svc.query_objects(
            ObjectQueryRequest(domains=["it_technology"], include_subdomains=False)
        )
        assert objs_exact["total_count"] == 0

        links_inc = query_svc.query_links(
            LinkQueryRequest(domains=["it_technology"], include_subdomains=True)
        )
        assert links_inc["total_count"] == 1
        assert links_inc["data"][0]["backing_table"] == "lnk_installed_on"

        rules_inc = query_svc.query_rules(
            RuleQueryRequest(domains=["it_technology"], include_subdomains=True)
        )
        assert rules_inc["total_count"] == 1

        cons_inc = query_svc.query_constraints(
            ConstraintQueryRequest(domains=["it_technology"], include_subdomains=True)
        )
        assert cons_inc["total_count"] == 2

        schema_inc = reasoning_svc.get_schema(domain="it_technology")
        ot_names = {o["name"] for o in schema_inc["object_types"]}
        assert {"DatabaseServer", "GraphExtension"}.issubset(ot_names)

        # 5. 验证域层级树查询与父域过滤
        hierarchy = query_svc.get_domain_hierarchy()
        assert hierarchy["total_domains"] >= 8
        assert hierarchy["total_links"] >= 7
        sub_query = query_svc.query_domains(
            DomainQueryRequest(parent_domain="it_technology", include_subdomains=True)
        )
        sub_names = {d["api_name"] for d in sub_query["data"]}
        assert {"big_data", "storage_technology", "pg_database", "apache_age"}.issubset(sub_names)
    finally:
        db.close()


def test_annotations_compatibility_bundle_format_and_version_evolution(tmp_path: Path) -> None:
    """验证兼容现有 Google Drive YAML 的 annotations.* 解析、bundle 实例格式与版本/属性演进。"""
    db = Database(tmp_path / "compat.db")
    db.initialize()
    try:
        store = OntologyGraphStore(db)
        importer = LinkMLImporter(store)

        doc1 = _make_doc("doc-platform", "智能体平台规范")
        doc2 = _make_doc("doc-platform-v2", "智能体平台规范 v2")
        db.upsert_document(doc1)
        db.upsert_document(doc2)

        # 模拟现有 Google Drive 同步 YAML 结构（含双语 business_domain、
        # rules/relationships/actions/functions），并在 bundle 中携带 objects + link_instances
        bundle_yaml = """
id: https://example.org/ai/agent-platform
name: ai_agent_platform
title: AI 智能体工程平台本体
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
annotations:
  business_domain: "AI Agent Engineering Platform / 智能体工程平台"
  domain_boundaries: "覆盖智能体编排、任务调度与工具执行协议"
  ontology_relationships:
    - name: EXECUTES_TOOL
      source: AgentRuntime
      target: MCPTool
      cardinality: many_to_many
      description: "智能体运行时调用 MCP 工具"
  ontology_rules:
    - name: "写操作前必须预演"
      description: "执行高风险变更前必须调用模拟校验"
      subject_entities: ["AgentRuntime"]
  ontology_constraints:
    - name: "并发上限约束"
      target_entity: "AgentRuntime"
      target_property: "max_concurrency"
      operator: "<="
      value: "32"
      severity: warning
  ontology_actions:
    - name: "TriggerSchemaSync"
      display_name: "触发本体同步"
      description: "从云盘拉取并导入最新本体模型包"
      target_object_types: ["AgentRuntime"]
      effect: "更新本地 SQLite 实体表与关联表"
  ontology_functions:
    - name: "EvaluateRuleCompliance"
      display_name: "评估规则合规率"
      input_types: ["AgentRuntime"]
      output_type: "float"
      description: "计算智能体运行时的规则满足比例"
classes:
  AgentRuntime:
    description: "智能体执行运行时 v1"
    attributes:
      runtime_id:
        range: string
        required: true
      max_concurrency:
        range: integer
        description: "最大并发任务数"
  MCPTool:
    description: "标准 MCP 工具节点"
    attributes:
      tool_name:
        range: string
objects:
  - id: rt-01
    object_type: AgentRuntime
    title: "Antigravity Runtime"
    properties:
      runtime_id: "rt-01"
      max_concurrency: 16
  - id: tool-01
    object_type: MCPTool
    title: "ontology_get_schema"
    properties:
      tool_name: "ontology_get_schema"
link_instances:
  - source_object: "rt-01"
    relation_type: "EXECUTES_TOOL"
    target_object: "tool-01"
    status: "active"
"""
        r1 = importer.import_package(document_id=doc1.id, schema_yaml=bundle_yaml)
        assert r1.domains_created == 1  # 双语 "English / 中文" 保持单域，不被 '/' 误拆
        assert r1.rules_upserted == 1
        assert r1.constraints_upserted == 2  # 1 条显式约束 + 1 条 required 属性约束
        assert any(
            c.name == "并发上限约束" for c in store.list_constraints(document_id=doc1.id)
        )
        assert r1.action_types_upserted == 1
        assert r1.functions_upserted == 1
        assert r1.entities_upserted == 2
        assert r1.links_upserted == 1
        assert any(lt.api_name == "EXECUTES_TOOL" for lt in store.list_link_types())
        assert store.relational.get_object_table("AgentRuntime").row_count == 1
        assert store.relational.get_link_table("EXECUTES_TOOL").row_count == 1

        # 重复导入完全相同的包应保持严格幂等（不产生版本抖动）
        rev_before = store.get_ontology_revision()
        ot_v1 = store.get_type("AgentRuntime")
        assert ot_v1 is not None and ot_v1.version == 1
        importer.import_package(document_id=doc1.id, schema_yaml=bundle_yaml)
        assert store.get_ontology_revision() == rev_before
        assert store.get_type("AgentRuntime").version == 1

        # 通过 evolution_action: modify 显式修改已有属性描述并递增 ObjectType 版本号
        evolve_yaml = """
id: https://example.org/ai/agent-platform-v2
name: ai_agent_platform_v2
title: AI 智能体工程平台本体 v2
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
classes:
  AgentRuntime:
    description: "智能体执行运行时 v2（支持多租户隔离）"
    annotations:
      evolution_action: modify
    attributes:
      max_concurrency:
        range: integer
        description: "单租户最大并发执行上限（已修订）"
        unit: "tasks"
"""
        importer.import_package(document_id=doc2.id, schema_yaml=evolve_yaml)
        ot_v2 = store.get_type("AgentRuntime")
        assert ot_v2 is not None
        assert ot_v2.version == 2
        assert "多租户隔离" in ot_v2.description
        mc_spec = next(p for p in ot_v2.properties if p.name == "max_concurrency")
        assert "已修订" in mc_spec.description
        assert mc_spec.unit == "tasks"

        # 锁定后拒绝覆写属性描述与类型描述
        store.upsert_type(ot_v2.model_copy(update={"locked": True}))
        locked_attempt_yaml = """
id: https://example.org/ai/agent-platform-v3
name: ai_agent_platform_v3
prefixes:
  linkml: https://w3id.org/linkml/
imports:
  - linkml:types
default_range: string
classes:
  AgentRuntime:
    description: "尝试覆盖已锁定类型的描述"
    annotations:
      evolution_action: modify
    attributes:
      max_concurrency:
        range: integer
        description: "尝试覆盖已锁定属性"
"""
        importer.import_package(document_id=doc2.id, schema_yaml=locked_attempt_yaml)
        ot_locked = store.get_type("AgentRuntime")
        assert ot_locked is not None
        assert "多租户隔离" in ot_locked.description
        mc_locked = next(p for p in ot_locked.properties if p.name == "max_concurrency")
        assert "已修订" in mc_locked.description
    finally:
        db.close()


def test_cli_open_kb_autoloads_persisted_drive_oauth(tmp_path: Path, monkeypatch) -> None:
    """CLI / stdio MCP 入口 _open_kb() 应自动加载持久化 .doc-tor/drive_oauth.json 凭据。"""
    data_dir = tmp_path / ".doc-tor"
    wiki_dir = tmp_path / "docs"
    data_dir.mkdir(parents=True, exist_ok=True)
    wiki_dir.mkdir(parents=True, exist_ok=True)

    # 清除环境变量，确保凭据仅来自持久化 OAuth 文件
    for env_key in (
        "DOC_TOR_DRIVE_REFRESH_TOKEN",
        "DOC_TOR_DRIVE_CLIENT_ID",
        "DOC_TOR_DRIVE_CLIENT_SECRET",
    ):
        monkeypatch.delenv(env_key, raising=False)

    oauth_file = data_dir / OAUTH_FILENAME
    oauth_file.write_text(
        json.dumps(
            {
                "client_id": "persisted-client-id",
                "client_secret": "persisted-client-secret",
                "refresh_token": "persisted-refresh-token",
                "account_email": "agent@example.com",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert oauth_file.exists()

    kb = _open_kb(data_dir=data_dir, wiki_dir=wiki_dir)
    try:
        assert kb.settings.drive_refresh_token == "persisted-refresh-token"
        assert kb.settings.drive_client_id == "persisted-client-id"
        assert kb.settings.drive_client_secret == "persisted-client-secret"
    finally:
        kb.close()
