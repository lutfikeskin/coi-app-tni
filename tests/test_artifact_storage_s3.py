from __future__ import annotations

from hashlib import sha256

import pytest

from core.application.artifact_storage import (
    ArtifactAlreadyExistsError,
    ArtifactNotFoundError,
    ArtifactStoreUnavailableError,
)
from core.application.artifact_storage_s3 import S3ArtifactStore


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self) -> bytes:
        return self._data


class FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict] = {}
        self.fail_next: str | None = None

    def head_object(self, *, Bucket: str, Key: str):
        self._maybe_fail("head")
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise self._not_found()
        return {
            "ContentLength": item["size"],
            "ContentType": item["content_type"],
            "Metadata": dict(item["metadata"]),
        }

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs):
        self._maybe_fail("put")
        self.objects[(Bucket, Key)] = {
            "body": bytes(Body),
            "size": len(Body),
            "content_type": kwargs.get("ContentType"),
            "metadata": dict(kwargs.get("Metadata") or {}),
        }
        return {}

    def get_object(self, *, Bucket: str, Key: str):
        self._maybe_fail("get")
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise self._not_found()
        return {
            "Body": _FakeBody(item["body"]),
            "Metadata": dict(item["metadata"]),
            "ContentType": item["content_type"],
        }

    def delete_object(self, *, Bucket: str, Key: str):
        self._maybe_fail("delete")
        self.objects.pop((Bucket, Key), None)
        return {}

    def _maybe_fail(self, operation: str) -> None:
        if self.fail_next == operation:
            self.fail_next = None
            raise RuntimeError(f"injected {operation} failure")

    @staticmethod
    def _not_found():
        exc = Exception("Not Found")
        exc.response = {
            "Error": {"Code": "404"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        }
        return exc


def test_s3_artifact_store_put_get_stat_delete():
    client = FakeS3Client()
    store = S3ArtifactStore(bucket="coi-artifacts", client=client)
    payload = b"policy_number,days\nA,30\n"
    stored = store.put("jobs/a/result/b", payload, content_type="text/csv")

    assert stored.checksum_sha256 == sha256(payload).hexdigest()
    assert store.get("jobs/a/result/b") == payload
    assert store.stat("jobs/a/result/b").content_type == "text/csv"
    assert ("coi-artifacts", "artifacts/jobs/a/result/b") in client.objects

    store.delete("jobs/a/result/b")
    with pytest.raises(ArtifactNotFoundError):
        store.get("jobs/a/result/b")


def test_s3_artifact_store_rejects_overwrite_and_unsafe_keys():
    client = FakeS3Client()
    store = S3ArtifactStore(bucket="coi-artifacts", client=client)
    store.put("report-1", b"one")
    with pytest.raises(ArtifactAlreadyExistsError):
        store.put("report-1", b"two")
    for bad_key in ("../escape", "/abs", "a\\b", "", "has space"):
        with pytest.raises(ValueError):
            store.put(bad_key, b"x")


def test_s3_artifact_store_unavailable_and_checksum_guard():
    client = FakeS3Client()
    store = S3ArtifactStore(bucket="coi-artifacts", client=client)
    store.put("report-2", b"ok")
    client.objects[("coi-artifacts", "artifacts/report-2")]["metadata"][
        "checksum-sha256"
    ] = "0" * 64
    with pytest.raises(ArtifactStoreUnavailableError):
        store.get("report-2")

    client.fail_next = "put"
    with pytest.raises(ArtifactStoreUnavailableError):
        store.put("report-3", b"x")
