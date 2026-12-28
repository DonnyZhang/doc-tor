"""Deterministic Code Recomposer: mature selection -> dependency closure -> blueprint & scaffold."""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from doc_tor.code.reasoner import CodeReasoner
from doc_tor.llm.base import LLMProvider
from doc_tor.storage.database import Database
from doc_tor.storage.graph import OntologyGraphStore

_CLAUSE_SPLIT_RE = re.compile(
    r"[，,、;；+\n]|(?:\s+(?:and|with)\s+)|(?:以及|并且|加上|还有|结合|和|与)"
)


def _safe_pkg_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", name.strip().lower()).strip("_")
    return cleaned or "recomposed_app"


def _extract_source_slice(doc_markdown: str, start_line: int | None, end_line: int | None) -> str:
    lines = doc_markdown.splitlines()
    if not lines:
        return ""
    s = max(1, int(start_line or 1))
    e = min(len(lines), int(end_line or len(lines)))
    return "\n".join(lines[s - 1 : e])


def _extract_module_preamble(doc_markdown: str) -> tuple[str, str]:
    """Extract top-level imports and module-level constants via AST."""
    lines = doc_markdown.splitlines()
    try:
        tree = ast.parse(doc_markdown)
    except SyntaxError:
        return "", ""

    imports: list[str] = []
    constants: list[str] = []
    for node in tree.body:
        end_ln = node.end_lineno or node.lineno
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            imports.append("\n".join(lines[node.lineno - 1 : end_ln]))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and (end_ln - node.lineno) <= 180:
            constants.append("\n".join(lines[node.lineno - 1 : end_ln]))
    return "\n".join(imports), "\n".join(constants)


