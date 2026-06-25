import streamlit as st
import os
import hmac
from core.database import get_db_engine, get_session
import core.history_model # Ensure model is registered
from core.app_auth import (
    AuthConfig,
    can_access_app,
    get_or_create_login_user,
    is_admin_user,
    parse_csv_config,
)
from core.gmail_service import (
    GmailDraftError,
    GMAIL_CONNECT_SCOPES,
    GMAIL_OAUTH_PURPOSE,
    GmailOAuthConfig,
    clear_gmail_draft_session_state,
    consume_oauth_state,
    exchange_code_for_credentials,
    verify_google_identity,
)
from core.gmail_credentials import GmailCredentialError, GmailCredentialService
from core.services import UsageService
from core.telemetry import DEFAULT_EVENT_RETENTION_DAYS, TelemetryService, log_event
from core.audit import (
    DEFAULT_AUDIT_RETENTION_DAYS,
    AuditActor,
    AuditService,
    current_audit_actor,
)
from streamlit_option_menu import option_menu
from core.constants import DEFAULT_DAILY_BUDGET, APP_DISPLAY_TAGLINE

from views.dashboard import page_dashboard
from views.process_policies import page_process_policies
from views.database_page import page_database
from views.create_coi import page_create_coi, render_gmail_sidebar_section
from views.telemetry import page_telemetry
from views.settings_backup import render_unified_backup_section
from views.admin_users import render_user_approval_section
from views.audit_log import page_audit_log

st.set_page_config(
    page_title="Insurance Doc Intelligence", 
    page_icon="assets/browsericon.ico",
    layout="wide",
    initial_sidebar_state="expanded"
)

def load_css(file_name):
    if os.path.exists(file_name):
        with open(file_name, encoding="utf-8") as f:
            st.markdown(f'<style>{f.read()}</style>', unsafe_allow_html=True)

load_css("assets/style.css")


def _secret_value(name: str, default=""):
    try:
        return st.secrets.get(name, default)
    except Exception:
        return default


def _load_app_auth_config() -> AuthConfig:
    return AuthConfig(
        admin_emails=parse_csv_config(
            _secret_value("ADMIN_EMAILS", os.getenv("ADMIN_EMAILS", ""))
        ),
        auto_approved_domains=parse_csv_config(
            _secret_value(
                "AUTO_APPROVED_DOMAINS", os.getenv("AUTO_APPROVED_DOMAINS", "")
            )
        ),
    )

def _load_gmail_oauth_config() -> GmailOAuthConfig | None:
    try:
        auth = st.secrets.get("auth", {})
    except Exception:
        auth = {}
    client_id = (
        _secret_value("GOOGLE_OAUTH_CLIENT_ID", os.getenv("GOOGLE_OAUTH_CLIENT_ID", ""))
        or _secret_value("GMAIL_OAUTH_CLIENT_ID", os.getenv("GMAIL_OAUTH_CLIENT_ID", ""))
        or auth.get("client_id", "")
    )
    client_secret = (
        _secret_value(
            "GOOGLE_OAUTH_CLIENT_SECRET", os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")
        )
        or _secret_value(
            "GMAIL_OAUTH_CLIENT_SECRET", os.getenv("GMAIL_OAUTH_CLIENT_SECRET", "")
        )
        or auth.get("client_secret", "")
    )
    redirect_uri = (
        _secret_value("GOOGLE_OAUTH_REDIRECT_URI", os.getenv("GOOGLE_OAUTH_REDIRECT_URI", ""))
        or _secret_value("GMAIL_OAUTH_REDIRECT_URI", os.getenv("GMAIL_OAUTH_REDIRECT_URI", ""))
    )
    if client_id and client_secret and redirect_uri:
        return GmailOAuthConfig(
            client_id=str(client_id),
            client_secret=str(client_secret),
            redirect_uri=str(redirect_uri),
        )
    return None


def _gmail_token_encryption_key() -> str:
    return str(
        _secret_value(
            "GMAIL_TOKEN_ENCRYPTION_KEY",
            os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY", ""),
        )
        or ""
    ).strip()


