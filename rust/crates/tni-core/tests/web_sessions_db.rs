use chrono::{Duration, Utc};
use tni_core::{AppRuntime, WebSessionService, WebSettings};

async fn runtime() -> (AppRuntime, tempfile::TempDir) {
    let dir = tempfile::tempdir().expect("tempdir");
    let db_path = dir.path().join("sessions.db");
    let mut settings = WebSettings::default();
    settings.session_absolute_hours = 1;
    settings.session_idle_minutes = 10;
    let runtime = AppRuntime::for_sqlite_tests(settings, &db_path)
        .await
        .expect("sqlite runtime");
    (runtime, dir)
}

#[tokio::test]
async fn create_persists_hash_and_resolves_user() {
    let (runtime, _dir) = runtime().await;
    let user_id = runtime
        .app_users()
        .unwrap()
        .upsert_local_admin("operator@example.com")
        .await
        .unwrap();
    let now = Utc::now().naive_utc();
    let created = runtime
        .web_sessions()
        .unwrap()
        .create(user_id, Some(now), None, None)
        .await
        .unwrap();

    let row_hash: String = match runtime.pool().unwrap() {
        tni_core::DbPool::Sqlite(pool) => sqlx::query_scalar("SELECT token_hash FROM web_sessions")
            .fetch_one(pool)
            .await
            .unwrap(),
        _ => unreachable!(),
    };
    assert_eq!(row_hash, WebSessionService::hash_token(&created.raw_token));
    assert!(!row_hash.contains(&created.raw_token));

    let resolved = runtime
        .web_sessions()
        .unwrap()
        .resolve(&created.raw_token, Some(now), true)
        .await
        .unwrap()
        .expect("session resolves");
    assert_eq!(resolved.app_user_id, user_id);
    assert_eq!(resolved.email, "operator@example.com");
    assert!(WebSessionService::validate_csrf(
        &resolved,
        Some(&created.csrf_token)
    ));
}

#[tokio::test]
async fn revoked_and_expired_sessions_do_not_resolve() {
    let (runtime, _dir) = runtime().await;
    let users = runtime.app_users().unwrap();
    let approved_id = users.upsert_local_admin("approved@example.com").await.unwrap();
    let pending_id = users.upsert_local_admin("pending@example.com").await.unwrap();

    // Force pending status after upsert.
    if let tni_core::DbPool::Sqlite(pool) = runtime.pool().unwrap() {
        sqlx::query("UPDATE app_users SET status = 'pending', role = 'user' WHERE id = ?")
            .bind(pending_id)
            .execute(pool)
            .await
            .unwrap();
    }

    let now = Utc::now().naive_utc();
    let service = runtime.web_sessions().unwrap();
    let revoked = service
        .create(approved_id, Some(now), None, None)
        .await
        .unwrap();
    let expired = service
        .create(
            approved_id,
            Some(now - Duration::hours(2)),
            None,
            None,
        )
        .await
        .unwrap();
    let unapproved = service
        .create(pending_id, Some(now), None, None)
        .await
        .unwrap();
    assert!(service
        .revoke_by_id(revoked.id, "logout", Some(now))
        .await
        .unwrap());

    assert!(service
        .resolve(&revoked.raw_token, Some(now), true)
        .await
        .unwrap()
        .is_none());
    assert!(service
        .resolve(&expired.raw_token, Some(now), true)
        .await
        .unwrap()
        .is_none());
    assert!(service
        .resolve(&unapproved.raw_token, Some(now), true)
        .await
        .unwrap()
        .is_none());
    assert!(service
        .resolve("unknown", Some(now), true)
        .await
        .unwrap()
        .is_none());
}

#[tokio::test]
async fn logout_invalidates_token_hash_row() {
    let (runtime, _dir) = runtime().await;
    let user_id = runtime
        .app_users()
        .unwrap()
        .upsert_local_admin("local-admin@localhost")
        .await
        .unwrap();
    let created = runtime
        .web_sessions()
        .unwrap()
        .create(user_id, None, None, None)
        .await
        .unwrap();
    assert!(runtime
        .web_sessions()
        .unwrap()
        .revoke_by_token(&created.raw_token, "logout", None)
        .await
        .unwrap());
    assert!(runtime
        .web_sessions()
        .unwrap()
        .resolve(&created.raw_token, None, true)
        .await
        .unwrap()
        .is_none());
}
