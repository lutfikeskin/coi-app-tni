from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from core.application.bitrix_sync import BITRIX_PREMIUM_INTEGRATION, RUNNING, BitrixSyncResult
from core.application.web_sessions import WebSessionService
from core.database import AppUser, IntegrationSyncRun, init_db
from core.platform.unit_of_work import UnitOfWork
from integrations.bitrix.client import (
    NEW_POLICY_NUMBER_FIELD,
    PREMIUM_PRICE_FIELD,
    RESPONSIBLE_AGENT_FIELD,
    BitrixApiError,
)
from integrations.bitrix.premium_import import (
    BitrixPremiumApplyResult,
    BitrixPremiumMatch,
    BitrixPremiumRecord,
)
from web.app import create_app
from web.presenters.bitrix import format_sync_result_notice, sync_result_notice_tone
from web.security.rate_limit import MemoryRateLimiter
from web.settings import WebSettings

WEBHOOK_SECRET = "https://example.bitrix24.com/rest/1/secret-token-abc/"


def _settings() -> WebSettings:
    return WebSettings(
        environment="development",
        public_origin="http://testserver",
        allowed_hosts=("testserver",),
    )


def _session(engine, *, role: str, email: str):
    with UnitOfWork(engine) as uow:
        user = AppUser(email=email, role=role, status="approved")
        uow.session.add(user)
        uow.session.flush()
        created = WebSessionService(uow.session).create(int(user.id))
        uow.commit()
        return created


def _sample_matches() -> list[BitrixPremiumMatch]:
    return [
        BitrixPremiumMatch(
            status="auto_match",
            reason="Exact policy number match.",
            bitrix=BitrixPremiumRecord(
                deal_id="101",
                policy_number="POL-1",
                premium="$1,000.00",
                premium_amount="1000.00",
                premium_currency="USD",
                has_premium=True,
                carrier_name="Carrier A",
                stage_name="Sold",
            ),
            policy_id=1,
            local_policy_number="POL-1",
            local_premium="$900.00",
            premium_changed=True,
        ),
        BitrixPremiumMatch(
            status="needs_review",
            reason="Multiple local policies.",
            bitrix=BitrixPremiumRecord(
                deal_id="102",
                policy_number="POL-2",
                premium="$2,000.00",
                premium_amount="2000.00",
                premium_currency="USD",
                has_premium=True,
            ),
            policy_id=None,
            local_policy_number=None,
            local_premium=None,
            premium_changed=False,
        ),
        BitrixPremiumMatch(
            status="no_match",
            reason="No local policy.",
            bitrix=BitrixPremiumRecord(
                deal_id="103",
                policy_number="POL-3",
                premium="",
                premium_amount="",
                premium_currency="",
                has_premium=False,
            ),
            premium_changed=False,
        ),
    ]


def _deal_item(record: BitrixPremiumRecord) -> dict:
    """The deal as Bitrix lists it, carrying what ``record`` was read from."""
    return {
        "id": record.deal_id,
        NEW_POLICY_NUMBER_FIELD: record.policy_number,
        PREMIUM_PRICE_FIELD: (
            f"{record.premium_amount}|{record.premium_currency}" if record.has_premium else ""
        ),
        "stageId": record.stage_id,
        "contactId": record.contact_id,
        "assignedById": record.sales_manager_id,
        RESPONSIBLE_AGENT_FIELD: record.responsible_agent_id,
    }


def _bitrix_still_shows(client_mock: MagicMock, matches, **changed: dict) -> None:
    """Apply reads the previewed deals again; answer with them as previewed.

    ``changed`` maps ``deal_<id>`` to fields that differ in Bitrix now.
    """
    items = {match.bitrix.deal_id: _deal_item(match.bitrix) for match in matches}
    for deal_id, fields in changed.items():
        items[deal_id.removeprefix("deal_")] |= fields
    client_mock.last_list_truncated = False
    client_mock.fetch_deals_by_ids.side_effect = lambda ids: [
        items[deal_id] for deal_id in ids if deal_id in items
    ]


