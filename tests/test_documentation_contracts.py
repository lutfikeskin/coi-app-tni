from __future__ import annotations

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
ROOT_GUIDE = ROOT / "AGENTS.md"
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
    "docs/execplans/pipeline-migration-execplan.md",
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
    ROOT / "docs" / "page-contracts" / "README.md",
)
LINK = re.compile(r"(?<!!)\[[^]]*\]\(([^)#]+)(?:#[^)]+)?\)")


def _local_links(path: Path):
    for target in LINK.findall(path.read_text(encoding="utf-8")):
        if "://" not in target and not target.startswith("mailto:"):
            yield target


def test_root_agent_guide_is_the_single_policy_authority():
    assert ROOT_GUIDE.exists()
    assert not (ROOT / "CLAUDE.md").exists()
    assert "project-specific architectural and migration rules" in ROOT_GUIDE.read_text(encoding="utf-8")


def test_root_agent_guide_links_to_active_migration_plan():
    text = ROOT_GUIDE.read_text(encoding="utf-8")
    missing = sorted(link for link in REQUIRED_GUIDE_LINKS if link not in text)
    assert missing == [], f"{ROOT_GUIDE.name} is missing required links: {missing}"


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


def test_active_documentation_links_resolve():
    for path in (ROOT_GUIDE, *ACTIVE_INDEXES):
        missing = sorted(
            target for target in _local_links(path) if not (path.parent / target).resolve().exists()
        )
        assert missing == [], f"{path.relative_to(ROOT)} has broken local links: {missing}"


def test_retired_authorities_are_not_presented_as_current():
    for path in (ROOT_GUIDE, *ACTIVE_INDEXES):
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
    text = ROOT_GUIDE.read_text(encoding="utf-8")
    offenders = sorted(fragment for fragment in forbidden_fragments if fragment in text)
    assert offenders == [], f"{ROOT_GUIDE.name} contains forbidden content: {offenders}"


def test_extraction_docs_state_bounded_commercial_auto_live_gate_result():
    extraction = (ROOT / "docs" / "EXTRACTION.md").read_text(encoding="utf-8")
    architecture = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    required = (
        "authorized M7 live-comparison gate completed",
        "five sanitized fixtures",
        "not a universal accuracy claim",
        "does not establish release readiness",
    )
    for text in (extraction, architecture):
        missing = [marker for marker in required if marker not in text]
        assert missing == [], missing
