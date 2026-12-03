use anyhow::{bail, Result};
use tni_core::{platform::production::validate_web_settings, AppRuntime, WebSettings};

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::from_default_env())
        .init();

    let settings = WebSettings::from_env().map_err(|err| anyhow::anyhow!("{err}"))?;
    if let Err(err) = validate_web_settings(&settings) {
        bail!("{err}");
    }

    let runtime = AppRuntime::from_settings(settings).await?;
    tracing::info!(
        tasks = ?tni_worker::known_task_names(),
        "tni-worker starting; draining pending extraction execute outbox once"
    );

    let outcomes = tni_worker::drain_pending_extraction_jobs(&runtime, 25).await?;
    for outcome in &outcomes {
        tracing::info!(
            job_uuid = %outcome.job_uuid,
            status = %outcome.status,
            error_code = ?outcome.error_code,
            fake = outcome.used_fake_provider,
            "jobs.execute finished"
        );
    }
    tracing::info!(count = outcomes.len(), "tni-worker drain complete");
    Ok(())
}
