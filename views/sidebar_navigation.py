"""Collapsible sidebar navigation with a nested Create Documents group."""

from __future__ import annotations

import streamlit as st

CREATE_DOCUMENTS_MENU = "Create Documents"
CREATE_DOCUMENTS_SUB_OPTIONS = ("COI", "No Loss Statement", "Cancellation")

TOP_NAV_ITEMS = (
    ("Dashboard", "house-fill"),
    ("Process Policies", "cloud-arrow-up-fill"),
    ("Database", "database-fill"),
)

CREATE_DOCUMENTS_SUB_ICONS = {
    "COI": "file-earmark-pdf-fill",
    "No Loss Statement": "file-earmark-text-fill",
    "Cancellation": "file-earmark-x-fill",
}

ADMIN_NAV_ITEMS = (
    ("Bitrix Premiums", "currency-dollar"),
    ("Telemetry", "bar-chart-line-fill"),
    ("Audit Log", "journal-text"),
)

ADMIN_PAGE_IDS = frozenset(page_id for page_id, _icon in ADMIN_NAV_ITEMS)

DEFAULT_SIDEBAR_PAGE = "Dashboard"
_NAV_KEY_PREFIX = "sidebar_nav_"


def all_sidebar_pages(*, include_admin: bool) -> tuple[str, ...]:
    pages = [item[0] for item in TOP_NAV_ITEMS]
    pages.extend(CREATE_DOCUMENTS_SUB_OPTIONS)
    if include_admin:
        pages.extend(item[0] for item in ADMIN_NAV_ITEMS)
    return tuple(pages)


def resolve_sidebar_page(page: str | None, *, is_admin: bool) -> tuple[str, str | None]:
    current = (page or "").strip() or DEFAULT_SIDEBAR_PAGE
    allowed = set(all_sidebar_pages(include_admin=is_admin))

    if current in allowed:
        return current, None

    if current in ADMIN_PAGE_IDS and not is_admin:
        return DEFAULT_SIDEBAR_PAGE, "That page requires admin access."

    return DEFAULT_SIDEBAR_PAGE, f"Unknown page: {current}"


def apply_sidebar_nav_request(session_state, *, is_admin: bool) -> None:
    req = session_state.pop("nav_request", None)
    if not req:
        return

    sub_req = session_state.pop("nav_sub_request", None)
    if req in ("Create COI", CREATE_DOCUMENTS_MENU):
        if sub_req in CREATE_DOCUMENTS_SUB_OPTIONS:
            session_state["sidebar_page"] = sub_req
        else:
            session_state["sidebar_page"] = "COI"
        session_state["create_documents_expanded"] = True
        return

    allowed = set(all_sidebar_pages(include_admin=is_admin))
    if req not in allowed:
        return

    session_state["sidebar_page"] = req
    if req in CREATE_DOCUMENTS_SUB_OPTIONS:
        session_state["create_documents_expanded"] = True
    else:
        session_state["create_documents_expanded"] = False


def sync_sidebar_navigation_state(
    session_state,
    *,
    is_admin: bool,
) -> tuple[str, bool, str | None]:
    apply_sidebar_nav_request(session_state, is_admin=is_admin)

    page, warning = resolve_sidebar_page(
        session_state.get("sidebar_page"),
        is_admin=is_admin,
    )
    if page != session_state.get("sidebar_page"):
        session_state["sidebar_page"] = page
        if page not in CREATE_DOCUMENTS_SUB_OPTIONS:
            session_state["create_documents_expanded"] = False

    expanded = bool(session_state.get("create_documents_expanded", False))
    return page, expanded, warning


def is_admin_sidebar_page(page_id: str) -> bool:
    return page_id in ADMIN_PAGE_IDS


def _select_sidebar_page(page_id: str) -> None:
    st.session_state["sidebar_page"] = page_id
    if page_id in CREATE_DOCUMENTS_SUB_OPTIONS:
        st.session_state["create_documents_expanded"] = True
    else:
        st.session_state["create_documents_expanded"] = False
    st.rerun()


def _nav_button_key(page_id: str, *, child: bool = False) -> str:
    slug = page_id.lower().replace(" ", "_")
    if child:
        return f"{_NAV_KEY_PREFIX}sub_{slug}"
    return f"{_NAV_KEY_PREFIX}{slug}"


def _render_nav_row(
    page_id: str,
    icon: str,
    *,
    current_page: str,
    child: bool = False,
) -> None:
    selected = current_page == page_id
    icon_class = "tni-nav-icon tni-nav-icon-child" if child else "tni-nav-icon"
    icon_col, button_col = st.columns([0.11, 0.89] if child else [0.14, 0.86], gap="small")
    with icon_col:
        st.markdown(
            f'<i class="bi bi-{icon} {icon_class}"></i>',
            unsafe_allow_html=True,
        )
    with button_col:
        if st.button(
            page_id,
            key=_nav_button_key(page_id, child=child),
            use_container_width=True,
            type="primary" if selected else "secondary",
        ):
            _select_sidebar_page(page_id)


def render_sidebar_navigation(
    *,
    current_page: str,
    expanded: bool,
    is_admin: bool,
) -> None:
    for page_id, icon in TOP_NAV_ITEMS:
        _render_nav_row(
            page_id,
            icon,
            current_page=current_page,
        )

    group_active = current_page in CREATE_DOCUMENTS_SUB_OPTIONS
    chevron = "▼" if expanded else "▶"
    icon_col, button_col = st.columns([0.14, 0.86], gap="small")
    with icon_col:
        st.markdown(
            '<i class="bi bi-folder2-open tni-nav-icon"></i>',
            unsafe_allow_html=True,
        )
    with button_col:
        if st.button(
            f"{CREATE_DOCUMENTS_MENU}  {chevron}",
            key=f"{_NAV_KEY_PREFIX}toggle_create_documents",
            use_container_width=True,
            type="primary" if group_active else "secondary",
        ):
            st.session_state["create_documents_expanded"] = not expanded
            st.rerun()

    if expanded:
        with st.container(key="sidebar_create_documents_children"):
            for page_id in CREATE_DOCUMENTS_SUB_OPTIONS:
                _render_nav_row(
                    page_id,
                    CREATE_DOCUMENTS_SUB_ICONS[page_id],
                    current_page=current_page,
                    child=True,
                )

    if is_admin:
        for page_id, icon in ADMIN_NAV_ITEMS:
            _render_nav_row(
                page_id,
                icon,
                current_page=current_page,
            )
