from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROOT_GUIDE = ROOT / "AGENTS.md"
DOCS_INDEX = ROOT / "docs" / "README.md"
ACTIVE_AUTHORITY_DOCS = (
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/DEVELOPMENT.md",
    "docs/EXTRACTION.md",
    "docs/DATABASE.md",
    "docs/SECURITY.md",
    "docs/OPERATIONS.md",
)
DOMAIN_AUTHORITY_DOCS = ACTIVE_AUTHORITY_DOCS[1:]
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
    ROOT / "docs" / "page-contracts" / "README.md",
)
LINK = re.compile(r"(?<!!)\[[^]]*\]\(([^)#]+)(?:#[^)]+)?\)")


def _local_links(path: Path):
    for target in LINK.findall(path.read_text(encoding="utf-8")):
        if "://" not in target and not target.startswith("mailto:"):
            yield target


def test_root_agent_guide_is_the_single_policy_authority():
    assert ROOT_GUIDE.exists()
    claude_guide = ROOT / "CLAUDE.md"
    # CLAUDE.md may exist only as a bare import so Claude Code loads AGENTS.md.
    if claude_guide.exists():
        assert claude_guide.read_text(encoding="utf-8").strip() == "@AGENTS.md"


def test_docs_index_links_to_all_domain_authorities():
    text = DOCS_INDEX.read_text(encoding="utf-8")
    missing = sorted(
        link for link in DOMAIN_AUTHORITY_DOCS if link.removeprefix("docs/") not in text
    )
    assert missing == [], f"docs/README.md is missing domain authority links: {missing}"


def test_docs_index_contains_evidence_and_intent():
    text = DOCS_INDEX.read_text(encoding="utf-8")
    assert "## Evidence and intent" in text
    missing = [marker for marker in EVIDENCE_AND_INTENT_MARKERS if marker not in text]
    assert missing == [], f"docs/README.md is missing evidence-and-intent text: {missing}"


def test_active_documentation_links_resolve():
    public_docs = (
        *(ROOT / relative for relative in ACTIVE_AUTHORITY_DOCS),
        ROOT / "docs" / "IDENTIFIER_PROTECTION.md",
        *(ROOT / "docs" / "page-contracts").rglob("*.md"),
    )
    private_directories = tuple(
        ROOT / "docs" / name for name in ("execplans", "prompts", "history")
    )
    for path in (ROOT_GUIDE, *public_docs):
        resolved_links = (
            (target, (path.parent / target).resolve()) for target in _local_links(path)
        )
        missing = sorted(
            target
            for target, resolved in resolved_links
            if not resolved.exists()
            or any(resolved.is_relative_to(directory) for directory in private_directories)
            or resolved.name in {"ROADMAP.md", "ROADMAP.local.md"}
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