def _native_oidc_configured() -> bool:
    try:
        auth = st.secrets.get("auth", {})
    except Exception:
        return False
    required = {"redirect_uri", "cookie_secret", "client_id", "client_secret", "server_metadata_url"}
    return all(str(auth.get(key, "")).strip() for key in required)


def _configured_app_password() -> str:
    configured = ""
    try:
        configured = (st.secrets.get("APP_PASSWORD") or "").strip()
    except Exception:
        pass
    if not configured:
        configured = (os.getenv("APP_PASSWORD") or "").strip()
    return configured


def ensure_app_password():
    configured = _configured_app_password()
    if not configured:
        return
    if st.session_state.get("_app_auth_ok"):
        return

    st.title("Sign in")
    with st.form("app_password_form", clear_on_submit=False):
        entered = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Continue")
    if submitted:
        if hmac.compare_digest(
            entered.encode("utf-8"), configured.encode("utf-8")
        ):
            st.session_state["_app_auth_ok"] = True
            st.rerun()
        else:
            st.error("Invalid password.")
    st.stop()


def _clear_login_session() -> None:
    for key in (
        "current_app_user",
        "current_app_user_email",
        "current_app_user_name",
        "current_app_user_is_admin",
        "gmail_credentials",
        "gmail_authorized_email",
        "gmail_oauth_success",
        "gmail_oauth_error",
        "gmail_connection_error",
        "_auth_login_recorded",
        "_gmail_oauth_config",
    ):
        st.session_state.pop(key, None)
    for key in list(st.session_state.keys()):
        if str(key).startswith("gmail_connect_url_"):
            st.session_state.pop(key, None)
    clear_gmail_draft_session_state(st.session_state)


def _record_auth_audit(
    action: str,
    outcome: str,
    *,
    actor: AuditActor | None = None,
    object_id: int | None = None,
    metadata: dict | None = None,
) -> None:
    session = get_session(st.session_state.db_engine)
    try:
        AuditService(session).record(
            action,
            category="authentication",
            outcome=outcome,
            actor=actor,
            object_type="app_user" if object_id is not None else None,
            object_id=object_id,
            metadata=metadata,
        )
    finally:
        session.close()


if 'db_engine' not in st.session_state:
    st.session_state.db_engine = get_db_engine()


