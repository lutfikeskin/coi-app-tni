//! Google OpenID Connect authorization-code helpers.
//!
//! Real HTTP exchange is injectable so unit tests never call Google. Gmail scopes
//! during login remain deferred (still Python-owned).

use std::sync::Arc;

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use chrono::{DateTime, Utc};
use rand::RngCore;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use tni_core::WebSettings;

pub const GOOGLE_AUTHORIZATION_ENDPOINT: &str = "https://accounts.google.com/o/oauth2/v2/auth";
pub const GOOGLE_TOKEN_ENDPOINT: &str = "https://oauth2.googleapis.com/token";
pub const GOOGLE_JWKS_ENDPOINT: &str = "https://www.googleapis.com/oauth2/v3/certs";
pub const LOGIN_SCOPES: &str = "openid email profile";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GoogleIdentity {
    pub email: String,
    pub name: String,
    pub subject: String,
    pub issuer: String,
    pub authenticated_at: Option<DateTime<Utc>>,
}

#[derive(Debug, Clone)]
pub struct GoogleOidcConfig {
    pub client_id: String,
    pub client_secret: String,
    pub redirect_uri: String,
}

impl GoogleOidcConfig {
    pub fn from_settings(settings: &WebSettings) -> Option<Self> {
        if settings.google_client_id.is_empty()
            || settings.google_client_secret.is_empty()
            || settings.google_redirect_uri.is_empty()
        {
            return None;
        }
        Some(Self {
            client_id: settings.google_client_id.clone(),
            client_secret: settings.google_client_secret.clone(),
            redirect_uri: settings.google_redirect_uri.clone(),
        })
    }
}

pub fn build_google_authorization_url(
    config: &GoogleOidcConfig,
    state: &str,
    code_challenge: &str,
    nonce: &str,
    request_auth_time: bool,
) -> String {
    let mut pairs: Vec<(String, String)> = vec![
        ("client_id".into(), config.client_id.clone()),
        ("redirect_uri".into(), config.redirect_uri.clone()),
        ("response_type".into(), "code".into()),
        ("scope".into(), LOGIN_SCOPES.into()),
        ("state".into(), state.into()),
        ("nonce".into(), nonce.into()),
        ("code_challenge".into(), code_challenge.into()),
        ("code_challenge_method".into(), "S256".into()),
        ("prompt".into(), "select_account".into()),
    ];
    if request_auth_time {
        pairs.push((
            "claims".into(),
            "{\"id_token\":{\"auth_time\":{\"essential\":true}}}".into(),
        ));
    }
    let query = url::form_urlencoded::Serializer::new(String::new())
        .extend_pairs(pairs)
        .finish();
    format!("{GOOGLE_AUTHORIZATION_ENDPOINT}?{query}")
}

pub fn pkce_challenge(verifier: &str) -> String {
    let digest = Sha256::digest(verifier.as_bytes());
    URL_SAFE_NO_PAD.encode(digest)
}

pub fn new_pkce_verifier() -> String {
    let mut bytes = [0u8; 32];
    rand::rng().fill_bytes(&mut bytes);
    URL_SAFE_NO_PAD.encode(bytes)
}

#[derive(Clone)]
pub enum GoogleTokenExchanger {
    Http(Arc<HttpGoogleTokenExchanger>),
    Fake(FakeGoogleTokenExchanger),
}

impl GoogleTokenExchanger {
    pub fn http() -> Self {
        Self::Http(Arc::new(HttpGoogleTokenExchanger::new()))
    }

    pub async fn exchange(
        &self,
        config: &GoogleOidcConfig,
        code: &str,
        code_verifier: &str,
        nonce: &str,
    ) -> Result<GoogleIdentity, String> {
        match self {
            Self::Http(inner) => inner.exchange(config, code, code_verifier, nonce).await,
            Self::Fake(inner) => inner.exchange(config, code, code_verifier, nonce).await,
        }
    }
}

pub struct HttpGoogleTokenExchanger {
    client: reqwest::Client,
}

impl HttpGoogleTokenExchanger {
    pub fn new() -> Self {
        Self {
            client: reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(10))
                .build()
                .expect("reqwest client"),
        }
    }

    pub async fn exchange(
        &self,
        config: &GoogleOidcConfig,
        code: &str,
        code_verifier: &str,
        nonce: &str,
    ) -> Result<GoogleIdentity, String> {
        let response = self
            .client
            .post(GOOGLE_TOKEN_ENDPOINT)
            .form(&[
                ("code", code),
                ("client_id", config.client_id.as_str()),
                ("client_secret", config.client_secret.as_str()),
                ("redirect_uri", config.redirect_uri.as_str()),
                ("grant_type", "authorization_code"),
                ("code_verifier", code_verifier),
            ])
            .send()
            .await
            .map_err(|err| err.to_string())?;
        if !response.status().is_success() {
            return Err(format!("Google token endpoint returned {}", response.status()));
        }
        let token: TokenResponse = response.json().await.map_err(|err| err.to_string())?;
        let id_token = token
            .id_token
            .filter(|v| !v.is_empty())
            .ok_or_else(|| "Google did not return an identity token.".to_string())?;
        validate_id_token_claims(&id_token, config, nonce)
    }
}

