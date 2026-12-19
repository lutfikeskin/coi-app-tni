import json
from pathlib import Path

import accuracy_harness
from accuracy_config import CARRIER_FIELD_WEIGHTS, COLLECTION_FIELDS
from accuracy_harness import fixture_inventory, load_accuracy_manifest, manifest_readiness


def test_accuracy_manifest_is_structured_and_honest_about_readiness():
    manifest = load_accuracy_manifest()
    assert manifest["schema_version"] == 2
    readiness = manifest_readiness()
    assert readiness["sanitized_count"] == len(manifest["fixtures"])
    assert readiness["available_sanitized_count"] == len(manifest["fixtures"])
    assert readiness["missing_or_invalid_fixture_ids"] == []
    assert readiness["release_ready"] is False
    assert readiness["private_holdout_ready"] is False


def test_fixture_inventory_reports_missing_files(tmp_path):
    manifest = {
        "fixtures": [
            {
                "id": "missing-example",
                "tier": "sanitized",
                "carrier": "default",
                "document_type": "certificate_of_insurance",
                "policy_type": "commercial_auto",
                "scanned": False,
                "compare_mode": "flat",
                "pdf_path": str(tmp_path / "missing.pdf"),
                "golden_path": str(tmp_path / "missing.json"),
            }
        ]
    }

    inventory = fixture_inventory(manifest)

    assert inventory[0]["available"] is False
    assert inventory[0]["issues"] == ["golden_file_missing", "pdf_file_missing"]


def test_fixture_inventory_reports_manifest_metadata_mismatch(tmp_path):
    golden_path = tmp_path / "fixture.json"
    pdf_path = tmp_path / "fixture.pdf"
    golden_path.write_text(
        json.dumps(
            {
                "_meta": {
                    "carrier": "geico",
                    "document_type": "memorandum",
                    "policy_type": "commercial_auto",
                }
            }
        ),
        encoding="utf-8",
    )
    pdf_path.write_bytes(b"%PDF-1.7")
    manifest = {
        "fixtures": [
            {
                "id": "mismatch-example",
                "tier": "sanitized",
                "carrier": "progressive",
                "document_type": "memorandum",
                "policy_type": "commercial_auto",
                "scanned": False,
                "compare_mode": "flat",
                "pdf_path": str(pdf_path),
                "golden_path": str(golden_path),
            }
        ]
    }

    inventory = fixture_inventory(manifest)

    assert inventory[0]["available"] is False
    assert inventory[0]["issues"] == ["metadata_mismatch:carrier"]


def test_fixture_inventory_requires_all_cohort_dimensions(tmp_path):
    golden_path = tmp_path / "fixture.json"
    pdf_path = tmp_path / "fixture.pdf"
    golden_path.write_text(
        json.dumps(
            {
                "_meta": {
                    "carrier": "default",
                    "document_type": "certificate_of_insurance",
                    "policy_type": "commercial_auto",
                    "compare_mode": "flat",
                }
            }
        ),
        encoding="utf-8",
    )
    pdf_path.write_bytes(b"%PDF-1.7")

    inventory = fixture_inventory(
        {
            "fixtures": [
                {
                    "id": "incomplete-example",
                    "tier": "sanitized",
                    "pdf_path": str(pdf_path),
                    "golden_path": str(golden_path),
                }
            ]
        }
    )

    assert inventory[0]["available"] is False
    assert inventory[0]["issues"] == [
        "missing_field:carrier",
        "missing_field:document_type",
        "missing_field:policy_type",
        "missing_field:scanned",
        "missing_field:compare_mode",
    ]


def test_duplicate_fixture_declarations_are_not_available(tmp_path):
    golden_path = tmp_path / "fixture.json"
    pdf_path = tmp_path / "fixture.pdf"
    golden_path.write_text(
        json.dumps(
            {
                "_meta": {
                    "carrier": "default",
                    "document_type": "certificate_of_insurance",
                    "policy_type": "commercial_auto",
                    "compare_mode": "flat",
                }
            }
        ),
        encoding="utf-8",
    )
    pdf_path.write_bytes(b"%PDF-1.7")
    fixture = {
        "id": "duplicate-example",
        "tier": "sanitized",
        "carrier": "default",
        "document_type": "certificate_of_insurance",
        "policy_type": "commercial_auto",
        "scanned": False,
        "compare_mode": "flat",
        "pdf_path": str(pdf_path),
        "golden_path": str(golden_path),
    }

    inventory = fixture_inventory({"fixtures": [fixture, dict(fixture)]})

    assert all(row["available"] is False for row in inventory)
    assert inventory[0]["issues"] == [
        "duplicate_id",
        "duplicate_golden_path",
        "duplicate_pdf_path",
    ]