class CodeRecomposer:
    """Assemble new Python module scaffolds from proven, mature historical code slices."""

    def __init__(
        self,
        db: Database,
        graph_store: OntologyGraphStore,
        reasoner: CodeReasoner,
        llm: LLMProvider | None = None,
    ) -> None:
        self.db = db
        self.graph_store = graph_store
        self.reasoner = reasoner
        self.llm = llm

    def recompose(
        self,
        requirement: str,
        *,
        entry_fqns: list[str] | None = None,
        capabilities: list[str] | None = None,
        repo: str | None = None,
        target_package: str = "recomposed_app",
        min_maturity: float = 0.45,
        max_components: int = 5,
        write_to: Path | None = None,
    ) -> dict[str, Any]:
        """Select mature code, compute closure, and assemble a provenance-tracked scaffold."""
        pkg = _safe_pkg_name(target_package)
        selected: list[dict[str, Any]] = []
        seen_fqns: set[str] = set()

        if entry_fqns:
            for raw in entry_fqns:
                ent = self.reasoner.resolve_symbol(raw, repo=repo)
                if ent is None:
                    continue
                fqn = str(ent.properties.get("fqn") or ent.canonical_key)
                if fqn in seen_fqns:
                    continue
                seen_fqns.add(fqn)
                selected.append(
                    {
                        "id": ent.id,
                        "name": ent.name,
                        "entity_type": ent.entity_type,
                        "fqn": fqn,
                        "repo": ent.properties.get("repo") or ent.scope,
                        "rel_path": ent.properties.get("rel_path", ""),
                        "module_name": ent.properties.get("module_name", ""),
                        "start_line": ent.properties.get("start_line"),
                        "end_line": ent.properties.get("end_line"),
                        "signature": ent.properties.get("signature", ""),
                        "summary": ent.summary,
                        "maturity_score": float(ent.properties.get("maturity_score", 0.0)),
                        "test_count": int(ent.properties.get("test_count", 0)),
                        "capabilities": list(ent.properties.get("capabilities", [])),
                        "selection_score": 1.0,
                        "rationale": "explicitly selected entry FQN",
                    }
                )
        else:
            # Decompose compound requirements into clauses + explicit capabilities
            clauses = [
                c.strip() for c in _CLAUSE_SPLIT_RE.split(requirement) if len(c.strip()) >= 2
            ]
            if not clauses:
                clauses = [requirement.strip()]

            for cap in capabilities or []:
                cands = self.reasoner.select_mature_candidates(
                    requirement,
                    capability=cap,
                    repo=repo,
                    min_maturity=min_maturity,
                    top_k=2,
                )
                for cand in cands:
                    if cand["fqn"] not in seen_fqns and len(selected) < max_components:
                        seen_fqns.add(cand["fqn"])
                        selected.append(cand)

            for clause in clauses:
                if len(selected) >= max_components:
                    break
                cands = self.reasoner.select_mature_candidates(
                    clause,
                    repo=repo,
                    min_maturity=min_maturity,
                    top_k=3,
                )
                for cand in cands:
                    if cand["fqn"] not in seen_fqns and len(selected) < max_components:
                        seen_fqns.add(cand["fqn"])
                        selected.append(cand)
                        break

            # Fill remaining slots from overall requirement query if needed
            if len(selected) < min(2, max_components):
                for cand in self.reasoner.select_mature_candidates(
                    requirement,
                    repo=repo,
                    min_maturity=max(0.0, min_maturity - 0.15),
                    top_k=max_components,
                ):
                    if cand["fqn"] not in seen_fqns and len(selected) < max_components:
                        seen_fqns.add(cand["fqn"])
                        selected.append(cand)

        closure = self.reasoner.dependency_closure(
            [c["fqn"] for c in selected],
            repo=repo,
        )

        # Group closure symbols by source file and extract exact verbatim slices from SQLite
        slices_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
        provenance_ledger: list[dict[str, Any]] = []
        for sym in closure["internal_symbols"]:
            rel_path = sym.get("rel_path") or ""
            if not rel_path:
                continue
            ent = self.graph_store.get_entity(sym["id"])
            doc = (
                self.db.get_document(ent.source_doc_ids[0])
                if (ent and ent.source_doc_ids)
                else None
            )
            if doc is None:
                continue
            code_slice = _extract_source_slice(
                doc.markdown, sym.get("start_line"), sym.get("end_line")
            )
            if not code_slice.strip():
                continue
            slices_by_file[rel_path].append(
                {
                    "sym": sym,
                    "doc": doc,
                    "code": code_slice,
                }
            )
            provenance_ledger.append(
                {
                    "fqn": sym["fqn"],
                    "repo": sym["repo"],
                    "rel_path": rel_path,
                    "lines": f"L{sym.get('start_line')}-L{sym.get('end_line')}",
                    "maturity_score": sym["maturity_score"],
                    "is_entry": sym.get("is_entry", False),
                }
            )

        assembled_files: dict[str, str] = {}

        # 1. Minimal pyproject.toml
        dep_lines = [f'    "{d["spec"]}",' for d in closure["external_packages"]]
        deps_block = "\n".join(dep_lines) if dep_lines else ""
        assembled_files["pyproject.toml"] = (
            "[build-system]\n"
            'requires = ["hatchling>=1.25.0"]\n'
            'build-backend = "hatchling.build"\n\n'
            "[project]\n"
            f'name = "{pkg}"\n'
            'version = "0.1.0"\n'
            f'description = "Recomposed from proven code ontology slices: {requirement[:120]}"\n'
            'requires-python = ">=3.12"\n'
            "dependencies = [\n"
            f"{deps_block}\n"
            "]\n"
        )
        assembled_files[f"src/{pkg}/__init__.py"] = (
            f'"""Recomposed package `{pkg}` generated by doc-tor Code Ontology Engine."""\n'
        )
        assembled_files[f"src/{pkg}/components/__init__.py"] = (
            '"""Verbatim proven source slices extracted via dependency closure."""\n'
        )

        # 2. Extracted component slice files with provenance headers
        imported_components: list[tuple[str, str]] = []
        for rel_path, entries in sorted(slices_by_file.items()):
            stem = Path(rel_path).stem
            target_mod_name = re.sub(r"[^a-zA-Z0-9_]+", "_", stem).strip("_") or "slice"
            target_file = f"src/{pkg}/components/{target_mod_name}.py"
            # Avoid filename collision across subpackages
            if target_file in assembled_files:
                parent_slug = re.sub(r"[^a-zA-Z0-9_]+", "_", Path(rel_path).parent.name).strip("_")
                target_mod_name = f"{parent_slug}_{target_mod_name}"
                target_file = f"src/{pkg}/components/{target_mod_name}.py"

            first_doc = entries[0]["doc"]
            import_block, const_block = _extract_module_preamble(first_doc.markdown)
            parts = [
                f'"""Proven code slice extracted from `{rel_path}`.\n\n'
                f"Requirement: {requirement}\n"
                '"""\n',
            ]
            if import_block:
                parts.append(import_block)
            if const_block:
                parts.append("# --- Module-level constants ---")
                parts.append(const_block)
            for item in entries:
                s = item["sym"]
                span = f"L{s.get('start_line')}-L{s.get('end_line')}"
                mat_str = f"{s['maturity_score']:.2f}"
                parts.append(f"\n# Source: {s['fqn']} ({rel_path}:{span}) | maturity={mat_str}")
                parts.append(item["code"])
                if s.get("is_entry"):
                    imported_components.append((target_mod_name, s["name"]))
            assembled_files[target_file] = "\n\n".join(parts).rstrip() + "\n"

        # 3. Assembly facade wiring the selected components
        facade_lines = [
            f'"""Assembly facade for `{pkg}`.\n\nRequirement: {requirement}\n"""',
            "",
            "from __future__ import annotations",
            "",
            "# Selected mature components (provenance-verified):",
        ]
        for mod_name, sym_name in imported_components:
            facade_lines.append(f"# from {pkg}.components.{mod_name} import {sym_name}")
        facade_lines.append("")
        if closure["boundary_couplings"]:
            facade_lines.append("# Boundary adapters to inject before production use:")
            for bc in closure["boundary_couplings"]:
                facade_lines.append(f"#   - {bc['fqn']} ({bc['rel_path']}): {bc['reason']}")
            facade_lines.append("")
        ext_pkg_names = [d["package"] for d in closure["external_packages"]]
        facade_lines.extend(
            [
                "def describe_assembly() -> dict[str, object]:",
                '    """Return manifest of selected components and required boundary adapters."""',
                "    return {",
                f'        "package": "{pkg}",',
                f'        "requirement": {requirement!r},',
                f'        "components": {[f"{m}.{s}" for m, s in imported_components]!r},',
                f'        "external_packages": {ext_pkg_names!r},',
                "    }",
                "",
            ]
        )
        assembled_files[f"src/{pkg}/facade.py"] = "\n".join(facade_lines)

        # 4. Markdown Recomposition Blueprint
        blueprint = self._render_blueprint(
            requirement=requirement,
            pkg=pkg,
            selected=selected,
            closure=closure,
            provenance=provenance_ledger,
            file_paths=sorted(assembled_files.keys()),
        )
        assembled_files["RECOMPOSITION_BLUEPRINT.md"] = blueprint

        written_paths: list[str] = []
        if write_to is not None:
            out_root = Path(write_to).resolve()
            for rel, content in assembled_files.items():
                dest = out_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
                written_paths.append(str(dest))

        return {
            "requirement": requirement,
            "target_package": pkg,
            "selected_components": selected,
            "dependency_closure": closure,
            "provenance": provenance_ledger,
            "assembled_files": assembled_files,
            "written_paths": written_paths,
            "blueprint_markdown": blueprint,
        }

    def _render_blueprint(
        self,
        *,
        requirement: str,
        pkg: str,
        selected: list[dict[str, Any]],
        closure: dict[str, Any],
        provenance: list[dict[str, Any]],
        file_paths: list[str],
    ) -> str:
        lines = [
            f"# Code Recomposition Blueprint: `{pkg}`",
            "",
            f"**Requirement**: {requirement}",
            "",
            "## 1. Selected Mature Building Blocks",
            "",
        ]
        if selected:
            for idx, item in enumerate(selected, start=1):
                loc_str = f"{item['rel_path']}:L{item.get('start_line')}-L{item.get('end_line')}"
                lines.append(
                    f"{idx}. **`{item['name']}`** (`{item['entity_type']}`, "
                    f"maturity=`{item['maturity_score']:.2f}`, "
                    f"tests=`{item['test_count']}`) — `{loc_str}`"
                )
                lines.append(f"   - Rationale: {item.get('rationale', '-')}")
        else:
            lines.append("- No matching mature components met the threshold.")

        lines.extend(["", "## 2. Deterministic Dependency Closure (Topological Order)", ""])
        for p in provenance:
            tag = " *(entry)*" if p["is_entry"] else ""
            mat = f"{p['maturity_score']:.2f}"
            lines.append(f"- `{p['fqn']}` ({p['rel_path']}:{p['lines']}, maturity=`{mat}`){tag}")

        lines.extend(["", "## 3. Minimal Third-Party Packages (`pyproject.toml`)", ""])
        if closure["external_packages"]:
            for dep in closure["external_packages"]:
                lines.append(f"- `{dep['spec']}`")
        else:
            lines.append("- Pure Python standard library only.")

        lines.extend(["", "## 4. Boundary Couplings & Adaptation Checklist", ""])
        if closure["boundary_couplings"]:
            for bc in closure["boundary_couplings"]:
                lines.append(f"- **`{bc['fqn']}`** (`{bc['rel_path']}`): {bc['reason']}")
        else:
            lines.append(
                "- Self-contained slice — no external infrastructure boundary crossings detected."
            )

        lines.extend(["", "## 5. Supporting Unit Tests to Port", ""])
        if closure["supporting_tests"]:
            for t in closure["supporting_tests"]:
                lines.append(f"- `{t['rel_path']}` (`{t['name']}`)")
        else:
            lines.append("- No direct test modules linked yet.")

        lines.extend(["", "## 6. Generated Target File Tree", ""])
        for fp in file_paths:
            lines.append(f"- `{fp}`")
        lines.append("")
        return "\n".join(lines)
