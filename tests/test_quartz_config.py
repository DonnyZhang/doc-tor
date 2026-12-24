"""Validation tests for the Quartz GitHub Pages workflow and configuration."""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "pages.yml"
CONFIG_PATH = REPO_ROOT / "quartz" / "quartz.config.ts"
LAYOUT_PATH = REPO_ROOT / "quartz" / "quartz.layout.ts"


def _load_workflow() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def test_pages_workflow_permissions_and_concurrency() -> None:
    workflow = _load_workflow()

    assert workflow["name"] == "Deploy Wiki (Quartz)"
    assert workflow["permissions"] == {
        "contents": "read",
        "pages": "write",
        "id-token": "write",
    }
    assert workflow["concurrency"] == {
        "group": "pages",
        "cancel-in-progress": False,
    }


def test_pages_workflow_triggers() -> None:
    workflow = _load_workflow()
    # PyYAML 1.1 parses the top-level `on` key as boolean True.
    triggers = workflow.get("on", workflow.get(True))

    assert "workflow_dispatch" in triggers
    push_cfg = triggers["push"]
    assert "main" in push_cfg["branches"]
    assert "docs/**" in push_cfg["paths"]
    assert "quartz/**" in push_cfg["paths"]
    assert ".github/workflows/pages.yml" in push_cfg["paths"]


def test_pages_workflow_actions_and_paths() -> None:
    workflow = _load_workflow()
    build_steps = workflow["jobs"]["build"]["steps"]
    deploy_steps = workflow["jobs"]["deploy"]["steps"]

    build_uses = [step.get("uses", "") for step in build_steps]
    deploy_uses = [step.get("uses", "") for step in deploy_steps]

    assert any(action == "actions/checkout@v7" for action in build_uses)
    assert any(action.startswith("actions/setup-node@v") for action in build_uses)
    assert any(action.startswith("actions/upload-pages-artifact@v") for action in build_uses)
    assert any(action.startswith("actions/deploy-pages@v") for action in deploy_uses)
    assert workflow["jobs"]["deploy"]["needs"] == "build"

    quartz_checkout = next(
        step
        for step in build_steps
        if step.get("with", {}).get("repository") == "jackyzha0/quartz"
    )
    assert quartz_checkout["with"]["path"] == ".quartz"
    assert quartz_checkout["with"]["ref"] == "v4.5.2"

    raw_workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "quartz/quartz.config.ts" in raw_workflow
    assert "quartz/quartz.layout.ts" in raw_workflow
    assert "docs" in raw_workflow
    assert ".gitkeep" in raw_workflow
    assert "npm ci" in raw_workflow
    assert "npx quartz build" in raw_workflow
    assert ".quartz/public" in raw_workflow


def test_quartz_config_expected_settings_and_plugins() -> None:
    config = CONFIG_PATH.read_text(encoding="utf-8")

    assert 'pageTitle: "doc-tor Wiki"' in config
    assert "enableSPA: true" in config
    assert "enablePopovers: true" in config
    assert "**/.gitkeep" in config
    assert 'markdownLinkResolution: "shortest"' in config

    expected_plugins = [
        "Plugin.FrontMatter",
        "Plugin.SyntaxHighlighting",
        "Plugin.ObsidianFlavoredMarkdown",
        "Plugin.GitHubFlavoredMarkdown",
        "Plugin.TableOfContents",
        "Plugin.CrawlLinks",
        "Plugin.Description",
        "Plugin.ContentIndex",
        "Plugin.RemoveDrafts",
        "Plugin.ContentPage",
        "Plugin.FolderPage",
        "Plugin.TagPage",
        "Plugin.Assets",
        "Plugin.Static",
        "Plugin.NotFoundPage",
    ]
    for plugin in expected_plugins:
        assert plugin in config, f"Missing Quartz plugin: {plugin}"


def test_quartz_layout_expected_components() -> None:
    layout = LAYOUT_PATH.read_text(encoding="utf-8")

    expected_components = [
        "Component.Search",
        "Component.Explorer",
        "Component.Graph",
        "Component.Backlinks",
        "Component.TableOfContents",
        "Component.Breadcrumbs",
        "Component.Darkmode",
        "Component.Footer",
    ]
    for component in expected_components:
        assert component in layout, f"Missing Quartz component: {component}"
