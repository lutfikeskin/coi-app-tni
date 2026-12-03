//! Filesystem artifact store (Python `FileSystemArtifactStore` subset).

use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use sha2::{Digest, Sha256};
use thiserror::Error;

use crate::crypto::hex_encode;

#[derive(Debug, Error)]
pub enum ArtifactStoreError {
    #[error("artifact store unavailable: {0}")]
    Unavailable(String),
    #[error("artifact already exists: {0}")]
    AlreadyExists(String),
    #[error(transparent)]
    Io(#[from] io::Error),
}

#[derive(Debug, Clone)]
pub struct StoredArtifact {
    pub key: String,
    pub size_bytes: usize,
    pub content_type: String,
    pub checksum_sha256: String,
}

/// Write-only FS store used when `WEB_ARTIFACT_DIR` is set (S3 remains deferred).
pub struct FileSystemArtifactStore {
    base_dir: PathBuf,
}

impl FileSystemArtifactStore {
    pub const BACKEND_NAME: &'static str = "filesystem";

    pub fn new(base_dir: impl AsRef<Path>) -> Result<Self, ArtifactStoreError> {
        let base_dir = base_dir.as_ref().to_path_buf();
        fs::create_dir_all(&base_dir).map_err(|err| {
            ArtifactStoreError::Unavailable(format!(
                "Artifact directory is unavailable: {}: {err}",
                base_dir.display()
            ))
        })?;
        Ok(Self { base_dir })
    }

    pub fn put(
        &self,
        key: &str,
        data: &[u8],
        content_type: &str,
    ) -> Result<StoredArtifact, ArtifactStoreError> {
        let safe_key = validate_key(key)?;
        let checksum = hex_encode(&Sha256::digest(data));
        let payload_path = self.payload_path(&safe_key);
        let meta_path = self.meta_path(&safe_key);
        if payload_path.exists() || meta_path.exists() {
            return Err(ArtifactStoreError::AlreadyExists(safe_key));
        }
        if let Some(parent) = payload_path.parent() {
            fs::create_dir_all(parent)?;
        }
        let temp_payload = payload_path.with_extension("tmp");
        let temp_meta = meta_path.with_extension("tmp");
        fs::write(&temp_payload, data)?;
        let meta = serde_json::json!({
            "key": safe_key,
            "size_bytes": data.len(),
            "content_type": content_type,
            "checksum_sha256": checksum,
        });
        fs::write(&temp_meta, meta.to_string())?;
        fs::rename(&temp_payload, &payload_path)?;
        fs::rename(&temp_meta, &meta_path)?;
        Ok(StoredArtifact {
            key: safe_key,
            size_bytes: data.len(),
            content_type: content_type.to_string(),
            checksum_sha256: checksum,
        })
    }

    pub fn delete(&self, key: &str) -> Result<(), ArtifactStoreError> {
        let safe_key = validate_key(key)?;
        let payload_path = self.payload_path(&safe_key);
        let meta_path = self.meta_path(&safe_key);
        if payload_path.exists() {
            fs::remove_file(payload_path)?;
        }
        if meta_path.exists() {
            fs::remove_file(meta_path)?;
        }
        Ok(())
    }

    fn payload_path(&self, key: &str) -> PathBuf {
        self.base_dir.join(key)
    }

    fn meta_path(&self, key: &str) -> PathBuf {
        self.base_dir.join(format!("{key}.meta.json"))
    }
}

fn validate_key(key: &str) -> Result<String, ArtifactStoreError> {
    let trimmed = key.trim().trim_start_matches('/');
    if trimmed.is_empty() || trimmed.contains("..") {
        return Err(ArtifactStoreError::Unavailable(
            "Invalid artifact storage key.".into(),
        ));
    }
    for segment in trimmed.split('/') {
        if segment.is_empty()
            || segment.len() > 200
            || !segment
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-'))
        {
            return Err(ArtifactStoreError::Unavailable(
                "Invalid artifact storage key.".into(),
            ));
        }
    }
    Ok(trimmed.to_string())
}
