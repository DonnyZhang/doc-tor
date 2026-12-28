"""Pure-Python AST static analyzer, code chunker, test-linkage & maturity scorer.

Extracts a deterministic two-layer Code Ontology from Python repositories using only the
Python standard library (``ast``, ``tomllib``):

1. Structural layer (FQN-scoped, zero hallucination):
   Repository -> CodeModule -> CodeClass / DataSchema / CodeFunction / CodeMethod / ApiEndpoint
   with directed CONTAINS, IMPORTS, INHERITS, CALLS, EXPOSES, USES_DEP, and TESTED_BY links.
2. Semantic & quality layer:
   Reusable Capability links (PROVIDES_CAPABILITY) and transparent maturity scores.
"""

from __future__ import annotations

import ast
import hashlib
import re
import sys
import tomllib
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from doc_tor.code.schema import CAPABILITY_RULES, IMPORT_TO_PACKAGE, CapabilityRule
from doc_tor.models.document import Chunk, ChunkMetadata, Document, DocumentFormat
from doc_tor.models.ontology import EntityInstance, RelationLink
from doc_tor.storage.fts import split_code_identifier
from doc_tor.storage.gdrive import _git_info, collect_repo_files

_DATA_SCHEMA_BASES: frozenset[str] = frozenset(
    {"BaseModel", "BaseSettings", "TypedDict", "Enum", "StrEnum", "IntEnum", "NamedTuple"}
)
_HTTP_METHODS: frozenset[str] = frozenset(
    {"get", "post", "put", "patch", "delete", "options", "head"}
)
_STDLIB_MODULES: frozenset[str] = getattr(sys, "stdlib_module_names", frozenset())
_DEP_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass
class AnalyzedSymbol:
    """Intermediate representation of an extracted Python class/function/method/schema."""

    fqn: str
    name: str
    entity_type: str  # CodeClass | DataSchema | CodeFunction | CodeMethod
    module_name: str
    rel_path: str
    start_line: int
    end_line: int
    signature: str = ""
    docstring: str = ""
    parent_class_fqn: str | None = None
    bases: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    is_async: bool = False
    is_protocol: bool = False
    schema_kind: str = ""
    complexity: int = 1
    type_hint_ratio: float = 0.0
    decorators: list[str] = field(default_factory=list)
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    raw_calls: list[tuple[str, int]] = field(default_factory=list)
    attr_types: dict[str, str] = field(default_factory=dict)
    return_type: str = ""
    local_var_types: dict[str, str] = field(default_factory=dict)
    local_var_factories: dict[str, str] = field(default_factory=dict)
    referenced_types: list[str] = field(default_factory=list)
    source_code: str = ""
    test_refs: set[str] = field(default_factory=set)
    in_degree: int = 0
    maturity_score: float = 0.0
    maturity_breakdown: dict[str, float] = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)
    chunk_id: str | None = None


@dataclass
class AnalyzedModule:
    """Intermediate representation of an analyzed Python source file."""

    repo_name: str
    rel_path: str
    module_name: str
    is_test: bool
    source: str
    lines: list[str]
    content_hash: str
    docstring: str = ""
    imports: dict[str, str] = field(default_factory=dict)  # local_alias -> target module/symbol
    imported_modules: list[tuple[str, int]] = field(default_factory=list)
    external_imports: set[str] = field(default_factory=set)
    symbols: list[AnalyzedSymbol] = field(default_factory=list)
    test_refs: set[str] = field(default_factory=set)
    in_degree: int = 0
    maturity_score: float = 0.0
    capabilities: list[str] = field(default_factory=list)
    doc_id: str = ""


@dataclass
class CodeAnalysisResult:
    """Complete repository analysis ready to index into SQLite, FTS5, vectors, and ontology."""

    repo_name: str
    commit_sha: str
    branch: str
    documents: list[Document]
    chunks_by_doc: dict[str, list[Chunk]]
    entities: list[EntityInstance]
    links: list[RelationLink]
    stats: dict[str, Any]


def path_to_module_name(rel_posix: str) -> str:
    """Convert a repo-relative path like ``src/doc_tor/pipeline.py`` to ``doc_tor.pipeline``."""
    cleaned = rel_posix
    if cleaned.startswith("src/"):
        cleaned = cleaned.removeprefix("src/")
    if cleaned.endswith("/__init__.py"):
        cleaned = cleaned.removesuffix("/__init__.py")
    elif cleaned == "__init__.py":
        cleaned = "root"
    elif cleaned.endswith(".py"):
        cleaned = cleaned.removesuffix(".py")
    return cleaned.replace("/", ".")


def _is_test_path(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    filename = parts[-1]
    return (
        "tests" in parts
        or "test" in parts
        or filename.startswith("test_")
        or filename.endswith("_test.py")
    )


def _unparse_safe(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def _cyclomatic_complexity(node: ast.AST) -> int:
    """Approximate cyclomatic complexity by counting control-flow decision points."""
    score = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
                ast.IfExp,
                ast.Assert,
                ast.comprehension,
            ),
        ):
            score += 1
        elif isinstance(child, ast.BoolOp):
            score += max(0, len(child.values) - 1)
        elif hasattr(ast, "match_case") and isinstance(child, ast.match_case):
            score += 1
    return score


def _func_signature_and_typing(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, float]:
    args = node.args
    all_args = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if args.vararg:
        all_args.append(args.vararg)
    if args.kwarg:
        all_args.append(args.kwarg)

    non_self = [a for a in all_args if a.arg not in {"self", "cls"}]
    annotated = sum(1 for a in non_self if a.annotation is not None)
    total_slots = len(non_self) + 1  # +1 for return type
    if node.returns is not None:
        annotated += 1
    ratio = annotated / total_slots if total_slots > 0 else 1.0

    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    arg_str = _unparse_safe(args)
    ret_str = f" -> {_unparse_safe(node.returns)}" if node.returns is not None else ""
    sig = f"{prefix} {node.name}({arg_str}){ret_str}"
    return sig, round(ratio, 3)


