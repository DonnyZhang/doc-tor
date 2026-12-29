"""GitHub public code discovery fallback for the Python Code Ontology Engine.

Uses the authenticated ``gh`` CLI (``gh search repos``, ``gh search code``,
``gh repo clone``) so local KB misses automatically discover mature open-source
Python implementations and can ingest them into the ontology.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

CommandRunner = Callable[[list[str]], subprocess.CompletedProcess[str]]


class GitHubSearchError(RuntimeError):
    """Raised when a GitHub CLI search or clone operation fails."""


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=90)


# Bilingual mapping for common engineering concepts so Chinese queries produce
# crisp, high-signal GitHub search queries without requiring an LLM call.
_ZH_TO_EN_TERMS: tuple[tuple[str, str], ...] = (
    ("令牌桶", "token bucket"),
    ("漏桶", "leaky bucket"),
    ("限流", "rate limiter"),
    ("熔断器", "circuit breaker"),
    ("熔断", "circuit breaker"),
    ("分布式锁", "distributed lock"),
    ("分布式", "distributed"),
    ("重试", "retry backoff"),
    ("任务队列", "task queue"),
    ("消息队列", "message queue"),
    ("缓存", "cache"),
    ("全文检索", "full text search"),
    ("中文分词", "chinese tokenizer"),
    ("混合检索", "hybrid search"),
    ("向量检索", "vector search"),
    ("知识图谱", "knowledge graph"),
    ("本体", "ontology"),
    ("代码分析", "ast code analysis"),
    ("调用链", "call graph"),
    ("工作流", "workflow engine"),
    ("状态机", "state machine"),
    ("爬虫", "web crawler"),
    ("定时任务", "scheduler"),
    ("权限", "rbac authorization"),
    ("认证", "authentication jwt"),
    ("审计日志", "audit log"),
    ("可观测", "observability telemetry"),
    ("配置中心", "config management"),
    ("插件系统", "plugin architecture"),
)

_EN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,}")
_STOP_EN = frozenset({"python", "module", "code", "build", "create", "with", "and", "the", "for"})


def normalize_github_query(raw_query: str) -> str:
    """Extract or translate a bilingual query into concise GitHub search keywords."""
    q = raw_query.strip()
    terms: list[str] = []

    for zh, en in _ZH_TO_EN_TERMS:
        if zh in q:
            terms.append(en)

    for tok in _EN_TOKEN_RE.findall(q):
        low = tok.lower()
        if low not in _STOP_EN:
            terms.append(tok)

    deduped = list(dict.fromkeys(terms))
    if deduped:
        return " ".join(deduped[:8])
    return q[:100]


class GitHubCodeSearcher:
    """Thin authenticated ``gh`` CLI wrapper for public Python repo & code search."""

    def __init__(
        self,
        gh_bin: str = "gh",
        runner: CommandRunner | None = None,
    ) -> None:
        self.gh_bin = gh_bin
        self._run: CommandRunner = runner or _default_runner

    def is_available(self) -> bool:
        """Return True if ``gh`` CLI is installed and authenticated."""
        if self._run is _default_runner and shutil.which(self.gh_bin) is None:
            return False
        proc = self._run([self.gh_bin, "auth", "status"])
        return proc.returncode == 0

    def _exec_json(self, args: list[str]) -> Any:
        proc = self._run([self.gh_bin, *args])
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise GitHubSearchError(f"gh command failed ({' '.join(args)}): {err}")
        text = (proc.stdout or "").strip()
        return json.loads(text) if text else []

    def search_repos(
        self,
        query: str,
        *,
        language: str = "python",
        limit: int = 5,
        min_stars: int | None = None,
    ) -> list[dict[str, Any]]:
        """Search public GitHub repositories sorted by stars."""
        effective_q = normalize_github_query(query)
        args = [
            "search",
            "repos",
            effective_q,
            "--language",
            language,
            "--sort",
            "stars",
            "--limit",
            str(max(1, min(limit, 20))),
            "--json",
            "fullName,description,stargazersCount,license,url,updatedAt",
        ]
        if min_stars is not None and min_stars > 0:
            args.extend(["--stars", f">={min_stars}"])
        raw = self._exec_json(args)
        results: list[dict[str, Any]] = []
        for item in raw if isinstance(raw, list) else []:
            lic = item.get("license") or {}
            results.append(
                {
                    "full_name": item.get("fullName", ""),
                    "description": item.get("description") or "",
                    "stars": int(item.get("stargazersCount") or 0),
                    "license": lic.get("key") or lic.get("name") or "",
                    "url": item.get("url", ""),
                    "updated_at": item.get("updatedAt", ""),
                }
            )
        return results

    def search_code(
        self,
        query: str,
        *,
        language: str = "python",
        repo: str | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Search public GitHub source files matching ``query``."""
        effective_q = normalize_github_query(query)
        args = [
            "search",
            "code",
            effective_q,
            "--language",
            language,
            "--limit",
            str(max(1, min(limit, 20))),
            "--json",
            "repository,path,url",
        ]
        if repo:
            args.extend(["--repo", repo])
        raw = self._exec_json(args)
        results: list[dict[str, Any]] = []
        for item in raw if isinstance(raw, list) else []:
            repo_obj = item.get("repository") or {}
            results.append(
                {
                    "repo": repo_obj.get("nameWithOwner", ""),
                    "path": item.get("path", ""),
                    "url": item.get("url", ""),
                    "repo_url": repo_obj.get("url", ""),
                }
            )
        return results

    def search(
        self,
        query: str,
        *,
        language: str = "python",
        limit: int = 5,
    ) -> dict[str, Any]:
        """Run combined public repository + code file discovery with progressive relaxation."""
        normalized = normalize_github_query(query)
        words = normalized.split()
        candidates = [normalized]
        if len(words) > 4:
            candidates.append(" ".join(words[:4]))
        if len(words) > 2:
            candidates.append(" ".join(words[:2]))

        repos: list[dict[str, Any]] = []
        code_hits: list[dict[str, Any]] = []
        errors: list[str] = []
        used_query = normalized

        for cand_q in candidates:
            used_query = cand_q
            try:
                repos = self.search_repos(cand_q, language=language, limit=limit)
            except GitHubSearchError as exc:
                errors.append(str(exc))
                break
            if repos:
                break

        try:
            code_hits = self.search_code(used_query, language=language, limit=limit)
        except GitHubSearchError as exc:
            errors.append(str(exc))

        return {
            "raw_query": query,
            "search_query": used_query,
            "language": language,
            "repositories": repos,
            "code_matches": code_hits,
            "errors": errors,
        }

    def shallow_clone(self, owner_repo: str, dest_dir: Path) -> Path:
        """Shallow-clone a public GitHub repository (``--depth=1``) for ontology ingestion."""
        clean_ref = owner_repo.strip().strip("/")
        if "/" not in clean_ref or len(clean_ref.split("/")) != 2:
            raise GitHubSearchError(f"Expected 'owner/repo' format, got: {owner_repo!r}")
        dest = Path(dest_dir).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        proc = self._run([self.gh_bin, "repo", "clone", clean_ref, str(dest), "--", "--depth=1"])
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise GitHubSearchError(f"Failed to clone '{clean_ref}': {err}")
        return dest
