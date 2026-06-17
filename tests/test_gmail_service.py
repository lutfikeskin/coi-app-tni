import base64
from email import policy
from email.parser import BytesParser

from core.gmail_service import create_draft_body


def test_create_draft_body_includes_pdf_attachment():
    body = create_draft_body(
        sender_email="agent@example.com",
        to="holder@example.com",
        subject="COI for Insured",
        body_text="Please see attached.",
        attachment_bytes=b"%PDF-1.4 test",
        attachment_filename="COI - Insured - Holder.pdf",
    )

    raw = body["message"]["raw"]
    message_bytes = base64.urlsafe_b64decode(raw.encode("utf-8"))
    message = BytesParser(policy=policy.default).parsebytes(message_bytes)

    assert message["To"] == "holder@example.com"
    assert message["From"] == "agent@example.com"
    assert message["Subject"] == "COI for Insured"

    attachments = list(message.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "COI - Insured - Holder.pdf"
    assert attachments[0].get_content_type() == "application/pdf"
    assert attachments[0].get_payload(decode=True) == b"%PDF-1.4 test"
