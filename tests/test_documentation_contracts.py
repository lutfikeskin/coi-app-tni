from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ROOT_GUIDES = (ROOT / "AGENTS.md", ROOT / "CLAUDE.md")
REQUIRED_GUIDE_LINKS = {
    "docs/README.md",
    "docs/CHANGE_IMPACT.md",
    "docs/TESTING.md",
    ".agent/PLANS.md",
}


def _normalized_guide(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[2].startswith("Agent context for ")
    lines[2] = "Agent context for <audience>. **Production branch:** `main`. **Active frontend-migration branch:** `feat/htmx-jinja-migration`."
    return "\n".join(lines)


def test_root_agent_guides_have_identical_substantive_policy():
    agents, claude = ROOT_GUIDES

    assert _normalized_guide(agents) == _normalized_guide(claude)


def test_root_agent_guides_link_to_progressive_disclosure_docs():
    for path in ROOT_GUIDES:
        text = path.read_text(encoding="utf-8")
        missing = sorted(link for link in REQUIRED_GUIDE_LINKS if link not in text)
        assert missing == [], f"{path.name} is missing required links: {missing}"


def test_every_active_execplan_is_indexed():
    execplans = ROOT / "docs" / "execplans"
    index = (execplans / "README.md").read_text(encoding="utf-8")
    missing = sorted(
        path.name
        for path in execplans.glob("*.md")
        if path.name != "README.md" and f"]({path.name})" not in index
    )

    assert missing == []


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
