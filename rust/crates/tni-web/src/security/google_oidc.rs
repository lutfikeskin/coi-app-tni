//! Google OpenID Connect authorization-code helpers.
//!
//! ID tokens are verified with RS256 against a JWKS document (live Google certs
//! in production; injectable fixture keys in tests). The Fake exchanger bypasses
//! network/JWKS for route-level session tests. Gmail scopes during login remain
//! deferred (Python-owned).

use std::sync::Arc;

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use chrono::{DateTime, Utc};
use jsonwebtoken::{decode, decode_header, Algorithm, DecodingKey, Validation};
use rand::RngCore;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use tni_core::WebSettings;

pub const GOOGLE_AUTHORIZATION_ENDPOINT: &str = "https://accounts.google.com/o/oauth2/v2/auth";
pub const GOOGLE_TOKEN_ENDPOINT: &str = "https://oauth2.googleapis.com/token";
pub const GOOGLE_JWKS_ENDPOINT: &str = "https://www.googleapis.com/oauth2/v3/certs";
pub const LOGIN_SCOPES: &str = "openid email profile";
const GOOGLE_ISSUERS: &[&str] = &["https://accounts.google.com", "accounts.google.com"];
const CLAIM_LEEWAY_SECS: u64 = 60;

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

#[derive(Debug, Clone, Deserialize)]
pub struct JwksDocument {
    pub keys: Vec<JwkRsa>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct JwkRsa {
    pub kty: String,
    pub kid: Option<String>,
    pub n: String,
    pub e: String,
    pub alg: Option<String>,
    #[serde(rename = "use")]
    pub use_: Option<String>,
}

#[derive(Clone)]
pub enum JwksSource {
    Http(Arc<reqwest::Client>),
    Fixed(Arc<JwksDocument>),
}

impl JwksSource {
    pub fn http_client(client: reqwest::Client) -> Self {
        Self::Http(Arc::new(client))
    }

    pub fn fixed_json(json: &str) -> Result<Self, String> {
        let doc: JwksDocument = serde_json::from_str(json).map_err(|err| err.to_string())?;
        if doc.keys.is_empty() {
            return Err("JWKS document has no keys.".into());
        }
        Ok(Self::Fixed(Arc::new(doc)))
    }

    pub async fn load(&self) -> Result<JwksDocument, String> {
        match self {
            Self::Fixed(doc) => Ok((**doc).clone()),
            Self::Http(client) => {
                let response = client
                    .get(GOOGLE_JWKS_ENDPOINT)
                    .send()
                    .await
                    .map_err(|err| err.to_string())?;
                if !response.status().is_success() {
                    return Err(format!("Google JWKS endpoint returned {}", response.status()));
                }
                response
                    .json::<JwksDocument>()
                    .await
                    .map_err(|err| err.to_string())
            }
        }
    }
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

    pub fn http_with_jwks(jwks: JwksSource) -> Self {
        Self::Http(Arc::new(HttpGoogleTokenExchanger::with_jwks(jwks)))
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
    jwks: JwksSource,
}

impl HttpGoogleTokenExchanger {
    pub fn new() -> Self {
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(10))
            .build()
            .expect("reqwest client");
        Self {
            jwks: JwksSource::http_client(client.clone()),
            client,
        }
    }