def ensure_google_app_auth():
    auth_config = _load_app_auth_config()
    google_config = _load_gmail_oauth_config()

    if google_config is None or not _native_oidc_configured():
        if not _configured_app_password():
            st.title("Authentication setup required")
            st.error(
                "Google authentication is not configured. Add the native [auth] OIDC "
                "settings plus GOOGLE_OAUTH_REDIRECT_URI "
                "or set APP_PASSWORD as a temporary bootstrap fallback."
            )
            st.stop()
        ensure_app_password()
        st.session_state["current_app_user"] = None
        st.session_state["current_app_user_email"] = "password-user"
        st.session_state["current_app_user_is_admin"] = True
        return

    if not st.user.is_logged_in:
        st.title("Sign in")
        st.write("Use your Google account to access Insurance Doc Intelligence.")
        oauth_error = st.session_state.pop("gmail_oauth_error", None)
        if oauth_error:
            st.error(oauth_error)
        if st.button("Log in with Google", type="primary"):
            st.login()
        st.stop()

    email = str(st.user.get("email") or "").strip().lower()
    name = str(st.user.get("name") or "").strip()
    google_subject = str(st.user.get("sub") or "").strip()
    google_issuer = str(st.user.get("iss") or "").strip()
    if not email or not google_subject or st.user.get("email_verified") is False:
        st.error("Google login did not provide a verified identity.")
        st.stop()

    session = get_session(st.session_state.db_engine)
    try:
        prior_user = None
        if google_subject:
            from core.database import AppUser
            prior_user = session.query(AppUser).filter(
                AppUser.google_subject == google_subject
            ).one_or_none()
        if prior_user is None:
            from core.database import AppUser
            prior_user = session.query(AppUser).filter(AppUser.email == email).one_or_none()
        prior_status = prior_user.status if prior_user is not None else None
        user = get_or_create_login_user(
            session,
            email=email,
            name=name,
            google_subject=google_subject,
            google_issuer=google_issuer,
            config=auth_config,
        )
        st.session_state["current_app_user"] = {
            "id": user.id,
            "email": user.email,
            "name": user.name,
            "role": user.role,
            "status": user.status,
            "google_subject": user.google_subject,
        }
        st.session_state["current_app_user_email"] = user.email
        st.session_state["current_app_user_name"] = user.name or ""
        st.session_state["current_app_user_is_admin"] = is_admin_user(user)
        st.session_state["_gmail_oauth_config"] = google_config
        if not st.session_state.get("_auth_login_recorded"):
            actor = AuditActor(user.id, user.email, user.role)
            _record_auth_audit(
                "auth.login",
                "success" if user.status == "approved" else user.status,
                actor=actor,
                object_id=user.id,
                metadata={
                    "status": user.status,
                    "approval_mode": user.approved_by or "pending",
                    "provider": "google_oidc",
                },
            )
            if (
                prior_status != "approved"
                and user.approved_by in {"ADMIN_EMAILS", "AUTO_APPROVED_DOMAINS"}
            ):
                _record_auth_audit(
                    "user.auto_approved",
                    "success",
                    actor=actor,
                    object_id=user.id,
                    metadata={"approval_mode": user.approved_by, "role": user.role},
                )
            st.session_state["_auth_login_recorded"] = True
        if can_access_app(user):
            return

        st.title("Access pending")
        if user.status == "denied":
            st.error("This Google account is not approved for this app.")
        else:
            st.info(
                "Your login was received and is waiting for admin approval. "
                "Ask an admin to approve your email in Settings."
            )
        st.caption(user.email)
        if st.button("Log out"):
            _record_auth_audit(
                "auth.logout",
                "success",
                actor=current_audit_actor(st.session_state),
                object_id=user.id,
            )
            _clear_login_session()
            if st.user.is_logged_in:
                st.logout()
            st.rerun()
        st.stop()
    finally:
        session.close()

def _query_param_value(name: str) -> str:
    try:
        value = st.query_params.get(name, "")
    except Exception:
        return ""
    if isinstance(value, list):
        return str(value[0] if value else "")
    return str(value or "")


def _clear_query_params() -> None:
    try:
        st.query_params.clear()
    except Exception:
        try:
            st.experimental_set_query_params()
        except Exception:
            pass


def handle_gmail_oauth_callback() -> None:
    code = _query_param_value("code")
    state = _query_param_value("state")
    error = _query_param_value("error")
    if not (code or error):
        return

    session = get_session(st.session_state.db_engine)
    try:
        if error:
            st.session_state["gmail_oauth_error"] = error
            _record_auth_audit("auth.oauth_failed", "failure", metadata={"reason": error})
            _clear_query_params()
            return
        gmail_config = _load_gmail_oauth_config()
        if gmail_config is None:
            st.session_state["gmail_oauth_error"] = (
                "Google OAuth is not configured. Set GOOGLE_OAUTH_REDIRECT_URI and "
                "Google OAuth client secrets in Streamlit Cloud."
            )
            _clear_query_params()
            return
        try:
            oauth_state = consume_oauth_state(
                session,
                state=state,
                purpose=GMAIL_OAUTH_PURPOSE,
            )
            credentials = exchange_code_for_credentials(
                config=gmail_config,
                code=code,
                state=state,
                code_verifier=oauth_state.code_verifier,
                scopes=GMAIL_CONNECT_SCOPES,
            )
            identity = verify_google_identity(credentials, client_id=gmail_config.client_id)
            current_user = st.session_state.get("current_app_user") or {}
            if not current_user.get("id"):
                raise GmailDraftError("Your app login expired. Log in before connecting Gmail.")
            encryption_key = _gmail_token_encryption_key()
            if not encryption_key:
                raise GmailCredentialError(
                    "Gmail token encryption is not configured."
                )
            GmailCredentialService(
                session,
                encryption_key=encryption_key,
                oauth_config=gmail_config,
            ).store_authorization(
                app_user_id=int(current_user["id"]),
                expected_email=str(current_user.get("email") or ""),
                expected_subject=str(st.user.get("sub") or ""),
                credentials_info=credentials,
                identity=identity,
            )
        except GmailDraftError as exc:
            st.session_state["gmail_oauth_error"] = str(exc)
            _record_auth_audit("auth.oauth_failed", "failure", metadata={"reason": str(exc)})
            _clear_query_params()
            return
        except Exception as exc:
            st.session_state["gmail_oauth_error"] = f"Google authorization failed: {exc}"
            _record_auth_audit("auth.oauth_failed", "failure", metadata={"reason": str(exc)})
            _clear_query_params()
            return

        st.session_state["gmail_credentials"] = credentials
        st.session_state["gmail_authorized_email"] = identity["email"]
        st.session_state["gmail_oauth_success"] = True
        st.session_state.pop(f"gmail_connect_url_{current_user['id']}", None)
        current_user = st.session_state.get("current_app_user") or {}
        audit_actor = current_audit_actor(st.session_state)
        _record_auth_audit(
            "gmail.connect",
            "success",
            actor=audit_actor,
            object_id=current_user.get("id"),
            metadata={"provider": "google", "scope": "gmail.compose"},
        )
        if oauth_state.redirect_after:
            st.session_state["nav_request"] = oauth_state.redirect_after
        _clear_query_params()
        st.rerun()
    finally:
        session.close()


