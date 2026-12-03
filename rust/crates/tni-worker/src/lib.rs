//! Worker library: durable job execute / reconcile / cleanup will land here.
//! Python Celery task names to preserve as capability IDs:
//! `jobs.execute`, `jobs.reconcile`, `jobs.cleanup_artifacts`,
//! `bitrix.sync_changed`, `bitrix.sync_full`, `ops.operational_smoke`.

pub fn known_task_names() -> &'static [&'static str] {
    &[
        "ops.operational_smoke",
        "jobs.execute",
        "jobs.reconcile",
        "jobs.cleanup_artifacts",
        "bitrix.sync_changed",
        "bitrix.sync_full",
    ]
}

#[allow(unused_imports)]
use tni_core as _;
