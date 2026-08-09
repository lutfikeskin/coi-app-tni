from __future__ import annotations

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
AGENTS_GUIDE = ROOT / "AGENTS.md"
CLAUDE_GUIDE = ROOT / "CLAUDE.md"
ROOT_GUIDES = (AGENTS_GUIDE, CLAUDE_GUIDE)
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
REQUIRED_CLAUDE_GUIDE_LINKS = {
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/DEVELOPMENT.md",
    "docs/ROADMAP.md",
    ".agent/PLANS.md",
}
REQUIRED_AGENTS_AUTHORITY_LINKS = {
    "docs/ARCHITECTURE.md",
    "docs/EXTRACTION.md",
    "docs/DATABASE.md",
    "docs/ROADMAP.md",
    "docs/DEVELOPMENT.md",
    "docs/OPERATIONS.md",
    "docs/SECURITY.md",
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
    ROOT / "docs" / "page-contracts" / "README.md",
)
LINK = re.compile(r"(?<!!)\[[^]]*\]\(([^)#]+)(?:#[^)]+)?\)")


def _normalized_claude_guide(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[2].startswith("Agent context for ")
    lines[2] = (
        "Agent context for <audience>. **Production branch:** `main`. "
        "**Active frontend-migration branch:** `feat/htmx-jinja-migration`."
    )
    return "\n".join(lines)


def _local_links(path: Path):
    for target in LINK.findall(path.read_text(encoding="utf-8")):
        if "://" not in target and not target.startswith("mailto:"):
            yield target


def test_claude_guide_has_platform_agent_context_header():
    lines = CLAUDE_GUIDE.read_text(encoding="utf-8").splitlines()
    assert lines[2].startswith("Agent context for ")
    assert _normalized_claude_guide(CLAUDE_GUIDE)


def test_claude_guide_uses_selective_documentation_guidance():
    text = CLAUDE_GUIDE.read_text(encoding="utf-8")
    assert "## Using project documentation" in text
    assert "## Read before changing" not in text
    assert "Consult only the task-relevant document" in text


def test_claude_guide_link_to_progressive_disclosure_docs():
    text = CLAUDE_GUIDE.read_text(encoding="utf-8")
    missing = sorted(link for link in REQUIRED_CLAUDE_GUIDE_LINKS if link not in text)
    assert missing == [], f"CLAUDE.md is missing required links: {missing}"


def test_claude_guide_link_to_all_active_authorities():
    text = CLAUDE_GUIDE.read_text(encoding="utf-8")
    missing = sorted(link for link in ACTIVE_AUTHORITY_DOCS if link not in text)
    assert missing == [], f"CLAUDE.md is missing active authority links: {missing}"


def test_agents_guide_links_extraction_authorities():
    text = AGENTS_GUIDE.read_text(encoding="utf-8")
    missing = sorted(link for link in REQUIRED_AGENTS_AUTHORITY_LINKS if link not in text)
    assert missing == [], f"AGENTS.md is missing extraction authority links: {missing}"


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


NEP_STATUS_LEDGER = ROOT / "docs" / "architecture" / "nep_status_ledger.md"
NEP_STATUS_ROUTERS = (
    ROOT / "docs" / "README.md",
    ROOT / "docs" / "ROADMAP.md",
    ROOT / "docs" / "architecture" / "README.md",
    ROOT / "docs" / "execplans" / "README.md",
)


def test_nep_current_status_readers_route_to_authoritative_ledger():
    assert NEP_STATUS_LEDGER.exists()
    for path in NEP_STATUS_ROUTERS:
        text = path.read_text(encoding="utf-8")
        assert "nep_status_ledger.md" in text, f"{path.relative_to(ROOT)} does not route to ledger"
    ledger = NEP_STATUS_LEDGER.read_text(encoding="utf-8")
    assert "sole documentation authority" in ledger
    assert "2026-08-09" in ledger and "c7de828" in ledger


def test_nep_status_ledger_requires_git_ancestry_merge_evidence():
    text = NEP_STATUS_LEDGER.read_text(encoding="utf-8")
    assert "`MERGED` is an ancestry claim" in text
    assert "git merge-base --is-ancestor" in text
    assert "PR #19 merge commit `b88b33d`" in text
    assert "PR #25 merge commit `c5f1fc5`" in text
    assert "M07R-F | **DEFERRED**" in text
    assert "M11 controlled promotion | **NOT STARTED**" in text


def test_nep_status_ledger_preserves_authority_rails():
    text = NEP_STATUS_LEDGER.read_text(encoding="utf-8")
    required = (
        "`GeminiExtractionPipeline` remains the **sole authoritative extraction baseline**",
        "disabled, shadow-only, or a review suggestion",
        "must not write authoritative canonical policy values",
        "No status in this ledger constitutes a promotion decision",
        "Prior extraction runs, evidence, and policy revisions remain immutable",
    )
    missing = [marker for marker in required if marker not in text]
    assert missing == [], f"NEP status ledger is missing authority rails: {missing}"


def test_nep_status_ledger_records_reproducible_slice_commit_anchors():
    text = NEP_STATUS_LEDGER.read_text(encoding="utf-8")
    for commit in ("76e905c", "f60112c", "ac0c0a3", "407463f"):
        assert f"`{commit}` was ancestry-tested against `c7de828`" in text


def test_nep_secondary_status_inventories_are_frozen_snapshots():
    snapshot_docs = (
        ROOT / "docs" / "architecture" / "nep_architecture_alignment.md",
        ROOT / "docs" / "architecture" / "insurance_document_intelligence_nep_deviation_record.md",
        ROOT / "docs" / "execplans" / "README.md",
    )
    frozen_phrase = "Frozen historical snapshot: 2026-08-09 at c7de828"
    for path in snapshot_docs:
        text = path.read_text(encoding="utf-8")
        assert frozen_phrase in text, f"{path.relative_to(ROOT)} lacks frozen snapshot qualifier"
        assert "Current status only:" in text
        assert "nep_status_ledger.md" in text