def test_release_readiness_requires_sanitized_and_private_corpora(tmp_path, monkeypatch):
    golden_path = tmp_path / "sanitized.json"
    pdf_path = tmp_path / "sanitized.pdf"
    golden_path.write_text(
        json.dumps(
            {
                "_meta": {
                    "carrier": "default",
                    "document_type": "certificate_of_insurance",
                    "policy_type": "commercial_auto",
                    "compare_mode": "flat",
                }
            }
        ),
        encoding="utf-8",
    )
    pdf_path.write_bytes(b"%PDF-1.7")
    manifest = {
        "schema_version": 2,
        "required_release_fixture_count": 1,
        "required_private_holdout_count": 1,
        "fixtures": [
            {
                "id": "sanitized-example",
                "tier": "sanitized",
                "carrier": "default",
                "document_type": "certificate_of_insurance",
                "policy_type": "commercial_auto",
                "scanned": False,
                "compare_mode": "flat",
                "pdf_path": str(pdf_path),
                "golden_path": str(golden_path),
            }
        ],
    }
    monkeypatch.setattr(accuracy_harness, "load_accuracy_manifest", lambda: manifest)

    without_private = manifest_readiness()
    assert without_private["sanitized_ready"] is True
    assert without_private["private_holdout_ready"] is False
    assert without_private["release_ready"] is False

    private_root = tmp_path / "private"
    private_root.mkdir()
    (private_root / "holdout.json").write_text("{}", encoding="utf-8")
    (private_root / "holdout.pdf").write_bytes(b"%PDF-1.7")

    with_private = manifest_readiness(private_root)
    assert with_private["private_holdout_ready"] is True
    assert with_private["release_ready"] is True


def test_canonical_path_aliases_are_duplicate_fixtures(tmp_path):
    golden_path = tmp_path / "fixture.json"
    pdf_path = tmp_path / "fixture.pdf"
    golden_path.write_text(
        json.dumps(
            {
                "_meta": {
                    "carrier": "default",
                    "document_type": "certificate_of_insurance",
                    "policy_type": "commercial_auto",
                    "compare_mode": "flat",
                }
            }
        ),
        encoding="utf-8",
    )
    pdf_path.write_bytes(b"%PDF-1.7")

    def fixture(fixture_id, pdf_value, golden_value):
        return {
            "id": fixture_id,
            "tier": "sanitized",
            "carrier": "default",
            "document_type": "certificate_of_insurance",
            "policy_type": "commercial_auto",
            "scanned": False,
            "compare_mode": "flat",
            "pdf_path": str(pdf_value),
            "golden_path": str(golden_value),
        }

    inventory = fixture_inventory(
        {
            "fixtures": [
                fixture("direct", pdf_path, golden_path),
                fixture(
                    "alias",
                    tmp_path / "unused" / ".." / pdf_path.name,
                    tmp_path / "unused" / ".." / golden_path.name,
                ),
            ]
        }
    )

    assert all(row["available"] is False for row in inventory)
    assert "duplicate_pdf_path" in inventory[0]["issues"]
    assert "duplicate_golden_path" in inventory[0]["issues"]


def test_malformed_private_pairs_do_not_count_toward_readiness(tmp_path, monkeypatch):
    manifest = {
        "schema_version": 2,
        "required_release_fixture_count": 0,
        "required_private_holdout_count": 1,
        "fixtures": [],
    }
    monkeypatch.setattr(accuracy_harness, "load_accuracy_manifest", lambda: manifest)
    (tmp_path / "holdout.json").write_text("{not-json", encoding="utf-8")
    (tmp_path / "holdout.pdf").write_bytes(b"not-a-pdf")
    (tmp_path / "list_payload.json").write_text("[]", encoding="utf-8")
    (tmp_path / "list_payload.pdf").write_bytes(b"%PDF-1.7")

    readiness = manifest_readiness(tmp_path)

    assert readiness["private_holdout_count"] == 0
    assert readiness["private_holdout_ready"] is False
    assert readiness["release_ready"] is False


def test_variable_fields_are_collections_not_scalars():
    for config in CARRIER_FIELD_WEIGHTS.values():
        assert set(config["variable"]) <= set(COLLECTION_FIELDS)
        assert "underwriter_name" not in config["variable"]
        assert not (set(config["critical"]) & set(COLLECTION_FIELDS))


