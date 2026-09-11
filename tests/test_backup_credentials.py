import sqlite3
import zipfile
from io import BytesIO

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine

from core.backup_bundle import build_backup_bundle
from core.database import AppUser, Base, get_session
from core.gmail_credentials import GmailCredentialService
from core.gmail_service import GmailOAuthConfig


@pytest.mark.parametrize("bundle", [False, True])
def test_backup_restores_database_holders_by_tenant(tmp_path, monkeypatch, bundle):
    from core.application.backup_service import BackupService
    from core.application.context import RequestContext
    from core.database import CoiHolder
    from modules.coi import holders

    seed = tmp_path / "holders.json"
    seed.write_text('[{"name": "Legacy Holder"}]', encoding="utf-8")
    monkeypatch.setattr(holders, "DEFAULT_HOLDERS_PATH", seed)
    source_path = tmp_path / "source.db"
    source_engine = create_engine(f"sqlite:///{source_path}")
    target_engine = create_engine(f"sqlite:///{tmp_path / 'target.db'}")
    Base.metadata.create_all(source_engine)
    Base.metadata.create_all(target_engine)
    context = RequestContext(role="admin")
    with get_session(source_engine) as source, get_session(target_engine) as target:
        for tenant_id in (1, 2):
            source.add(CoiHolder(tenant_id=tenant_id, name="Shared Holder", name_key="shared holder",
                                 email=f"tenant{tenant_id}@example.com"))
        source.commit()
        exporter = BackupService(source, context=context, db_path=source_path)
        data = exporter.build_unified_backup() if bundle else exporter.export_holder_library()
        seed.write_text("[]", encoding="utf-8")
        importer = BackupService(target, context=context)
        restore = importer.import_unified_backup if bundle else importer.merge_holder_library
        result = restore(data)
        assert (result.holders if bundle else result).imported == 3
        target.commit()
        target.expire_all()
        assert holders.load_coi_holders(seed, session=target, tenant_id=1)["Shared Holder"]["email"] == "tenant1@example.com"
        assert holders.load_coi_holders(seed, session=target, tenant_id=2)["Shared Holder"]["email"] == "tenant2@example.com"
        repeated = restore(data)
        assert (repeated.holders if bundle else repeated).skipped_duplicates == 3
        assert target.query(CoiHolder).count() == 3
    source_engine.dispose()
    target_engine.dispose()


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