def test_anonymous_bitrix_page_is_unauthorized(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "bitrix-anon.db"))

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        response = client.get("/admin/bitrix-premiums")

    assert response.status_code == 401
    assert response.json()["error_code"] == "auth.unauthorized"


def test_operator_bitrix_page_is_forbidden(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-forbidden.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/admin/bitrix-premiums")

    assert response.status_code == 403
    assert response.json()["error_code"] == "auth.missing_capability"


def test_admin_bitrix_page_shows_status_without_webhook_secret(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-status.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/admin/bitrix-premiums")

    assert response.status_code == 200
    assert "Bitrix sync" in response.text
    assert "Connected" in response.text
    assert "BITRIX_AUTO_SYNC" not in response.text
    assert "Sync now" in response.text
    assert "Never run" in response.text
    assert "Fetch from Bitrix" in response.text
    assert WEBHOOK_SECRET not in response.text
    assert "secret-token-abc" not in response.text


def test_sync_now_rejects_missing_csrf(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-csrf.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post("/admin/bitrix-premiums/sync", data={})

    assert response.status_code == 403
    assert response.json()["error_code"] == "csrf.invalid"


def test_sync_now_without_webhook_shows_notice(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-no-webhook.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.delenv("BITRIX_WEBHOOK_URL", raising=False)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/admin/bitrix-premiums/sync",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert "Bitrix is not connected" in response.text
    assert "Not connected" in response.text


def test_sync_now_htmx_shows_success_notice(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-sync-ok.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    result = BitrixSyncResult(
        run_id=1,
        status="success",
        fetched=12,
        auto_matched=4,
        updated=3,
        unchanged=1,
        skipped_protected=2,
        protected_mismatch=0,
        metadata_updated=1,
        needs_review=0,
        no_match=5,
        failed=0,
        messages=[],
    )
    monkeypatch.setattr(
        "web.routes.bitrix.run_bitrix_sync_once",
        lambda runtime, engine: result,
    )

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/admin/bitrix-premiums/sync",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )

    assert response.status_code == 200
    assert 'id="bitrix-sync-status"' in response.text
    assert "Synced. 12 fetched, 3 updated." in response.text
    assert WEBHOOK_SECRET not in response.text
    assert "<html" not in response.text.lower()


def _sync_result(**overrides) -> BitrixSyncResult:
    payload = {
        "run_id": 1,
        "status": "success",
        "fetched": 0,
        "auto_matched": 0,
        "updated": 0,
        "unchanged": 0,
        "skipped_protected": 0,
        "protected_mismatch": 0,
        "metadata_updated": 0,
        "needs_review": 0,
        "no_match": 0,
        "failed": 0,
        "messages": [],
    }
    payload.update(overrides)
    return BitrixSyncResult(**payload)


def test_format_sync_result_notice_preserves_non_success_status():
    skipped = _sync_result(
        status="skipped",
        messages=["Another Bitrix sync is already running."],
    )
    failed = _sync_result(status="failure", failed=1, messages=["Timeout"])
    partial = _sync_result(status="partial_failure", fetched=4, updated=1, failed=2)

    assert format_sync_result_notice(skipped) == (
        "Sync skipped. Another Bitrix sync is already running."
    )
    assert sync_result_notice_tone(skipped) == "warning"
    assert format_sync_result_notice(failed) == "Sync failed. Try again."
    assert sync_result_notice_tone(failed) == "error"
    assert format_sync_result_notice(partial) == (
        "Sync finished with errors. 4 fetched, 1 updated. 2 failed."
    )
    assert sync_result_notice_tone(partial) == "warning"


def test_sync_now_blocks_active_run(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-active.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="admin@example.com")

    called = {"value": False}

    def _should_not_run(runtime, engine_arg):
        called["value"] = True
        raise AssertionError("run_bitrix_sync_once should not be called")

    monkeypatch.setattr("web.routes.bitrix.run_bitrix_sync_once", _should_not_run)

    with UnitOfWork(engine) as uow:
        uow.session.add(
            IntegrationSyncRun(
                integration=BITRIX_PREMIUM_INTEGRATION,
                started_at=datetime.now(UTC).replace(tzinfo=None),
                status=RUNNING,
                fetched=0,
                auto_matched=0,
                updated=0,
                unchanged=0,
                skipped_protected=0,
                needs_review=0,
                no_match=0,
                failed=0,
            )
        )
        uow.commit()

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/admin/bitrix-premiums/sync",
            data={"_csrf": session.csrf_token},
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )

    assert response.status_code == 409
    assert "already running" in response.text
    assert "Sync running" in response.text
    assert called["value"] is False


def test_operator_preview_export_apply_forbidden(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-op-preview.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="user", email="operator@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        preview = client.post(
            "/admin/bitrix-premiums/preview",
            data={"_csrf": session.csrf_token, "max_records": "200"},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        export = client.get("/admin/bitrix-premiums/export.csv")
        apply = client.post(
            "/admin/bitrix-premiums/apply",
            data={"_csrf": session.csrf_token, "confirm": "1", "preview_token": "x"},
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert preview.status_code == 403
    assert export.status_code == 403
    assert apply.status_code == 403


def test_fetch_preview_shows_results_without_webhook_secret(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-fetch.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    matches = _sample_matches()

    client_mock = MagicMock()
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    import_mock = MagicMock()
    import_mock.fetch_preview.return_value = matches

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime,
            "bitrix_premium_import",
            lambda session, actor=None: import_mock,
        )
        client.cookies.set("coi_session", session.raw_token)
        response = client.post(
            "/admin/bitrix-premiums/preview",
            data={
                "_csrf": session.csrf_token,
                "max_records": "200",
                "status": "All",
                "stage_mode": "sold",
                "premium_mode": "with_premium",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert response.status_code == 200
    assert "Loaded 3 records." in response.text
    assert "POL-1" in response.text
    assert "Ready" in response.text
    assert "1" in response.text
    assert WEBHOOK_SECRET not in response.text
    import_mock.fetch_preview.assert_called_once()
    # Rows read as what the import does with them, with plain labels.
    assert '<span class="status-badge status-future">Ready</span>' in response.text
    assert '<span class="status-badge status-review">Review</span>' in response.text
    assert '<span class="status-badge ">No match</span>' in response.text
    assert '<a class="bitrix-link" href="/database/policies/1">POL-1</a>' in response.text
    # The CSV is a file download, not a boosted navigation.
    assert 'class="admin-text-link" hx-boost="false" download>Download CSV</a>' in response.text
    # The tiles filter by match status; the current one is marked.
    assert 'href="/admin/bitrix-premiums?status=needs_review&amp;changed_only=0"' in response.text
    assert (
        'href="/admin/bitrix-premiums?status=All&amp;changed_only=0" '
        'hx-get="/admin/bitrix-premiums?status=All&amp;changed_only=0" '
        'hx-target="#bitrix-preview-results" hx-swap="outerHTML" hx-push-url="true" '
        'aria-current="true"'
    ) in response.text


def test_filter_query_changes_visible_rows(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-filter.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    matches = _sample_matches()

    client_mock = MagicMock()
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    import_mock = MagicMock()
    import_mock.fetch_preview.return_value = matches

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime,
            "bitrix_premium_import",
            lambda session, actor=None: import_mock,
        )
        client.cookies.set("coi_session", session.raw_token)
        client.post(
            "/admin/bitrix-premiums/preview",
            data={
                "_csrf": session.csrf_token,
                "max_records": "200",
                "status": "All",
                "stage_mode": "sold",
                "premium_mode": "with_premium",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        filtered = client.get(
            "/admin/bitrix-premiums?status=auto_match&changed_only=1",
            headers={"HX-Request": "true"},
        )

    assert filtered.status_code == 200
    assert "POL-1" in filtered.text
    assert "POL-2" not in filtered.text
    assert "POL-3" not in filtered.text
    assert import_mock.fetch_preview.call_count == 1


def test_export_csv_uses_filtered_view(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-export.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    matches = _sample_matches()

    client_mock = MagicMock()
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    import_mock = MagicMock()
    import_mock.fetch_preview.return_value = matches

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime,
            "bitrix_premium_import",
            lambda session, actor=None: import_mock,
        )
        client.cookies.set("coi_session", session.raw_token)
        client.post(
            "/admin/bitrix-premiums/preview",
            data={
                "_csrf": session.csrf_token,
                "max_records": "200",
                "stage_mode": "sold",
                "premium_mode": "with_premium",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        response = client.get("/admin/bitrix-premiums/export.csv?status=auto_match&changed_only=1")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "bitrix_premium_preview.csv" in response.headers["content-disposition"]
    assert "POL-1" in response.text
    assert "POL-2" not in response.text
    assert WEBHOOK_SECRET not in response.text


def test_apply_requires_confirm_and_valid_token(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-apply.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    matches = _sample_matches()
    apply_result = BitrixPremiumApplyResult(
        updated_count=1,
        unchanged_count=0,
        skipped_count=2,
        skipped_protected_count=0,
        protected_mismatch_count=0,
        metadata_updated_count=0,
        failed_count=0,
        messages=[],
    )

    client_mock = MagicMock()
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    _bitrix_still_shows(client_mock, matches)
    import_mock = MagicMock()
    import_mock.fetch_preview.return_value = matches
    import_mock.apply_auto_matches.return_value = apply_result

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime,
            "bitrix_premium_import",
            lambda session, actor=None: import_mock,
        )
        client.cookies.set("coi_session", session.raw_token)
        preview = client.post(
            "/admin/bitrix-premiums/preview",
            data={
                "_csrf": session.csrf_token,
                "max_records": "200",
                "stage_mode": "sold",
                "premium_mode": "with_premium",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert preview.status_code == 200
        stored = client.app.state.bitrix_preview_store.get(session.id)
        assert stored is not None

        no_confirm = client.post(
            "/admin/bitrix-premiums/apply",
            data={
                "_csrf": session.csrf_token,
                "preview_token": stored.preview_token,
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert no_confirm.status_code == 422
        assert "Check the box to import." in no_confirm.text
        import_mock.apply_auto_matches.assert_not_called()

        stale = client.post(
            "/admin/bitrix-premiums/apply",
            data={
                "_csrf": session.csrf_token,
                "preview_token": "not-the-token",
                "confirm": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert stale.status_code == 409
        assert "Fetch again." in stale.text

        ok = client.post(
            "/admin/bitrix-premiums/apply",
            data={
                "_csrf": session.csrf_token,
                "preview_token": stored.preview_token,
                "confirm": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        assert ok.status_code == 200
        assert "Imported 1 premiums." in ok.text
        assert client.app.state.bitrix_preview_store.get(session.id) is None
        import_mock.apply_auto_matches.assert_called_once()


def test_export_without_preview_is_gone(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-export-gone.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        response = client.get("/admin/bitrix-premiums/export.csv")

    assert response.status_code == 410


def test_import_bar_counts_protected_premiums_and_ignores_table_filters(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-protected.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    protected = BitrixPremiumMatch(
        status="auto_match",
        reason="Exact normalized policy number match.",
        bitrix=BitrixPremiumRecord(
            deal_id="104",
            policy_number="POL-4",
            premium="$4,000.00",
            premium_amount="4000.00",
            premium_currency="USD",
            has_premium=True,
        ),
        policy_id=4,
        local_policy_number="POL-4",
        local_premium="$3,500.00",
        premium_changed=True,
        premium_protected=True,
        links_policy=True,
    )
    matches = [*_sample_matches(), protected]
    import_mock = MagicMock()
    import_mock.fetch_preview.return_value = matches
    import_mock.apply_auto_matches.return_value = BitrixPremiumApplyResult(
        updated_count=1,
        unchanged_count=0,
        skipped_count=2,
        skipped_protected_count=1,
        protected_mismatch_count=1,
        metadata_updated_count=1,
        failed_count=0,
        messages=[],
    )
    client_mock = MagicMock()
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    _bitrix_still_shows(client_mock, matches)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime, "bitrix_premium_import", lambda session, actor=None: import_mock
        )
        client.cookies.set("coi_session", session.raw_token)
        preview = client.post(
            "/admin/bitrix-premiums/preview",
            data={
                "_csrf": session.csrf_token,
                "max_records": "200",
                "stage_mode": "sold",
                "premium_mode": "with_premium",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        stored = client.app.state.bitrix_preview_store.get(session.id)
        applied = client.post(
            "/admin/bitrix-premiums/apply",
            data={
                "_csrf": session.csrf_token,
                "preview_token": stored.preview_token,
                "confirm": "1",
                # Filters on the table must not narrow what Import applies.
                "status": "no_match",
                "changed_only": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert preview.status_code == 200
    assert "Update 1 premium and link 1 deal" in preview.text
    assert (
        "Applies to every exact match among the 4 fetched records, not only the rows shown."
        in preview.text
    )
    assert "Needs-review and unmatched records are left alone." in preview.text
    assert (
        "1 premium was entered here or from extraction and will not be overwritten." in preview.text
    )
    assert "Yes (protected)" in preview.text
    assert applied.status_code == 200
    sent = import_mock.apply_auto_matches.call_args.args[0]
    assert {match.bitrix.deal_id for match in sent} == {"101", "104"}
    assert "1 protected premiums kept (1 differ from Bitrix)." in applied.text


def test_export_csv_neutralizes_spreadsheet_formulas(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-export-formula.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    matches = [
        BitrixPremiumMatch(
            status="auto_match",
            reason="Exact policy number match.",
            bitrix=BitrixPremiumRecord(
                deal_id="101",
                policy_number="POL-1",
                premium="$1,000.00",
                premium_amount="1000.00",
                premium_currency="USD",
                has_premium=True,
                carrier_name='=HYPERLINK("http://evil.example","click")',
                stage_name="Sold",
            ),
            policy_id=1,
            local_policy_number="POL-1",
            local_premium="$900.00",
            premium_changed=True,
        )
    ]

    client_mock = MagicMock()
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    import_mock = MagicMock()
    import_mock.fetch_preview.return_value = matches

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime,
            "bitrix_premium_import",
            lambda session, actor=None: import_mock,
        )
        client.cookies.set("coi_session", session.raw_token)
        client.post(
            "/admin/bitrix-premiums/preview",
            data={
                "_csrf": session.csrf_token,
                "max_records": "200",
                "stage_mode": "sold",
                "premium_mode": "with_premium",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        response = client.get("/admin/bitrix-premiums/export.csv")

    assert response.status_code == 200
    assert "'=HYPERLINK(" in response.text
    assert ",=HYPERLINK(" not in response.text
    assert '"=HYPERLINK(' not in response.text


def test_apply_sends_the_previewed_policy_version_to_the_import(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-apply-version.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    matches = [replace(_sample_matches()[0], policy_version=5)]
    import_mock = MagicMock()
    import_mock.fetch_preview.return_value = matches
    import_mock.apply_auto_matches.return_value = BitrixPremiumApplyResult(
        updated_count=0,
        unchanged_count=0,
        skipped_count=1,
        skipped_protected_count=0,
        protected_mismatch_count=0,
        metadata_updated_count=0,
        failed_count=0,
        messages=["Policy id 1 changed since the preview; fetch again."],
    )
    client_mock = MagicMock()
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    _bitrix_still_shows(client_mock, matches)

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime, "bitrix_premium_import", lambda session, actor=None: import_mock
        )
        client.cookies.set("coi_session", session.raw_token)
        client.post(
            "/admin/bitrix-premiums/preview",
            data={
                "_csrf": session.csrf_token,
                "max_records": "200",
                "stage_mode": "sold",
                "premium_mode": "with_premium",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )
        stored = client.app.state.bitrix_preview_store.get(session.id)
        applied = client.post(
            "/admin/bitrix-premiums/apply",
            data={
                "_csrf": session.csrf_token,
                "preview_token": stored.preview_token,
                "confirm": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token},
        )

    assert applied.status_code == 200
    sent = import_mock.apply_auto_matches.call_args.args[0]
    assert [match.policy_version for match in sent] == [5]


def _protected_match() -> BitrixPremiumMatch:
    return BitrixPremiumMatch(
        status="auto_match",
        reason="Exact normalized policy number match.",
        bitrix=BitrixPremiumRecord(
            deal_id="104",
            policy_number="POL-4",
            premium="$4,000.00",
            premium_amount="4000.00",
            premium_currency="USD",
            has_premium=True,
            stage_id="C1:WON",
        ),
        policy_id=4,
        local_policy_number="POL-4",
        local_premium="$3,500.00",
        premium_changed=True,
        premium_protected=True,
        links_policy=True,
        policy_version=1,
    )


def _preview_then_apply(monkeypatch, tmp_path, name, matches, client_mock, import_mock):
    db_path = tmp_path / f"{name}.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")
    client_mock.sold_stage_ids.return_value = ["C1:WON"]
    import_mock.fetch_preview.return_value = matches

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        runtime = client.app.state.runtime
        monkeypatch.setattr(runtime, "bitrix_client", lambda: client_mock)
        monkeypatch.setattr(
            runtime, "bitrix_premium_import", lambda session, actor=None: import_mock
        )
        client.cookies.set("coi_session", session.raw_token)
        client.post(
            "/admin/bitrix-premiums/preview",
            data={"_csrf": session.csrf_token, "max_records": "200"},
            headers={"X-CSRF-Token": session.csrf_token},
        )
        stored = client.app.state.bitrix_preview_store.get(session.id)
        applied = client.post(
            "/admin/bitrix-premiums/apply",
            data={
                "_csrf": session.csrf_token,
                "preview_token": stored.preview_token,
                "confirm": "1",
            },
            headers={"X-CSRF-Token": session.csrf_token, "HX-Request": "true"},
        )
        kept = client.app.state.bitrix_preview_store.get(session.id)
    return applied, kept


def test_apply_skips_deals_changed_in_bitrix_since_the_preview(monkeypatch, tmp_path):
    matches = [replace(_sample_matches()[0], policy_version=3), _protected_match()]
    client_mock = MagicMock()
    # Deal 104's premium was edited in Bitrix after the preview; 101 was not.
    _bitrix_still_shows(client_mock, matches, deal_104={PREMIUM_PRICE_FIELD: "4100|USD"})
    import_mock = MagicMock()
    import_mock.apply_auto_matches.return_value = BitrixPremiumApplyResult(
        updated_count=1,
        unchanged_count=0,
        skipped_count=0,
        skipped_protected_count=0,
        protected_mismatch_count=0,
        metadata_updated_count=0,
        failed_count=0,
        messages=[],
    )

    applied, kept = _preview_then_apply(
        monkeypatch, tmp_path, "bitrix-apply-changed", matches, client_mock, import_mock
    )

    assert applied.status_code == 200
    (asked,) = client_mock.fetch_deals_by_ids.call_args_list
    assert sorted(asked.args[0]) == ["101", "104"]
    sent = import_mock.apply_auto_matches.call_args.args[0]
    assert [match.bitrix.deal_id for match in sent] == ["101"]
    assert "Imported 1 premiums." in applied.text
    assert "1 changed in Bitrix since the preview and were not applied." in applied.text
    assert "notice-warning" in applied.text
    assert kept is None


def test_apply_imports_nothing_when_bitrix_cannot_confirm_the_preview(monkeypatch, tmp_path):
    matches = [replace(_sample_matches()[0], policy_version=3), _protected_match()]
    client_mock = MagicMock()
    client_mock.fetch_deals_by_ids.side_effect = BitrixApiError("Bitrix request failed")
    import_mock = MagicMock()

    applied, kept = _preview_then_apply(
        monkeypatch, tmp_path, "bitrix-apply-down", matches, client_mock, import_mock
    )

    assert applied.status_code == 409
    assert "could not be reached to confirm the preview, so nothing was imported" in applied.text
    import_mock.apply_auto_matches.assert_not_called()
    # The preview stays, so Import can be retried once Bitrix answers.
    assert kept is not None
    assert WEBHOOK_SECRET not in applied.text


def test_bitrix_is_one_area_with_tabs_and_a_shared_sync_header(monkeypatch, tmp_path):
    db_path = tmp_path / "bitrix-hub.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    session = _session(init_db(str(db_path)), role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        hub = client.get("/admin/bitrix", follow_redirects=False)
        pages = {
            tab: client.get(path)
            for tab, path in (
                ("Sync &amp; premiums", "/admin/bitrix-premiums"),
                ("Contacts", "/admin/bitrix-contacts"),
                ("Cancellations", "/admin/bitrix-cancellations"),
            )
        }

    assert hub.status_code == 303
    assert hub.headers["location"] == "/admin/bitrix-premiums"
    for tab, page in pages.items():
        assert page.status_code == 200
        assert "<h1>Bitrix</h1>" in page.text
        assert 'id="bitrix-sync-status"' in page.text
        assert "Sync now" in page.text
        assert f'aria-current="page">{tab}</a>' in page.text
        # One sidebar entry, current on every tab.
        assert ">Bitrix Contacts<" not in page.text
        assert ">Bitrix Cancellations<" not in page.text
        assert 'href="/admin/bitrix-premiums" aria-current="page"' in page.text
        assert WEBHOOK_SECRET not in page.text


def test_premiums_page_lists_policy_numbers_to_fix_in_bitrix(monkeypatch, tmp_path):
    from core.database import BitrixDealIndex, Policy

    db_path = tmp_path / "bitrix-number-issues.db"
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_path))
    monkeypatch.setenv("BITRIX_WEBHOOK_URL", WEBHOOK_SECRET)
    engine = init_db(str(db_path))
    session = _session(engine, role="admin", email="admin@example.com")

    with TestClient(create_app(_settings(), rate_limiter=MemoryRateLimiter())) as client:
        client.cookies.set("coi_session", session.raw_token)
        empty = client.get("/admin/bitrix-premiums")
        with UnitOfWork(engine) as uow:
            policy = Policy(policy_number="9300157018", bitrix_deal_id="35592")
            uow.session.add(policy)
            uow.session.add_all(
                [
                    BitrixDealIndex(
                        deal_id="35592",
                        policy_number_normalized="9300157018",
                        raw_policy_number="9300157018 (switched over to Geico)",
                        number_issue="note",
                        seen_at=datetime.now(UTC).replace(tzinfo=None),
                    ),
                    BitrixDealIndex(
                        deal_id="35593",
                        policy_number_normalized=None,
                        raw_policy_number="123456789 / 987654321",
                        number_issue="unreadable",
                        seen_at=datetime.now(UTC).replace(tzinfo=None),
                    ),
                ]
            )
            uow.commit()
            policy_id = policy.id
        page = client.get("/admin/bitrix-premiums")

    assert "Policy numbers to fix in Bitrix" not in empty.text
    assert page.status_code == 200
    assert "Policy numbers to fix in Bitrix" in page.text
    assert "1 can&#39;t be read" in page.text or "1 can't be read" in page.text
    assert "1 have a note" in page.text
    assert "123456789 / 987654321" in page.text
    assert "https://example.bitrix24.com/crm/deal/details/35593/" in page.text
    assert f'href="/database/policies/{policy_id}"' in page.text
    assert "/rest/" not in page.text
