//! Auth routes: local password + Google OIDC (Python `web.routes.auth`).
//!
//! Gmail consent-on-login and auth audit events remain deferred.

use axum::body::Bytes;
use axum::extract::{Query, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::{get, post};
use axum::Router;
use minijinja::context;
use serde::Deserialize;
use tni_core::GoogleLoginError;

use crate::middleware::security::{form_field, LOGIN_CSRF_COOKIE};
use crate::security::cookies::{
    clear_auth_attempt_cookie, clear_login_csrf_cookie, clear_session_cookie, cookie_value,
    set_auth_attempt_cookie, set_login_csrf_cookie, set_session_cookie, AUTH_ATTEMPT_COOKIE,
};
use crate::security::google_oidc::{
    build_google_authorization_url, GoogleOidcConfig,
};
use crate::security::return_to::safe_return_target;
use crate::sessions::{constant_time_eq, token_urlsafe, ResolvedSession};
use crate::AppState;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/", get(sign_in))
        .route("/auth/login", get(google_login))
        .route("/auth/callback", get(google_callback))
        .route("/auth/local-login", post(local_login))
        .route("/auth/logout", post(logout))
}

#[derive(Debug, Default, Deserialize)]
struct SignInQuery {
    next: Option<String>,
    error: Option<String>,
    reauth: Option<String>,
}

async fn sign_in(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<SignInQuery>,
) -> Response {
    let settings = &state.runtime.settings;
    let reauthenticating = params.reauth.as_deref() == Some("1");
    if !reauthenticating {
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
                google_enabled => settings.google_login_enabled(),
                error => params.error.clone().unwrap_or_default(),
                reauth => reauthenticating,
                asset_version => settings.asset_version.clone(),
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));

    let mut response = Html(html).into_response();
    set_login_csrf_cookie(&mut response, &csrf_token, settings);
    response
}

#[derive(Debug, Default, Deserialize)]
struct GoogleLoginQuery {
    next: Option<String>,
    reauth: Option<String>,
}

async fn google_login(State(state): State<AppState>, Query(params): Query<GoogleLoginQuery>) -> Response {
    let settings = &state.runtime.settings;
    let Some(config) = GoogleOidcConfig::from_settings(settings) else {
        return Redirect::to("/?error=google_unavailable").into_response();
    };
    let attempt = match state
        .auth_attempts
        .create(
            &state.runtime,
            safe_return_target(params.next.as_deref(), "/dashboard"),
        )
        .await
    {
        Ok(attempt) => attempt,
        Err(_) => return Redirect::to("/?error=google_unavailable").into_response(),
    };
    let url = build_google_authorization_url(
        &config,
        &attempt.state,
        &attempt.code_challenge,
        &attempt.nonce,
        params.reauth.as_deref() == Some("1"),
    );
    let mut response = Redirect::to(&url).into_response();
    *response.status_mut() = StatusCode::FOUND;
    set_auth_attempt_cookie(&mut response, &attempt.browser_binding, settings);
    response
}

#[derive(Debug, Default, Deserialize)]
struct GoogleCallbackQuery {
    code: Option<String>,
    state: Option<String>,
    error: Option<String>,
}

