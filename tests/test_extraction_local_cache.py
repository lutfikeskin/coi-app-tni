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