    pub fn with_jwks(jwks: JwksSource) -> Self {
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(10))
            .build()
            .expect("reqwest client");
        Self { client, jwks }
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
        let jwks = self.jwks.load().await?;
        verify_id_token(&id_token, config, nonce, &jwks)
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
    exp: Option<i64>,
    iat: Option<i64>,
}

/// Verify RS256 signature against JWKS, then validate OIDC claims. Fail closed.
pub fn verify_id_token(
    id_token: &str,
    config: &GoogleOidcConfig,
    expected_nonce: &str,
    jwks: &JwksDocument,
) -> Result<GoogleIdentity, String> {
    let header = decode_header(id_token).map_err(|err| format!("ID token header invalid: {err}"))?;
    if header.alg != Algorithm::RS256 {
        return Err(format!(
            "Google identity token algorithm {:?} is not RS256.",
            header.alg
        ));
    }
    let key = select_decoding_key(jwks, header.kid.as_deref())?;

    let mut validation = Validation::new(Algorithm::RS256);
    validation.set_audience(&[config.client_id.clone()]);
    validation.set_issuer(GOOGLE_ISSUERS);
    validation.leeway = CLAIM_LEEWAY_SECS;
    validation.validate_exp = true;
    validation.set_required_spec_claims(&["exp", "iss", "aud", "sub"]);

    let token_data = decode::<IdTokenClaims>(id_token, &key, &validation)
        .map_err(|err| format!("Google identity token signature or claims invalid: {err}"))?;
    let claims = token_data.claims;

    if !GOOGLE_ISSUERS.contains(&claims.iss.as_str()) {
        return Err("Google identity issuer is invalid.".into());
    }
    let aud_ok = match &claims.aud {
        serde_json::Value::String(s) => s == &config.client_id,
        serde_json::Value::Array(items) => items
            .iter()
            .any(|v| v.as_str() == Some(config.client_id.as_str())),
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
    let _ = (claims.exp, claims.iat);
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

fn select_decoding_key(jwks: &JwksDocument, kid: Option<&str>) -> Result<DecodingKey, String> {
    if jwks.keys.is_empty() {
        return Err("JWKS document has no keys.".into());
    }
    let candidates: Vec<&JwkRsa> = if let Some(kid) = kid {
        let matched: Vec<_> = jwks
            .keys
            .iter()
            .filter(|k| k.kid.as_deref() == Some(kid))
            .collect();
        if matched.is_empty() {
            return Err(format!("JWKS has no key for kid {kid}."));
        }
        matched
    } else {
        jwks.keys.iter().collect()
    };

    let mut last_err = String::from("no usable RSA key in JWKS");
    for jwk in candidates {
        if jwk.kty != "RSA" {
            last_err = format!("JWKS key kty={} is not RSA", jwk.kty);
            continue;
        }
        if let Some(alg) = jwk.alg.as_deref() {
            if alg != "RS256" {
                last_err = format!("JWKS key alg={alg} is not RS256");
                continue;
            }
        }
        match DecodingKey::from_rsa_components(&jwk.n, &jwk.e) {
            Ok(key) => return Ok(key),
            Err(err) => last_err = format!("JWKS RSA components invalid: {err}"),
        }
    }
    Err(last_err)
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
    use jsonwebtoken::{encode, EncodingKey, Header};

    const TEST_PRIV_PEM: &str = r#"
-----BEGIN PRIVATE KEY-----
MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQCqQU4yha0Wzh9S
jd14932szAmtGSx4Z2bznrBqVH7KhKBHx1Zv12urjR40qjei7RGRAoWAKsr4L8O/
T69KvmHdacZCgeN2JnFpDqDrHNTj4nzUua18HlsqkUTp4j+6j7GQ+wEZOwPCFJvH
C16Obs2B7wQgaa8pgjfxoiK8nODfr/H9/JtjWd02A0xu79m0csivaAsS8lFKkHxR
j6lfgdztOUGQNTIjjqvSikB6g26r7JCZbzEKJPShRn9fvDc4RfVMG50wGUb9Kyus
Jm5rr0DGmkpcDQFPdzCkfUPEMtFosaUNGLQBRUWMqnnDLYXo9H5s6AYzgL2j5yx0
si+52FtHAgMBAAECggEABIvfVhXuFA5SQCMoc86M99xawDzak24UVP3ecVsc0oot
jqJ3WJip/xuWbhHtyL5kcxVcNZqu7y5DWIHD89XXF4M+vpbpA+KfQBz98hI1oyP+
4tAA9AVfuGiOHmHbremggqH807BgBbR22DuTbzcJP/TUfqhq7UuqgnEOOIV/s4z4
sM6ORdgk362gnjKLL2HrVUfHKDzgsjNnuDNMJieyIOIHljW6Boe+OSy/3e04pHff
eQUd5TzAK5slqU+dGtsOhpfAQqo3X/GS4Je3IZ8y40FiOQKkAKw0mVozs19VA3aZ
kjQCdEh6BLELkAcVqksULu2/64d5iK/+9xxpwykpeQKBgQDZU+x9vq7XrQqzMeXU
n4daAfM8mt8fKS5CCWgcNmfLT4icAv70QSaOCTQ4wDVtE4Hm/rhEhap7qxUbqYWA
lCnTFq+9EYMOrCqy3EY6ljGZOMbQ0qHXBaN2jA4l70AH7MASqAj4ocpY2LV2lEX7
jGvSc9k7XozIcs3jMrX8ZciybwKBgQDIjQwIW5J6wa3g91ZB8ghZIwzNO0HxOh1h
rlh40XQSS5Qu5hzw+eLbmzZ1us/aY4JoyPVycWI0D1TKgTYsUg4ZkHkvI8qTHgfJ
rEiOuQHTgH21X4VdJfttSAM8D30QUGqjh8RbnyeyAvKcQXXquL6g5zaSBIrOEgSO
kjrgR1ZwqQKBgQCUsOXCFr97Uqpadg5ATjGF9IWd9nwnzr4WcmcnvlV/ddgKncYg
CZ8+WK/BEEi9azZae/ZI84bz+9aCSZbMpRKEmSX93shjNoo0O59VIEOpCH6Gi0Yt
Xm87gZGAhNOzWFkFqrAQpGlUJljpW4MSGz3+DEMZapQ55MpW4vA+UslgwwKBgBbg
oCLD7225clBbZqeXKISiju9KdzdBXeCqtsTxf8AmhvzimyKSHuLWTdwYN2W+PD4f
zoADlyRBK3b+TmO36IvaAzjxaEZoApNq58wAJsktuylZgCkkEA5jTJspWSbnRYLq
Fegtu6V+2JYikYT5FiXcukjl47+mJobs/3JeMOohAoGBAJDs8tUb1HQ/4gcouI34
EN2lc60kkrzXeS36phAgFhmlZ/Fv1Dd2olVJlG8Jug9Gagigg7C1oCEt1Nv+Yp8f
4VWzoEH0y3MXlzHNEdym4yFQm9WpgOXBHiM7bhGmBM95I7dPGhxcRcjq63F8vjIo
IHeL6e7WpWqGI4lTM9c2UY5Q
-----END PRIVATE KEY-----
"#;

    const TEST_JWKS_JSON: &str = r#"
{"keys":[{"kty":"RSA","kid":"test-kid-1","use":"sig","alg":"RS256","n":"qkFOMoWtFs4fUo3dePd9rMwJrRkseGdm856walR-yoSgR8dWb9drq40eNKo3ou0RkQKFgCrK-C_Dv0-vSr5h3WnGQoHjdiZxaQ6g6xzU4-J81LmtfB5bKpFE6eI_uo-xkPsBGTsDwhSbxwtejm7Nge8EIGmvKYI38aIivJzg36_x_fybY1ndNgNMbu_ZtHLIr2gLEvJRSpB8UY-pX4Hc7TlBkDUyI46r0opAeoNuq-yQmW8xCiT0oUZ_X7w3OEX1TBudMBlG_SsrrCZua69AxppKXA0BT3cwpH1DxDLRaLGlDRi0AUVFjKp5wy2F6PR-bOgGM4C9o-csdLIvudhbRw","e":"AQAB"}]}
"#;

    fn test_config() -> GoogleOidcConfig {
        GoogleOidcConfig {
            client_id: "cid".into(),
            client_secret: "sec".into(),
            redirect_uri: "http://127.0.0.1:8081/auth/callback".into(),
        }
    }

    fn sign_id_token(claims: serde_json::Value, kid: &str) -> String {
        let mut header = Header::new(Algorithm::RS256);
        header.kid = Some(kid.into());
        let key = EncodingKey::from_rsa_pem(TEST_PRIV_PEM.as_bytes()).expect("test pem");
        encode(&header, &claims, &key).expect("sign")
    }

    fn valid_claims(nonce: &str) -> serde_json::Value {
        let now = Utc::now().timestamp();
        serde_json::json!({
            "iss": "https://accounts.google.com",
            "aud": "cid",
            "sub": "sub-1",
            "email": "a@b.c",
            "email_verified": true,
            "nonce": nonce,
            "name": "Ada",
            "iat": now,
            "exp": now + 3600,
        })
    }

    #[test]
    fn authorization_url_contains_pkce_and_state() {
        let config = test_config();
        let url = build_google_authorization_url(&config, "state-1", "challenge", "nonce-1", true);
        assert!(url.contains("accounts.google.com"));
        assert!(url.contains("code_challenge=challenge"));
        assert!(url.contains("state=state-1"));
        assert!(url.contains("nonce=nonce-1"));
        assert!(url.contains("claims="));
    }

    #[test]
    fn verifies_signed_token_against_jwks_fixture() {
        let jwks: JwksDocument = serde_json::from_str(TEST_JWKS_JSON).unwrap();
        let token = sign_id_token(valid_claims("n1"), "test-kid-1");
        let identity = verify_id_token(&token, &test_config(), "n1", &jwks).unwrap();
        assert_eq!(identity.email, "a@b.c");
        assert_eq!(identity.subject, "sub-1");
    }

    #[test]
    fn rejects_tampered_payload() {
        let jwks: JwksDocument = serde_json::from_str(TEST_JWKS_JSON).unwrap();
        let token = sign_id_token(valid_claims("n1"), "test-kid-1");
        let mut parts: Vec<&str> = token.split('.').collect();
        let bad_payload = URL_SAFE_NO_PAD.encode(
            br#"{"iss":"https://accounts.google.com","aud":"cid","sub":"evil","email":"x@y.z","email_verified":true,"nonce":"n1","iat":1,"exp":9999999999}"#,
        );
        parts[1] = bad_payload.as_str();
        let tampered = parts.join(".");
        let err = verify_id_token(&tampered, &test_config(), "n1", &jwks).unwrap_err();
        assert!(err.contains("signature") || err.contains("invalid"), "unexpected err: {err}");
    }

    #[test]
    fn rejects_alg_none_unsigned_token() {
        let jwks: JwksDocument = serde_json::from_str(TEST_JWKS_JSON).unwrap();
        let header = URL_SAFE_NO_PAD.encode(br#"{"alg":"none","typ":"JWT"}"#);
        let payload = URL_SAFE_NO_PAD.encode(
            br#"{"iss":"https://accounts.google.com","aud":"cid","sub":"sub-1","email":"a@b.c","email_verified":true,"nonce":"n1","exp":9999999999}"#,
        );
        let token = format!("{header}.{payload}.");
        let err = verify_id_token(&token, &test_config(), "n1", &jwks).unwrap_err();
        assert!(err.contains("RS256") || err.contains("algorithm") || err.contains("header"), "unexpected err: {err}");
    }

    #[test]
    fn rejects_unknown_kid() {
        let jwks: JwksDocument = serde_json::from_str(TEST_JWKS_JSON).unwrap();
        let token = sign_id_token(valid_claims("n1"), "other-kid");
        let err = verify_id_token(&token, &test_config(), "n1", &jwks).unwrap_err();
        assert!(err.contains("kid"), "unexpected err: {err}");
    }

    #[test]
    fn rejects_nonce_mismatch_after_signature_ok() {
        let jwks: JwksDocument = serde_json::from_str(TEST_JWKS_JSON).unwrap();
        let token = sign_id_token(valid_claims("n1"), "test-kid-1");
        let err = verify_id_token(&token, &test_config(), "wrong", &jwks).unwrap_err();
        assert!(err.contains("nonce"), "unexpected err: {err}");
    }
}
