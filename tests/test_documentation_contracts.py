"""Structural checks on the agent guide and the docs folder.

They pin structure (imports, links, size), never sentences: a rule worth
pinning belongs in a test of the code it governs.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROOT_GUIDE = ROOT / "AGENTS.md"
DOCS = ROOT / "docs"
# AGENTS.md is loaded into every agent session. Keep it to what no test, lint
# or type can check; grow a check instead of the guide.
ROOT_GUIDE_MAX_BYTES = 4096
RETIRED_AUTHORITIES = {
    "docs/FRONTEND_STRATEGY.md",
    "docs/WEB_ARCHITECTURE.md",
    "docs/TODO.md",
    "docs/TESTING.md",
    "docs/CHANGE_IMPACT.md",
    "docs/POSTGRES.md",
    "docs/RUNBOOK_WEB.md",
    # Removed in favor of tests after the agent-text ablation (2026-12).
    "docs/ARCHITECTURE.md",
    "docs/DATABASE.md",
    "docs/SECURITY.md",
    "docs/IDENTIFIER_PROTECTION.md",
    "docs/IN_APP_AGENT.md",
    "docs/page-contracts/",
}
PRIVATE_DIRECTORIES = tuple(DOCS / name for name in ("execplans", "prompts", "history", "audits"))
LOCAL_ONLY_NAMES = {"ROADMAP.md", "ROADMAP.local.md"}
LINK = re.compile(r"(?<!!)\[[^]]*\]\(([^)#]+)(?:#[^)]+)?\)")
CODE_PATH = re.compile(r"`((?:docs|tests|scripts|core|web|modules|policyextract)/[\w./-]+\.\w+)`")


def _tracked_docs():
    return sorted(
        path
        for path in DOCS.rglob("*.md")
        if not any(path.is_relative_to(directory) for directory in PRIVATE_DIRECTORIES)
    )


def _local_links(path: Path):
    for target in LINK.findall(path.read_text(encoding="utf-8")):
        if "://" not in target and not target.startswith("mailto:"):
            yield target


def test_claude_md_only_imports_the_agent_guide():
    claude_guide = ROOT / "CLAUDE.md"
    assert ROOT_GUIDE.exists()
    if claude_guide.exists():
        assert claude_guide.read_text(encoding="utf-8").strip() == "@AGENTS.md"


def test_agent_guide_stays_within_its_budget():
    size = len(ROOT_GUIDE.read_bytes())
    assert size <= ROOT_GUIDE_MAX_BYTES, (
        f"AGENTS.md is {size} bytes (budget {ROOT_GUIDE_MAX_BYTES}); "
        "turn the new rule into a test or lint instead"
    )


def test_documentation_links_resolve():
    for path in (ROOT_GUIDE, *_tracked_docs()):
        missing = sorted(
            target
            for target in _local_links(path)
            if not (resolved := (path.parent / target).resolve()).exists()
            or any(resolved.is_relative_to(directory) for directory in PRIVATE_DIRECTORIES)
            or resolved.name in LOCAL_ONLY_NAMES
        )
        assert missing == [], f"{path.relative_to(ROOT)} has broken local links: {missing}"


def test_paths_named_in_the_agent_guide_and_docs_exist():
    for path in (ROOT_GUIDE, *_tracked_docs()):
        missing = sorted(
            {
                named
                for named in CODE_PATH.findall(path.read_text(encoding="utf-8"))
                if "*" not in named
                and "<" not in named
                and Path(named).name not in LOCAL_ONLY_NAMES
                and not (ROOT / named).exists()
            }
        )
        assert missing == [], f"{path.relative_to(ROOT)} names missing files: {missing}"


def test_docs_index_lists_every_top_level_doc():
    index = DOCS / "README.md"
    if not index.exists():
        return
    text = index.read_text(encoding="utf-8")
    unlisted = sorted(
        path.name for path in DOCS.glob("*.md") if path != index and path.name not in text
    )
    assert unlisted == [], f"docs/README.md does not list {unlisted}"


def test_retired_authorities_are_not_presented_as_current():
    for path in (ROOT_GUIDE, *_tracked_docs()):
        text = path.read_text(encoding="utf-8")
        present = sorted(retired for retired in RETIRED_AUTHORITIES if retired in text)
        assert present == [], f"{path.relative_to(ROOT)} presents retired authorities: {present}"


def test_agent_guide_keeps_the_approved_provider_rule():
    # The maintainer approved this rule with the library's public API (#177).
    text = " ".join(ROOT_GUIDE.read_text(encoding="utf-8").split())
    assert (
        "Do not add another provider merely to prove abstraction. A provider is added when a "
        "customer requirement needs it and the evaluation shows it meets the release gate on "
        "the customer's routes."
    ) in text
