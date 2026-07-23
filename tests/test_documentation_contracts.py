from __future__ import annotations

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
ROOT_GUIDES = (ROOT / "AGENTS.md", ROOT / "CLAUDE.md")
DOCS_INDEX = ROOT / "docs" / "README.md"
ACTIVE_AUTHORITY_DOCS = (
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/ROADMAP.md",
    "docs/DEVELOPMENT.md",
    "docs/EXTRACTION.md",
    "docs/DATABASE.md",
    "docs/SECURITY.md",
    "docs/OPERATIONS.md",
)
DOMAIN_AUTHORITY_DOCS = ACTIVE_AUTHORITY_DOCS[1:]
REQUIRED_GUIDE_LINKS = {
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/DEVELOPMENT.md",
    "docs/ROADMAP.md",
    ".agent/PLANS.md",
}
EVIDENCE_AND_INTENT_MARKERS = (
    "Current runtime behavior and deployed configuration are the strongest evidence",
    "verify the implementation and update the owning document rather than coding to stale text",
)
RETIRED_AUTHORITIES = {
    "docs/FRONTEND_STRATEGY.md",
    "docs/WEB_ARCHITECTURE.md",
    "docs/TODO.md",
    "docs/TESTING.md",
    "docs/CHANGE_IMPACT.md",
    "docs/POSTGRES.md",
    "docs/RUNBOOK_WEB.md",
}
ACTIVE_INDEXES = (
    DOCS_INDEX,
    ROOT / "docs" / "execplans" / "README.md",
    ROOT / "docs" / "execplans" / "completed" / "README.md",
    ROOT / "docs" / "page-contracts" / "README.md",
)
LINK = re.compile(r"(?<!!)\[[^]]*\]\(([^)#]+)(?:#[^)]+)?\)")


def _normalized_guide(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[2].startswith("Agent context for ")
    lines[2] = "Agent context for <audience>. **Production branch:** `main`. **Active frontend-migration branch:** `feat/htmx-jinja-migration`."
    return "\n".join(lines)


def _local_links(path: Path):
    for target in LINK.findall(path.read_text(encoding="utf-8")):
        if "://" not in target and not target.startswith("mailto:"):
            yield target


def test_root_agent_guides_have_identical_substantive_policy():
    agents, claude = ROOT_GUIDES
    assert _normalized_guide(agents) == _normalized_guide(claude)


def test_root_agent_guides_use_selective_documentation_guidance():
    for path in ROOT_GUIDES:
        text = path.read_text(encoding="utf-8")
        assert "## Using project documentation" in text
        assert "## Read before changing" not in text
        assert "Consult only the task-relevant document" in text


def test_root_agent_guides_link_to_progressive_disclosure_docs():
    for path in ROOT_GUIDES:
        text = path.read_text(encoding="utf-8")
        missing = sorted(link for link in REQUIRED_GUIDE_LINKS if link not in text)
        assert missing == [], f"{path.name} is missing required links: {missing}"


def test_root_agent_guides_link_to_all_active_authorities():
    for path in ROOT_GUIDES:
        text = path.read_text(encoding="utf-8")
        missing = sorted(link for link in ACTIVE_AUTHORITY_DOCS if link not in text)
        assert missing == [], f"{path.name} is missing active authority links: {missing}"


def test_docs_index_links_to_all_domain_authorities():
    text = DOCS_INDEX.read_text(encoding="utf-8")
    missing = sorted(link for link in DOMAIN_AUTHORITY_DOCS if link.removeprefix("docs/") not in text)
    assert missing == [], f"docs/README.md is missing domain authority links: {missing}"


def test_docs_index_contains_evidence_and_intent():
    text = DOCS_INDEX.read_text(encoding="utf-8")
    assert "## Evidence and intent" in text
    missing = [marker for marker in EVIDENCE_AND_INTENT_MARKERS if marker not in text]
    assert missing == [], f"docs/README.md is missing evidence-and-intent text: {missing}"


def test_every_active_execplan_is_indexed():
    execplans = ROOT / "docs" / "execplans"
    index = (execplans / "README.md").read_text(encoding="utf-8")
    missing = sorted(
        path.name
        for path in execplans.glob("*.md")
        if path.name != "README.md" and f"]({path.name})" not in index
    )
    assert missing == []


def test_completed_execplans_are_indexed_only_in_completed_index():
    completed = ROOT / "docs" / "execplans" / "completed"
    completed_index = (completed / "README.md").read_text(encoding="utf-8")
    active_index = (ROOT / "docs" / "execplans" / "README.md").read_text(encoding="utf-8")
    missing = sorted(
        path.name
        for path in completed.glob("*.md")
        if path.name != "README.md" and f"]({path.name})" not in completed_index
    )
    leaked = sorted(
        path.name
        for path in completed.glob("*.md")
        if path.name != "README.md" and f"]({path.name})" in active_index
    )
    assert missing == []
    assert leaked == []


def test_active_documentation_links_resolve():
    for path in (*ROOT_GUIDES, *ACTIVE_INDEXES):
        missing = sorted(
            target for target in _local_links(path) if not (path.parent / target).resolve().exists()
        )
        assert missing == [], f"{path.relative_to(ROOT)} has broken local links: {missing}"


def test_retired_authorities_are_not_presented_as_current():
    for path in (*ROOT_GUIDES, *ACTIVE_INDEXES):
        text = path.read_text(encoding="utf-8")
        present = sorted(retired for retired in RETIRED_AUTHORITIES if retired in text)
        assert present == [], f"{path.relative_to(ROOT)} presents retired authorities: {present}"


def test_root_agent_guides_do_not_contain_local_or_stale_examples():
    forbidden_fragments = {
        "C:\\Users\\",
        'APP_PASSWORD = "123"',
        "APP_PASSWORD = '123'",
        "## #",
        "gemini_transport.py`: `ROUTING_MODEL`",
    }
    for path in ROOT_GUIDES:
        text = path.read_text(encoding="utf-8")
        offenders = sorted(fragment for fragment in forbidden_fragments if fragment in text)
        assert offenders == [], f"{path.name} contains forbidden content: {offenders}"
