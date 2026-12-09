from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest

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


def _guide_section(heading: str) -> str:
    text = ROOT_GUIDE.read_text(encoding="utf-8")
    marker = f"\n{heading}\n"
    assert text.count(marker) == 1, f"AGENTS.md needs one {heading!r} heading"
    body = text.split(marker, 1)[1]
    end = re.search(r"^#{1,3} ", body, re.MULTILINE)
    return body[: end.start()] if end else body


def test_code_map_names_the_library_and_its_import_boundary():
    boundary_test = ROOT / "tests" / "library" / "test_import_boundary.py"
    tree = ast.parse(boundary_test.read_text(encoding="utf-8"))
    forbidden = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(getattr(target, "id", None) == "FORBIDDEN_TOP_LEVEL" for target in node.targets)
    )
    section = _guide_section("## Code map and quick commands")
    (entry,) = [line for line in section.splitlines() if line.startswith("- `policyextract/`")]
    named = ("core", "modules", "web", "worker", "integrations", "utils")
    assert all(f"`{name}`" in entry for name in named)
    assert set(named) <= set(forbidden)
    assert "`tests/library/test_import_boundary.py`" in entry


def test_the_only_pyproject_is_the_library_packaging_manifest():
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("needs git and a git checkout of the repository")
    listed = subprocess.run(
        [git, "ls-files", "--", "pyproject.toml", "*/pyproject.toml"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert listed == ["packaging/policyextract/pyproject.toml"]
    section = _guide_section("## Linting and Formatting")
    assert "The project has no `pyproject.toml`" not in section
    assert "packaging manifest in `packaging/policyextract/`" in section
    assert "Ruff stays\nconfigured only by `ruff.toml`" in section


def test_provider_rule_names_when_a_provider_is_added():
    section = " ".join(_guide_section("### Provider boundary").split())
    assert (
        "Do not add another provider merely to prove abstraction. A provider is added when a "
        "customer requirement needs it and the evaluation shows it meets the release gate on "
        "the customer's routes."
    ) in section
