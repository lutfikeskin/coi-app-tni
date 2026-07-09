from accuracy_harness import load_accuracy_manifest, manifest_readiness


def test_accuracy_manifest_is_structured_and_honest_about_readiness():
    manifest = load_accuracy_manifest()
    assert manifest["schema_version"] == 1
    readiness = manifest_readiness()
    assert readiness["sanitized_count"] == len(manifest["fixtures"])
    assert readiness["release_ready"] is False
