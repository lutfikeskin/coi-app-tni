"""Small synthetic regressions for identifier detection and PDF normalization."""

from __future__ import annotations

import numpy as np
import pymupdf
import pytest

from modules.extraction import identifier_protection as ip
from modules.extraction.identifier_detection import (
    KIND_EMAIL,
    KIND_PHONE,
    TextRow,
    detect_identifiers,
    value_pattern,
)
from modules.extraction.identifier_ocr import OcrJob, ocr_available, ocr_rows


PHONE = "(212)555-0148"
POLICY = "CA 1234567-01"


def _row(text: str) -> TextRow:
    boxes = tuple((index * 8.0, 0.0, (index + 1) * 8.0, 14.0) for index in range(len(text)))
    return TextRow(0, text, boxes)


def _type3_document() -> bytes:
    """Build a page whose tiny Type3 glyph advertises an oversized bbox."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((50, 100), f"Policy Number: {POLICY}", fontsize=16)
    page.insert_text((50, 140), "Coverage Limit: $1,000,000", fontsize=16)

    charproc = doc.get_new_xref()
    doc.update_object(charproc, "<< /Length 0 >>")
    doc.update_stream(
        charproc,
        b"500 1000 100000 100000 d1\n100 100 400 600 re f",
    )
    charprocs = doc.get_new_xref()
    doc.update_object(charprocs, f"<< /A {charproc} 0 R >>")
    encoding = doc.get_new_xref()
    doc.update_object(encoding, "<< /Type /Encoding /Differences [65 /A] >>")
    type3 = doc.get_new_xref()
    doc.update_object(
        type3,
        f"<< /Type /Font /Subtype /Type3 /Name /T3 "
        f"/FontBBox [0 0 100000 100000] /FontMatrix [0.001 0 0 0.001 0 0] "
        f"/CharProcs {charprocs} 0 R /Encoding {encoding} 0 R "
        f"/FirstChar 65 /LastChar 65 /Widths [500] /Resources << >> >>",
    )
    _kind, resources = doc.xref_get_key(page.xref, "Resources")
    resource_xref = int(resources.split()[0])
    doc.xref_set_key(resource_xref, "Font/T3", f"{type3} 0 R")
    content_xref = page.get_contents()[0]
    content = doc.xref_stream(content_xref)
    doc.update_stream(
        content_xref,
        content + b"\nq BT /T3 1 Tf 1 0 0 1 45 100 Tm <41> Tj ET Q\n",
    )
    data = doc.tobytes()
    doc.close()
    return data


def _rotated_scan_strip(
    text: str,
    *,
    fontsize: float = 26,
    color: tuple[float, float, float] = (0, 0, 0),
    background: tuple[float, float, float] = (1, 1, 1),
) -> bytes:
    source = pymupdf.open()
    page = source.new_page(width=120, height=420)
    page.draw_rect(page.rect, color=background, fill=background)
    page.insert_text((50, 400), text, fontname="helv", fontsize=fontsize, color=color, rotate=90)
    pixmap = page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)
    data = pixmap.tobytes("png")
    source.close()
    return data


def _rotated_scan_document() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(
        pymupdf.Rect(40, 100, 160, 520),
        stream=_rotated_scan_strip(f"Policy Number: {POLICY}"),
    )
    page.insert_image(
        pymupdf.Rect(40, 600, 160, 720),
        stream=_rotated_scan_strip(
            "Coverage Limit $1,000,000",
            fontsize=22,
            color=(1, 1, 1),
            background=(0.2, 0.4, 0.8),
        ),
    )
    page.set_rotation(270)
    data = doc.tobytes()
    doc.close()
    return data


def _pixmap_array(page: pymupdf.Page) -> np.ndarray:
    # MuPDF caches downsampled images from earlier OCR renders. Clear that
    # resolution-dependent cache before comparing two 72 dpi renders.
    pymupdf.TOOLS.store_shrink(100)
    pixmap = page.get_pixmap(dpi=72, colorspace=pymupdf.csRGB, alpha=False)
    return np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )[:, :, :3]


def _crop(array: np.ndarray, rect: pymupdf.Rect) -> np.ndarray:
    return array[round(rect.y0) : round(rect.y1), round(rect.x0) : round(rect.x1)]


def test_bare_parenthesized_phone_is_detected_and_prompt_protected():
    found = detect_identifiers([_row(f"Call {PHONE}")])
    assert (KIND_PHONE, PHONE) in {(d.kind, d.value) for d in found}

    vault = ip.IdentifierVault()
    protected = vault.protect_text(f"Call {PHONE}")
    assert PHONE not in protected
    assert "PHONE-01H" in protected
    assert vault.restore_text("PHONE-01H") == PHONE


def test_ocr_coverage_words_and_compact_policy_dates_are_not_identifiers():
    text = "LiabilityCoverage  Policy period MAR142021toJUL292022  Limit $100,000"
    row = _row(text)
    assert detect_identifiers([TextRow(0, text, row.boxes, source="ocr")]) == []
    dob = "DOB MAR142021"
    row = _row(dob)
    assert [(d.kind, d.value) for d in detect_identifiers([TextRow(0, dob, row.boxes, source="ocr")])] == [("DOB", "MAR142021")]


def test_ocr_money_glued_to_coverage_words_remains_available():
    text = "$40,000EachPerson/$80,000EachAccident $2000Deductible $345.67Premium"
    row = _row(text)
    assert detect_identifiers([TextRow(0, text, row.boxes, source="ocr")]) == []


def test_overlong_optical_vin_field_protects_the_entire_reading_for_review():
    value = "1HGCM82633A004352-X7Y8Z9"
    text = f"VIN:{value}  Premium $123.45"
    row = _row(text)
    found = detect_identifiers([TextRow(0, text, row.boxes, source="ocr")])
    assert [(d.kind, d.value, d.confidence) for d in found] == [("ID", value, "low")]
    vault = ip.IdentifierVault()
    token = vault.token_for(found[0].kind, found[0].value, "ocr")
    assert vault.restore_text(token) == value


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_inflated_type3_boxes_preserve_unrelated_coverage_and_limits():
    source = _type3_document()
    original = pymupdf.open(stream=source, filetype="pdf")
    assert any(font[2] == "Type3" for font in original[0].get_fonts(full=True))
    type3_rows = [
        char
        for block in original[0].get_text("rawdict")["blocks"]
        for line in block.get("lines", [])
        for span in line.get("spans", [])
        if span.get("font") == "T3"
        for char in span.get("chars", [])
    ]
    assert type3_rows and type3_rows[0]["bbox"][3] - type3_rows[0]["bbox"][1] > 50

    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.restore_text("POL-01H") == POLICY
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    visible = " ".join(row.text for row in ocr_rows(protected[0], protected[0].rect, 0))
    assert value_pattern(POLICY).search(visible) is None
    assert "Coverage" in visible and "1,000,000" in visible


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_rotated_scanned_source_redacts_only_identifier_location():
    source = _rotated_scan_document()
    original = pymupdf.open(stream=source, filetype="pdf")
    assert original[0].rotation == 270
    before = _pixmap_array(original[0])

    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.restore_text("POL-01H") == POLICY
    protected = pymupdf.open(stream=result.protected_bytes, filetype="pdf")
    visible = " ".join(row.text for row in ocr_rows(protected[0], protected[0].rect, 0))
    assert value_pattern(POLICY).search(visible) is None
    assert "POL-01H" in visible

    after = _pixmap_array(protected[0])
    source_crop = pymupdf.Rect(100, 500, 520, 560)
    coverage_crop = pymupdf.Rect(580, 480, 740, 550)
    assert not np.array_equal(_crop(before, source_crop), _crop(after, source_crop))
    assert np.array_equal(_crop(before, coverage_crop), _crop(after, coverage_crop))
    original_images = original[0].get_image_info(hashes=True)
    protected_images = protected[0].get_image_info(hashes=True)
    assert original_images[1]["digest"] in {item["digest"] for item in protected_images}


def test_unreachable_broken_xref_is_cleaned_before_side_channel_scrubbing():
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((30, 50), "Policy No. SYN-7654321  Coverage Limit $100,000")
        unused = doc.get_new_xref()
        doc.update_object(unused, "<< /Unused true >>")
        data = doc.tobytes(garbage=0)
    header = f"{unused} 0 obj".encode()
    source = data.replace(header, b"%" * len(header))
    with pymupdf.open(stream=source, filetype="pdf") as doc:
        with pytest.raises(RuntimeError):
            doc.scrub()
    result = ip.protect_document(source)
    assert result.status == ip.STATUS_PROTECTED
    with pymupdf.open(stream=result.protected_bytes, filetype="pdf") as doc:
        text = doc[0].get_text()
        assert "SYN-7654321" not in text
        assert "POL-01H" in text and "$100,000" in text
    assert result.vault.restore_text("POL-01H") == "SYN-7654321"


def test_empty_ocr_result_withholds_required_scanned_content(monkeypatch):
    monkeypatch.setattr(ip, "ocr_available", lambda: True)
    monkeypatch.setattr(
        ip,
        "render_region",
        lambda page, region, index: OcrJob(
            np.zeros((10, 10, 3), dtype=np.uint8), pymupdf.Rect(region), index
        ),
    )
    monkeypatch.setattr(ip, "recognize_many", lambda jobs: [[] for _ in jobs])
    result = ip.protect_document(_rotated_scan_document(), scanned=ip.SCANNED_OCR)
    assert result.blocked
    assert result.protected_bytes is None
    assert result.pages_withheld == (1,)
    assert result.withheld_reasons == {1: "ocr_unreadable"}
    assert result.ocr_attempted


def test_unreadable_mixed_image_clip_is_blanked(monkeypatch):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 60),
        "COMMERCIAL AUTO POLICY DECLARATIONS  Named Insured: ACME LLC",
        fontsize=9,
    )
    page.insert_image(
        pymupdf.Rect(50, 100, 90, 240),
        stream=_rotated_scan_strip(f"Policy {POLICY}", fontsize=20),
    )
    source = doc.tobytes()
    doc.close()
    monkeypatch.setattr(ip, "ocr_available", lambda: True)
    monkeypatch.setattr(
        ip,
        "render_region",
        lambda page, region, index: OcrJob(
            np.zeros((10, 10, 3), dtype=np.uint8), pymupdf.Rect(region), index
        ),
    )
    monkeypatch.setattr(ip, "recognize_many", lambda jobs: [[] for _ in jobs])
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.pages_withheld == ()
    assert result.images_blanked >= 1
    assert any(f.code == ip.CODE_IMAGES_WITHHELD for f in result.findings())
    with pymupdf.open(stream=result.protected_bytes, filetype="pdf") as protected:
        assert "ACME LLC" in protected[0].get_text()


def test_mixed_page_survives_one_empty_image_reading(monkeypatch):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), f"Policy Number: {POLICY}  Named Insured: ACME LLC", fontsize=9)
    page.insert_image(
        pymupdf.Rect(50, 200, 90, 340),
        stream=_rotated_scan_strip("Coverage Limit", fontsize=20),
    )
    source = doc.tobytes()
    doc.close()
    monkeypatch.setattr(ip, "ocr_available", lambda: True)
    monkeypatch.setattr(
        ip,
        "render_region",
        lambda page, region, index: OcrJob(
            np.zeros((10, 10, 3), dtype=np.uint8), pymupdf.Rect(region), index
        ),
    )
    monkeypatch.setattr(ip, "recognize_many", lambda jobs: [[] for _ in jobs])
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.restore_text("POL-01H") == POLICY


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_rotated_repeat_of_same_image_gets_independent_recognition(monkeypatch):
    strip = _rotated_scan_strip(f"Policy {POLICY}", fontsize=20)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 60),
        "COMMERCIAL AUTO POLICY DECLARATIONS  Named Insured: ACME LLC",
        fontsize=9,
    )
    page.insert_image(pymupdf.Rect(50, 100, 90, 240), stream=strip)
    page.insert_image(pymupdf.Rect(50, 260, 90, 400), stream=strip, rotate=90)
    source = doc.tobytes()
    doc.close()
    job_count = []

    def counting_recognize(jobs):
        job_count.append(len(jobs))
        return [[] for _ in jobs]

    monkeypatch.setattr(ip, "recognize_many", counting_recognize)
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert sum(job_count) == 2
    assert result.images_blanked >= 2


def test_native_line_sweep_redacts_glued_known_value_and_keeps_neighbor():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 70), f"Policy Number: {POLICY}", fontsize=10)
    second = doc.new_page()
    second.insert_text((60, 120), POLICY, fontsize=10)
    width = pymupdf.get_text_length("ZZ", fontname="helv", fontsize=20)
    second.insert_text((60 - width - 0.3, 111), "ZZ", fontsize=20)
    second.insert_text((50, 300), "Unrelated coverage text keeps this page readable.", fontsize=9)
    source = doc.tobytes()
    doc.close()
    result = ip.protect_document(source)
    assert result.status == ip.STATUS_PROTECTED
    assert result.pages_withheld == ()
    with pymupdf.open(stream=result.protected_bytes, filetype="pdf") as protected:
        text = "".join(p.get_text() for p in protected)
    assert value_pattern(POLICY).search(text) is None
    assert "ZZ" in text and "POL-01H" in text
    assert "Unrelated coverage text" in text


def test_partly_off_page_image_is_flattened_and_recognized_per_rendered_pixels(
    monkeypatch,
):
    import hashlib

    value = "123-45-6789"
    image = _rotated_scan_strip(f"SSN {value}", fontsize=20)
    doc = pymupdf.open()
    for x0 in (-40.0, 552.0):
        page = doc.new_page()
        page.insert_text(
            (50, 60), "Ordinary readable policy declaration coverage content."
        )
        page.insert_image(pymupdf.Rect(x0, 120, x0 + 100, 260), stream=image)
    infos = [doc[index].get_image_info(hashes=True)[0] for index in (0, 1)]
    assert infos[0]["digest"] == infos[1]["digest"]
    original_digest = infos[0]["digest"]
    source = doc.tobytes()
    doc.close()

    seen = []

    def spy(jobs):
        seen.append(
            [hashlib.sha256(np.ascontiguousarray(job.image)).digest() for job in jobs]
        )
        text = f"SSN {value}"
        return [
            [
                TextRow(
                    job.page_index,
                    text,
                    tuple(
                        (
                            job.clip.x0 + 10 + i * 8,
                            job.clip.y0 + 120,
                            job.clip.x0 + 18 + i * 8,
                            job.clip.y0 + 134,
                        )
                        for i in range(len(text))
                    ),
                    source="ocr",
                )
            ]
            for job in jobs
        ]

    monkeypatch.setattr(ip, "ocr_available", lambda: True)
    monkeypatch.setattr(ip, "recognize_many", spy)
    monkeypatch.setattr(
        "modules.extraction.identifier_redaction.recognize_many",
        lambda jobs: [[] for _ in jobs],
    )
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.pages_withheld == ()
    assert len(seen[0]) == 2
    assert seen[0][0] != seen[0][1]
    assert result.vault.restore_text("SSN-01H") == value
    with pymupdf.open(stream=result.protected_bytes, filetype="pdf") as protected:
        for index in (0, 1):
            page = protected[index]
            assert value not in page.get_text()
            assert original_digest not in {
                item["digest"] for item in page.get_image_info(hashes=True)
            }
    with pymupdf.open(stream=source, filetype="pdf") as check:
        assert check[0].get_image_info(hashes=True)[0]["digest"] == original_digest

    blocked = ip.protect_document(source, scanned=ip.SCANNED_WITHHOLD)
    assert blocked.blocked
    assert blocked.protected_bytes is None
    assert blocked.withheld_reasons == {1: "unverified", 2: "unverified"}


def test_rendered_clip_pixels_defeat_digest_reuse_when_overlay_differs(monkeypatch):
    import hashlib

    image = _rotated_scan_strip("Coverage Limit", fontsize=20)
    overlays = ("SSN 111-22-3333 service line", "SSN 222-33-4444 service line")
    doc = pymupdf.open()
    for overlay in overlays:
        page = doc.new_page()
        page.insert_text(
            (50, 60), "Ordinary readable policy declaration coverage content."
        )
        page.insert_image(pymupdf.Rect(50, 200, 150, 340), stream=image)
        page.insert_text((52, 240), overlay, fontsize=8)
    infos = [doc[index].get_image_info(hashes=True)[0] for index in (0, 1)]
    assert infos[0]["digest"] == infos[1]["digest"]
    assert infos[0]["transform"] == infos[1]["transform"]
    source = doc.tobytes()
    doc.close()

    seen = []

    def spy(jobs):
        seen.append(
            [hashlib.sha256(np.ascontiguousarray(job.image)).digest() for job in jobs]
        )
        return [[] for _ in jobs]

    monkeypatch.setattr(ip, "ocr_available", lambda: True)
    monkeypatch.setattr(ip, "recognize_many", spy)
    monkeypatch.setattr(
        "modules.extraction.identifier_redaction.recognize_many",
        lambda jobs: [[] for _ in jobs],
    )
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert len(seen) == 1 and len(seen[0]) == 2
    assert seen[0][0] != seen[0][1]
    with pymupdf.open(stream=result.protected_bytes, filetype="pdf") as protected:
        for index, overlay in enumerate(overlays):
            text = protected[index].get_text()
            assert overlay not in text
            assert (
                "Ordinary readable policy declaration coverage content." in text
            )


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_rotated_reused_image_is_recognized_and_redacted_at_each_transform():
    value = "123-45-6789"
    with pymupdf.open() as strip:
        strip_page = strip.new_page(width=300, height=300)
        strip_page.insert_text((20, 40), f"SSN: {value}", fontsize=18)
        value_box = strip_page.search_for(value)[0]
        image = strip_page.get_pixmap(dpi=200).tobytes("png")
    doc = pymupdf.open()
    for rotation in (0, 180):
        page = doc.new_page()
        page.insert_text(
            (50, 60), "Ordinary readable policy declaration coverage content."
        )
        page.insert_image(
            pymupdf.Rect(50, 100, 350, 400), stream=image, rotate=rotation
        )
    infos0 = doc[0].get_image_info(hashes=True)[0]
    infos1 = doc[1].get_image_info(hashes=True)[0]
    assert infos0["digest"] == infos1["digest"]
    assert infos0["transform"] != infos1["transform"]
    source = doc.tobytes()
    doc.close()

    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.kind_counts()["SSN"] >= 1
    with pymupdf.open(stream=result.protected_bytes, filetype="pdf") as protected:
        for index in (0, 1):
            page = protected[index]
            visible = " ".join(r.text for r in ocr_rows(page, page.rect, index))
            assert value not in visible
            assert (
                "Ordinary readable policy declaration coverage content."
                in page.get_text()
            )
        original = pymupdf.open(stream=source, filetype="pdf")
        before = _pixmap_array(original[1])
        after = _pixmap_array(protected[1])
        rect = pymupdf.Rect(
            350 - value_box.x1, 400 - value_box.y1, 350 - value_box.x0, 400 - value_box.y0
        )
        assert not np.array_equal(_crop(before, rect), _crop(after, rect))


def test_vector_identifier_paths_are_removed_not_just_covered(monkeypatch):
    from modules.extraction.identifier_ocr import OcrJob

    segments = {
        "0": "abcdef", "1": "bc", "2": "abdeg", "3": "abcdg", "4": "bcfg",
        "5": "acdfg", "6": "acdefg", "7": "abc", "8": "abcdefg", "9": "abcdfg",
        "-": "g",
    }
    coords = {
        "a": (1, 0, 8, 2), "b": (7, 1, 9, 9), "c": (7, 9, 9, 17),
        "d": (1, 16, 8, 18), "e": (0, 9, 2, 17), "f": (0, 1, 2, 9),
        "g": (1, 8, 8, 10),
    }
    value = "123-45-6789"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), "Ordinary readable policy declaration coverage content.")
    for i, char in enumerate(value):
        for segment in segments[char]:
            x0, y0, x1, y1 = coords[segment]
            page.draw_rect(
                pymupdf.Rect(
                    50 + i * 10 + x0, 100 + y0, 50 + i * 10 + x1, 100 + y1
                ),
                color=None,
                fill=(0, 0, 0),
                overlay=True,
            )
    original_black = [
        tuple(d["rect"])
        for d in page.get_cdrawings()
        if d.get("fill") == (0.0, 0.0, 0.0)
    ]
    source = doc.tobytes()
    doc.close()

    monkeypatch.setattr(ip, "ocr_available", lambda: True)
    monkeypatch.setattr(
        ip,
        "render_region",
        lambda p, c, i: OcrJob(
            np.zeros((10, 10, 3), dtype=np.uint8), pymupdf.Rect(c), i
        ),
    )
    ocr_row = TextRow(
        0,
        value,
        tuple(
            (50 + i * 10, 100, 50 + (i + 1) * 10, 118)
            for i in range(len(value))
        ),
        source="ocr",
    )
    monkeypatch.setattr(
        ip, "recognize_many", lambda jobs: [[ocr_row] for _ in jobs]
    )
    monkeypatch.setattr(
        "modules.extraction.identifier_redaction.recognize_many",
        lambda jobs: [[] for _ in jobs],
    )
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert result.vault.restore_text("SSN-01H") == value
    with pymupdf.open(stream=source, filetype="pdf") as original, pymupdf.open(
        stream=result.protected_bytes, filetype="pdf"
    ) as protected:
        remaining = [
            tuple(d["rect"])
            for d in protected[0].get_cdrawings()
            if d.get("fill") == (0.0, 0.0, 0.0)
        ]
        before = _pixmap_array(original[0])
        after = _pixmap_array(protected[0])
        rect = pymupdf.Rect(50, 100, 50 + len(value) * 10, 118)
    assert sum(r in remaining for r in original_black) == 0
    assert not np.array_equal(_crop(before, rect), _crop(after, rect))


def test_native_email_is_authoritative_for_overlapping_ocr_on_glyph_vector_page(
    monkeypatch,
):
    from modules.extraction.identifier_ocr import OcrJob

    email = "agent@example.test"
    other = "contact@elsewhere.test"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 60), "Ordinary readable policy declaration coverage content."
    )
    page.insert_text(
        (50, 80), f"Contact {email} for claims handling and service details."
    )
    for i in range(45):
        x = 50 + (i % 15) * 12
        y = 110 + (i // 15) * 22
        page.draw_rect(
            pymupdf.Rect(x, y, x + 8, y + 14),
            color=None,
            fill=(0, 0, 0),
            overlay=True,
        )
    email_rect = page.search_for(email)[0]
    original_glyphs = [
        tuple(d["rect"])
        for d in page.get_cdrawings()
        if d.get("fill") == (0.0, 0.0, 0.0)
    ]
    source = doc.tobytes()
    doc.close()

    def ocr_row(text, rect):
        return TextRow(
            0,
            text,
            tuple(
                (
                    rect.x0 + i * rect.width / len(text),
                    rect.y0,
                    rect.x0 + (i + 1) * rect.width / len(text),
                    rect.y1,
                )
                for i in range(len(text))
            ),
            source="ocr",
        )

    rows = [
        ocr_row("agent@wrong.test", email_rect),
        ocr_row(other, pymupdf.Rect(350, 400, 520, 416)),
    ]
    monkeypatch.setattr(ip, "ocr_available", lambda: True)
    monkeypatch.setattr(
        ip,
        "render_region",
        lambda p, c, i: OcrJob(
            np.zeros((10, 10, 3), dtype=np.uint8), pymupdf.Rect(c), i
        ),
    )
    monkeypatch.setattr(ip, "recognize_many", lambda jobs: [rows for _ in jobs])
    monkeypatch.setattr(
        "modules.extraction.identifier_redaction.recognize_many",
        lambda jobs: [[] for _ in jobs],
    )
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    token = result.vault.lookup_token(email, KIND_EMAIL)
    assert token is not None
    assert result.vault.lookup_token("agent@wrong.test") is None
    assert result.vault.restore_text(token) == email
    assert result.vault._source_by_token[token] == "native"
    other_token = result.vault.lookup_token(other, KIND_EMAIL)
    assert other_token is not None and other_token != token
    with pymupdf.open(stream=source, filetype="pdf") as original, pymupdf.open(
        stream=result.protected_bytes, filetype="pdf"
    ) as protected:
        page = protected[0]
        text = page.get_text()
        assert email not in text and "agent@wrong.test" not in text
        assert other not in text
        found = page.search_for(token)
        assert len(found) == 1 and found[0].intersects(email_rect)
        remaining = [
            tuple(d["rect"])
            for d in page.get_cdrawings()
            if d.get("fill") == (0.0, 0.0, 0.0)
        ]
        assert sum(r in remaining for r in original_glyphs) == 0
        before = _pixmap_array(original[0])
        after = _pixmap_array(page)
        assert not np.array_equal(
            _crop(before, email_rect), _crop(after, email_rect)
        )


def test_xref_numeric_arrays_do_not_resemble_identifiers():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 70), "Coverage Limit $1,000,000", fontsize=10)
    catalog = doc.pdf_catalog()
    doc.xref_set_key(catalog, "Trap", "[100 20 3000 400]")
    content_xref = page.get_contents()[0]
    content = doc.xref_stream(content_xref)
    doc.update_stream(content_xref, content + b"\n100 20 3000 400 re S\n")
    source = doc.tobytes()
    doc.close()
    result = ip.protect_document(source)
    assert result.status == ip.STATUS_PROTECTED


def test_xref_string_key_read_failure_fails_closed(monkeypatch):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 70), "Coverage Limit $1,000,000", fontsize=10)
    doc.xref_set_key(doc.pdf_catalog(), "Injected", "(value)")
    source = doc.tobytes()
    doc.close()
    original = pymupdf.Document.xref_get_key

    def fail_on_injected(self, xref, key):
        if key == "Injected":
            raise ValueError("corrupt key")
        return original(self, xref, key)

    monkeypatch.setattr(pymupdf.Document, "xref_get_key", fail_on_injected)
    result = ip.protect_document(source)
    assert result.blocked
    assert result.protected_bytes is None
    assert result.reason_code == ip.REASON_FAILED


def test_unvaulted_ssn_in_catalog_string_blocks_protection():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 70), "Coverage Limit $1,000,000", fontsize=10)
    catalog = doc.pdf_catalog()
    doc.xref_set_key(catalog, "PII", "(123-45-6789)")
    source = doc.tobytes()
    doc.close()
    result = ip.protect_document(source)
    assert result.blocked
    assert result.protected_bytes is None
    assert result.reason_code == ip.REASON_VERIFY_FAILED
    assert result.vault.token_count == 0


@pytest.mark.skipif(not ocr_available(), reason="rapidocr_onnxruntime not installed")
def test_vector_art_does_not_discard_readable_native_identifiers():
    email = "synthetic.agent@example.test"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), f"Contact: {email}", fontsize=8)
        for index in range(45):
            x = 40 + index * 5
            page.draw_rect(pymupdf.Rect(x, 100, x + 3, 108), fill=(0, 0, 0))
        source = doc.tobytes()
    result = ip.protect_document(source, scanned=ip.SCANNED_OCR)
    assert result.status == ip.STATUS_PROTECTED
    assert email in result.vault._value_by_token.values()
    with pymupdf.open(stream=result.protected_bytes, filetype="pdf") as doc:
        assert email not in doc[0].get_text()
        assert "EMAIL-01H" in doc[0].get_text()


def test_truncated_ocr_email_does_not_overlay_a_second_restoration_value():
    from modules.extraction.identifier_redaction import (
        _PagePlan, _redact_page, reconcile_ocr_detections, native_rows,
    )

    email = "synthetic.agent@mail.example.test"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), email)
        native = native_rows(page, 0)[0]
        optical = TextRow(0, email[:-5], native.boxes[:-5], source="ocr")
        # A different record with the same prefix must remain separate.
        other = TextRow(0, email[:-5], tuple((b[0], b[1] + 40, b[2], b[3] + 40) for b in optical.boxes), source="ocr")
        plan = _PagePlan(rows=[native, optical, other])
        plan.detections = detect_identifiers(plan.rows)
        reconcile_ocr_detections(plan)
        assert [(d.value, d.row_index) for d in plan.detections] == [(email, 0), (email, 1), (email[:-5], 2)]
        vault = ip.IdentifierVault()
        _redact_page(page, plan, vault)
        words = page.get_text("words")
        first_row = [w[4] for w in words if w[1] < 65]
        assert first_row == ["EMAIL-01H"]
        assert vault.restore_text(first_row[0]) == email
