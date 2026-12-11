"""The project's Claude Code skills and agents stay loadable and self-consistent."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / ".claude" / "skills"
AGENTS = ROOT / ".claude" / "agents"
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
LINK = re.compile(r"(?<!!)\[[^]]*\]\(([^)#]+)(?:#[^)]+)?\)")
SLASH_SKILL = re.compile(r"(?<![\w./])/([a-z][a-z0-9]*(?:-[a-z0-9]+)+)\b")
BOLD_SKILL = re.compile(r"\*\*([a-z][a-z0-9-]+)\*\* skill")
AGENT_TOOLS = {"Read", "Grep", "Glob", "Edit", "Write", "Bash", "Skill"}


def _frontmatter(path: Path) -> dict[str, str]:
    match = FRONTMATTER.match(path.read_text(encoding="utf-8"))
    assert match, f"{path.relative_to(ROOT)} has no YAML frontmatter"
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip().strip('"')
    return fields


def _skill_files():
    return sorted(SKILLS.glob("*/SKILL.md")) if SKILLS.exists() else []


def _agent_files():
    return sorted(AGENTS.glob("*.md")) if AGENTS.exists() else []


def _vendored_skill_names() -> set[str]:
    return {path.parent.name for path in _skill_files()}


def test_skills_register_under_their_folder_name():
    for path in _skill_files():
        fields = _frontmatter(path)
        assert fields.get("name") == path.parent.name, path
        assert len(fields.get("description", "")) >= 40, f"{path}: describe when to use it"
        assert fields.get("disable-model-invocation", "true") in {"true", "false"}, path


def test_agents_register_under_their_file_name_with_known_tools():
    for path in _agent_files():
        fields = _frontmatter(path)
        assert fields.get("name") == path.stem, path
        assert fields.get("description"), path
        tools = {tool.strip() for tool in fields.get("tools", "").split(",") if tool.strip()}
        assert tools <= AGENT_TOOLS, f"{path}: unknown tools {tools - AGENT_TOOLS}"


@pytest.mark.parametrize("path", [*_skill_files(), *_agent_files()], ids=lambda p: p.parent.name)
def test_skill_text_points_only_at_things_that_exist(path):
    text = path.read_text(encoding="utf-8")
    assert ".cursor/" not in text, f"{path}: use .claude/ paths"
    broken = sorted(
        target for target in LINK.findall(text) if not (path.parent / target).resolve().exists()
    )
    assert broken == [], f"{path} links to missing files: {broken}"
    named = set(SLASH_SKILL.findall(text)) | set(BOLD_SKILL.findall(text))
    missing = sorted(name for name in named if name not in _vendored_skill_names())
    assert missing == [], f"{path} names skills that are not in .claude/skills: {missing}"


def test_workflow_skills_that_launch_the_app_or_open_prs_stay_manual():
    for name in ("create-verification-skill", "maintain-verification-skill"):
        path = SKILLS / name / "SKILL.md"
        if path.exists():
            assert _frontmatter(path).get("disable-model-invocation") == "true", path


def test_vendored_skills_keep_their_license_notice():
    notice = ROOT / ".claude" / "THIRD_PARTY_NOTICES.md"
    vendored = [
        name
        for name in _vendored_skill_names()
        if name.startswith("principle-") or name.endswith("-verification-skill")
    ]
    if not vendored:
        return
    text = notice.read_text(encoding="utf-8")
    assert "MIT License" in text
    assert all(f"skills/{name}/" in text for name in vendored)
    if (ROOT / ".claude" / "agents" / "comment-sicko.md").exists():
        assert "agents/comment-sicko.md" in text
