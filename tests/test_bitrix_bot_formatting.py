"""Assistant answers as Bitrix messages: no model-made tags or links, readable markup, splitting."""

from __future__ import annotations

from core.application.bitrix_bot.formatting import (
    ReplyLink,
    _inline,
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
    deal = "https://tni.bitrix24.com/crm/deal/details/7/"
    messages = to_bitrix(
        "Done.",
        prepared=["Create report"],
        can_confirm=True,
        sources=[ReplyLink("Deal [7]", deal)],
    )
    assert messages == [
        "Done.\n\nOnly TNI Ops users can do this: confirm it in TNI Ops within 10 minutes.\n\n"
        f"• [url={deal}]Deal (7)[/url]"
    ]
    assert to_bitrix("Done.", prepared=["Create report"]) == [
        "Done.\n\nOnly TNI Ops users can do this, in TNI Ops."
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


def test_nul_characters_are_stripped_before_placeholder_substitution():
    assert inert("a\x00b") == "ab"
    assert _inline("\x000\x00 and `code`") == "0 and code"
    assert markdown_to_bbcode("\x000\x00") == "0"
    assert markdown_to_bbcode("`a` and \x001\x00") == "a and 1"
    assert to_bitrix("\x000\x00") == ["0"]


def test_a_structured_answer_keeps_its_bold_line_labels_bullets_and_groups():
    text = (
        "**3 deals are waiting on you, #17254 first.**\n\n"
        "**Waiting on documents**\n"
        "- #17254 Acme Trucking\n"
        "- #7800 Blue Line\n"
        "- #5120 Coast Haulers\n\n"
        "**Ready to bind**\n"
        "#6611 Delta Freight"
    )
    deal = "https://tni.bitrix24.com/crm/deal/details/17254/"
    assert to_bitrix(text, sources=[ReplyLink("Bitrix deal #17254", deal)]) == [
        "[b]3 deals are waiting on you, #17254 first.[/b]\n\n"
        "[b]Waiting on documents[/b]\n"
        "• #17254 Acme Trucking\n"
        "• #7800 Blue Line\n"
        "• #5120 Coast Haulers\n\n"
        "[b]Ready to bind[/b]\n"
        "#6611 Delta Freight\n\n"
        f"• [url={deal}]Bitrix deal #17254[/url]"
    ]


def test_a_long_structured_answer_keeps_every_item_and_splits_between_groups():
    groups = [
        f"**Group {group}**\n"
        + "\n".join(f"- #{group}{item:02} Deal {group}-{item}" for item in range(12))
        for group in range(1, 6)
    ]
    text = "**60 open deals.**\n\n" + "\n\n".join(groups)
    messages = to_bitrix(text, limit=500)

    assert len(messages) > 1
    assert all(len(message) <= 500 for message in messages)
    joined = "\n".join(messages)
    for group in range(1, 6):
        for item in range(12):
            assert f"• #{group}{item:02} Deal {group}-{item}\n" in joined + "\n"
    for message in messages:
        # Each group fits under the limit, so none is cut in the middle.
        assert message.startswith("[b]")