def _extract_endpoints(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    rel_path: str,
) -> list[dict[str, Any]]:
    endpoints: list[dict[str, Any]] = []
    for dec in node.decorator_list:
        if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
            continue
        attr = dec.func.attr.lower()
        target_name = _unparse_safe(dec.func.value).lower()
        if attr in _HTTP_METHODS and any(
            k in target_name for k in ("router", "app", "application")
        ):
            route_path = ""
            if (
                dec.args
                and isinstance(dec.args[0], ast.Constant)
                and isinstance(dec.args[0].value, str)
            ):
                route_path = dec.args[0].value
            endpoints.append(
                {
                    "kind": "http",
                    "method": attr.upper(),
                    "path": route_path or "/",
                    "line": getattr(dec, "lineno", node.lineno),
                    "rel_path": rel_path,
                }
            )
        elif attr == "command":
            cmd_name = node.name.replace("_", "-")
            if (
                dec.args
                and isinstance(dec.args[0], ast.Constant)
                and isinstance(dec.args[0].value, str)
            ):
                cmd_name = dec.args[0].value
            endpoints.append(
                {
                    "kind": "cli",
                    "method": "CLI",
                    "path": f"{target_name}:{cmd_name}" if target_name else cmd_name,
                    "line": getattr(dec, "lineno", node.lineno),
                    "rel_path": rel_path,
                }
            )
    return endpoints


def _extract_calls(node: ast.AST) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        lineno = getattr(child, "lineno", 0)
        func = child.func
        if isinstance(func, ast.Name):
            calls.append((func.id, lineno))
        elif isinstance(func, ast.Attribute):
            expr = _unparse_safe(func)
            if expr and len(expr) <= 120:
                calls.append((expr, lineno))
        for kw in child.keywords:
            if kw.arg in {"default_factory", "factory", "key"} and isinstance(kw.value, ast.Name):
                calls.append((kw.value.id, lineno))
    return calls


def _extract_class_attr_types(cls_node: ast.ClassDef) -> dict[str, str]:
    """Infer ``self.<attr> -> TypeName`` from class annotations and ``__init__`` assignments."""
    attr_types: dict[str, str] = {}
    for stmt in cls_node.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            t_str = _unparse_safe(stmt.annotation)
            if t_str:
                attr_types[stmt.target.id] = t_str
        elif isinstance(stmt, ast.FunctionDef) and stmt.name == "__init__":
            param_types: dict[str, str] = {}
            for arg in [*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs]:
                if arg.annotation is not None:
                    param_types[arg.arg] = _unparse_safe(arg.annotation)
            for sub in ast.walk(stmt):
                if (
                    isinstance(sub, ast.AnnAssign)
                    and isinstance(sub.target, ast.Attribute)
                    and isinstance(sub.target.value, ast.Name)
                    and sub.target.value.id == "self"
                ):
                    t_str = _unparse_safe(sub.annotation)
                    if t_str:
                        attr_types[sub.target.attr] = t_str
                elif isinstance(sub, ast.Assign):
                    for target in sub.targets:
                        if (
                            isinstance(target, ast.Attribute)
                            and isinstance(target.value, ast.Name)
                            and target.value.id == "self"
                        ):
                            val = sub.value
                            if isinstance(val, ast.Name) and val.id in param_types:
                                attr_types[target.attr] = param_types[val.id]
                            elif isinstance(val, ast.Call):
                                callee = _unparse_safe(val.func).split(".")[-1]
                                if callee and callee[0].isupper():
                                    attr_types[target.attr] = callee
                            elif isinstance(val, ast.BoolOp) and isinstance(val.op, ast.Or):
                                for branch in val.values:
                                    if isinstance(branch, ast.Name) and branch.id in param_types:
                                        attr_types[target.attr] = param_types[branch.id]
                                        break
                                    if isinstance(branch, ast.Call):
                                        callee = _unparse_safe(branch.func).split(".")[-1]
                                        if callee and callee[0].isupper():
                                            attr_types[target.attr] = callee
                                            break
    return attr_types


_BUILTIN_TYPE_NAMES: frozenset[str] = frozenset(
    {
        "None",
        "Optional",
        "Any",
        "Union",
        "Callable",
        "Iterator",
        "AsyncIterator",
        "Awaitable",
        "Sequence",
        "Mapping",
        "Iterable",
        "Annotated",
        "ClassVar",
        "Final",
        "Literal",
        "Self",
        "list",
        "dict",
        "set",
        "frozenset",
        "tuple",
        "str",
        "int",
        "float",
        "bool",
        "bytes",
        "object",
        "type",
        "Path",
    }
)


def _normalize_type_name(type_expr: str) -> str:
    """Extract primary class identifier from annotations like ``OntologyGraphStore | None``."""
    for part in re.split(r"[|,\[\]\s()]+", type_expr):
        clean = part.strip().split(".")[-1]
        if clean and clean not in _BUILTIN_TYPE_NAMES and clean[0].isupper():
            return clean
    return ""


def _extract_annotation_type_names(type_expr: str) -> list[str]:
    """Extract all non-builtin PascalCase type identifiers from an annotation expression."""
    found: list[str] = []
    for part in re.split(r"[|,\[\]\s()]+", type_expr):
        clean = part.strip().split(".")[-1]
        if clean and clean not in _BUILTIN_TYPE_NAMES and clean[0].isupper():
            found.append(clean)
    return list(dict.fromkeys(found))