#[derive(Debug, Deserialize)]
struct TokenResponse {
    id_token: Option<String>,
}

#[derive(Debug, Deserialize)]
struct IdTokenClaims {
    iss: String,
    aud: serde_json::Value,
    sub: String,
    email: String,
    email_verified: bool,
    name: Option<String>,
    nonce: Option<String>,
    auth_time: Option<i64>,
}

fn validate_id_token_claims(
    id_token: &str,
    config: &GoogleOidcConfig,
    expected_nonce: &str,
) -> Result<GoogleIdentity, String> {
    let parts: Vec<&str> = id_token.split('.').collect();
    if parts.len() < 2 {
        return Err("Google identity token is malformed.".into());
    }
    let payload_bytes = URL_SAFE_NO_PAD
        .decode(parts[1])
        .map_err(|err| err.to_string())?;
    let claims: IdTokenClaims =
        serde_json::from_slice(&payload_bytes).map_err(|err| err.to_string())?;
    let issuers = ["https://accounts.google.com", "accounts.google.com"];
    if !issuers.contains(&claims.iss.as_str()) {
        return Err("Google identity issuer is invalid.".into());
    }
    let aud_ok = match &claims.aud {
        serde_json::Value::String(s) => s == &config.client_id,
        serde_json::Value::Array(items) => items.iter().any(|v| v.as_str() == Some(config.client_id.as_str())),
        _ => false,
    };
    if !aud_ok {
        return Err("Google identity audience is invalid.".into());
    }
    if !claims.email_verified {
        return Err("Google email is not verified.".into());
    }
    if claims.nonce.as_deref() != Some(expected_nonce) {
        return Err("Google identity nonce mismatch.".into());
    }
    let authenticated_at = claims
        .auth_time
        .and_then(|ts| DateTime::from_timestamp(ts, 0));
    Ok(GoogleIdentity {
        email: claims.email,
        name: claims.name.unwrap_or_default(),
        subject: claims.sub,
        issuer: claims.iss,
        authenticated_at,
    })
}

#[derive(Clone, Default)]
pub struct FakeGoogleTokenExchanger {
    pub identity: Option<GoogleIdentity>,
    pub error: Option<String>,
}

impl FakeGoogleTokenExchanger {
    pub async fn exchange(
        &self,
        _config: &GoogleOidcConfig,
        _code: &str,
        _code_verifier: &str,
        _nonce: &str,
    ) -> Result<GoogleIdentity, String> {
        if let Some(err) = &self.error {
            return Err(err.clone());
        }
        self.identity
            .clone()
            .ok_or_else(|| "fake google exchanger has no identity".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn authorization_url_contains_pkce_and_state() {
        let config = GoogleOidcConfig {
            client_id: "cid".into(),
            client_secret: "sec".into(),
            redirect_uri: "http://127.0.0.1:8081/auth/callback".into(),
        };
        let url = build_google_authorization_url(&config, "state-1", "challenge", "nonce-1", true);
        assert!(url.contains("accounts.google.com"));
        assert!(url.contains("code_challenge=challenge"));
        assert!(url.contains("state=state-1"));
        assert!(url.contains("nonce=nonce-1"));
        assert!(url.contains("claims="));
    }

    #[test]
    fn validates_unsigned_payload_claims_for_tests() {
        // header.payload.sig with minimal payload
        use base64::engine::general_purpose::URL_SAFE_NO_PAD;
        let header = URL_SAFE_NO_PAD.encode(br#"{"alg":"none"}"#);
        let payload = URL_SAFE_NO_PAD.encode(
            br#"{"iss":"https://accounts.google.com","aud":"cid","sub":"sub-1","email":"a@b.c","email_verified":true,"nonce":"n1","name":"Ada"}"#,
        );
        let token = format!("{header}.{payload}.x");
        let config = GoogleOidcConfig {
            client_id: "cid".into(),
            client_secret: "sec".into(),
            redirect_uri: "http://localhost/callback".into(),
        };
        let identity = validate_id_token_claims(&token, &config, "n1").unwrap();
        assert_eq!(identity.email, "a@b.c");
        assert_eq!(identity.subject, "sub-1");
    }
}