ensure_google_app_auth()
handle_gmail_oauth_callback()

_audit_retention_key = f"audit_retention_{__import__('datetime').date.today().isoformat()}"
if not st.session_state.get(_audit_retention_key):
    retention_session = get_session(st.session_state.db_engine)
    try:
        deleted_audit_events = AuditService(retention_session).purge_expired(
            DEFAULT_AUDIT_RETENTION_DAYS
        )
        if deleted_audit_events:
            AuditService(retention_session).record(
                "audit.retention_cleanup",
                category="admin",
                outcome="success",
                actor=current_audit_actor(st.session_state),
                object_type="audit_log",
                object_id="retention",
                metadata={"retention_days": DEFAULT_AUDIT_RETENTION_DAYS},
            )
    finally:
        retention_session.close()
    st.session_state[_audit_retention_key] = True

_telemetry_retention_key = f"telemetry_retention_{__import__('datetime').date.today().isoformat()}"
if not st.session_state.get(_telemetry_retention_key):
    telemetry_retention_session = get_session(st.session_state.db_engine)
    try:
        deleted_telemetry_events = TelemetryService(telemetry_retention_session).purge_old_events(
            DEFAULT_EVENT_RETENTION_DAYS
        )
        if deleted_telemetry_events:
            AuditService(telemetry_retention_session).record(
                "admin.telemetry_retention_cleanup",
                category="admin",
                outcome="success",
                actor=current_audit_actor(st.session_state),
                object_type="telemetry",
                object_id="retention",
                metadata={
                    "retention_days": DEFAULT_EVENT_RETENTION_DAYS,
                    "deleted": deleted_telemetry_events,
                    "source": "auto",
                },
            )
    finally:
        telemetry_retention_session.close()
    st.session_state[_telemetry_retention_key] = True

api_key = st.session_state.get("GEMINI_API_KEY", os.getenv("GEMINI_API_KEY", ""))

if not api_key:
    try:
        if "GEMINI_API_KEY" in st.secrets:
            api_key = st.secrets["GEMINI_API_KEY"]
            st.session_state["GEMINI_API_KEY"] = api_key
    except:
        pass

