use anyhow::{bail, Result};
use tni_core::platform::production::validate_web_settings;
use tni_core::WebSettings;
use tni_web::app;

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "info,tower_http=info".into()),
        )
        .init();

    let settings = WebSettings::from_env()?;
    if let Err(err) = validate_web_settings(&settings) {
        tracing::error!(code = err.code, message = %err.message, "production validation");
        bail!("production validation failed; refusing to start");
    }

    let bind = settings.http_bind;
    let runtime = tni_core::AppRuntime::from_settings(settings).await?;
    let app = app(runtime);

    tracing::info!(%bind, "tni-web listening (Rust strangler; Python remains on :8080 by default)");
    let listener = tokio::net::TcpListener::bind(bind).await?;
    axum::serve(listener, app).await?;
    Ok(())
}