def test_manifest_declares_every_sanitized_pdf_golden_pair():
    declared = {
        (
            Path(row["pdf_path"]).as_posix(),
            Path(row["golden_path"]).as_posix(),
        )
        for row in load_accuracy_manifest()["fixtures"]
        if row.get("tier") == "sanitized"
    }
    discovered = set()
    data_dir = Path("tests/data")
    for json_path in data_dir.rglob("*.json"):
        if json_path.name == "ontology_golden.json":
            continue
        pdf_path = json_path.with_suffix(".pdf")
        if pdf_path.is_file():
            discovered.add((pdf_path.as_posix(), json_path.as_posix()))

    assert discovered == declared


def _product_fixture(directory: Path, name: str, policy_type: str) -> dict:
    golden_path = directory / f"{name}.json"
    pdf_path = directory / f"{name}.pdf"
    golden_path.write_text(
        json.dumps(
            {
                "_meta": {
                    "carrier": "default",
                    "document_type": "declarations_page",
                    "policy_type": policy_type,
                    "compare_mode": "flat",
                }
            }
        ),
        encoding="utf-8",
    )
    pdf_path.write_bytes(b"%PDF-1.7")
    return {
        "id": name,
        "tier": "sanitized",
        "carrier": "default",
        "document_type": "declarations_page",
        "policy_type": policy_type,
        "scanned": False,
        "compare_mode": "flat",
        "pdf_path": str(pdf_path),
        "golden_path": str(golden_path),
    }


def test_manifest_readiness_counts_only_the_requested_products_fixtures(tmp_path, monkeypatch):
    manifest = {
        "schema_version": 2,
        "required_release_fixture_count": 2,
        "required_private_holdout_count": 0,
        "fixtures": [
            _product_fixture(tmp_path, "ca-one", "commercial_auto"),
            _product_fixture(tmp_path, "pa-one", "personal_auto"),
            _product_fixture(tmp_path, "ca-two", "commercial_auto"),
        ],
    }
    # A second Personal Auto row reusing a Commercial Auto PDF stays a duplicate
    # under the product filter: inventory checks run over the whole manifest.
    duplicate = dict(_product_fixture(tmp_path, "pa-two", "personal_auto"))
    duplicate["pdf_path"] = manifest["fixtures"][0]["pdf_path"]
    manifest["fixtures"].append(duplicate)
    monkeypatch.setattr(accuracy_harness, "load_accuracy_manifest", lambda: manifest)

    everything = manifest_readiness()
    commercial = manifest_readiness(product="commercial_auto")
    personal = manifest_readiness(product="personal_auto")

    assert everything["sanitized_count"] == 4
    assert [row["id"] for row in commercial["fixtures"]] == ["ca-one", "ca-two"]
    assert commercial["sanitized_count"] == 2
    assert commercial["available_sanitized_count"] == 1
    assert commercial["missing_or_invalid_fixture_ids"] == ["ca-one"]
    assert [row["id"] for row in personal["fixtures"]] == ["pa-one", "pa-two"]
    assert personal["missing_or_invalid_fixture_ids"] == ["pa-two"]
    assert personal["sanitized_ready"] is False
    assert manifest_readiness(product="bop")["sanitized_count"] == 0


def test_private_holdout_count_follows_the_golden_policy_type(tmp_path, monkeypatch):
    manifest = {
        "schema_version": 2,
        "required_release_fixture_count": 0,
        "required_private_holdout_count": 2,
        "fixtures": [],
    }
    monkeypatch.setattr(accuracy_harness, "load_accuracy_manifest", lambda: manifest)
    _product_fixture(tmp_path, "held-ca", "commercial_auto")
    _product_fixture(tmp_path, "held-pa-one", "personal_auto")
    nested = tmp_path / "nested"
    nested.mkdir()
    _product_fixture(nested, "held-pa-two", "personal_auto")
    (tmp_path / "held-unlabelled.json").write_text(json.dumps({"_meta": {}}), encoding="utf-8")
    (tmp_path / "held-unlabelled.pdf").write_bytes(b"%PDF-1.7")

    assert manifest_readiness(tmp_path)["private_holdout_count"] == 4
    personal = manifest_readiness(tmp_path, product="personal_auto")
    assert personal["private_holdout_count"] == 2
    assert personal["private_holdout_ready"] is True
    commercial = manifest_readiness(tmp_path, product="commercial_auto")
    assert commercial["private_holdout_count"] == 1
    assert commercial["private_holdout_ready"] is False