@st.dialog("⚙️ Application Settings")
def settings_modal():
    if not st.session_state.get("current_app_user_is_admin"):
        st.error("Admin access is required for Settings.")
        return
    admin_session = get_session(st.session_state.db_engine)
    telemetry = TelemetryService(admin_session)
    try:
        current_admin_email = st.session_state.get("current_app_user_email", "")
        render_user_approval_section(admin_session, admin_email=current_admin_email)

        st.divider()
        st.write("Configure your application settings below.")
        current_key = st.session_state.get("GEMINI_API_KEY", "")
        new_key = st.text_input("Gemini API Key", value=current_key if current_key else "", type="password", help="Enter your Google Gemini API Key for policy extraction.")

        if st.button("Save & Refresh", width='stretch', type="primary"):
            if new_key:
                st.session_state["GEMINI_API_KEY"] = new_key
                AuditService(admin_session).record(
                    "admin.api_key_updated",
                    category="admin",
                    outcome="success",
                    actor=current_audit_actor(st.session_state),
                    object_type="setting",
                    object_id="gemini_api_key",
                )
                st.success("Settings saved successfully!")
                st.rerun()
            else:
                st.warning("Please enter a valid key.")

        st.divider()
        st.markdown("##### 📊 Usage Management")
        if st.button("Reset Daily Usage Meter", width='stretch', type="secondary"):
            usage_svc = UsageService(admin_session)
            success, msg = usage_svc.clear_usage()
            AuditService(admin_session).record(
                "admin.usage_reset",
                category="admin",
                outcome="success" if success else "failure",
                actor=current_audit_actor(st.session_state),
                object_type="usage_meter",
                object_id="daily",
            )
            telemetry.record_event(
                "admin_usage_reset",
                category="admin",
                status="success" if success else "failure",
                metadata={"message": msg},
            )
            log_event(
                "admin_usage_reset",
                status="success" if success else "failure",
                message=msg,
            )
            if success:
                st.success("Usage meter reset successfully!")
                st.rerun()
            else:
                st.error(f"Error: {msg}")

        if st.button(
            f"Clear telemetry events older than {DEFAULT_EVENT_RETENTION_DAYS} days",
            width='stretch',
            type="secondary",
        ):
            deleted = telemetry.purge_old_events(DEFAULT_EVENT_RETENTION_DAYS)
            AuditService(admin_session).record(
                "admin.telemetry_cleanup",
                category="admin",
                outcome="success",
                actor=current_audit_actor(st.session_state),
                object_type="telemetry",
                object_id="retention",
                metadata={"retention_days": DEFAULT_EVENT_RETENTION_DAYS},
            )
            telemetry.record_event(
                "admin_telemetry_retention_cleanup",
                category="admin",
                status="success",
                count_value=deleted,
                metadata={"retention_days": DEFAULT_EVENT_RETENTION_DAYS},
            )
            log_event(
                "admin_telemetry_retention_cleanup",
                status="success",
                metadata={"deleted": deleted, "retention_days": DEFAULT_EVENT_RETENTION_DAYS},
            )
            st.success(f"Deleted {deleted} old telemetry events.")
            st.rerun()

        if st.button(
            f"Clear audit events older than {DEFAULT_AUDIT_RETENTION_DAYS} days",
            width="stretch",
            type="secondary",
        ):
            audit_service = AuditService(admin_session)
            deleted = audit_service.purge_expired(DEFAULT_AUDIT_RETENTION_DAYS)
            audit_service.record(
                "audit.retention_cleanup",
                category="admin",
                outcome="success",
                actor=current_audit_actor(st.session_state),
                object_type="audit_log",
                object_id="retention",
                metadata={"retention_days": DEFAULT_AUDIT_RETENTION_DAYS},
            )
            st.success(f"Deleted {deleted} expired audit events.")
            st.rerun()

        st.divider()
        st.markdown("##### Local backup and restore")
        render_unified_backup_section(telemetry=telemetry)
    finally:
        admin_session.close()

