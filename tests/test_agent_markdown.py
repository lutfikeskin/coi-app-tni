"""The assistant's Markdown subset: escape first, emit only its own markup (audit I10, L1)."""

import time

import pytest

from core.application.agent.markdown import MAX_INPUT, render


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        "<a href='javascript:alert(1)'>x</a>",
        "**<b>bold</b>**",
        "`<script>`",
        "| <i>h</i> |\n| --- |\n| <svg onload=alert(1)> |",
        "- <iframe src=//evil>",
        "```\n</code></pre><script>alert(1)</script>\n```",
    ],
)
def test_html_in_answers_is_escaped(text):
    html = render(text)
    for tag in ("<script", "<img", "<a ", "<b>", "<i>", "<svg", "<iframe"):
        assert tag not in html
    assert "&lt;" in html


@pytest.mark.parametrize(
    "text",
    [
        "[click](javascript:alert(1))",
        "[docs](https://evil.example)",
        "![x](https://evil.example/pixel.png)",
        "<https://evil.example>",
        "https://evil.example/path",
    ],
)
def test_links_and_images_are_never_produced(text):
    html = render(text)
    assert "<a" not in html and "<img" not in html and "href" not in html and "src=" not in html


def test_supported_markup_is_rendered():
    html = render(
        "# Policy 9300217157\n\n**Carrier:** Progressive, *active*, `CG-7713`\n\n"
        "- one\n- two\n\n1. first\n2. second\n\n| Field | Value |\n| --- | --- |\n| A | 1 |"
    )
    assert '<p class="agent-md-heading"><strong>Policy 9300217157</strong></p>' in html
    assert "<strong>Carrier:</strong> Progressive, <em>active</em>, <code>CG-7713</code>" in html
    assert "<ul><li>one</li><li>two</li></ul>" in html
    assert "<ol><li>first</li><li>second</li></ol>" in html
    assert "<th>Field</th>" in html and "<td>1</td>" in html


def test_code_keeps_markup_characters_literal():
    assert render("`**not bold** <b>`") == "<p><code>**not bold** &lt;b&gt;</code></p>"
    fenced = render("```\n**x** <y> & z\n```")
    assert fenced == "<pre><code>**x** &lt;y&gt; &amp; z</code></pre>"


def test_inline_code_placeholders_cannot_be_forged():
    # NUL delimits the placeholder for inline code; it is stripped from input.
    assert render("a\x000\x00 `b`") == "<p>a0 <code>b</code></p>"


def test_attribute_quotes_are_escaped():
    assert "&quot;" in render('say "hi" onmouseover="x"')


def test_input_is_capped():
    html = render("a" * (MAX_INPUT + 5_000))
    assert html.count("a") == MAX_INPUT


@pytest.mark.parametrize("unit", ["*a ", "**a ", "`a ", "* ", "*a*b ", "| a ", "- *a "])
def test_rendering_the_largest_answer_stays_fast(unit):
    """L1: the italic pattern used to take 4.9 s on "*a *a ..." at the 40,000 cap."""

    text = (unit * (MAX_INPUT // len(unit) + 1))[:MAX_INPUT]
    started = time.perf_counter()
    render(text)
    assert time.perf_counter() - started < 0.5
