from views.sidebar_navigation import (
    CREATE_DOCUMENTS_SUB_OPTIONS,
    apply_sidebar_nav_request,
    resolve_sidebar_page,
    sync_sidebar_navigation_state,
)


def test_apply_nav_request_maps_create_documents_to_coi_subpage():
    session_state = {
        "nav_request": "Create Documents",
        "nav_sub_request": "COI",
    }
    apply_sidebar_nav_request(session_state, is_admin=True)
    assert session_state["sidebar_page"] == "COI"
    assert session_state["create_documents_expanded"] is True
    assert "nav_request" not in session_state


def test_apply_nav_request_legacy_create_coi_still_works():
    session_state = {"nav_request": "Create COI"}
    apply_sidebar_nav_request(session_state, is_admin=True)
    assert session_state["sidebar_page"] == "COI"
    assert session_state["create_documents_expanded"] is True


def test_apply_nav_request_top_level_page_collapses_documents_group():
    session_state = {
        "nav_request": "Database",
        "create_documents_expanded": True,
    }
    apply_sidebar_nav_request(session_state, is_admin=True)
    assert session_state["sidebar_page"] == "Database"
    assert session_state["create_documents_expanded"] is False


def test_apply_nav_request_noop_without_nav_request():
    session_state = {"sidebar_page": "COI"}
    apply_sidebar_nav_request(session_state, is_admin=True)
    assert session_state["sidebar_page"] == "COI"


def test_apply_nav_request_invalid_sub_request_defaults_to_coi():
    session_state = {
        "nav_request": "Create Documents",
        "nav_sub_request": "Telemetry",
    }
    apply_sidebar_nav_request(session_state, is_admin=True)
    assert session_state["sidebar_page"] == "COI"


def test_apply_nav_request_ignores_admin_page_for_non_admin():
    session_state = {"nav_request": "Telemetry"}
    apply_sidebar_nav_request(session_state, is_admin=False)
    assert "sidebar_page" not in session_state


def test_resolve_sidebar_page_rejects_admin_page_for_non_admin():
    page, warning = resolve_sidebar_page("Telemetry", is_admin=False)
    assert page == "Dashboard"
    assert warning == "That page requires admin access."


def test_resolve_sidebar_page_rejects_unknown_page():
    page, warning = resolve_sidebar_page("Not A Page", is_admin=True)
    assert page == "Dashboard"
    assert "Unknown page" in (warning or "")


def test_sync_sidebar_navigation_state_preserves_collapsed_documents_group():
    session_state = {
        "sidebar_page": "COI",
        "create_documents_expanded": False,
    }
    page, expanded, warning = sync_sidebar_navigation_state(
        session_state,
        is_admin=True,
    )
    assert page == "COI"
    assert expanded is False
    assert warning is None


def test_sync_sidebar_navigation_state_normalizes_invalid_page():
    session_state = {"sidebar_page": "Create Documents"}
    page, expanded, warning = sync_sidebar_navigation_state(
        session_state,
        is_admin=True,
    )
    assert page == "Dashboard"
    assert expanded is False
    assert warning is not None