with st.sidebar:
    if os.path.exists("assets/logo.png"):
        st.image("assets/logo.png", width=150)
    else:
        st.markdown(
            f'<div class="brand-header"><h3>Truckers National</h3>'
            f'<p style="color: #666; font-size: 0.8rem;">{APP_DISPLAY_TAGLINE}</p></div>',
            unsafe_allow_html=True,
        )
    
    is_current_admin = bool(st.session_state.get("current_app_user_is_admin"))
    MENU_OPTIONS = ["Dashboard", "Process Policies", "Database", "Create COI"]
    MENU_ICONS = ["house-fill", "cloud-arrow-up-fill", "database-fill", "file-earmark-pdf-fill"]
    if is_current_admin:
        MENU_OPTIONS.extend(["Telemetry", "Audit Log"])
        MENU_ICONS.extend(["bar-chart-line-fill", "journal-text"])
    manual_nav = None
    if st.session_state.get("nav_request"):
        req = st.session_state.pop("nav_request", None)
        if req in MENU_OPTIONS:
            manual_nav = MENU_OPTIONS.index(req)

    selected = option_menu(
        menu_title=None,
        options=MENU_OPTIONS,
        icons=MENU_ICONS,
        menu_icon="cast",
        default_index=0,
        manual_select=manual_nav,
        key="sidebar_nav_menu",
        styles={
            "container": {"padding": "0!important", "background-color": "#fff", "border-radius": "0"},
            "icon": {"color": "#005AA9", "font-size": "18px"}, 
            "nav-link": {
                "font-size": "15px", 
                "text-align": "left", 
                "margin": "5px 0px", 
                "padding": "10px 15px",
                "color": "#444",
                "font-weight": "500",
                "border-radius": "8px"
            },
            "nav-link-selected": {
                "background-color": "#E6F4FF", 
                "color": "#005AA9",
                "font-weight": "600",
                "border-left": "4px solid #005AA9"
            },
        }
    )
    
    st.spacer = st.empty()
    st.markdown("<br>" * 10, unsafe_allow_html=True) 
    
    st.divider()
    if st.button("⚙️ Settings", width='stretch'):
        settings_modal()
    
    user_email = st.session_state.get("current_app_user_email")
    if user_email:
        st.caption(f"Signed in as {user_email}")
    render_gmail_sidebar_section()
    if st.button("Log out", width="stretch"):
        _record_auth_audit(
            "auth.logout",
            "success",
            actor=current_audit_actor(st.session_state),
            object_id=(st.session_state.get("current_app_user") or {}).get("id"),
        )
        _clear_login_session()
        if _native_oidc_configured() and st.user.is_logged_in:
            st.logout()
        st.rerun()

    if api_key:
        st.success("API Active", icon="✅")

        try:
            from core.services import UsageService
            from zoneinfo import ZoneInfo

            ET = ZoneInfo("America/New_York")
            usage_service = UsageService(get_session(st.session_state.db_engine))
            daily_spend = usage_service.get_daily_usage()
            calls_today = usage_service.get_todays_call_count()
            in_tok, out_tok = usage_service.get_todays_token_stats()
            budget_limit = DEFAULT_DAILY_BUDGET
            progress = min(daily_spend / budget_limit, 1.0) if budget_limit else 0.0

            st.markdown("---")
            st.caption("USAGE TODAY · ET")

            c1, c2 = st.columns(2)
            c1.metric("Spend", f"${daily_spend:.4f}")
            c2.metric("Calls", f"{calls_today}")

            st.progress(progress, text=f"${daily_spend:.4f} / ${budget_limit:.2f}")
            if daily_spend >= budget_limit:
                st.error("Daily limit reached")

            st.caption(f"Tokens — in: {in_tok:,} · out: {out_tok:,}")

            recent_logs = usage_service.get_recent_usage(limit=5)
            if recent_logs:
                with st.expander("Recent activity", expanded=False):
                    for log in recent_logs:
                        ts_et = log.timestamp.replace(tzinfo=ZoneInfo("UTC")).astimezone(ET)
                        model = (log.model_name or "").replace("gemini-", "")
                        st.caption(
                            f"{ts_et.strftime('%b %d %H:%M')} · {log.request_type} · "
                            f"{model} · ${log.cost:.5f}"
                        )

        except Exception as e:
            st.error(f"Usage Error: {e}")
    else:
        st.warning("API Missing", icon="⚠️")

if selected == "Dashboard":
    page_dashboard()
elif selected == "Process Policies":
    page_process_policies(api_key)
elif selected == "Database":
    page_database()
elif selected == "Create COI":
    page_create_coi()
elif selected == "Telemetry":
    page_telemetry()
elif selected == "Audit Log":
    page_audit_log()
