from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

from core.application.artifact_storage import (
    ArtifactAlreadyExistsError,
    ArtifactNotFoundError,
    StoredArtifact,
)
from core.application.artifact_storage_fs import FileSystemArtifactStore


def test_filesystem_artifact_store_put_get_stat_delete(tmp_path: Path):
    store = FileSystemArtifactStore(tmp_path / "artifacts")
    payload = b"policy_number,days\nA,30\n"
    stored = store.put("report-1", payload, content_type="text/csv")

    assert stored == StoredArtifact(
        key="report-1",
        size_bytes=len(payload),
        content_type="text/csv",
        checksum_sha256=sha256(payload).hexdigest(),
    )
    assert store.get("report-1") == payload
    assert store.stat("report-1") == stored
    assert (tmp_path / "artifacts" / "report-1").is_file()
    assert (tmp_path / "artifacts" / "report-1.meta.json").is_file()

    store.delete("report-1")
    with pytest.raises(ArtifactNotFoundError):
        store.get("report-1")
    with pytest.raises(ArtifactNotFoundError):
        store.stat("report-1")
    with pytest.raises(ArtifactNotFoundError):
        store.delete("report-1")


def test_filesystem_artifact_store_rejects_overwrite_and_unsafe_keys(tmp_path: Path):
    store = FileSystemArtifactStore(tmp_path / "artifacts")
    store.put("report-1", b"one")

    with pytest.raises(ArtifactAlreadyExistsError):
        store.put("report-1", b"two")
    assert store.get("report-1") == b"one"

    for bad_key in ("../escape", "/abs", "a\\b", "", "has space", "unicode-🔑", "ends/"):
        with pytest.raises(ValueError):
            store.put(bad_key, b"x")


def test_filesystem_artifact_store_supports_nested_keys_and_restart(tmp_path: Path):
    root = tmp_path / "artifacts"
    first = FileSystemArtifactStore(root)
    nested_key = "jobs/abc-123/result/result-uuid"
    first.put(nested_key, b"persisted-bytes", content_type="application/octet-stream")

    second = FileSystemArtifactStore(root)
    assert second.get(nested_key) == b"persisted-bytes"
    assert second.stat(nested_key).content_type == "application/octet-stream"
    assert second.stat(nested_key).checksum_sha256 == sha256(b"persisted-bytes").hexdigest()
    assert (root / "jobs" / "abc-123" / "result" / "result-uuid").is_file()
