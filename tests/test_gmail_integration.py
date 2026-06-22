"""Opt-in Gmail draft integration test for a controlled Google account."""

import base64
import json
import os
import uuid
from email import policy
from email.parser import BytesParser

import pytest

from core.gmail_service import build_gmail_service, create_gmail_draft


def test_create_ten_unique_gmail_drafts_with_matching_attachments():
    if os.getenv("RUN_GMAIL_INTEGRATION") != "1":
        pytest.skip("Set RUN_GMAIL_INTEGRATION=1 with controlled Gmail test credentials.")
    raw_credentials = os.getenv("GMAIL_TEST_CREDENTIALS_JSON")
    account_email = os.getenv("GMAIL_TEST_ACCOUNT_EMAIL")
    if not raw_credentials or not account_email:
        pytest.skip("Gmail integration credentials/account email are not configured.")

    credentials = json.loads(raw_credentials)
    service = build_gmail_service(credentials)
    created_draft_ids = []
    try:
        for index in range(10):
            operation_uuid = str(uuid.uuid4())
            attachment = f"%PDF-1.4 integration-{index}".encode()
            draft = create_gmail_draft(
                credentials_info=credentials,
                sender_email=account_email,
                to=account_email,
                subject=f"COI integration {operation_uuid}",
                body_text="Controlled integration draft; safe to delete.",
                attachment_bytes=attachment,
                attachment_filename=f"coi-{index}.pdf",
                operation_uuid=operation_uuid,
                service=service,
            )
            created_draft_ids.append(draft["id"])
            fetched = (
                service.users()
                .drafts()
                .get(userId="me", id=draft["id"], format="raw")
                .execute()
            )
            message = BytesParser(policy=policy.default).parsebytes(
                base64.urlsafe_b64decode(fetched["message"]["raw"])
            )
            assert message["X-COI-Operation-ID"] == operation_uuid
            attachments = list(message.iter_attachments())
            assert len(attachments) == 1
            assert attachments[0].get_payload(decode=True) == attachment
    finally:
        for draft_id in created_draft_ids:
            service.users().drafts().delete(userId="me", id=draft_id).execute()
