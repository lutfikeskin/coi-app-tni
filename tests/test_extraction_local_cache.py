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
