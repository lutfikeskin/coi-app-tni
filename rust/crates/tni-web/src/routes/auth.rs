//! Local auth routes mirroring Python `web.routes.auth` for the smoke path.
//! Google OIDC remains deferred to the Python process.

use axum::body::Bytes;
use axum::extract::{Query, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::{get, post};
use axum::Router;
use minijinja::context;
use serde::Deserialize;

use crate::middleware::security::{form_field, LOGIN_CSRF_COOKIE};
use crate::security::cookies::{
    clear_login_csrf_cookie, clear_session_cookie, cookie_value, set_login_csrf_cookie,
    set_session_cookie,
};
use crate::security::return_to::safe_return_target;
use crate::sessions::{constant_time_eq, token_urlsafe, ResolvedSession};
use crate::AppState;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/", get(sign_in))
        .route("/auth/local-login", post(local_login))
        .route("/auth/logout", post(logout))
}

#[derive(Debug, Default, Deserialize)]
struct SignInQuery {
    next: Option<String>,
    error: Option<String>,
}

async fn sign_in(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<SignInQuery>,
) -> Response {
    let settings = &state.runtime.settings;
    if let Some(session_token) = cookie_value(&headers, settings.session_cookie_name()) {
        if state
            .sessions
            .resolve(&state.runtime, session_token, true)
            .await
            .is_some()
        {
            return Redirect::to(&safe_return_target(params.next.as_deref(), "/dashboard"))
                .into_response();
        }
    }

    let csrf_token = cookie_value(&headers, LOGIN_CSRF_COOKIE)
        .map(str::to_string)
        .unwrap_or_else(token_urlsafe);
    let html = state
        .templates
        .render(
            "auth/sign_in.html",
            context! {
                csrf_token => csrf_token.clone(),
                next_target => safe_return_target(params.next.as_deref(), "/dashboard"),
                local_login_enabled => settings.local_login_enabled(),
                error => params.error.clone().unwrap_or_default(),
                asset_version => settings.asset_version.clone(),
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));

    let mut response = Html(html).into_response();
    set_login_csrf_cookie(&mut response, &csrf_token, settings);
    response
}

async fn local_login(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let settings = &state.runtime.settings;
    if !settings.local_login_enabled() {
        return Redirect::to("/?error=invalid_login").into_response();
    }

    let supplied_csrf = form_field(&body, "_csrf").unwrap_or_default();
    let cookie_csrf = cookie_value(&headers, LOGIN_CSRF_COOKIE).unwrap_or("");
    let supplied_password = form_field(&body, "password").unwrap_or_default();
    let next_target = safe_return_target(form_field(&body, "next").as_deref(), "/dashboard");

    if cookie_csrf.is_empty()
        || !constant_time_eq(cookie_csrf.as_bytes(), supplied_csrf.as_bytes())
    {
        return Redirect::to("/?error=invalid_login").into_response();
    }
    if !constant_time_eq(
        settings.local_password.as_bytes(),
        supplied_password.as_bytes(),
    ) {
        return Redirect::to("/?error=invalid_login").into_response();
    }

    let created = match state
        .sessions
        .create_for_local_login(&state.runtime, &settings.local_admin_email)
        .await
    {
        Ok(created) => created,
        Err(_) => return Redirect::to("/?error=invalid_login").into_response(),
    };

    let mut response = Redirect::to(&next_target).into_response();
    *response.status_mut() = StatusCode::SEE_OTHER;
    set_session_cookie(&mut response, &created.raw_token, settings);
    clear_login_csrf_cookie(&mut response, settings);
    response
}

async fn logout(State(state): State<AppState>, headers: HeaderMap) -> Response {
    let settings = &state.runtime.settings;
    if let Some(token) = cookie_value(&headers, settings.session_cookie_name()) {
        state.sessions.revoke(&state.runtime, token).await;
    }
    let mut response = Redirect::to("/").into_response();
    *response.status_mut() = StatusCode::SEE_OTHER;
    clear_session_cookie(&mut response, settings);
    response.headers_mut().insert(
        "clear-site-data",
        header::HeaderValue::from_static("\"cache\""),
    );
    response
}

pub async fn require_session(headers: &HeaderMap, state: &AppState) -> Option<ResolvedSession> {
    let token = cookie_value(headers, state.runtime.settings.session_cookie_name())?;
    state.sessions.resolve(&state.runtime, token, true).await
}
