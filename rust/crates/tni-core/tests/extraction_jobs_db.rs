use tni_core::application::extraction_jobs::{sha256_hex, validate_pdf_magic};
use tni_core::{AppRuntime, ExtractionJobError, WebSettings};

fn minimal_pdf() -> Vec<u8> {
    // Tiny PDF-like payload with magic bytes (not a full PDF; magic gate only).
    let mut bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n".to_vec();
    bytes.extend_from_slice(b"1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");
    bytes
}

#[tokio::test]
async fn create_queues_job_with_fs_store_and_list_shows_it() {
    let dir = tempfile::tempdir().unwrap();
    let artifacts = dir.path().join("artifacts");
    let mut settings = WebSettings::default();
    settings.local_password = "dev".into();
    settings.extraction_jobs_inline_enabled = true;
    settings.artifact_dir = artifacts.display().to_string();
    settings.sqlite_db_path = dir.path().join("jobs.db");

    let runtime = AppRuntime::from_settings(settings).await.expect("runtime");
    let user_id = runtime
        .app_users()
        .unwrap()
        .upsert_local_admin("ops@localhost")
        .await
        .unwrap();

    let pdf = minimal_pdf();
    validate_pdf_magic(&pdf, Some("application/pdf")).unwrap();
    let sha = sha256_hex(&pdf);

    let created = runtime
        .extraction_jobs()
        .unwrap()
        .create_process_pdf_job(
            user_id,
            &pdf,
            Some("policy.pdf"),
            Some("application/pdf"),
            &sha,
            "idem-1",
            Some("commercial_auto"),
            false,
        )
        .await
        .expect("create");
    assert!(created.created);

    let listed = runtime
        .extraction_jobs()
        .unwrap()
        .list_recent_operational(user_id, 25)
        .await
        .unwrap();
    assert_eq!(listed.len(), 1);
    assert_eq!(listed[0].job_uuid, created.job_uuid);
    assert_eq!(listed[0].status, "queued");
    assert_eq!(listed[0].display_filename, "policy.pdf");
    assert!(!listed[0].request_json["artifact_uuid"]
        .as_str()
        .unwrap_or("")
        .is_empty());
}

#[tokio::test]
async fn create_fails_closed_without_artifact_storage() {
    let dir = tempfile::tempdir().unwrap();
    let mut settings = WebSettings::default();
    settings.extraction_jobs_inline_enabled = true;
    settings.artifact_dir.clear();
    settings.s3_bucket.clear();
    settings.sqlite_db_path = dir.path().join("jobs-no-store.db");

    let runtime = AppRuntime::from_settings(settings).await.unwrap();
    let user_id = runtime
        .app_users()
        .unwrap()
        .upsert_local_admin("ops@localhost")
        .await
        .unwrap();
    let pdf = minimal_pdf();
    let sha = sha256_hex(&pdf);

    let err = runtime
        .extraction_jobs()
        .unwrap()
        .create_process_pdf_job(
            user_id,
            &pdf,
            Some("policy.pdf"),
            Some("application/pdf"),
            &sha,
            "idem-2",
            None,
            false,
        )
        .await
        .expect_err("storage required");
    match err {
        ExtractionJobError::StorageUnavailable { code, .. } => {
            assert_eq!(code, "artifact.storage_unavailable");
        }
        other => panic!("unexpected {other:?}"),
    }
}

#[tokio::test]
async fn create_fails_closed_when_only_s3_configured() {
    let dir = tempfile::tempdir().unwrap();
    let mut settings = WebSettings::default();
    settings.extraction_jobs_inline_enabled = true;
    settings.artifact_dir.clear();
    settings.s3_bucket = "private-artifacts".into();
    settings.sqlite_db_path = dir.path().join("jobs-s3.db");

    let runtime = AppRuntime::from_settings(settings).await.unwrap();
    let user_id = runtime
        .app_users()
        .unwrap()
        .upsert_local_admin("ops@localhost")
        .await
        .unwrap();
    let pdf = minimal_pdf();
    let sha = sha256_hex(&pdf);

    let err = runtime
        .extraction_jobs()
        .unwrap()
        .create_process_pdf_job(
            user_id,
            &pdf,
            Some("policy.pdf"),
            Some("application/pdf"),
            &sha,
            "idem-3",
            None,
            false,
        )
        .await
        .expect_err("s3 not ported");
    match err {
        ExtractionJobError::StorageUnavailable { code, .. } => {
            assert_eq!(code, "artifact.s3_not_ported");
        }
        other => panic!("unexpected {other:?}"),
    }
}
