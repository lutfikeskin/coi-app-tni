from modules.extraction.extraction_local_cache import ExtractionCache


def test_default_cache_uses_writable_temp_directory(monkeypatch, tmp_path):
    monkeypatch.delenv("EXTRACTION_CACHE_DIR", raising=False)
    monkeypatch.setattr(
        "modules.extraction.extraction_local_cache.tempfile.gettempdir",
        lambda: str(tmp_path),
    )

    cache = ExtractionCache()

    assert cache.cache_dir == str(tmp_path / "coi-extraction-cache")
    assert (tmp_path / "coi-extraction-cache" / "index.json").is_file()


def test_cache_directory_can_be_configured(monkeypatch, tmp_path):
    configured = tmp_path / "cache"
    monkeypatch.setenv("EXTRACTION_CACHE_DIR", str(configured))

    cache = ExtractionCache()

    assert cache.cache_dir == str(configured)
    assert (configured / "index.json").is_file()


def _age(path, *, hours: float) -> None:
    import os
    import time

    stamp = time.time() - hours * 3600
    os.utime(path, (stamp, stamp))


def test_expired_entries_are_misses_and_are_deleted(monkeypatch, tmp_path):
    monkeypatch.delenv("EXTRACTION_CACHE_TTL_HOURS", raising=False)
    cache = ExtractionCache(str(tmp_path / "cache"))
    assert cache.ttl_seconds == 24 * 3600

    cache.save("a" * 64, {"policy": {"policy_number": "X"}}, cache_scope="auto")
    cache.save("b" * 64, {"policy": {"policy_number": "Y"}}, cache_scope="auto")
    fresh = tmp_path / "cache" / f"{cache._result_storage_key('a' * 64, 'auto')}.json"
    stale = tmp_path / "cache" / f"{cache._result_storage_key('b' * 64, 'auto')}.json"
    _age(stale, hours=25)

    assert cache.get("a" * 64) == {"policy": {"policy_number": "X"}}
    assert cache.get("b" * 64) is None
    assert fresh.exists()
    assert not stale.exists()


def test_ttl_is_configurable_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("EXTRACTION_CACHE_TTL_HOURS", "2")
    assert ExtractionCache(str(tmp_path / "env")).ttl_seconds == 2 * 3600
    monkeypatch.setenv("EXTRACTION_CACHE_TTL_HOURS", "not-a-number")
    assert ExtractionCache(str(tmp_path / "bad")).ttl_seconds == 24 * 3600
    assert ExtractionCache(str(tmp_path / "kw"), ttl_hours=0.5).ttl_seconds == 1800


def test_purge_expired_removes_stale_results_and_temp_files_only(tmp_path):
    cache = ExtractionCache(str(tmp_path / "cache"), ttl_hours=1)
    cache.save("c" * 64, {"ok": True})
    cache.save("d" * 64, {"ok": True})
    stale_result = tmp_path / "cache" / f"{cache._result_storage_key('d' * 64, 'auto')}.json"
    stale_tmp = tmp_path / "cache" / ".tmp_extract_leftover.json"
    fresh_tmp = tmp_path / "cache" / ".tmp_extract_inflight.json"
    unrelated = tmp_path / "cache" / "notes.txt"
    for path in (stale_tmp, fresh_tmp, unrelated):
        path.write_text("{}", encoding="utf-8")
    _age(stale_result, hours=2)
    _age(stale_tmp, hours=2)
    _age(unrelated, hours=2)
    _age(tmp_path / "cache" / "index.json", hours=2)

    assert cache.purge_expired() == 2

    remaining = sorted(p.name for p in (tmp_path / "cache").iterdir() if p.is_file())
    assert stale_result.name not in remaining
    assert ".tmp_extract_leftover.json" not in remaining
    assert ".tmp_extract_inflight.json" in remaining
    assert "index.json" in remaining
    assert "notes.txt" in remaining
    assert cache._result_storage_key("c" * 64, "auto") + ".json" in remaining
    assert cache.purge_expired() == 0


def test_result_storage_key_tracks_protection_configuration(monkeypatch, tmp_path):
    monkeypatch.delenv("IDENTIFIER_PROTECTION", raising=False)
    monkeypatch.delenv("IDENTIFIER_PROTECTION_SCANNED", raising=False)
    monkeypatch.setattr(
        "modules.extraction.extraction_local_cache.ocr_available", lambda: True
    )
    cache = ExtractionCache(cache_dir=str(tmp_path))
    base = cache._result_storage_key("filehash", "auto")

    monkeypatch.setattr(
        "modules.extraction.extraction_local_cache.ocr_available", lambda: False
    )
    assert cache._result_storage_key("filehash", "auto") != base
    monkeypatch.setattr(
        "modules.extraction.extraction_local_cache.ocr_available", lambda: True
    )
    assert cache._result_storage_key("filehash", "auto") == base

    monkeypatch.setenv("IDENTIFIER_PROTECTION_SCANNED", "withhold")
    assert cache._result_storage_key("filehash", "auto") != base
    monkeypatch.delenv("IDENTIFIER_PROTECTION_SCANNED")
    monkeypatch.setenv("IDENTIFIER_PROTECTION", "off")
    assert cache._result_storage_key("filehash", "auto") != base
    monkeypatch.setenv("IDENTIFIER_PROTECTION", "enforce")
    assert cache._result_storage_key("filehash", "auto") == base
