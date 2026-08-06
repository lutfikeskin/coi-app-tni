"""Filesystem store tests for the gold labeler."""

from __future__ import annotations

import os
from pathlib import Path

from modules.coi.generator import COIGenerator
from tools.gold_labeler.store import GoldLabelStore


def test_create_batch_and_export(tmp_path: Path):
    store = GoldLabelStore(root=tmp_path)
    batch = store.create_batch(
        [("Acme Policy.pdf", b"%PDF-1.4 fake"), ("Acme Policy.pdf", b"%PDF-1.4 other")],
        requested_policy_type="commercial_auto",
    )
    assert batch.batch_id
    assert len(batch.docs) == 2
    assert batch.docs[0].doc_id == "Acme_Policy"
    assert batch.docs[1].doc_id == "Acme_Policy_2"
    assert store.pdf_path(batch.batch_id, batch.docs[0].doc_id).read_bytes().startswith(b"%PDF")

    doc = batch.docs[0]
    store.write_json(
        store.draft_path(batch.batch_id, doc.doc_id),
        {"policy": {"policy_number": "DRAFT"}},
    )
    store.write_json(
        store.golden_path(batch.batch_id, doc.doc_id),
        {"_meta": {"carrier": "default"}, "policy": {"policy_number": "1"}},
    )
    store.write_json(
        store.edit_diff_path(batch.batch_id, doc.doc_id),
        {"changed_count": 1, "changed_paths": ["policy.policy_number"], "changes": []},
    )
    doc.status = "extracted"
    store.update_doc(batch.batch_id, doc)
    assert store.first_review_doc_id(batch.batch_id) == doc.doc_id
    doc.status = "saved"
    store.update_doc(batch.batch_id, doc)
    export_dir = store.export_saved_pair(batch.batch_id, doc.doc_id)
    assert (export_dir / f"{doc.doc_id}.pdf").is_file()
    assert (export_dir / f"{doc.doc_id}.json").is_file()
    assert (export_dir / f"{doc.doc_id}.draft.json").is_file()
    assert (export_dir / f"{doc.doc_id}.edit_diff.json").is_file()
    assert store.first_review_doc_id(batch.batch_id) is None


def test_coi_generator_resolves_template_from_any_cwd(tmp_path: Path):
    previous = os.getcwd()
    try:
        os.chdir(tmp_path)
        gen = COIGenerator()
        assert Path(gen.template_path).is_file()
        pdf = gen.generate_coi(
            {
                "policy_number": "1",
                "insured_name": "A",
                "has_auto_liability": True,
                "has_general_liability": False,
                "coi_type": "Additional Insured",
            },
            {"name": "Holder"},
        )
        assert isinstance(pdf, (bytes, bytearray)) and len(pdf) > 1000
    finally:
        os.chdir(previous)
