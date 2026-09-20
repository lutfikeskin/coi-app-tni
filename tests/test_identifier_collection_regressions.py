"""Small synthetic regressions for identifier detection and PDF normalization."""

from __future__ import annotations

import numpy as np
import pymupdf
import pytest

from modules.extraction import identifier_protection as ip
from modules.extraction.identifier_detection import (
    KIND_PHONE,
    TextRow,
    detect_identifiers,
    value_pattern,
)
from modules.extraction.identifier_ocr import ocr_available, ocr_rows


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
    monkeypatch.setattr(ip, "recognize_many", lambda jobs: [[] for _ in jobs])
    result = ip.protect_document(_rotated_scan_document(), scanned=ip.SCANNED_OCR)
    assert result.blocked
    assert result.protected_bytes is None
    assert result.pages_withheld == (1,)
    assert result.withheld_reasons == {1: "ocr_unreadable"}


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