async fn google_callback(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<GoogleCallbackQuery>,
) -> Response {
    let settings = &state.runtime.settings;
    let binding = cookie_value(&headers, AUTH_ATTEMPT_COOKIE).map(str::to_string);
    if params.error.is_some() || params.code.as_deref().unwrap_or("").is_empty() {
        return auth_error(
            &state,
            StatusCode::BAD_REQUEST,
            "Google sign-in was not completed. Start a new sign-in attempt.",
            settings,
        );
    }
    let Some(state_value) = params.state.as_deref() else {
        return auth_error(
            &state,
            StatusCode::BAD_REQUEST,
            "This sign-in attempt is invalid or expired. Start again.",
            settings,
        );
    };
    let attempt = match state
        .auth_attempts
        .consume(&state.runtime, state_value, binding.as_deref())
        .await
    {
        Ok(Some(attempt)) => attempt,
        Ok(None) | Err(_) => {
            return auth_error(
                &state,
                StatusCode::BAD_REQUEST,
                "This sign-in attempt is invalid or expired. Start again.",
                settings,
            );
        }
    };
    let Some(config) = GoogleOidcConfig::from_settings(settings) else {
        return auth_error(
            &state,
            StatusCode::BAD_REQUEST,
            "Google sign-in could not be verified. Start a new attempt.",
            settings,
        );
    };

    let identity = match state
        .google_exchanger
        .exchange(
            &config,
            params.code.as_deref().unwrap_or(""),
            &attempt.code_verifier,
            &attempt.nonce,
        )
        .await
    {
        Ok(identity) => identity,
        Err(_) => {
            return auth_error(
                &state,
                StatusCode::BAD_REQUEST,
                "Google sign-in could not be verified. Start a new attempt.",
                settings,
            );
        }
    };

    if settings.require_google_auth_time && identity.authenticated_at.is_none() {
        return auth_error(
            &state,
            StatusCode::FORBIDDEN,
            "Google did not report when you signed in, so this action cannot confirm a recent sign-in. Ask an administrator to enable Session age claims for the Google OAuth app.",
            settings,
        );
    }

    let users = match state.runtime.app_users() {
        Ok(users) => users,
        Err(_) => {
            return auth_error(
                &state,
                StatusCode::BAD_REQUEST,
                "Google sign-in could not be verified. Start a new attempt.",
                settings,
            );
        }
    };

    let resolution = match users
        .resolve_google_login(
            &identity.email,
            &identity.name,
            &identity.subject,
            &identity.issuer,
            &settings.admin_emails,
            &settings.auto_approved_domains,
        )
        .await
    {
        Ok(resolution) => resolution,
        Err(GoogleLoginError::SubjectMismatch) => {
            return auth_error(
                &state,
                StatusCode::FORBIDDEN,
                "This email address is already linked to a different Google account. Ask an administrator to review the account before signing in.",
                settings,
            );
        }
        Err(_) => {
            return auth_error(
                &state,
                StatusCode::BAD_REQUEST,
                "Google sign-in could not be verified. Start a new attempt.",
                settings,
            );
        }
    };

    if resolution.status == "approved" {
        let created = match state
            .sessions
            .create_for_user(
                &state.runtime,
                resolution.user_id,
                resolution.email.clone(),
                resolution.role.clone(),
            )
            .await
        {
            Ok(created) => created,
            Err(_) => {
                return auth_error(
                    &state,
                    StatusCode::BAD_REQUEST,
                    "Google sign-in could not be verified. Start a new attempt.",
                    settings,
                );
            }
        };
        let mut response = Redirect::to(&attempt.return_to).into_response();
        *response.status_mut() = StatusCode::SEE_OTHER;
        set_session_cookie(&mut response, &created.raw_token, settings);
        clear_auth_attempt_cookie(&mut response, settings);
        return response;
    }

    let template = if resolution.status == "denied" {
        "auth/denied.html"
    } else {
        "auth/pending.html"
    };
    let status = if resolution.status == "denied" {
        StatusCode::FORBIDDEN
    } else {
        StatusCode::ACCEPTED
    };
    let html = state
        .templates
        .render(
            template,
            context! {
                email => resolution.email.clone(),
                asset_version => settings.asset_version.clone(),
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));
    let mut response = Html(html).into_response();
    *response.status_mut() = status;
    clear_auth_attempt_cookie(&mut response, settings);
    response
}

fn auth_error(
    state: &AppState,
    status: StatusCode,
    message: &str,
    settings: &tni_core::WebSettings,
) -> Response {
    let html = state
        .templates
        .render(
            "auth/error.html",
            context! {
                message => message,
                asset_version => settings.asset_version.clone(),
            },
        )
        .unwrap_or_else(|_| message.to_string());
    let mut response = Html(html).into_response();
    *response.status_mut() = status;
    clear_auth_attempt_cookie(&mut response, settings);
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
        let _ = state.sessions.revoke(&state.runtime, token).await;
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
