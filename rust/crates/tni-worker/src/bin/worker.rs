use anyhow::Result;

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::from_default_env())
        .init();
    tracing::info!(
        tasks = ?tni_worker::known_task_names(),
        "tni-worker scaffold; job loop not implemented yet"
    );
    Ok(())
}