def _extract_function_typing_context(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[str, dict[str, str], dict[str, str], list[str]]:
    """Extract return type, local variable types, factory calls, and referenced types."""
    local_types: dict[str, str] = {}
    local_factories: dict[str, str] = {}
    ref_types: list[str] = []

    all_args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    if node.args.vararg:
        all_args.append(node.args.vararg)
    if node.args.kwarg:
        all_args.append(node.args.kwarg)
    for arg in all_args:
        if arg.arg in {"self", "cls"} or arg.annotation is None:
            continue
        t_expr = _unparse_safe(arg.annotation)
        if t_expr:
            primary = _normalize_type_name(t_expr)
            if primary:
                local_types[arg.arg] = primary
            ref_types.extend(_extract_annotation_type_names(t_expr))

    return_type = _unparse_safe(node.returns) if node.returns is not None else ""
    if return_type:
        ref_types.extend(_extract_annotation_type_names(return_type))

    for sub in ast.walk(node):
        if isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
            t_expr = _unparse_safe(sub.annotation)
            if t_expr:
                primary = _normalize_type_name(t_expr)
                if primary:
                    local_types[sub.target.id] = primary
                ref_types.extend(_extract_annotation_type_names(t_expr))
        elif isinstance(sub, ast.Assign):
            val = sub.value
            for target in sub.targets:
                if not isinstance(target, ast.Name):
                    continue
                if isinstance(val, ast.Call):
                    callee = _unparse_safe(val.func)
                    short = callee.split(".")[-1]
                    if short and short[0].isupper():
                        local_types[target.id] = short
                    elif callee and len(callee) <= 80:
                        local_factories[target.id] = callee
                elif isinstance(val, ast.Name) and val.id in local_types:
                    local_types[target.id] = local_types[val.id]

    return return_type, local_types, local_factories, list(dict.fromkeys(ref_types))


def _resolve_relative_import(
    current_module: str, is_pkg: bool, level: int, module: str | None
) -> str:
    if level <= 0:
        return module or ""
    parts = current_module.split(".")
    base = parts if is_pkg else parts[:-1]
    trim = max(0, level - 1)
    prefix = base[: len(base) - trim] if trim < len(base) else []
    if module:
        prefix.append(module)
    return ".".join(p for p in prefix if p)


def _match_capabilities(rel_path: str, name: str, docstring: str) -> list[CapabilityRule]:
    path_l = rel_path.lower()
    path_segments = set(re.split(r"[/._-]+", path_l))
    sym_tokens: set[str] = set()
    for raw in re.findall(r"[A-Za-z0-9_]+", f"{name} {docstring}"):
        sym_tokens.add(raw.lower())
        sym_tokens.update(split_code_identifier(raw))

    matched: list[CapabilityRule] = []
    for rule in CAPABILITY_RULES:
        path_hit = any((h in path_l) if "/" in h else (h in path_segments) for h in rule.path_hints)
        sym_hit = any(h in sym_tokens for h in rule.symbol_hints)
        if path_hit or sym_hit:
            matched.append(rule)
    return matched[:4]


def _parse_pyproject_deps(repo_path: Path) -> dict[str, str]:
    """Parse ``[project.dependencies]`` and optional dependencies from ``pyproject.toml``."""
    pyproject = repo_path / "pyproject.toml"
    if not pyproject.is_file():
        return {}
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except Exception:
        return {}

    deps: dict[str, str] = {}
    project = data.get("project", {})
    raw_specs: list[str] = list(project.get("dependencies", []) or [])
    for group_specs in (project.get("optional-dependencies", {}) or {}).values():
        if isinstance(group_specs, list):
            raw_specs.extend(str(s) for s in group_specs)

    for spec in raw_specs:
        m = _DEP_NAME_RE.match(spec.strip())
        if not m:
            continue
        pkg = m.group(1).lower().replace("_", "-")
        if pkg not in deps:
            deps[pkg] = spec.strip()
    return deps


def _compute_maturity(
    *,
    test_count: int,
    module_test_count: int,
    type_hint_ratio: float,
    has_docstring: bool,
    complexity: int,
    in_degree: int,
) -> tuple[float, dict[str, float]]:
    """Compute a transparent [0.0, 1.0] maturity score for a production symbol."""
    direct_test = min(1.0, test_count / 2.0)
    indirect_test = min(0.65, module_test_count * 0.25)
    test_score = max(direct_test, indirect_test)
    typing_score = max(0.0, min(1.0, type_hint_ratio))
    doc_score = 1.0 if has_docstring else 0.0
    complexity_score = 1.0 if complexity <= 8 else max(0.25, 1.0 - (complexity - 8) * 0.045)
    reuse_score = min(1.0, in_degree / 3.0)

    total = (
        0.30 * test_score
        + 0.22 * typing_score
        + 0.16 * doc_score
        + 0.17 * complexity_score
        + 0.15 * reuse_score
    )
    breakdown = {
        "test": round(test_score, 3),
        "typing": round(typing_score, 3),
        "doc": round(doc_score, 3),
        "maintainability": round(complexity_score, 3),
        "reuse": round(reuse_score, 3),
    }
    return round(min(1.0, total), 3), breakdown


class PythonCodeAnalyzer:
    """Deterministic Python AST code ontology extractor and AST-aligned chunker."""

    def analyze_repository(
        self,
        repo_path: Path,
        repo_name: str | None = None,
        *,
        include_tests: bool = True,
    ) -> CodeAnalysisResult:
        root = repo_path.resolve()
        name = (repo_name or root.name).strip()
        git_meta = _git_info(root)
        commit_sha = git_meta.get("commit_sha", "")
        branch = git_meta.get("branch", "")
        declared_deps = _parse_pyproject_deps(root)

        py_files = [p for p in collect_repo_files(root) if p.suffix.lower() == ".py"]
        modules: list[AnalyzedModule] = []
        module_by_name: dict[str, AnalyzedModule] = {}

        # -- Pass 1: Parse AST & extract symbols per file --
        for fp in py_files:
            rel_posix = fp.relative_to(root).as_posix()
            is_test = _is_test_path(rel_posix)
            if is_test and not include_tests:
                continue
            raw_bytes = fp.read_bytes()
            source = raw_bytes.decode("utf-8", errors="replace")
            try:
                tree = ast.parse(source, filename=rel_posix)
            except SyntaxError:
                continue

            mod_name = path_to_module_name(rel_posix)
            is_pkg = fp.name == "__init__.py"
            lines = source.splitlines()
            content_hash = hashlib.sha256(raw_bytes).hexdigest()
            mod_doc = ast.get_docstring(tree) or ""
            doc_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"code://{name}/{rel_posix}"))

            mod = AnalyzedModule(
                repo_name=name,
                rel_path=rel_posix,
                module_name=mod_name,
                is_test=is_test,
                source=source,
                lines=lines,
                content_hash=content_hash,
                docstring=mod_doc,
                doc_id=doc_id,
            )

            # Extract imports
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        target = alias.name
                        local = alias.asname or target.split(".")[0]
                        mod.imports[local] = target
                        mod.imported_modules.append((target, getattr(node, "lineno", 1)))
                elif isinstance(node, ast.ImportFrom):
                    resolved_mod = _resolve_relative_import(
                        mod_name, is_pkg, node.level, node.module
                    )
                    if resolved_mod:
                        mod.imported_modules.append((resolved_mod, getattr(node, "lineno", 1)))
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        local = alias.asname or alias.name
                        mod.imports[local] = (
                            f"{resolved_mod}.{alias.name}" if resolved_mod else alias.name
                        )

            # Extract top-level classes, schemas, functions, and methods
            for stmt in tree.body:
                if isinstance(stmt, ast.ClassDef):
                    self._collect_class(stmt, mod, name)
                elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self._collect_function(stmt, mod, name)

            modules.append(mod)
            module_by_name[mod_name] = mod

        # Build repo-wide symbol lookup indexes (production modules first)
        prod_modules = [m for m in modules if not m.is_test]
        test_modules = [m for m in modules if m.is_test]
        prod_top_pkgs = {m.module_name.split(".")[0] for m in prod_modules}

        symbol_by_fqn: dict[str, AnalyzedSymbol] = {}
        symbol_by_mod_local: dict[tuple[str, str], AnalyzedSymbol] = {}
        symbols_by_short_name: dict[str, list[AnalyzedSymbol]] = defaultdict(list)
        class_methods: dict[str, dict[str, AnalyzedSymbol]] = defaultdict(dict)
        class_bases_map: dict[str, list[str]] = {}

        for mod in prod_modules:
            for sym in mod.symbols:
                symbol_by_fqn[sym.fqn] = sym
                if sym.parent_class_fqn is None:
                    symbol_by_mod_local[(mod.module_name, sym.name)] = sym
                    symbols_by_short_name[sym.name].append(sym)
                    if sym.entity_type in {"CodeClass", "DataSchema"}:
                        class_bases_map[sym.fqn] = list(sym.bases)
                else:
                    class_methods[sym.parent_class_fqn][sym.name] = sym

        # Identify external third-party packages imported by each production module
        for mod in prod_modules:
            for imp_mod, _ in mod.imported_modules:
                top = imp_mod.split(".")[0]
                if not top or top in _STDLIB_MODULES or top in prod_top_pkgs:
                    continue
                pkg = IMPORT_TO_PACKAGE.get(top, top.lower().replace("_", "-"))
                mod.external_imports.add(pkg)

        # -- Pass 2: Build Entities & Directed Multi-Relation Links --
        repo_fqn = f"{name}"
        entities_by_key: dict[tuple[str, str], EntityInstance] = {}
        links_acc: list[RelationLink] = []
        seen_links: set[tuple[str, str, str]] = set()

        def register_entity(ent: EntityInstance) -> EntityInstance:
            key = (ent.canonical_key.lower(), ent.entity_type)
            existing = entities_by_key.get(key)
            if existing is not None:
                return existing
            entities_by_key[key] = ent
            return ent

        def add_link(
            src_id: str,
            rel: str,
            tgt_id: str,
            *,
            weight: float = 1.0,
            props: dict[str, Any] | None = None,
            evidence_chunk_id: str | None = None,
        ) -> None:
            if not src_id or not tgt_id or src_id == tgt_id:
                return
            lk_key = (src_id, rel, tgt_id)
            if lk_key in seen_links:
                return
            seen_links.add(lk_key)
            links_acc.append(
                RelationLink(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"link://{src_id}/{rel}/{tgt_id}")),
                    source_entity_id=src_id,
                    relation_type=rel,
                    target_entity_id=tgt_id,
                    properties=dict(props or {}),
                    weight=weight,
                    evidence_chunk_id=evidence_chunk_id,
                )
            )

        # Repository entity
        repo_ent = register_entity(
            EntityInstance(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"repo://{repo_fqn}")),
                name=name,
                entity_type="Repository",
                canonical_key=f"repo::{name}",
                scope=name,
                summary=(
                    f"Python repository '{name}' "
                    f"({len(prod_modules)} source modules, {len(test_modules)} test files)."
                ),
                properties={
                    "repo": name,
                    "commit_sha": commit_sha,
                    "branch": branch,
                    "file_count": len(prod_modules),
                    "test_file_count": len(test_modules),
                    "symbol_count": len(symbol_by_fqn),
                },
            )
        )

        # External dependencies (global scope so cross-repo dependency queries work!)
        ext_dep_ents: dict[str, EntityInstance] = {}
        all_pkgs = sorted(
            set(declared_deps.keys()) | {p for m in prod_modules for p in m.external_imports}
        )
        for pkg in all_pkgs:
            dep_ent = register_entity(
                EntityInstance(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"dep://{pkg}")),
                    name=pkg,
                    entity_type="ExternalDep",
                    canonical_key=f"dep::{pkg}",
                    scope="global",
                    summary=f"Third-party Python dependency '{declared_deps.get(pkg, pkg)}'.",
                    properties={"package": pkg, "spec": declared_deps.get(pkg, pkg)},
                )
            )
            ext_dep_ents[pkg] = dep_ent
            if pkg in declared_deps:
                add_link(repo_ent.id, "USES_DEP", dep_ent.id, props={"source": "pyproject.toml"})

        # Resolve test coverage linkage (TESTED_BY) BEFORE final maturity calculation
        test_mod_ents: dict[str, EntityInstance] = {}
        for tmod in test_modules:
            t_fqn = f"{name}::{tmod.rel_path}"
            tent = register_entity(
                EntityInstance(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"mod://{t_fqn}")),
                    name=tmod.module_name,
                    entity_type="CodeModule",
                    canonical_key=t_fqn,
                    scope=name,
                    summary=f"Test module {tmod.rel_path}",
                    properties={
                        "repo": name,
                        "rel_path": tmod.rel_path,
                        "module_name": tmod.module_name,
                        "fqn": t_fqn,
                        "start_line": 1,
                        "end_line": max(1, len(tmod.lines)),
                        "loc": len(tmod.lines),
                        "is_test": True,
                    },
                )
            )
            test_mod_ents[tmod.module_name] = tent
            add_link(repo_ent.id, "CONTAINS", tent.id)

            # Match imported production modules & symbols
            for imp_mod, _ in tmod.imported_modules:
                if imp_mod in module_by_name and not module_by_name[imp_mod].is_test:
                    module_by_name[imp_mod].test_refs.add(tmod.module_name)
            for target_path in tmod.imports.values():
                if "." in target_path:
                    m_part, sym_part = target_path.rsplit(".", 1)
                    if m_part in module_by_name and not module_by_name[m_part].is_test:
                        module_by_name[m_part].test_refs.add(tmod.module_name)
                    sym = symbol_by_mod_local.get((m_part, sym_part))
                    if sym is not None:
                        sym.test_refs.add(tmod.module_name)
                        for meth in class_methods.get(sym.fqn, {}).values():
                            meth.test_refs.add(tmod.module_name)

        # Helper to resolve a symbol reference inside a production module
        def resolve_ref(mod: AnalyzedModule, name_expr: str) -> AnalyzedSymbol | None:
            if "." not in name_expr:
                if (mod.module_name, name_expr) in symbol_by_mod_local:
                    return symbol_by_mod_local[(mod.module_name, name_expr)]
                imp = mod.imports.get(name_expr)
                if imp and "." in imp:
                    m_part, s_part = imp.rsplit(".", 1)
                    return symbol_by_mod_local.get((m_part, s_part))
                return None

            parts = name_expr.split(".")
            head = parts[0]
            imp = mod.imports.get(head)
            if imp:
                candidate = ".".join([imp, *parts[1:]])
                if "." in candidate:
                    m_part, s_part = candidate.rsplit(".", 1)
                    sym = symbol_by_mod_local.get((m_part, s_part))
                    if sym:
                        return sym
            return None

        # Precompute resolved edges to compute in_degree before creating final entities/chunks
        resolved_imports: list[tuple[AnalyzedModule, AnalyzedModule, int]] = []
        resolved_inherits: list[tuple[AnalyzedSymbol, AnalyzedSymbol]] = []
        resolved_calls: list[tuple[AnalyzedSymbol, AnalyzedSymbol, int]] = []
        resolved_uses_types: list[tuple[AnalyzedSymbol, AnalyzedSymbol]] = []

        def resolve_type_sym(mod: AnalyzedModule, type_name: str) -> AnalyzedSymbol | None:
            if not type_name:
                return None
            sym = resolve_ref(mod, type_name)
            if sym is None and len(symbols_by_short_name.get(type_name, [])) == 1:
                sym = symbols_by_short_name[type_name][0]
            return sym

        def resolve_chain_call(
            mod: AnalyzedModule,
            root_cls: AnalyzedSymbol | None,
            attr_chain: list[str],
        ) -> AnalyzedSymbol | None:
            curr = root_cls
            if curr is None or not attr_chain:
                return None
            for idx, attr in enumerate(attr_chain):
                is_last = idx == len(attr_chain) - 1
                if is_last:
                    meth = class_methods.get(curr.fqn, {}).get(attr)
                    if meth is not None:
                        return meth
                    next_type = _normalize_type_name(curr.attr_types.get(attr, ""))
                    return resolve_type_sym(mod, next_type) if next_type else None
                next_type = _normalize_type_name(curr.attr_types.get(attr, ""))
                if not next_type:
                    return None
                curr = resolve_type_sym(mod, next_type)
                if curr is None:
                    return None
            return None

        for mod in prod_modules:
            for imp_mod, lineno in mod.imported_modules:
                target_mod = module_by_name.get(imp_mod)
                if (
                    target_mod
                    and not target_mod.is_test
                    and target_mod.module_name != mod.module_name
                ):
                    resolved_imports.append((mod, target_mod, lineno))
                    target_mod.in_degree += 1

            for sym in mod.symbols:
                # Inheritance
                if sym.entity_type in {"CodeClass", "DataSchema"}:
                    for base in sym.bases:
                        base_sym = resolve_ref(mod, base)
                        if base_sym and base_sym.fqn != sym.fqn:
                            resolved_inherits.append((sym, base_sym))
                            base_sym.in_degree += 1

                # Type-annotation references (USES_TYPE)
                for ref_t in sym.referenced_types:
                    type_sym = resolve_type_sym(mod, ref_t)
                    if (
                        type_sym is not None
                        and type_sym.fqn != sym.fqn
                        and type_sym.fqn != sym.parent_class_fqn
                        and type_sym.entity_type in {"CodeClass", "DataSchema"}
                    ):
                        resolved_uses_types.append((sym, type_sym))

                # Resolve factory-assigned local variable types (e.g. kb = _open_kb(...))
                effective_locals = dict(sym.local_var_types)
                for var_name, factory_expr in sym.local_var_factories.items():
                    if var_name in effective_locals:
                        continue
                    factory_sym = resolve_ref(mod, factory_expr)
                    if factory_sym is not None and factory_sym.return_type:
                        ret_t = _normalize_type_name(factory_sym.return_type)
                        if ret_t:
                            effective_locals[var_name] = ret_t

                # Calls
                parent_sym = (
                    symbol_by_fqn.get(sym.parent_class_fqn) if sym.parent_class_fqn else None
                )
                for call_expr, lineno in sym.raw_calls:
                    target_sym: AnalyzedSymbol | None = None
                    if call_expr.startswith("self.") and parent_sym is not None:
                        call_parts = call_expr.split(".")[1:]
                        target_sym = resolve_chain_call(mod, parent_sym, call_parts)
                    else:
                        target_sym = resolve_ref(mod, call_expr)
                        if target_sym is None and "." in call_expr:
                            parts = call_expr.split(".")
                            head = parts[0]
                            if head in effective_locals:
                                root_cls = resolve_type_sym(mod, effective_locals[head])
                                target_sym = resolve_chain_call(mod, root_cls, parts[1:])
                            if target_sym is None:
                                # Check ClassName.method() calls
                                cls_part, meth_part = call_expr.rsplit(".", 1)
                                cls_sym = resolve_ref(mod, cls_part)
                                if cls_sym is not None:
                                    target_sym = class_methods.get(cls_sym.fqn, {}).get(meth_part)

                    if target_sym is not None and target_sym.fqn != sym.fqn:
                        resolved_calls.append((sym, target_sym, lineno))
                        target_sym.in_degree += 1

        # Compute maturity scores & capability tags
        cap_ents: dict[str, EntityInstance] = {}
        for mod in prod_modules:
            mod_caps = _match_capabilities(mod.rel_path, mod.module_name, mod.docstring)
            mod.capabilities = [c.slug for c in mod_caps]
            for rule in mod_caps:
                if rule.slug not in cap_ents:
                    cap_ents[rule.slug] = register_entity(
                        EntityInstance(
                            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"cap://{rule.slug}")),
                            name=rule.slug,
                            entity_type="Capability",
                            canonical_key=f"cap::{rule.slug}",
                            scope="global",
                            aliases=[rule.zh_label],
                            summary=f"{rule.zh_label}: {rule.description}",
                            properties={
                                "category": rule.category,
                                "zh_label": rule.zh_label,
                                "keywords": list(rule.symbol_hints),
                            },
                        )
                    )

            sym_scores: list[float] = []
            for sym in mod.symbols:
                score, breakdown = _compute_maturity(
                    test_count=len(sym.test_refs),
                    module_test_count=len(mod.test_refs),
                    type_hint_ratio=sym.type_hint_ratio,
                    has_docstring=bool(sym.docstring.strip()),
                    complexity=sym.complexity,
                    in_degree=sym.in_degree,
                )
                sym.maturity_score = score
                sym.maturity_breakdown = breakdown
                sym_caps = _match_capabilities(mod.rel_path, sym.name, sym.docstring) or mod_caps
                sym.capabilities = [c.slug for c in sym_caps]
                for rule in sym_caps:
                    if rule.slug not in cap_ents:
                        cap_ents[rule.slug] = register_entity(
                            EntityInstance(
                                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"cap://{rule.slug}")),
                                name=rule.slug,
                                entity_type="Capability",
                                canonical_key=f"cap::{rule.slug}",
                                scope="global",
                                aliases=[rule.zh_label],
                                summary=f"{rule.zh_label}: {rule.description}",
                                properties={
                                    "category": rule.category,
                                    "zh_label": rule.zh_label,
                                    "keywords": list(rule.symbol_hints),
                                },
                            )
                        )
                sym_scores.append(score)

            mod.maturity_score = (
                round(sum(sym_scores) / len(sym_scores), 3)
                if sym_scores
                else round(
                    min(1.0, 0.4 + 0.2 * len(mod.test_refs) + (0.15 if mod.docstring else 0.0)), 3
                )
            )

        # Build Documents, AST Chunks, and production Entities
        documents: list[Document] = []
        chunks_by_doc: dict[str, list[Chunk]] = {}
        mod_ents: dict[str, EntityInstance] = {}
        sym_ents: dict[str, EntityInstance] = {}

        for mod in prod_modules:
            doc = Document(
                id=mod.doc_id,
                title=f"{name}/{mod.rel_path}",
                source_path=f"{name}/{mod.rel_path}",
                format=DocumentFormat.PYTHON,
                content_hash=mod.content_hash,
                markdown=mod.source,
                metadata={
                    "repo": name,
                    "rel_path": mod.rel_path,
                    "module_name": mod.module_name,
                    "commit_sha": commit_sha,
                    "language": "python",
                    "loc": len(mod.lines),
                    "maturity_score": mod.maturity_score,
                    "capabilities": mod.capabilities,
                    "test_count": len(mod.test_refs),
                },
            )
            documents.append(doc)

            chunks = self._build_module_chunks(mod, commit_sha)
            chunks_by_doc[doc.id] = chunks
            mod_chunk_id = chunks[0].id if chunks else None

            mod_fqn = f"{name}::{mod.rel_path}"
            m_ent = register_entity(
                EntityInstance(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"mod://{mod_fqn}")),
                    name=mod.module_name,
                    entity_type="CodeModule",
                    canonical_key=mod_fqn,
                    scope=name,
                    aliases=[mod.rel_path],
                    summary=mod.docstring.splitlines()[0][:240]
                    if mod.docstring
                    else f"Python module {mod.rel_path}",
                    properties={
                        "repo": name,
                        "rel_path": mod.rel_path,
                        "module_name": mod.module_name,
                        "fqn": mod_fqn,
                        "start_line": 1,
                        "end_line": max(1, len(mod.lines)),
                        "loc": len(mod.lines),
                        "is_test": False,
                        "test_count": len(mod.test_refs),
                        "in_degree": mod.in_degree,
                        "maturity_score": mod.maturity_score,
                        "capabilities": mod.capabilities,
                        "external_deps": sorted(mod.external_imports),
                    },
                    source_doc_ids=[doc.id],
                    source_chunk_ids=[mod_chunk_id] if mod_chunk_id else [],
                )
            )
            mod_ents[mod.module_name] = m_ent
            add_link(repo_ent.id, "CONTAINS", m_ent.id)

            for pkg in sorted(mod.external_imports):
                if pkg in ext_dep_ents:
                    add_link(m_ent.id, "USES_DEP", ext_dep_ents[pkg].id)

            for t_name in sorted(mod.test_refs):
                if t_name in test_mod_ents:
                    add_link(m_ent.id, "TESTED_BY", test_mod_ents[t_name].id)

            for cap_slug in mod.capabilities:
                if cap_slug in cap_ents:
                    add_link(
                        m_ent.id,
                        "PROVIDES_CAPABILITY",
                        cap_ents[cap_slug].id,
                        weight=mod.maturity_score,
                    )

            for sym in mod.symbols:
                first_doc = sym.docstring.splitlines()[0][:240] if sym.docstring else ""
                s_ent = register_entity(
                    EntityInstance(
                        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"sym://{sym.fqn}")),
                        name=sym.name,
                        entity_type=sym.entity_type,
                        canonical_key=sym.fqn,
                        scope=name,
                        aliases=[f"{mod.module_name}.{sym.name}"],
                        summary=first_doc
                        or (
                            f"{sym.entity_type} {sym.signature or sym.name} "
                            f"({mod.rel_path}:L{sym.start_line}-L{sym.end_line})"
                        ),
                        properties={
                            "repo": name,
                            "rel_path": mod.rel_path,
                            "module_name": mod.module_name,
                            "fqn": sym.fqn,
                            "signature": sym.signature,
                            "parent_class": sym.parent_class_fqn or "",
                            "bases": sym.bases,
                            "fields": sym.fields,
                            "schema_kind": sym.schema_kind,
                            "is_async": sym.is_async,
                            "is_protocol": sym.is_protocol,
                            "start_line": sym.start_line,
                            "end_line": sym.end_line,
                            "complexity": sym.complexity,
                            "type_hint_ratio": sym.type_hint_ratio,
                            "test_count": len(sym.test_refs) or len(mod.test_refs),
                            "direct_test_count": len(sym.test_refs),
                            "in_degree": sym.in_degree,
                            "maturity_score": sym.maturity_score,
                            "maturity_breakdown": sym.maturity_breakdown,
                            "capabilities": sym.capabilities,
                        },
                        source_doc_ids=[doc.id],
                        source_chunk_ids=[sym.chunk_id] if sym.chunk_id else [],
                    )
                )
                sym_ents[sym.fqn] = s_ent
                if sym.parent_class_fqn is None:
                    add_link(m_ent.id, "CONTAINS", s_ent.id, evidence_chunk_id=sym.chunk_id)

                for t_name in sorted(sym.test_refs):
                    if t_name in test_mod_ents:
                        add_link(s_ent.id, "TESTED_BY", test_mod_ents[t_name].id)

                for cap_slug in sym.capabilities:
                    if cap_slug in cap_ents and sym.parent_class_fqn is None:
                        add_link(
                            s_ent.id,
                            "PROVIDES_CAPABILITY",
                            cap_ents[cap_slug].id,
                            weight=sym.maturity_score,
                            evidence_chunk_id=sym.chunk_id,
                        )

                # Exposed FastAPI / CLI endpoints
                for ep in sym.endpoints:
                    ep_key = f"{name}::{ep['kind']}::{ep['method']}::{ep['path']}"
                    ep_ent = register_entity(
                        EntityInstance(
                            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"ep://{ep_key}")),
                            name=f"{ep['method']} {ep['path']}",
                            entity_type="ApiEndpoint",
                            canonical_key=ep_key,
                            scope=name,
                            summary=(
                                f"{ep['kind'].upper()} endpoint {ep['method']} {ep['path']} "
                                f"handled by {sym.name}"
                            ),
                            properties={
                                "repo": name,
                                "rel_path": mod.rel_path,
                                "fqn": ep_key,
                                "kind": ep["kind"],
                                "method": ep["method"],
                                "path": ep["path"],
                                "handler_fqn": sym.fqn,
                                "start_line": ep["line"],
                                "end_line": sym.end_line,
                            },
                            source_doc_ids=[doc.id],
                            source_chunk_ids=[sym.chunk_id] if sym.chunk_id else [],
                        )
                    )
                    add_link(
                        s_ent.id,
                        "EXPOSES",
                        ep_ent.id,
                        props={"evidence_file": mod.rel_path, "evidence_line": ep["line"]},
                        evidence_chunk_id=sym.chunk_id,
                    )

        # Link Class -> Method CONTAINS after all sym_ents exist
        for sym in symbol_by_fqn.values():
            if sym.parent_class_fqn and sym.parent_class_fqn in sym_ents and sym.fqn in sym_ents:
                add_link(
                    sym_ents[sym.parent_class_fqn].id,
                    "CONTAINS",
                    sym_ents[sym.fqn].id,
                    evidence_chunk_id=sym.chunk_id,
                )

        # Emit IMPORTS, INHERITS, CALLS links with exact file/line evidence
        for src_mod, tgt_mod, lineno in resolved_imports:
            add_link(
                mod_ents[src_mod.module_name].id,
                "IMPORTS",
                mod_ents[tgt_mod.module_name].id,
                props={"evidence_file": src_mod.rel_path, "evidence_line": lineno},
            )

        for child_sym, base_sym in resolved_inherits:
            add_link(
                sym_ents[child_sym.fqn].id,
                "INHERITS",
                sym_ents[base_sym.fqn].id,
                props={"evidence_file": child_sym.rel_path, "evidence_line": child_sym.start_line},
                evidence_chunk_id=child_sym.chunk_id,
            )

        for src_sym, tgt_sym, lineno in resolved_calls:
            add_link(
                sym_ents[src_sym.fqn].id,
                "CALLS",
                sym_ents[tgt_sym.fqn].id,
                props={"evidence_file": src_sym.rel_path, "evidence_line": lineno},
                evidence_chunk_id=src_sym.chunk_id,
            )

        for src_sym, type_sym in resolved_uses_types:
            add_link(
                sym_ents[src_sym.fqn].id,
                "USES_TYPE",
                sym_ents[type_sym.fqn].id,
                props={"evidence_file": src_sym.rel_path, "evidence_line": src_sym.start_line},
                evidence_chunk_id=src_sym.chunk_id,
            )

        entities = list(entities_by_key.values())
        type_counts: dict[str, int] = defaultdict(int)
        for ent in entities:
            type_counts[ent.entity_type] += 1
        rel_counts: dict[str, int] = defaultdict(int)
        for lk in links_acc:
            rel_counts[lk.relation_type] += 1

        stats = {
            "repo_name": name,
            "commit_sha": commit_sha,
            "branch": branch,
            "source_modules": len(prod_modules),
            "test_modules": len(test_modules),
            "documents": len(documents),
            "chunks": sum(len(cs) for cs in chunks_by_doc.values()),
            "entities": len(entities),
            "links": len(links_acc),
            "entities_by_type": dict(sorted(type_counts.items())),
            "links_by_type": dict(sorted(rel_counts.items())),
        }
        return CodeAnalysisResult(
            repo_name=name,
            commit_sha=commit_sha,
            branch=branch,
            documents=documents,
            chunks_by_doc=chunks_by_doc,
            entities=entities,
            links=links_acc,
            stats=stats,
        )

    def _collect_class(self, node: ast.ClassDef, mod: AnalyzedModule, repo_name: str) -> None:
        fqn = f"{repo_name}::{mod.rel_path}::{node.name}"
        bases = [_unparse_safe(b) for b in node.bases if _unparse_safe(b)]
        base_shorts = {b.split(".")[-1] for b in bases}
        decorators = [_unparse_safe(d) for d in node.decorator_list]
        is_dataclass = any("dataclass" in d for d in decorators)
        is_protocol = "Protocol" in base_shorts
        is_schema = is_dataclass or bool(base_shorts & _DATA_SCHEMA_BASES)
        entity_type = "DataSchema" if is_schema else "CodeClass"

        schema_kind = ""
        if is_dataclass:
            schema_kind = "dataclass"
        elif "BaseModel" in base_shorts:
            schema_kind = "pydantic_model"
        elif "BaseSettings" in base_shorts:
            schema_kind = "pydantic_settings"
        elif base_shorts & {"Enum", "StrEnum", "IntEnum"}:
            schema_kind = "enum"
        elif "TypedDict" in base_shorts:
            schema_kind = "typed_dict"

        fields: list[str] = []
        annotated_fields = 0
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.append(f"{stmt.target.id}: {_unparse_safe(stmt.annotation)}")
                annotated_fields += 1

        start_line = node.lineno
        end_line = getattr(node, "end_lineno", start_line)
        src_slice = "\n".join(mod.lines[start_line - 1 : end_line])
        attr_types = _extract_class_attr_types(node)

        methods = [s for s in node.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))]
        method_typing_scores = [_func_signature_and_typing(m)[1] for m in methods]
        if method_typing_scores:
            typing_ratio = round(sum(method_typing_scores) / len(method_typing_scores), 3)
        elif fields:
            typing_ratio = 1.0
        else:
            typing_ratio = 0.5

        cls_ref_types: list[str] = []
        for f_str in fields:
            _, _, ann = f_str.partition(":")
            cls_ref_types.extend(_extract_annotation_type_names(ann))
        for attr_t in attr_types.values():
            cls_ref_types.extend(_extract_annotation_type_names(attr_t))

        cls_sym = AnalyzedSymbol(
            fqn=fqn,
            name=node.name,
            entity_type=entity_type,
            module_name=mod.module_name,
            rel_path=mod.rel_path,
            start_line=start_line,
            end_line=end_line,
            signature=f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}",
            docstring=ast.get_docstring(node) or "",
            bases=bases,
            fields=fields[:40],
            is_protocol=is_protocol,
            schema_kind=schema_kind,
            complexity=max(
                1, sum(_cyclomatic_complexity(m) for m in methods) // max(1, len(methods))
            ),
            type_hint_ratio=typing_ratio,
            decorators=decorators,
            attr_types=attr_types,
            referenced_types=list(dict.fromkeys(cls_ref_types)),
            source_code=src_slice,
        )
        mod.symbols.append(cls_sym)

        for meth in methods:
            self._collect_function(
                meth, mod, repo_name, parent_class_fqn=fqn, parent_name=node.name
            )

    def _collect_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        mod: AnalyzedModule,
        repo_name: str,
        *,
        parent_class_fqn: str | None = None,
        parent_name: str | None = None,
    ) -> None:
        if parent_class_fqn and parent_name:
            fqn = f"{repo_name}::{mod.rel_path}::{parent_name}.{node.name}"
            entity_type = "CodeMethod"
        else:
            fqn = f"{repo_name}::{mod.rel_path}::{node.name}"
            entity_type = "CodeFunction"

        sig, typing_ratio = _func_signature_and_typing(node)
        ret_type, local_types, local_factories, ref_types = _extract_function_typing_context(node)
        start_line = node.lineno
        end_line = getattr(node, "end_lineno", start_line)
        src_slice = "\n".join(mod.lines[start_line - 1 : end_line])

        sym = AnalyzedSymbol(
            fqn=fqn,
            name=node.name,
            entity_type=entity_type,
            module_name=mod.module_name,
            rel_path=mod.rel_path,
            start_line=start_line,
            end_line=end_line,
            signature=sig,
            docstring=ast.get_docstring(node) or "",
            parent_class_fqn=parent_class_fqn,
            is_async=isinstance(node, ast.AsyncFunctionDef),
            complexity=_cyclomatic_complexity(node),
            type_hint_ratio=typing_ratio,
            decorators=[_unparse_safe(d) for d in node.decorator_list],
            endpoints=_extract_endpoints(node, mod.rel_path),
            raw_calls=_extract_calls(node),
            return_type=ret_type,
            local_var_types=local_types,
            local_var_factories=local_factories,
            referenced_types=ref_types,
            source_code=src_slice,
        )
        mod.symbols.append(sym)

    def _build_module_chunks(self, mod: AnalyzedModule, commit_sha: str) -> list[Chunk]:
        """Build AST-aligned code chunks with semantic headers and exact line provenance."""
        chunks: list[Chunk] = []
        idx = 0

        # Chunk 0: Module overview chunk (header, docstring, exported symbol directory)
        top_symbols = [s for s in mod.symbols if s.parent_class_fqn is None]
        sym_summary_lines = [
            f"- {s.entity_type} {s.signature or s.name} (L{s.start_line}-L{s.end_line})"
            for s in top_symbols[:30]
        ]
        cap_str = ", ".join(mod.capabilities) if mod.capabilities else "general"
        overview_parts = [
            f"[{mod.repo_name} | {mod.rel_path} | module:{mod.module_name} | "
            f"maturity={mod.maturity_score:.2f} | capabilities={cap_str}]",
        ]
        if mod.docstring:
            overview_parts.append(mod.docstring.strip())
        if sym_summary_lines:
            overview_parts.append("Symbols:\n" + "\n".join(sym_summary_lines))
        if mod.external_imports:
            overview_parts.append("External deps: " + ", ".join(sorted(mod.external_imports)))
        overview_text = "\n\n".join(overview_parts)

        chunks.append(
            Chunk(
                id=f"{mod.doc_id}:chunk:{idx}",
                document_id=mod.doc_id,
                content=overview_text,
                metadata=ChunkMetadata(
                    heading_path=[mod.repo_name, mod.rel_path, mod.module_name],
                    chunk_index=idx,
                    start_char=0,
                    end_char=len(overview_text),
                    extra={
                        "repo": mod.repo_name,
                        "rel_path": mod.rel_path,
                        "module_name": mod.module_name,
                        "language": "python",
                        "symbol_fqn": f"{mod.repo_name}::{mod.rel_path}",
                        "symbol_kind": "CodeModule",
                        "start_line": 1,
                        "end_line": max(1, len(mod.lines)),
                        "commit_sha": commit_sha,
                        "maturity_score": mod.maturity_score,
                        "capabilities": mod.capabilities,
                    },
                ),
            )
        )
        idx += 1

        # Symbol chunks (1 per class/schema/function/method; long bodies trimmed cleanly for index)
        for sym in mod.symbols:
            caps = ", ".join(sym.capabilities) if sym.capabilities else "general"
            header = (
                f"[{mod.repo_name} | {mod.rel_path}:L{sym.start_line}-L{sym.end_line} | "
                f"{sym.entity_type} {sym.fqn} | maturity={sym.maturity_score:.2f} | "
                f"capabilities={caps}]"
            )
            # Large classes keep header + docstring (methods are indexed individually)
            if sym.entity_type == "CodeClass" and len(sym.source_code) > 2200:
                body_text = "\n".join(
                    mod.lines[sym.start_line - 1 : min(sym.end_line, sym.start_line + 34)]
                )
                if sym.end_line > sym.start_line + 34:
                    body_text += "\n    # ... (methods indexed as individual chunks)"
            else:
                body_text = sym.source_code[:3200]

            parts = [header]
            if sym.docstring:
                parts.append(f"Summary: {sym.docstring.strip()}")
            parts.append(f"```python\n{body_text}\n```")
            content = "\n".join(parts)

            chunk_id = f"{mod.doc_id}:chunk:{idx}"
            sym.chunk_id = chunk_id
            chunks.append(
                Chunk(
                    id=chunk_id,
                    document_id=mod.doc_id,
                    content=content,
                    metadata=ChunkMetadata(
                        heading_path=[mod.repo_name, mod.rel_path, sym.name],
                        chunk_index=idx,
                        start_char=0,
                        end_char=len(content),
                        extra={
                            "repo": mod.repo_name,
                            "rel_path": mod.rel_path,
                            "module_name": mod.module_name,
                            "language": "python",
                            "symbol_fqn": sym.fqn,
                            "symbol_kind": sym.entity_type,
                            "start_line": sym.start_line,
                            "end_line": sym.end_line,
                            "commit_sha": commit_sha,
                            "maturity_score": sym.maturity_score,
                            "capabilities": sym.capabilities,
                        },
                    ),
                )
            )
            idx += 1

        return chunks
