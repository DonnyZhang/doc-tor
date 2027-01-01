"""Palantir 本体范式关系型物化存储层（一实体类型一数据表，一关系类型一关联表）。

负责在本地 SQLite 数据库中将动态演进的 Palantir ``ObjectType`` 与 ``LinkType``
自动物化为规范的关系型数据表与关联表，并在实体/关系增删改及文档撤回时保持同步：
- 对象类型数据表：``obj_<slug>``（每个对象实例占一行，包含主键列、标题列、强类型属性列与溯源字段）
- 关系类型关联表：``lnk_<slug>``（每条有向状态关系占一行，记录源/目标对象主键、
  所属实体表名与关系状态）
- 元数据目录表：``ontology_object_tables`` 与 ``ontology_link_tables``（记录表名映射、
  列定义、版本号与实时行数）
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
import unicodedata
from datetime import UTC, datetime
from typing import Any

from doc_tor.models.ontology import (
    EntityInstance,
    LinkTypeDefinition,
    OntologyType,
    PropertySpec,
    RelationalTableColumn,
    RelationalTableSpec,
    RelationLink,
)

_SAFE_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")

_OBJECT_SYSTEM_COLUMNS: frozenset[str] = frozenset(
    {
        "object_id",
        "primary_key_value",
        "title",
        "canonical_key",
        "aliases_json",
        "summary",
        "domains_json",
        "source_doc_ids_json",
        "extra_properties_json",
        "created_at",
        "updated_at",
    }
)

_SQLITE_RESERVED_WORDS: frozenset[str] = frozenset(
    {
        "abort",
        "action",
        "add",
        "after",
        "all",
        "alter",
        "and",
        "as",
        "asc",
        "autoincrement",
        "before",
        "begin",
        "between",
        "by",
        "cascade",
        "case",
        "cast",
        "check",
        "collate",
        "column",
        "commit",
        "conflict",
        "constraint",
        "create",
        "cross",
        "default",
        "delete",
        "desc",
        "distinct",
        "drop",
        "else",
        "end",
        "escape",
        "except",
        "exists",
        "foreign",
        "from",
        "full",
        "group",
        "having",
        "if",
        "in",
        "index",
        "inner",
        "insert",
        "intersect",
        "into",
        "is",
        "join",
        "key",
        "left",
        "like",
        "limit",
        "match",
        "natural",
        "not",
        "null",
        "offset",
        "on",
        "or",
        "order",
        "outer",
        "plan",
        "pragma",
        "primary",
        "query",
        "references",
        "regexp",
        "rename",
        "replace",
        "right",
        "rollback",
        "row",
        "select",
        "set",
        "table",
        "temp",
        "temporary",
        "then",
        "to",
        "transaction",
        "trigger",
        "union",
        "unique",
        "update",
        "using",
        "values",
        "view",
        "when",
        "where",
        "with",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


def _validate_ident(ident: str) -> str:
    if not _SAFE_IDENT_RE.fullmatch(ident):
        raise ValueError(f"非法 SQL 标识符：{ident!r}")
    return ident


def _quote_ident(ident: str) -> str:
    return f'"{_validate_ident(ident)}"'


def _value_type_to_sql_type(value_type: str) -> str:
    vt = (value_type or "string").strip().lower()
    if vt in {"integer", "int", "boolean", "bool"}:
        return "INTEGER"
    if vt in {"float", "double", "decimal", "number", "real"}:
        return "REAL"
    return "TEXT"


def _sanitize_slug(raw: str, prefix: str) -> str:
    norm = unicodedata.normalize("NFKC", str(raw or "")).strip()
    if not norm:
        return f"{prefix}_value"
    # 拆分驼峰命名（如 AIModel -> AI_Model, SoftwareFactory -> Software_Factory）
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", norm)
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", spaced)
    words = _ASCII_TOKEN_RE.findall(spaced)
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in norm)
    if words and not has_cjk:
        base = "_".join(w.lower() for w in words)
    elif words:
        head = "_".join(w.lower() for w in words[:3])[:24]
        base = f"{head}_{_short_hash(norm)}"
    else:
        base = f"{prefix}_{_short_hash(norm)}"
    base = re.sub(r"[^a-z0-9_]+", "_", base).strip("_")
    if not base:
        base = f"{prefix}_{_short_hash(norm)}"
    if base[0].isdigit():
        base = f"{prefix}_{base}"
    return base[:50]


def _sanitize_property_column(prop_name: str, used: set[str]) -> str:
    raw_slug = _sanitize_slug(prop_name, prefix="prop")
    col = raw_slug
    if col in _OBJECT_SYSTEM_COLUMNS or col in _SQLITE_RESERVED_WORDS:
        col = f"prop_{col}"
    col = col[:56]
    if col in used:
        col = f"{col[:49]}_{_short_hash(prop_name)}"
    idx = 2
    candidate = col
    while candidate in used:
        candidate = f"{col[:54]}_{idx}"
        idx += 1
    used.add(candidate)
    return _validate_ident(candidate)


def _coerce_sql_value(value: Any, *, value_type: str, sql_type: str) -> Any:
    """将属性值安全转换为对应 SQLite 列亲和类型，避免异常值导致写表失败。"""
    if value is None:
        return None
    vt = (value_type or "string").strip().lower()
    if vt in {"boolean", "bool"}:
        if isinstance(value, bool):
            return 1 if value else 0
        s = str(value).strip().lower()
        if s in {"true", "1", "yes", "是"}:
            return 1
        if s in {"false", "0", "no", "否"}:
            return 0
        return s or None
    if sql_type == "INTEGER":
        if isinstance(value, bool):
            return 1 if value else 0
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        s = str(value).strip()
        if not s:
            return None
        try:
            return int(s)
        except ValueError:
            try:
                f = float(s)
                return int(f) if f.is_integer() else f
            except ValueError:
                return s
    if sql_type == "REAL":
        if isinstance(value, bool):
            return 1.0 if value else 0.0
        if isinstance(value, (int, float)):
            return float(value)
        s = str(value).strip()
        if not s:
            return None
        stripped = s.rstrip("%").replace(",", "").strip()
        try:
            return float(stripped)
        except ValueError:
            return s
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _norm_key(text: str) -> str:
    return " ".join(str(text or "").strip().lower().split())


class OntologyRelationalStore:
    """管理 Palantir 风格的实体数据表（``obj_*``）与关系关联表（``lnk_*``）。"""

    def __init__(self, db: Any) -> None:
        self.db = db

    # -- 内部表名解析与元数据读取 --

    @staticmethod
    def _has_catalog_tables(conn: sqlite3.Connection) -> bool:
        rows = conn.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name IN ('ontology_object_tables', 'ontology_link_tables')
            """
        ).fetchall()
        return len(rows) == 2

    def _resolve_object_table_name_unlocked(
        self, conn: sqlite3.Connection, object_type_name: str
    ) -> str:
        row = conn.execute(
            "SELECT table_name FROM ontology_object_tables WHERE object_type_name = ?",
            (object_type_name,),
        ).fetchone()
        if row is not None:
            return _validate_ident(str(row["table_name"]))

        slug = _sanitize_slug(object_type_name, prefix="type")
        base_name = f"obj_{slug}"[:56]

        def _is_taken(tbl: str) -> bool:
            existing_owner = conn.execute(
                "SELECT object_type_name FROM ontology_object_tables WHERE table_name = ?",
                (tbl,),
            ).fetchone()
            if existing_owner is not None:
                return str(existing_owner["object_type_name"]) != object_type_name
            in_link_cat = conn.execute(
                "SELECT 1 FROM ontology_link_tables WHERE table_name = ?",
                (tbl,),
            ).fetchone()
            return in_link_cat is not None

        candidate = base_name
        if _is_taken(candidate):
            candidate = f"{base_name[:49]}_{_short_hash(object_type_name)}"
        idx = 2
        while _is_taken(candidate):
            candidate = f"{base_name[:45]}_{_short_hash(object_type_name)}_{idx}"
            idx += 1
        return _validate_ident(candidate)

    def _resolve_link_table_name_unlocked(
        self, conn: sqlite3.Connection, link_type_api_name: str
    ) -> str:
        rel_api = link_type_api_name.strip().upper()
        row = conn.execute(
            "SELECT table_name FROM ontology_link_tables WHERE link_type_api_name = ?",
            (rel_api,),
        ).fetchone()
        if row is not None:
            return _validate_ident(str(row["table_name"]))

        slug = _sanitize_slug(rel_api.lower(), prefix="rel")
        base_name = f"lnk_{slug}"[:56]

        def _is_taken(tbl: str) -> bool:
            existing_owner = conn.execute(
                "SELECT link_type_api_name FROM ontology_link_tables WHERE table_name = ?",
                (tbl,),
            ).fetchone()
            if existing_owner is not None:
                return str(existing_owner["link_type_api_name"]) != rel_api
            in_obj_cat = conn.execute(
                "SELECT 1 FROM ontology_object_tables WHERE table_name = ?",
                (tbl,),
            ).fetchone()
            return in_obj_cat is not None

        candidate = base_name
        if _is_taken(candidate):
            candidate = f"{base_name[:49]}_{_short_hash(rel_api)}"
        idx = 2
        while _is_taken(candidate):
            candidate = f"{base_name[:45]}_{_short_hash(rel_api)}_{idx}"
            idx += 1
        return _validate_ident(candidate)

    def _collect_effective_property_specs_unlocked(
        self,
        conn: sqlite3.Connection,
        ontology_type: OntologyType,
    ) -> list[tuple[PropertySpec, str | None]]:
        """聚合对象类型自身属性以及从 parent_type / implements 接口继承的属性定义。"""
        by_norm: dict[str, tuple[PropertySpec, str | None]] = {}

        # 1. 接口契约属性（ontology_interfaces）
        iface_exists = (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ontology_interfaces'"
            ).fetchone()
            is not None
        )
        if iface_exists and ontology_type.implements:
            visited_ifaces: set[str] = set()
            queue = list(ontology_type.implements)
            while queue:
                iname = queue.pop(0)
                if not iname or iname in visited_ifaces:
                    continue
                visited_ifaces.add(iname)
                irow = conn.execute(
                    "SELECT properties_json, extends_json FROM ontology_interfaces WHERE name = ?",
                    (iname,),
                ).fetchone()
                if irow is None:
                    continue
                for ext in json.loads(irow["extends_json"] or "[]"):
                    if ext and ext not in visited_ifaces:
                        queue.append(str(ext))
                for raw_p in json.loads(irow["properties_json"] or "[]"):
                    try:
                        ps = PropertySpec.model_validate(raw_p)
                    except Exception:
                        continue
                    nk = _norm_key(ps.name)
                    if nk and nk not in by_norm:
                        by_norm[nk] = (ps, iname)

        # 2. 父对象类型属性链（ontology_types.parent_type）
        visited_parents: set[str] = {ontology_type.name}
        curr_parent = ontology_type.parent_type
        while curr_parent and curr_parent not in visited_parents:
            visited_parents.add(curr_parent)
            prow = conn.execute(
                "SELECT properties_json, parent_type FROM ontology_types WHERE name = ?",
                (curr_parent,),
            ).fetchone()
            if prow is None:
                break
            for raw_p in json.loads(prow["properties_json"] or "[]"):
                try:
                    ps = PropertySpec.model_validate(raw_p)
                except Exception:
                    continue
                nk = _norm_key(ps.name)
                if nk and nk not in by_norm:
                    by_norm[nk] = (ps, curr_parent)
            curr_parent = str(prow["parent_type"]) if prow["parent_type"] else None

        # 3. 自身声明属性覆盖同名继承属性
        for ps in ontology_type.properties:
            nk = _norm_key(ps.name)
            if nk:
                by_norm[nk] = (ps, None)

        return sorted(by_norm.values(), key=lambda pair: pair[0].name.lower())

    def _refresh_table_row_count_unlocked(
        self, conn: sqlite3.Connection, *, catalog_table: str, key_col: str, key_val: str, tbl: str
    ) -> int:
        row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {_quote_ident(tbl)}").fetchone()
        cnt = int(row["cnt"]) if row is not None else 0
        conn.execute(
            f"UPDATE {catalog_table} SET row_count = ?, updated_at = ? WHERE {key_col} = ?",
            (cnt, _utc_now_iso(), key_val),
        )
        return cnt

    # -- 对象类型数据表（obj_*）物化与演进 --

    def ensure_object_table_unlocked(
        self,
        conn: sqlite3.Connection,
        ontology_type: OntologyType | str,
        *,
        _backfill_on_alter: bool = True,
    ) -> RelationalTableSpec | None:
        """创建或非破坏性演进对象类型对应的物理数据表（``obj_<slug>``）。"""
        if not self._has_catalog_tables(conn):
            return None

        if isinstance(ontology_type, str):
            type_name = ontology_type.strip()
            if not type_name:
                return None
            row = conn.execute(
                "SELECT * FROM ontology_types WHERE name = ? OR api_name = ?",
                (type_name, type_name),
            ).fetchone()
            if row is not None:
                ot = OntologyType(
                    name=str(row["name"]),
                    api_name=str(row["api_name"]) or str(row["name"]),
                    display_name=str(row["display_name"]) or str(row["name"]),
                    description=str(row["description"] or ""),
                    primary_key=str(row["primary_key"] or "id"),
                    title_property=str(row["title_property"] or "name"),
                    properties=[
                        PropertySpec.model_validate(p)
                        for p in json.loads(row["properties_json"] or "[]")
                    ],
                    implements=json.loads(row["implements_json"] or "[]"),
                    parent_type=str(row["parent_type"]) if row["parent_type"] else None,
                    version=int(row["version"] or 1),
                )
            else:
                ot = OntologyType(name=type_name, api_name=type_name, display_name=type_name)
        else:
            ot = ontology_type

        table_name = self._resolve_object_table_name_unlocked(conn, ot.name)
        q_tbl = _quote_ident(table_name)

        # 读取已有列映射与主键/标题映射以保持历史列名稳定，并检测元数据变更
        prev_cat = conn.execute(
            "SELECT primary_key_column, title_column, columns_json "
            "FROM ontology_object_tables WHERE object_type_name = ?",
            (ot.name,),
        ).fetchone()
        prev_pk_col = str(prev_cat["primary_key_column"]) if prev_cat is not None else ""
        prev_title_col = str(prev_cat["title_column"]) if prev_cat is not None else ""
        existing_col_by_prop: dict[str, RelationalTableColumn] = {}
        used_col_names: set[str] = set(_OBJECT_SYSTEM_COLUMNS)
        if prev_cat is not None:
            for item in json.loads(prev_cat["columns_json"] or "[]"):
                try:
                    col_spec = RelationalTableColumn.model_validate(item)
                    existing_col_by_prop[_norm_key(col_spec.property_name)] = col_spec
                    used_col_names.add(col_spec.column_name)
                except Exception:
                    continue

        effective_specs = self._collect_effective_property_specs_unlocked(conn, ot)
        columns: list[RelationalTableColumn] = []
        seen_prop_norms: set[str] = set()

        # 先保留既有目录列，避免因某次部分同步导致列丢失
        for norm_p, old_col in existing_col_by_prop.items():
            seen_prop_norms.add(norm_p)
            columns.append(old_col)

        col_idx_by_norm = {_norm_key(c.property_name): idx for idx, c in enumerate(columns)}
        for spec, inherited_from in effective_specs:
            nk = _norm_key(spec.name)
            if not nk:
                continue
            sql_type = _value_type_to_sql_type(spec.value_type)
            if nk in col_idx_by_norm:
                prev_col = columns[col_idx_by_norm[nk]]
                columns[col_idx_by_norm[nk]] = prev_col.model_copy(
                    update={
                        "value_type": spec.value_type,
                        "value_type_name": spec.value_type_name,
                        "required": spec.required,
                        "unit": spec.unit,
                        "inherited_from": inherited_from,
                    }
                )
            else:
                col_name = _sanitize_property_column(spec.name, used_col_names)
                new_col = RelationalTableColumn(
                    property_name=spec.name,
                    column_name=col_name,
                    sql_type=sql_type,
                    value_type=spec.value_type,
                    value_type_name=spec.value_type_name,
                    required=spec.required,
                    unit=spec.unit,
                    inherited_from=inherited_from,
                )
                col_idx_by_norm[nk] = len(columns)
                columns.append(new_col)

        # 创建物理表（若不存在）
        col_defs = [
            '"object_id" TEXT PRIMARY KEY',
            '"primary_key_value" TEXT NOT NULL DEFAULT \'\'',
            '"title" TEXT NOT NULL',
            '"canonical_key" TEXT NOT NULL DEFAULT \'\'',
            '"aliases_json" TEXT NOT NULL DEFAULT \'[]\'',
            '"summary" TEXT NOT NULL DEFAULT \'\'',
            '"domains_json" TEXT NOT NULL DEFAULT \'[]\'',
            '"source_doc_ids_json" TEXT NOT NULL DEFAULT \'[]\'',
            '"extra_properties_json" TEXT NOT NULL DEFAULT \'{}\'',
            '"created_at" TEXT NOT NULL',
            '"updated_at" TEXT NOT NULL',
        ]
        for col in columns:
            col_defs.append(f"{_quote_ident(col.column_name)} {col.sql_type}")
        col_defs.append('FOREIGN KEY ("object_id") REFERENCES entities(id) ON DELETE CASCADE')

        ddl = f"CREATE TABLE IF NOT EXISTS {q_tbl} (\n    " + ",\n    ".join(col_defs) + "\n)"
        conn.execute(ddl)

        # 检查已存在表缺失的属性列并执行非破坏性 ALTER TABLE ADD COLUMN
        physical_cols = {
            str(r["name"]) for r in conn.execute(f"PRAGMA table_info({q_tbl})").fetchall()
        }
        added_cols = 0
        for col in columns:
            if col.column_name not in physical_cols:
                conn.execute(
                    f"ALTER TABLE {q_tbl} ADD COLUMN {_quote_ident(col.column_name)} {col.sql_type}"
                )
                added_cols += 1

        idx_canon = _quote_ident(f"idx_{table_name[:48]}_canon")
        idx_pk = _quote_ident(f"idx_{table_name[:48]}_pk")
        conn.execute(f'CREATE INDEX IF NOT EXISTS {idx_canon} ON {q_tbl}("canonical_key")')
        conn.execute(f'CREATE INDEX IF NOT EXISTS {idx_pk} ON {q_tbl}("primary_key_value")')

        row_cnt_row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {q_tbl}").fetchone()
        row_count = int(row_cnt_row["cnt"]) if row_cnt_row is not None else 0
        now_iso = _utc_now_iso()

        pk_col_name = "object_id"
        if ot.primary_key and _norm_key(ot.primary_key) in col_idx_by_norm:
            pk_col_name = columns[col_idx_by_norm[_norm_key(ot.primary_key)]].column_name
        title_col_name = "title"
        if ot.title_property and _norm_key(ot.title_property) in col_idx_by_norm:
            title_col_name = columns[col_idx_by_norm[_norm_key(ot.title_property)]].column_name

        conn.execute(
            """
            INSERT INTO ontology_object_tables (
                object_type_name, table_name, primary_key_column, title_column,
                columns_json, schema_version, row_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(object_type_name) DO UPDATE SET
                table_name=excluded.table_name,
                primary_key_column=excluded.primary_key_column,
                title_column=excluded.title_column,
                columns_json=excluded.columns_json,
                schema_version=excluded.schema_version,
                row_count=excluded.row_count,
                updated_at=excluded.updated_at
            """,
            (
                ot.name,
                table_name,
                pk_col_name,
                title_col_name,
                json.dumps([c.model_dump() for c in columns], ensure_ascii=False),
                int(ot.version),
                row_count,
                now_iso,
            ),
        )

        spec_out = RelationalTableSpec(
            kind="object_table",
            ontology_name=ot.name,
            table_name=table_name,
            primary_key_column=pk_col_name,
            title_column=title_col_name,
            columns=columns,
            schema_version=int(ot.version),
            row_count=row_count,
            updated_at=datetime.fromisoformat(now_iso),
        )

        # 若为既有实体表新增了强类型属性列，或主键列/标题列映射发生变更，立即回填历史实例行，
        # 确保强类型列、primary_key_value、title 与 extra_properties_json 一致
        key_mapping_changed = bool(
            prev_cat is not None
            and (pk_col_name != prev_pk_col or title_col_name != prev_title_col)
        )
        if _backfill_on_alter and (added_cols > 0 or key_mapping_changed) and row_count > 0:
            ent_rows = conn.execute(
                "SELECT * FROM entities WHERE entity_type = ?",
                (ot.name,),
            ).fetchall()
            for er in ent_rows:
                ent_obj = EntityInstance(
                    id=str(er["id"]),
                    name=str(er["name"]),
                    entity_type=str(er["entity_type"]),
                    canonical_key=str(er["canonical_key"] or ""),
                    scope=str(er["scope"] or "global"),
                    aliases=list(json.loads(er["aliases_json"] or "[]")),
                    properties=dict(json.loads(er["properties_json"] or "{}")),
                    summary=str(er["summary"] or ""),
                    source_doc_ids=list(json.loads(er["source_doc_ids_json"] or "[]")),
                    source_chunk_ids=list(json.loads(er["source_chunk_ids_json"] or "[]")),
                    created_at=datetime.fromisoformat(str(er["created_at"])),
                    updated_at=datetime.fromisoformat(str(er["updated_at"])),
                )
                self.upsert_object_row_unlocked(conn, ent_obj, _ensure_spec=spec_out)

        return spec_out

    def upsert_object_row_unlocked(
        self,
        conn: sqlite3.Connection,
        entity: EntityInstance,
        *,
        domains: list[str] | None = None,
        _ensure_spec: RelationalTableSpec | None = None,
    ) -> str | None:
        """将对象实例写入其所属对象类型的独立关系表（``obj_<type>``）。"""
        if not self._has_catalog_tables(conn):
            return None
        spec = _ensure_spec or self.ensure_object_table_unlocked(
            conn, entity.entity_type, _backfill_on_alter=False
        )
        if spec is None:
            return None

        # 解析实体所属业务域（优先采用传入值，其次按文档域映射推导）
        resolved_domains = list(domains or [])
        if not resolved_domains and entity.source_doc_ids:
            placeholders = ",".join("?" for _ in entity.source_doc_ids)
            drows = conn.execute(
                f"SELECT DISTINCT domain_api_name FROM document_domains "
                f"WHERE document_id IN ({placeholders}) ORDER BY domain_api_name ASC",
                tuple(entity.source_doc_ids),
            ).fetchall()
            resolved_domains = [str(r["domain_api_name"]) for r in drows]

        col_by_norm: dict[str, RelationalTableColumn] = {
            _norm_key(c.property_name): c for c in spec.columns
        }
        prop_values: dict[str, Any] = {}
        extra_props: dict[str, Any] = {}

        for raw_k, raw_v in (entity.properties or {}).items():
            nk = _norm_key(raw_k)
            col = col_by_norm.get(nk)
            if col is not None:
                prop_values[col.column_name] = _coerce_sql_value(
                    raw_v,
                    value_type=col.value_type,
                    sql_type=col.sql_type,
                )
            else:
                extra_props[str(raw_k)] = raw_v

        # 提取业务主键值与标题值
        pk_value = entity.id
        pk_prop = prop_values.get(spec.primary_key_column)
        if spec.primary_key_column != "object_id" and pk_prop not in (
            None,
            "",
        ):
            pk_value = str(prop_values[spec.primary_key_column])
        elif entity.properties.get("primary_key_value"):
            pk_value = str(entity.properties["primary_key_value"])

        title_value = entity.name
        if spec.title_column != "title" and prop_values.get(spec.title_column) not in (None, ""):
            title_value = str(prop_values[spec.title_column])

        insert_cols = [
            "object_id",
            "primary_key_value",
            "title",
            "canonical_key",
            "aliases_json",
            "summary",
            "domains_json",
            "source_doc_ids_json",
            "extra_properties_json",
            "created_at",
            "updated_at",
        ]
        insert_vals: list[Any] = [
            entity.id,
            pk_value,
            title_value,
            entity.canonical_key or _norm_key(entity.name),
            json.dumps(entity.aliases, ensure_ascii=False),
            entity.summary,
            json.dumps(resolved_domains, ensure_ascii=False),
            json.dumps(entity.source_doc_ids, ensure_ascii=False),
            json.dumps(extra_props, ensure_ascii=False, default=str),
            entity.created_at.isoformat(),
            entity.updated_at.isoformat(),
        ]
        for col in spec.columns:
            insert_cols.append(col.column_name)
            insert_vals.append(prop_values.get(col.column_name))

        q_tbl = _quote_ident(spec.table_name)
        q_cols = ", ".join(_quote_ident(c) for c in insert_cols)
        placeholders = ", ".join("?" for _ in insert_cols)
        update_assigns = ", ".join(
            f"{_quote_ident(c)}=excluded.{_quote_ident(c)}"
            for c in insert_cols
            if c not in {"object_id", "created_at"}
        )

        conn.execute(
            f"INSERT INTO {q_tbl} ({q_cols}) VALUES ({placeholders}) "
            f"ON CONFLICT(\"object_id\") DO UPDATE SET {update_assigns}",
            tuple(insert_vals),
        )
        self._refresh_table_row_count_unlocked(
            conn,
            catalog_table="ontology_object_tables",
            key_col="object_type_name",
            key_val=spec.ontology_name,
            tbl=spec.table_name,
        )
        return spec.table_name

    def delete_object_row_unlocked(
        self,
        conn: sqlite3.Connection,
        entity_id: str,
        *,
        entity_type: str | None = None,
    ) -> None:
        """从对象类型数据表中删除对应实例行并刷新行数统计。"""
        if not self._has_catalog_tables(conn):
            return
        if entity_type:
            rows = conn.execute(
                "SELECT object_type_name, table_name FROM ontology_object_tables "
                "WHERE object_type_name = ?",
                (entity_type,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT object_type_name, table_name FROM ontology_object_tables"
            ).fetchall()
        for row in rows:
            tbl = _validate_ident(str(row["table_name"]))
            cur = conn.execute(
                f'DELETE FROM {_quote_ident(tbl)} WHERE "object_id" = ?',
                (entity_id,),
            )
            if cur.rowcount > 0:
                self._refresh_table_row_count_unlocked(
                    conn,
                    catalog_table="ontology_object_tables",
                    key_col="object_type_name",
                    key_val=str(row["object_type_name"]),
                    tbl=tbl,
                )

    # -- 关系类型关联表（lnk_*）物化与演进 --

    def ensure_link_table_unlocked(
        self,
        conn: sqlite3.Connection,
        link_type: LinkTypeDefinition | str,
    ) -> RelationalTableSpec | None:
        """创建或更新关系类型对应的物理关联表（``lnk_<slug>``）。"""
        if not self._has_catalog_tables(conn):
            return None

        if isinstance(link_type, str):
            rel_api = link_type.strip().upper()
            if not rel_api:
                return None
            row = conn.execute(
                "SELECT * FROM ontology_link_types WHERE api_name = ?",
                (rel_api,),
            ).fetchone()
            if row is not None:
                lt = LinkTypeDefinition(
                    api_name=str(row["api_name"]),
                    display_name=str(row["display_name"] or row["api_name"]),
                    description=str(row["description"] or ""),
                    source_object_types=json.loads(row["source_object_types_json"] or "[]"),
                    target_object_types=json.loads(row["target_object_types_json"] or "[]"),
                    cardinality=str(row["cardinality"] or "MANY_TO_MANY"),
                    version=int(row["version"] or 1),
                )
            else:
                lt = LinkTypeDefinition(api_name=rel_api, display_name=rel_api)
        else:
            lt = link_type.model_copy(update={"api_name": link_type.api_name.strip().upper()})

        table_name = self._resolve_link_table_name_unlocked(conn, lt.api_name)
        q_tbl = _quote_ident(table_name)

        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {q_tbl} (
                "link_id" TEXT PRIMARY KEY,
                "source_object_id" TEXT NOT NULL,
                "source_object_type" TEXT NOT NULL DEFAULT '',
                "source_table_name" TEXT NOT NULL DEFAULT '',
                "target_object_id" TEXT NOT NULL,
                "target_object_type" TEXT NOT NULL DEFAULT '',
                "target_table_name" TEXT NOT NULL DEFAULT '',
                "status" TEXT NOT NULL DEFAULT 'active',
                "condition" TEXT NOT NULL DEFAULT '',
                "evidence_excerpt" TEXT NOT NULL DEFAULT '',
                "weight" REAL NOT NULL DEFAULT 1.0,
                "properties_json" TEXT NOT NULL DEFAULT '{{}}',
                "source_doc_id" TEXT NOT NULL DEFAULT '',
                "created_at" TEXT NOT NULL,
                FOREIGN KEY ("link_id") REFERENCES entity_links(id) ON DELETE CASCADE,
                FOREIGN KEY ("source_object_id") REFERENCES entities(id) ON DELETE CASCADE,
                FOREIGN KEY ("target_object_id") REFERENCES entities(id) ON DELETE CASCADE
            )
            """
        )

        idx_pair = _quote_ident(f"idx_{table_name[:48]}_pair")
        idx_src = _quote_ident(f"idx_{table_name[:48]}_src")
        idx_tgt = _quote_ident(f"idx_{table_name[:48]}_tgt")
        conn.execute(
            f'CREATE UNIQUE INDEX IF NOT EXISTS {idx_pair} '
            f'ON {q_tbl}("source_object_id", "target_object_id")'
        )
        conn.execute(f'CREATE INDEX IF NOT EXISTS {idx_src} ON {q_tbl}("source_object_id")')
        conn.execute(f'CREATE INDEX IF NOT EXISTS {idx_tgt} ON {q_tbl}("target_object_id")')

        row_cnt_row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {q_tbl}").fetchone()
        row_count = int(row_cnt_row["cnt"]) if row_cnt_row is not None else 0
        now_iso = _utc_now_iso()

        conn.execute(
            """
            INSERT INTO ontology_link_tables (
                link_type_api_name, table_name, source_object_types_json,
                target_object_types_json, cardinality, schema_version, row_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(link_type_api_name) DO UPDATE SET
                table_name=excluded.table_name,
                source_object_types_json=excluded.source_object_types_json,
                target_object_types_json=excluded.target_object_types_json,
                cardinality=excluded.cardinality,
                schema_version=excluded.schema_version,
                row_count=excluded.row_count,
                updated_at=excluded.updated_at
            """,
            (
                lt.api_name,
                table_name,
                json.dumps(lt.source_object_types, ensure_ascii=False),
                json.dumps(lt.target_object_types, ensure_ascii=False),
                lt.cardinality or "MANY_TO_MANY",
                int(lt.version),
                row_count,
                now_iso,
            ),
        )

        return RelationalTableSpec(
            kind="link_table",
            ontology_name=lt.api_name,
            table_name=table_name,
            primary_key_column="link_id",
            title_column="status",
            source_object_types=list(lt.source_object_types),
            target_object_types=list(lt.target_object_types),
            cardinality=lt.cardinality or "MANY_TO_MANY",
            schema_version=int(lt.version),
            row_count=row_count,
            updated_at=datetime.fromisoformat(now_iso),
        )

    def upsert_link_row_unlocked(
        self,
        conn: sqlite3.Connection,
        link: RelationLink,
    ) -> str | None:
        """将有向关系实例写入对应关系类型的关联表（``lnk_<rel>``）。"""
        if not self._has_catalog_tables(conn):
            return None
        rel_api = link.relation_type.strip().upper()
        spec = self.ensure_link_table_unlocked(conn, rel_api)
        if spec is None:
            return None

        src_row = conn.execute(
            "SELECT entity_type FROM entities WHERE id = ?", (link.source_entity_id,)
        ).fetchone()
        tgt_row = conn.execute(
            "SELECT entity_type FROM entities WHERE id = ?", (link.target_entity_id,)
        ).fetchone()
        src_type = str(src_row["entity_type"]) if src_row is not None else ""
        tgt_type = str(tgt_row["entity_type"]) if tgt_row is not None else ""

        src_tbl = ""
        if src_type:
            st_row = conn.execute(
                "SELECT table_name FROM ontology_object_tables WHERE object_type_name = ?",
                (src_type,),
            ).fetchone()
            src_tbl = str(st_row["table_name"]) if st_row is not None else ""
        tgt_tbl = ""
        if tgt_type:
            tt_row = conn.execute(
                "SELECT table_name FROM ontology_object_tables WHERE object_type_name = ?",
                (tgt_type,),
            ).fetchone()
            tgt_tbl = str(tt_row["table_name"]) if tt_row is not None else ""

        q_tbl = _quote_ident(spec.table_name)
        # 若同一对 (source_object_id, target_object_id) 曾存在不同 link_id 的历史残余行，
        # 先予以清理，避免唯一索引冲突
        conn.execute(
            f'DELETE FROM {q_tbl} '
            'WHERE "source_object_id" = ? AND "target_object_id" = ? AND "link_id" != ?',
            (link.source_entity_id, link.target_entity_id, link.id),
        )
        conn.execute(
            f"""
            INSERT INTO {q_tbl} (
                "link_id", "source_object_id", "source_object_type", "source_table_name",
                "target_object_id", "target_object_type", "target_table_name",
                "status", "condition", "evidence_excerpt", "weight",
                "properties_json", "source_doc_id", "created_at"
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT("link_id") DO UPDATE SET
                "source_object_id"=excluded."source_object_id",
                "source_object_type"=excluded."source_object_type",
                "source_table_name"=excluded."source_table_name",
                "target_object_id"=excluded."target_object_id",
                "target_object_type"=excluded."target_object_type",
                "target_table_name"=excluded."target_table_name",
                "status"=excluded."status",
                "condition"=excluded."condition",
                "evidence_excerpt"=excluded."evidence_excerpt",
                "weight"=excluded."weight",
                "properties_json"=excluded."properties_json",
                "source_doc_id"=excluded."source_doc_id"
            """,
            (
                link.id,
                link.source_entity_id,
                src_type,
                src_tbl,
                link.target_entity_id,
                tgt_type,
                tgt_tbl,
                link.status or "active",
                link.condition or "",
                link.evidence_excerpt or "",
                float(link.weight),
                json.dumps(link.properties, ensure_ascii=False),
                link.source_doc_id or "",
                link.created_at.isoformat(),
            ),
        )
        self._refresh_table_row_count_unlocked(
            conn,
            catalog_table="ontology_link_tables",
            key_col="link_type_api_name",
            key_val=spec.ontology_name,
            tbl=spec.table_name,
        )
        return spec.table_name

    def delete_link_row_unlocked(
        self,
        conn: sqlite3.Connection,
        link_id: str,
        *,
        relation_type: str | None = None,
    ) -> None:
        """从关系关联表中删除指定关系行并刷新行数统计。"""
        if not self._has_catalog_tables(conn):
            return
        if relation_type:
            rows = conn.execute(
                "SELECT link_type_api_name, table_name FROM ontology_link_tables "
                "WHERE link_type_api_name = ?",
                (relation_type.strip().upper(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT link_type_api_name, table_name FROM ontology_link_tables"
            ).fetchall()
        for row in rows:
            tbl = _validate_ident(str(row["table_name"]))
            cur = conn.execute(
                f'DELETE FROM {_quote_ident(tbl)} WHERE "link_id" = ?',
                (link_id,),
            )
            if cur.rowcount > 0:
                self._refresh_table_row_count_unlocked(
                    conn,
                    catalog_table="ontology_link_tables",
                    key_col="link_type_api_name",
                    key_val=str(row["link_type_api_name"]),
                    tbl=tbl,
                )

    def find_entity_id_by_primary_key_unlocked(
        self,
        conn: sqlite3.Connection,
        object_type_name: str,
        primary_key_value: str,
    ) -> str | None:
        """按 Palantir 范式的 `(ObjectType, primary_key_value)` 在实体表中唯一定位对象 ID。"""
        clean_type = (object_type_name or "").strip()
        clean_pk = (primary_key_value or "").strip()
        if not clean_type or not clean_pk or not self._has_catalog_tables(conn):
            return None
        row = conn.execute(
            "SELECT table_name FROM ontology_object_tables WHERE object_type_name = ?",
            (clean_type,),
        ).fetchone()
        if row is None:
            return None
        tbl = _validate_ident(str(row["table_name"]))
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
        ).fetchone()
        if exists is None:
            return None
        hit = conn.execute(
            f'SELECT "object_id" FROM {_quote_ident(tbl)} WHERE "primary_key_value" = ? LIMIT 1',
            (clean_pk,),
        ).fetchone()
        return str(hit["object_id"]) if hit is not None else None

    def find_entity_id_by_primary_key(
        self,
        object_type_name: str,
        primary_key_value: str,
    ) -> str | None:
        """加锁按 `(ObjectType, primary_key_value)` 定位对象 ID。"""
        with self.db.lock:
            return self.find_entity_id_by_primary_key_unlocked(
                self.db.conn, object_type_name, primary_key_value
            )

    def refresh_links_for_entity_unlocked(
        self,
        conn: sqlite3.Connection,
        entity_id: str,
    ) -> int:
        """当实体的对象类型发生变更时，同步刷新所有关联表中的源/目标类型与表名引用。"""
        if not entity_id or not self._has_catalog_tables(conn):
            return 0
        ent_row = conn.execute(
            "SELECT entity_type FROM entities WHERE id = ?", (entity_id,)
        ).fetchone()
        if ent_row is None:
            return 0
        ent_type = str(ent_row["entity_type"])
        tbl_row = conn.execute(
            "SELECT table_name FROM ontology_object_tables WHERE object_type_name = ?",
            (ent_type,),
        ).fetchone()
        ent_tbl = str(tbl_row["table_name"]) if tbl_row is not None else ""

        updated = 0
        for row in conn.execute("SELECT table_name FROM ontology_link_tables").fetchall():
            lnk_tbl = _validate_ident(str(row["table_name"]))
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (lnk_tbl,)
            ).fetchone()
            if exists is None:
                continue
            q_tbl = _quote_ident(lnk_tbl)
            cur_src = conn.execute(
                f'UPDATE {q_tbl} SET "source_object_type" = ?, "source_table_name" = ? '
                'WHERE "source_object_id" = ?',
                (ent_type, ent_tbl, entity_id),
            )
            cur_tgt = conn.execute(
                f'UPDATE {q_tbl} SET "target_object_type" = ?, "target_table_name" = ? '
                'WHERE "target_object_id" = ?',
                (ent_type, ent_tbl, entity_id),
            )
            updated += max(0, cur_src.rowcount) + max(0, cur_tgt.rowcount)
        return updated

    def sync_descendant_object_tables_unlocked(
        self,
        conn: sqlite3.Connection,
        *,
        interface_name: str | None = None,
        parent_type_name: str | None = None,
    ) -> int:
        """当 Interface 或父 ObjectType 演化新增属性时，级联演进所有下属实体表并回填历史行。"""
        if not self._has_catalog_tables(conn):
            return 0
        target_ifaces: set[str] = set()
        if interface_name and interface_name.strip():
            root_iface = interface_name.strip()
            target_ifaces.add(root_iface)
            iface_exists = (
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ontology_interfaces'"
                ).fetchone()
                is not None
            )
            if iface_exists:
                iface_rows = conn.execute(
                    "SELECT name, extends_json FROM ontology_interfaces"
                ).fetchall()
                children_by_iface: dict[str, set[str]] = {}
                for r in iface_rows:
                    iname = str(r["name"])
                    for ext in json.loads(r["extends_json"] or "[]"):
                        if ext:
                            children_by_iface.setdefault(str(ext), set()).add(iname)
                queue = [root_iface]
                while queue:
                    curr = queue.pop(0)
                    for ch in children_by_iface.get(curr, set()):
                        if ch not in target_ifaces:
                            target_ifaces.add(ch)
                            queue.append(ch)

        ot_rows = conn.execute(
            "SELECT name, implements_json, parent_type FROM ontology_types"
        ).fetchall()
        children_by_type: dict[str, set[str]] = {}
        affected_types: set[str] = set()
        for r in ot_rows:
            ot_name = str(r["name"])
            parent = str(r["parent_type"]) if r["parent_type"] else ""
            if parent:
                children_by_type.setdefault(parent, set()).add(ot_name)
            impls = {str(x) for x in json.loads(r["implements_json"] or "[]") if x}
            if target_ifaces and (impls & target_ifaces):
                affected_types.add(ot_name)

        seed_parents: list[str] = list(affected_types)
        if parent_type_name and parent_type_name.strip():
            seed_parents.append(parent_type_name.strip())
        visited_parents: set[str] = set(seed_parents)
        while seed_parents:
            curr = seed_parents.pop(0)
            for child_ot in children_by_type.get(curr, set()):
                affected_types.add(child_ot)
                if child_ot not in visited_parents:
                    visited_parents.add(child_ot)
                    seed_parents.append(child_ot)

        synced = 0
        for ot_name in sorted(affected_types):
            spec_res = self.ensure_object_table_unlocked(
                conn, ot_name, _backfill_on_alter=True
            )
            if spec_res is not None:
                synced += 1
        return synced

    def refresh_object_domains_for_documents_unlocked(
        self,
        conn: sqlite3.Connection,
        doc_ids: list[str] | set[str],
    ) -> int:
        """当文档业务域归属发生变更时，同步刷新受影响实体在对应 `obj_*` 表中的 `domains_json`。"""
        clean_docs = {str(d).strip() for d in doc_ids if str(d or "").strip()}
        if not clean_docs or not self._has_catalog_tables(conn):
            return 0
        tbl_by_type = {
            str(r["object_type_name"]): _validate_ident(str(r["table_name"]))
            for r in conn.execute(
                "SELECT object_type_name, table_name FROM ontology_object_tables"
            ).fetchall()
        }
        if not tbl_by_type:
            return 0
        ent_rows = conn.execute(
            "SELECT id, entity_type, source_doc_ids_json FROM entities"
        ).fetchall()
        updated = 0
        for er in ent_rows:
            src_docs = list(json.loads(er["source_doc_ids_json"] or "[]"))
            if not (clean_docs & set(src_docs)):
                continue
            tbl = tbl_by_type.get(str(er["entity_type"]))
            if not tbl:
                continue
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
            ).fetchone()
            if exists is None:
                continue
            if src_docs:
                placeholders = ",".join("?" for _ in src_docs)
                drows = conn.execute(
                    f"SELECT DISTINCT domain_api_name FROM document_domains "
                    f"WHERE document_id IN ({placeholders}) ORDER BY domain_api_name ASC",
                    tuple(src_docs),
                ).fetchall()
                resolved_domains = [str(r["domain_api_name"]) for r in drows]
            else:
                resolved_domains = []
            cur = conn.execute(
                f'UPDATE {_quote_ident(tbl)} SET "domains_json" = ? WHERE "object_id" = ?',
                (json.dumps(resolved_domains, ensure_ascii=False), str(er["id"])),
            )
            if cur.rowcount > 0:
                updated += 1
        return updated

    def refresh_all_row_counts_unlocked(self, conn: sqlite3.Connection) -> None:
        """重新统计所有已物化实体表与关联表的实时行数（级联删除后调用）。"""
        if not self._has_catalog_tables(conn):
            return
        for row in conn.execute(
            "SELECT object_type_name, table_name FROM ontology_object_tables"
        ).fetchall():
            tbl = _validate_ident(str(row["table_name"]))
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
            ).fetchone()
            if exists is not None:
                self._refresh_table_row_count_unlocked(
                    conn,
                    catalog_table="ontology_object_tables",
                    key_col="object_type_name",
                    key_val=str(row["object_type_name"]),
                    tbl=tbl,
                )
        for row in conn.execute(
            "SELECT link_type_api_name, table_name FROM ontology_link_tables"
        ).fetchall():
            tbl = _validate_ident(str(row["table_name"]))
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
            ).fetchone()
            if exists is not None:
                self._refresh_table_row_count_unlocked(
                    conn,
                    catalog_table="ontology_link_tables",
                    key_col="link_type_api_name",
                    key_val=str(row["link_type_api_name"]),
                    tbl=tbl,
                )

    def sync_all_unlocked(self, conn: sqlite3.Connection) -> dict[str, int]:
        """幂等全量物化所有已注册对象类型表、关系关联表及其中实例行。"""
        if not self._has_catalog_tables(conn):
            return {"object_tables": 0, "link_tables": 0, "object_rows": 0, "link_rows": 0}

        ot_rows = conn.execute("SELECT name FROM ontology_types ORDER BY name ASC").fetchall()
        for row in ot_rows:
            self.ensure_object_table_unlocked(conn, str(row["name"]))

        lt_rows = conn.execute(
            "SELECT api_name FROM ontology_link_types ORDER BY api_name ASC"
        ).fetchall()
        for row in lt_rows:
            self.ensure_link_table_unlocked(conn, str(row["api_name"]))

        ent_rows = conn.execute("SELECT * FROM entities ORDER BY created_at ASC").fetchall()
        object_rows = 0
        for row in ent_rows:
            entity = EntityInstance(
                id=str(row["id"]),
                name=str(row["name"]),
                entity_type=str(row["entity_type"]),
                canonical_key=str(row["canonical_key"] or row["normalized_name"]),
                scope=str(row["scope"] or "global"),
                aliases=json.loads(row["aliases_json"] or "[]"),
                properties=json.loads(row["properties_json"] or "{}"),
                summary=str(row["summary"] or ""),
                source_doc_ids=json.loads(row["source_doc_ids_json"] or "[]"),
                source_chunk_ids=json.loads(row["source_chunk_ids_json"] or "[]"),
                created_at=datetime.fromisoformat(str(row["created_at"])),
                updated_at=datetime.fromisoformat(str(row["updated_at"])),
            )
            self.upsert_object_row_unlocked(conn, entity)
            object_rows += 1

        link_rows_data = conn.execute(
            "SELECT * FROM entity_links ORDER BY created_at ASC"
        ).fetchall()
        link_rows = 0
        for row in link_rows_data:
            link = RelationLink(
                id=str(row["id"]),
                source_entity_id=str(row["source_entity_id"]),
                relation_type=str(row["relation_type"]),
                target_entity_id=str(row["target_entity_id"]),
                status=str(row["status"] or "active"),
                condition=str(row["condition"] or ""),
                evidence_excerpt=str(row["evidence_excerpt"] or ""),
                properties=json.loads(row["properties_json"] or "{}"),
                weight=float(row["weight"]),
                source_doc_id=str(row["source_doc_id"] or ""),
                evidence_chunk_id=row["evidence_chunk_id"],
                created_at=datetime.fromisoformat(str(row["created_at"])),
            )
            self.upsert_link_row_unlocked(conn, link)
            link_rows += 1

        self.refresh_all_row_counts_unlocked(conn)
        obj_tbl_cnt = int(
            conn.execute("SELECT COUNT(*) FROM ontology_object_tables").fetchone()[0]
        )
        lnk_tbl_cnt = int(
            conn.execute("SELECT COUNT(*) FROM ontology_link_tables").fetchone()[0]
        )
        return {
            "object_tables": obj_tbl_cnt,
            "link_tables": lnk_tbl_cnt,
            "object_rows": object_rows,
            "link_rows": link_rows,
        }

    def sync_all(self) -> dict[str, int]:
        """加锁执行全量实体表与关联表同步物化。"""
        with self.db.lock, self.db.conn:
            return self.sync_all_unlocked(self.db.conn)

    # -- 只读查询接口（供 REST API v2 与 MCP 工具使用） --

    @staticmethod
    def _row_to_object_table_spec(row: sqlite3.Row) -> RelationalTableSpec:
        cols = [
            RelationalTableColumn.model_validate(c)
            for c in json.loads(row["columns_json"] or "[]")
        ]
        return RelationalTableSpec(
            kind="object_table",
            ontology_name=str(row["object_type_name"]),
            table_name=str(row["table_name"]),
            primary_key_column=str(row["primary_key_column"] or "object_id"),
            title_column=str(row["title_column"] or "title"),
            columns=cols,
            schema_version=int(row["schema_version"] or 1),
            row_count=int(row["row_count"] or 0),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
        )

    @staticmethod
    def _row_to_link_table_spec(row: sqlite3.Row) -> RelationalTableSpec:
        return RelationalTableSpec(
            kind="link_table",
            ontology_name=str(row["link_type_api_name"]),
            table_name=str(row["table_name"]),
            primary_key_column="link_id",
            title_column="status",
            source_object_types=list(json.loads(row["source_object_types_json"] or "[]")),
            target_object_types=list(json.loads(row["target_object_types_json"] or "[]")),
            cardinality=str(row["cardinality"] or "MANY_TO_MANY"),
            schema_version=int(row["schema_version"] or 1),
            row_count=int(row["row_count"] or 0),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
        )

    def list_object_tables(self) -> list[RelationalTableSpec]:
        with self.db.lock:
            if not self._has_catalog_tables(self.db.conn):
                return []
            rows = self.db.conn.execute(
                "SELECT * FROM ontology_object_tables ORDER BY row_count DESC, object_type_name ASC"
            ).fetchall()
        return [self._row_to_object_table_spec(r) for r in rows]

    def list_link_tables(self) -> list[RelationalTableSpec]:
        with self.db.lock:
            if not self._has_catalog_tables(self.db.conn):
                return []
            rows = self.db.conn.execute(
                "SELECT * FROM ontology_link_tables ORDER BY row_count DESC, link_type_api_name ASC"
            ).fetchall()
        return [self._row_to_link_table_spec(r) for r in rows]

    def get_object_table(self, name_or_table: str) -> RelationalTableSpec | None:
        key = (name_or_table or "").strip()
        if not key:
            return None
        with self.db.lock:
            if not self._has_catalog_tables(self.db.conn):
                return None
            row = self.db.conn.execute(
                """
                SELECT * FROM ontology_object_tables
                WHERE object_type_name = ? OR table_name = ?
                LIMIT 1
                """,
                (key, key),
            ).fetchone()
        return self._row_to_object_table_spec(row) if row is not None else None

    def get_link_table(self, name_or_table: str) -> RelationalTableSpec | None:
        key = (name_or_table or "").strip()
        if not key:
            return None
        with self.db.lock:
            if not self._has_catalog_tables(self.db.conn):
                return None
            row = self.db.conn.execute(
                """
                SELECT * FROM ontology_link_tables
                WHERE link_type_api_name = ? OR table_name = ?
                LIMIT 1
                """,
                (key.upper(), key),
            ).fetchone()
        return self._row_to_link_table_spec(row) if row is not None else None

    def query_table_rows(
        self,
        table_or_type: str,
        *,
        limit: int = 50,
        offset: int = 0,
        search: str | None = None,
    ) -> dict[str, Any]:
        """严格按目录白名单查询指定 ``obj_*`` 或 ``lnk_*`` 表中的实例行。"""
        spec = self.get_object_table(table_or_type) or self.get_link_table(table_or_type)
        if spec is None:
            raise ValueError(f"未找到对应的实体数据表或关系关联表：{table_or_type!r}")

        safe_limit = max(1, min(int(limit), 500))
        safe_offset = max(0, int(offset))
        q_tbl = _quote_ident(spec.table_name)

        with self.db.lock:
            col_info = self.db.conn.execute(f"PRAGMA table_info({q_tbl})").fetchall()
            physical_cols = [
                {"name": str(c["name"]), "sql_type": str(c["type"]), "pk": bool(c["pk"])}
                for c in col_info
            ]

            where_sql = ""
            params: list[Any] = []
            cleaned_search = (search or "").strip()
            if cleaned_search:
                escaped = (
                    cleaned_search.lower()
                    .replace("\\", "\\\\")
                    .replace("%", "\\%")
                    .replace("_", "\\_")
                )
                pattern = f"%{escaped}%"
                if spec.kind == "object_table":
                    where_sql = (
                        'WHERE LOWER("title") LIKE ? ESCAPE \'\\\' '
                        'OR LOWER("canonical_key") LIKE ? ESCAPE \'\\\' '
                        'OR LOWER("aliases_json") LIKE ? ESCAPE \'\\\' '
                        'OR LOWER("summary") LIKE ? ESCAPE \'\\\''
                    )
                    params.extend([pattern, pattern, pattern, pattern])
                else:
                    where_sql = (
                        'WHERE LOWER("source_object_type") LIKE ? ESCAPE \'\\\' '
                        'OR LOWER("target_object_type") LIKE ? ESCAPE \'\\\' '
                        'OR LOWER("status") LIKE ? ESCAPE \'\\\' '
                        'OR LOWER("condition") LIKE ? ESCAPE \'\\\' '
                        'OR LOWER("evidence_excerpt") LIKE ? ESCAPE \'\\\''
                    )
                    params.extend([pattern, pattern, pattern, pattern, pattern])

            total_row = self.db.conn.execute(
                f"SELECT COUNT(*) AS cnt FROM {q_tbl} {where_sql}",
                tuple(params),
            ).fetchone()
            total_count = int(total_row["cnt"]) if total_row is not None else 0

            order_col = (
                '"updated_at" DESC, "object_id" ASC'
                if spec.kind == "object_table"
                else '"created_at" DESC, "link_id" ASC'
            )
            rows = self.db.conn.execute(
                f"SELECT * FROM {q_tbl} {where_sql} ORDER BY {order_col} LIMIT ? OFFSET ?",
                (*params, safe_limit, safe_offset),
            ).fetchall()

        records: list[dict[str, Any]] = []
        json_cols = (
            "aliases_json",
            "domains_json",
            "source_doc_ids_json",
            "extra_properties_json",
            "properties_json",
        )
        for r in rows:
            rec = dict(r)
            for json_col in json_cols:
                if json_col in rec and isinstance(rec[json_col], str):
                    with contextlib.suppress(ValueError):
                        rec[json_col[:-5]] = json.loads(rec[json_col])
            records.append(rec)

        return {
            "table": spec.model_dump(mode="json"),
            "columns": physical_cols,
            "total_count": total_count,
            "offset": safe_offset,
            "limit": safe_limit,
            "rows": records,
        }
