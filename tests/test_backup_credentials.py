import sqlite3
import zipfile
from io import BytesIO

from cryptography.fernet import Fernet
from sqlalchemy import create_engine

from core.backup_bundle import build_backup_bundle
from core.database import AppUser, Base, get_session
from core.gmail_credentials import GmailCredentialService
from core.gmail_service import GmailOAuthConfig


def test_downloadable_backup_excludes_gmail_credentials(tmp_path):
    db_path = tmp_path / "source.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session = get_session(engine)
    user = AppUser(
        email="agent@example.com",
        google_subject="subject-1",
        role="user",
        status="approved",
    )
    session.add(user)
    session.commit()
    GmailCredentialService(
        session,
        encryption_key=Fernet.generate_key().decode("ascii"),
        oauth_config=GmailOAuthConfig("client", "secret", "https://app.example"),
    ).store_authorization(
        app_user_id=user.id,
        expected_email=user.email,
        expected_subject=user.google_subject,
        credentials_info={"refresh_token": "must-not-export"},
        identity={"email": user.email, "sub": user.google_subject},
    )

    bundle = build_backup_bundle(session, db_path)
    with zipfile.ZipFile(BytesIO(bundle)) as archive:
        exported = tmp_path / "exported.db"
        exported.write_bytes(archive.read("insurance_data.db"))

    connection = sqlite3.connect(exported)
    try:
        assert connection.execute("SELECT COUNT(*) FROM app_users").fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM gmail_oauth_credentials"
        ).fetchone()[0] == 0
    finally:
        connection.close()
        session.close()
