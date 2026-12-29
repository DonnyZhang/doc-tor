"""Iterative 4-step Code Ontology verification engine.

Runs a repeatable engineering loop against a business/technical goal:
1. Query   — calibrated local Code Ontology locate; if miss/low, search GitHub public code.
2. Reason  — graph insights, dependency closure, impact analysis, and call-chain tracing.
3. Recompose — assemble standalone Python package and verify isolated runtime importability.
4. Improve — synthesize prioritized, actionable defects & next-iteration actions.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from doc_tor.code.github_search import GitHubCodeSearcher
from doc_tor.code.reasoner import CodeReasoner
from doc_tor.code.recomposer import CodeRecomposer


def _run_isolated_import_check(
    package_root: Path,
    package_name: str,
    blocked_roots: list[str],
) -> dict[str, Any]:
    """Verify the recomposed package imports cleanly when original repo packages are blocked."""
    src_dir = package_root / "src"
    script = (
        "import importlib, json, sys\n"
        f"blocked = set({blocked_roots!r})\n"
        "class _BlockOrig:\n"
        "    def find_spec(self, fullname, path, target=None):\n"
        "        if fullname.split('.')[0] in blocked:\n"
        "            raise ModuleNotFoundError(f'Blocked original package: {fullname}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, _BlockOrig())\n"
        f"sys.path.insert(0, {str(src_dir)!r})\n"
        "try:\n"
        f"    mod = importlib.import_module('{package_name}.facade')\n"
        "    manifest = mod.describe_assembly()\n"
        "    print(json.dumps({'ok': True, 'manifest': manifest}, ensure_ascii=False))\n"
        "except Exception as exc:\n"
        "    print(json.dumps({'ok': False, 'error': f'{type(exc).__name__}: {exc}'}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=25,
    )
    out = (proc.stdout or "").strip().splitlines()
    if out:
        try:
            return json.loads(out[-1])
        except json.JSONDecodeError:
            pass
    return {
        "ok": False,
        "error": (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip(),
    }


class CodeOntologyVerifier:
    """Execute the 4-stage Code Ontology verification & continuous improvement cycle."""

    def __init__(
        self,
        reasoner: CodeReasoner,
        recomposer: CodeRecomposer,
        github_searcher: GitHubCodeSearcher | None = None,
    ) -> None:
        self.reasoner = reasoner
        self.recomposer = recomposer
        self.github_searcher = github_searcher or GitHubCodeSearcher()

    def verify(
        self,
        goal: str,
        *,
        repo: str | None = None,
        target_package: str = "verified_pkg",
        github_fallback: bool = True,
        min_maturity: float = 0.45,
        run_isolated_import: bool = True,
        write_to: Path | None = None,
    ) -> dict[str, Any]:
        """Run all 4 verification stages and return a structured report + improvement list."""
        improvements: list[dict[str, Any]] = []

        # === Stage 1: Query (+ GitHub public code fallback on miss/low confidence) ===
        loc_report = self.reasoner.locate_with_confidence(
            goal,
            repo=repo,
            min_maturity=0.0,
            top_k=8,
            include_methods=True,
        )
        local_hits = loc_report["results"]
        confidence = loc_report["confidence"]
        fallback_triggered = bool(loc_report["should_fallback_github"] and github_fallback)
        github_results: dict[str, Any] | None = None

        if fallback_triggered:
            github_results = self.github_searcher.search(goal, language="python", limit=5)
            top_repos = [r["full_name"] for r in github_results.get("repositories", [])[:3]]
            improvements.append(
                {
                    "priority": "P0",
                    "stage": "1_query",
                    "category": "coverage_gap",
                    "issue": (
                        f"Local Code Ontology confidence is '{confidence}' "
                        f"(top_relevance={loc_report['top_relevance']:.2f}) for goal '{goal}'."
                    ),
                    "recommendation": (
                        f"Ingest a proven GitHub candidate into the ontology "
                        f"(e.g. {', '.join(top_repos) or 'search with narrower keywords'}) "
                        "to expand reusable building blocks."
                    ),
                    "next_command": (
                        f"doc-tor code ingest-github {top_repos[0]}"
                        if top_repos
                        else f'doc-tor code github-search "{goal}"'
                    ),
                }
            )

        step_1_query = {
            "status": "hit" if confidence in {"high", "medium"} else confidence,
            "confidence": confidence,
            "top_relevance": loc_report["top_relevance"],
            "top_term_coverage": loc_report["top_term_coverage"],
            "inferred_capabilities": loc_report["inferred_capabilities"],
            "local_hit_count": len(local_hits),
            "top_local_hits": [
                {
                    "name": h["name"],
                    "entity_type": h["entity_type"],
                    "fqn": h["fqn"],
                    "location": f"{h['rel_path']}:L{h.get('start_line')}-L{h.get('end_line')}",
                    "relevance_score": h["relevance_score"],
                    "maturity_score": h["maturity_score"],
                    "test_count": h["test_count"],
                }
                for h in local_hits[:5]
            ],
            "github_fallback_triggered": fallback_triggered,
            "github_fallback": github_results,
        }

        # === Stage 2: Reason (closure, impact, call trace, architecture insights) ===
        insights = self.reasoner.architecture_insights(repo=repo)
        closure_summary: dict[str, Any] = {}
        impact_summary: dict[str, Any] = {}
        trace_sample: dict[str, Any] = {}

        mature_cands = (
            self.reasoner.select_mature_candidates(
                goal, repo=repo, min_maturity=min_maturity, top_k=3
            )
            if confidence in {"high", "medium"}
            else []
        )
        top_candidates = mature_cands or [
            h
            for h in local_hits
            if h["entity_type"] in {"CodeClass", "CodeFunction", "DataSchema"}
            and not h["name"].startswith("_")
        ]
        if top_candidates and confidence in {"high", "medium"}:
            primary = top_candidates[0]
            closure = self.reasoner.dependency_closure([primary["fqn"]], repo=repo)
            impact = self.reasoner.impact_analysis(primary["fqn"], repo=repo)
            closure_summary = {
                "entry_fqn": primary["fqn"],
                "internal_symbol_count": len(closure["internal_symbols"]),
                "internal_module_count": len(closure["internal_modules"]),
                "external_packages": [d["package"] for d in closure["external_packages"]],
                "boundary_coupling_count": len(closure["boundary_couplings"]),
                "supporting_test_count": len(closure["supporting_tests"]),
            }
            impact_summary = {
                "symbol_fqn": primary["fqn"],
                "risk_level": impact.get("risk_level", "unknown"),
                "direct_callers": impact.get("summary", {}).get("direct_count", 0),
                "transitive_callers": impact.get("summary", {}).get("transitive_count", 0),
                "affected_endpoints": impact.get("summary", {}).get("endpoint_count", 0),
                "covering_tests": impact.get("summary", {}).get("test_count", 0),
            }

            # Probe call-chain reachability between primary and a downstream symbol in its closure
            downstream = [
                s
                for s in closure["internal_symbols"]
                if s["fqn"] != primary["fqn"] and not s["name"].startswith("_")
            ]
            if downstream:
                tr = self.reasoner.trace_call_chain(
                    primary["fqn"], downstream[0]["fqn"], repo=repo, max_depth=6
                )
                trace_sample = {
                    "source": primary["fqn"],
                    "target": downstream[0]["fqn"],
                    "found": tr["found"],
                    "hops": tr["paths"][0]["hops"] if tr["paths"] else 0,
                }

            if impact_summary["covering_tests"] == 0:
                improvements.append(
                    {
                        "priority": "P1",
                        "stage": "2_reason",
                        "category": "missing_test_coverage",
                        "issue": f"Primary candidate '{primary['name']}' has 0 linked unit tests.",
                        "recommendation": (
                            "Add targeted unit tests importing this symbol before recomposing "
                            "it into production workloads."
                        ),
                        "next_command": f"doc-tor code impact {primary['fqn']}",
                    }
                )
            if closure_summary["boundary_coupling_count"] >= 4:
                improvements.append(
                    {
                        "priority": "P2",
                        "stage": "2_reason",
                        "category": "high_boundary_coupling",
                        "issue": (
                            f"Closure for '{primary['name']}' crosses "
                            f"{closure_summary['boundary_coupling_count']} IO/infra boundaries."
                        ),
                        "recommendation": (
                            "Extract a pure Protocol/interface boundary around storage/LLM "
                            "dependencies to make the slice lighter to reuse."
                        ),
                        "next_command": f"doc-tor code closure {primary['fqn']}",
                    }
                )

        if insights["circular_module_imports"]:
            improvements.append(
                {
                    "priority": "P1",
                    "stage": "2_reason",
                    "category": "circular_imports",
                    "issue": (
                        f"Detected {len(insights['circular_module_imports'])} circular module "
                        "import cycle(s) in the code ontology."
                    ),
                    "recommendation": "Break import cycles to keep dependency closures acyclic.",
                    "next_command": "doc-tor code insights",
                }
            )

        step_2_reason = {
            "status": "passed" if closure_summary else "skipped_on_miss",
            "circular_import_count": len(insights["circular_module_imports"]),
            "production_symbols": insights["production_symbols"],
            "closure": closure_summary,
            "impact": impact_summary,
            "trace_sample": trace_sample,
        }

        # === Stage 3: Recompose (+ isolated standalone runtime import verification) ===
        step_3_recompose: dict[str, Any]
        if confidence in {"high", "medium"}:
            recomp = self.recomposer.recompose(
                goal,
                repo=repo,
                target_package=target_package,
                min_maturity=min_maturity,
                write_to=write_to,
            )
            ver = recomp["verification"]
            isolated_res: dict[str, Any] = {"ok": True, "skipped": True}
            if run_isolated_import and recomp["selected_components"]:
                blocked_roots = sorted(
                    {
                        str(s.get("module_name", "")).split(".")[0]
                        for s in recomp["dependency_closure"]["internal_symbols"]
                        if s.get("module_name")
                    }
                )
                if write_to is not None:
                    isolated_res = _run_isolated_import_check(
                        Path(write_to).resolve(), recomp["target_package"], blocked_roots
                    )
                else:
                    with tempfile.TemporaryDirectory(prefix="doctor-verify-") as tmpdir:
                        tmp_root = Path(tmpdir)
                        for rel, content in recomp["assembled_files"].items():
                            dest = tmp_root / rel
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_text(content, encoding="utf-8")
                        isolated_res = _run_isolated_import_check(
                            tmp_root, recomp["target_package"], blocked_roots
                        )

            if not ver["syntax_ok"]:
                improvements.append(
                    {
                        "priority": "P0",
                        "stage": "3_recompose",
                        "category": "syntax_error",
                        "issue": f"Recomposed package has syntax errors: {ver['syntax_errors']}",
                        "recommendation": "Inspect AST slice boundaries in CodeRecomposer.",
                        "next_command": f'doc-tor code recompose "{goal}"',
                    }
                )
            if ver["unresolved_boundary_imports"]:
                improvements.append(
                    {
                        "priority": "P1",
                        "stage": "3_recompose",
                        "category": "unresolved_boundary_imports",
                        "issue": (
                            f"{len(ver['unresolved_boundary_imports'])} internal import(s) could "
                            "not be mapped inside the closure."
                        ),
                        "recommendation": (
                            "Add missing helper symbols to dependency closure or inject adapter "
                            "stubs in facade.py."
                        ),
                        "next_command": f'doc-tor code recompose "{goal}" --out-dir ./recomposed',
                    }
                )
            if run_isolated_import and not isolated_res.get("ok"):
                improvements.append(
                    {
                        "priority": "P0",
                        "stage": "3_recompose",
                        "category": "isolated_import_failed",
                        "issue": (
                            f"Standalone import check failed when original package is blocked: "
                            f"{isolated_res.get('error', '')}"
                        ),
                        "recommendation": (
                            "Inspect the missing symbol or transitive import and expand "
                            "CodeRecomposer's symbol pull-in or adapter generation."
                        ),
                        "next_command": f'doc-tor code recompose "{goal}" --out-dir ./recomposed',
                    }
                )

            recomp_passed = bool(
                ver["syntax_ok"]
                and ver["standalone_ready"]
                and (isolated_res.get("ok") if run_isolated_import else True)
            )
            step_3_recompose = {
                "status": "passed" if recomp_passed else "needs_improvement",
                "target_package": recomp["target_package"],
                "selected_components": [
                    {
                        "name": c["name"],
                        "fqn": c["fqn"],
                        "maturity_score": c["maturity_score"],
                    }
                    for c in recomp["selected_components"]
                ],
                "assembled_file_count": len(recomp["assembled_files"]),
                "static_verification": ver,
                "isolated_runtime_import": isolated_res,
            }
        else:
            step_3_recompose = {
                "status": "skipped_on_miss",
                "reason": (
                    "Skipped recomposition because local ontology did not reach sufficient "
                    "confidence; ingest a GitHub candidate first."
                ),
            }

        # === Stage 4: Improve (synthesize iterative next steps) ===
        if not improvements:
            improvements.append(
                {
                    "priority": "INFO",
                    "stage": "4_improve",
                    "category": "ready_for_next_iteration",
                    "issue": "All 3 verification stages passed with zero blocking defects.",
                    "recommendation": (
                        "Proceed to define concrete business acceptance tests on the recomposed "
                        "package or ingest additional historical repositories."
                    ),
                    "next_command": f'doc-tor code recompose "{goal}" --out-dir ./recomposed',
                }
            )

        p0_count = sum(1 for item in improvements if item["priority"] == "P0")
        p1_count = sum(1 for item in improvements if item["priority"] == "P1")
        overall_ready = (
            step_1_query["status"] == "hit"
            and step_2_reason["status"] == "passed"
            and step_3_recompose["status"] == "passed"
            and p0_count == 0
        )

        return {
            "goal": goal,
            "overall_ready": overall_ready,
            "summary": {
                "query_status": step_1_query["status"],
                "reason_status": step_2_reason["status"],
                "recompose_status": step_3_recompose["status"],
                "p0_defects": p0_count,
                "p1_defects": p1_count,
                "total_improvements": len(improvements),
            },
            "step_1_query": step_1_query,
            "step_2_reason": step_2_reason,
            "step_3_recompose": step_3_recompose,
            "step_4_improvements": improvements,
        }
