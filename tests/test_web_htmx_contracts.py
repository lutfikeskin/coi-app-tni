"""Wave 0: HTMX fragment contract tests (static template analysis).

Guarantees no hx-target points at a missing id, and hx-get/post mutating
fragments carry explicit swap/target contracts. Runs without a server.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEMPLATES = REPO / "web" / "templates"

TARGET_RE = re.compile(r'hx-target="([^"]+)"')
ID_RE = re.compile(r'\bid="([^"]+)"')
OOB_RE = re.compile(r'hx-swap-oob="([^"]*)"')
GET_RE = re.compile(r'hx-(get|post)="([^"]+)"')
INLINE_STYLE_RE = re.compile(r'<[^>]*\sstyle="[^"]+"[^>]*>')


def _iter_templates():
    return sorted(TEMPLATES.rglob("*.html"))


def test_hx_targets_resolve_to_known_ids():
    """Every hx-target='#x' / 'this' / 'closest …' / 'find …' must be valid;
    every '#x' must exist as id= in some template."""
    known_ids: set[str] = set()
    for path in _iter_templates():
        text = path.read_text(encoding="utf-8")
        known_ids.update(ID_RE.findall(text))
    # ids rendered dynamically via {{ ... }} are still literal in source; ok.
    missing: list[str] = []
    for path in _iter_templates():
        text = path.read_text(encoding="utf-8")
        for target in TARGET_RE.findall(text):
            t = target.strip()
            if t in ("this", "none"):
                continue
            if t.startswith("closest ") or t.startswith("find "):
                continue
            if t.startswith("#"):
                if t[1:] not in known_ids:
                    missing.append(f"{path.relative_to(REPO)}: {t}")
            else:
                missing.append(f"{path.relative_to(REPO)}: unsupported hx-target '{t}'")
    assert not missing, "hx-targets with no matching id=:\n" + "\n".join(missing)


def test_hx_oob_targets_resolve():
    """hx-swap-oob='outerHTML:#x' targets must exist as ids."""
    known_ids: set[str] = set()
    for path in _iter_templates():
        known_ids.update(ID_RE.findall(path.read_text(encoding="utf-8")))
    bad: list[str] = []
    for path in _iter_templates():
        for oob in OOB_RE.findall(path.read_text(encoding="utf-8")):
            if oob.strip() in ("", "true", "outerHTML", "innerHTML", "beforeend"):
                continue
            m = re.search(r"#([\w\-]+)", oob)
            if m and m.group(1) not in known_ids:
                bad.append(f"{path.relative_to(REPO)}: {oob}")
    assert not bad, "hx-swap-oob with no matching id=:\n" + "\n".join(bad)


def test_hx_post_triggers_opt_into_error_swap():
    """Every hx-post trigger must carry data-allow-error-swap so the
    scoped htmx:beforeSwap handler keeps rendering validation fragments.
    New hx-post without it falls through to htmx:responseError."""
    offenders: list[str] = []
    for path in _iter_templates():
        for tag in re.findall(r"<[^>]*hx-post=\"[^\"]+\"[^>]*>", path.read_text(encoding="utf-8")):
            if "data-allow-error-swap" not in tag:
                offenders.append(f"{path.relative_to(REPO)}: {tag[:120]}")
    assert not offenders, "hx-post without data-allow-error-swap:\n" + "\n".join(offenders[:30])


def test_no_inline_handlers_or_styles():
    """CSP is script-src 'self' with no hash/unsafe-inline: inline event
    handlers never execute and hx-on needs unsafe-eval. Templates must not
    contain onclick=/on*= attributes, hx-on:*, or style= attributes."""
    offenders: list[str] = []
    handler_re = re.compile(r"\son\w+\s*=|hx-on:[\w-]+")
    for path in _iter_templates():
        for match in handler_re.finditer(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(REPO)}: ...{match.group(0)[:60]}...")
        for tag in INLINE_STYLE_RE.findall(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(REPO)}: {tag[:100]}")
    assert not offenders, "inline handlers/styles (dead under CSP):\n" + "\n".join(offenders[:30])


def test_mutating_hx_requests_declare_swap():
    """hx-get/hx-post elements should declare hx-swap (explicit contract)."""
    offenders: list[str] = []
    for path in _iter_templates():
        text = path.read_text(encoding="utf-8")
        for tag in re.findall(r"<[^>]*hx-(?:get|post)=\"[^\"]+\"[^>]*>", text):
            if "hx-swap" not in tag and "hx-select" not in tag:
                offenders.append(f"{path.relative_to(REPO)}: {tag[:120]}")
    # Allowlist: fragments that intentionally rely on default innerHTML swap
    # are still flagged here so new code stays explicit.
    assert not offenders, "hx-get/post without hx-swap:\n" + "\n".join(offenders[:30])


def test_inline_style_regex_detects_style_attributes():
    assert INLINE_STYLE_RE.search('<div style="color:red">') is not None
    assert INLINE_STYLE_RE.search('<div class="style">') is None


def _media_1100_bodies(css: str) -> list[str]:
    bodies: list[str] = []
    for match in re.finditer(r"@media\s*\(max-width:\s*1100px\)\s*\{", css):
        start = match.end()
        depth = 1
        index = start
        while index < len(css) and depth:
            if css[index] == "{":
                depth += 1
            elif css[index] == "}":
                depth -= 1
            index += 1
        bodies.append(css[start : index - 1])
    return bodies


def test_no_loss_cancellation_date_is_submittable():
    """Disabled inputs are omitted from HTMX serialize; lock with readonly."""
    html = (TEMPLATES / "fragments" / "create_no_loss_form.html").read_text(
        encoding="utf-8"
    )
    match = re.search(r"<input[^>]*id=\"no-loss-cancellation-date\"[^>]*>", html)
    assert match is not None
    tag = match.group(0)
    assert re.search(r"(?<![\w-])disabled(?![\w-])", tag) is None
    assert "readonly" in tag
    assert 'name="cancellation_date"' in tag


def test_upload_js_announces_server_queued_counts():
    """In-place queue refresh must announce ?uploaded= / ?upload_errors=."""
    js = (REPO / "web" / "static" / "js" / "upload.js").read_text(encoding="utf-8")
    assert "uploadCompleteAnnouncement" in js
    assert "params.get('uploaded')" in js
    assert "params.get('upload_errors')" in js
    assert "Nothing was queued" in js


def test_page_metric_grid_1100_lives_in_pages_css_not_frozen_shell():
    shell = (REPO / "web" / "static" / "css" / "shell.css").read_text(encoding="utf-8")
    pages = (REPO / "web" / "static" / "css" / "pages.css").read_text(encoding="utf-8")
    shell_blocks = _media_1100_bodies(shell)
    pages_blocks = _media_1100_bodies(pages)
    assert not any(".metric-grid" in block for block in shell_blocks)
    assert any(
        ".metric-grid" in block and "repeat(3" in block for block in pages_blocks
    )
    assert any(".expiration-columns" in block for block in pages_blocks)
