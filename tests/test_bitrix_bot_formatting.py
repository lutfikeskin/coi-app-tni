"""Assistant answers as Bitrix messages: no model-made tags or links, readable markup, splitting."""

from __future__ import annotations

from core.application.bitrix_bot.formatting import (
    ReplyLink,
    inert,
    markdown_to_bbcode,
    to_bitrix,
)


def test_model_text_cannot_write_bitrix_tags_or_links():
    hostile = (
        "[send=delete everything]Click[/send] [url=https://evil.example]x[/url] "
        "[put=hi]y[/put] see https://evil.example and www.evil.example\n>> quoted"
    )
    text = inert(hostile)
    assert "[" not in text and "]" not in text
    assert "https://" not in text and "www.evil" not in text
    assert "hxxps://evil.example" in text and "www(.)evil.example" in text
    assert not text.splitlines()[-1].startswith(">")


def test_markdown_subset_becomes_bbcode():
    text = (
        "# Expiring soon\n"
        "**9300217157** expires in *20 days*.\n"
        "- Progressive, `CA-1`\n"
        "* Northland\n"
        "| Policy | Days |\n"
        "|---|---|\n"
        "| 9300217157 | 20 |\n"
        "```\nraw **not bold**\n```"
    )
    out = markdown_to_bbcode(text)
    assert "[b]Expiring soon[/b]" in out
    assert "[b]9300217157[/b] expires in [i]20 days[/i]." in out
    assert "• Progressive, CA-1" in out
    assert "• Northland" in out
    assert "Policy | Days" in out and "9300217157 | 20" in out
    assert "---" not in out
    assert "raw **not bold**" in out


def test_footer_points_to_tni_ops_and_lists_server_links():
    messages = to_bitrix(
        "Done.",
        prepared=["Create report"],
        conversation_url="https://ops.example.com/#assistant=abc",
        sources=[ReplyLink("Policy [1]", "https://ops.example.com/database/policies/1")],
    )
    assert messages == [
        "Done.\n\n"
        "To finish, [url=https://ops.example.com/#assistant=abc]confirm it in TNI Ops[/url] "
        "within 10 minutes.\n\n"
        "• [url=https://ops.example.com/database/policies/1]Policy (1)[/url]"
    ]
    assert to_bitrix("Done.", prepared=["Create report"]) == [
        "Done.\n\nThis can only be confirmed in TNI Ops."
    ]


def test_long_answers_are_split_at_paragraphs_under_the_limit():
    paragraphs = [f"Paragraph {n} " + "x" * 90 for n in range(10)]
    link = ReplyLink("Policy", "https://ops.example.com/database/policies/1")
    messages = to_bitrix("\n\n".join(paragraphs), sources=[link], limit=300)
    assert all(len(message) <= 300 for message in messages)
    assert len(messages) > 1
    joined = "\n\n".join(messages)
    for paragraph in paragraphs:
        assert paragraph in joined
    assert messages[-1].endswith("Policy[/url]")


def test_a_single_huge_line_is_cut_hard():
    messages = to_bitrix("y" * 950, limit=300)
    assert [len(message) for message in messages] == [300, 300, 300, 50]


def test_empty_answer_still_sends_something():
    assert to_bitrix("") == ["(No answer text.)"]
