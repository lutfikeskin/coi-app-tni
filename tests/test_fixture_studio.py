from __future__ import annotations

import json
from pathlib import Path

from tools.fixture_studio.storage import (
    carrier_bucket,
    fixture_dir,
    save_corrected_only,
    save_fixture_pack,
    slug,
    suggest_fixture_id,
    suggest_meta_from_extraction,
)


def test_slug_and_carrier_bucket():
    assert slug("Commercial Auto / Foo") == "commercial_auto_foo"
    assert slug("") == ""
    assert carrier_bucket("Progressive Commercial") == "progressive"
    assert carrier_bucket("GEICO Marine") == "geico"
    assert carrier_bucket("Other Mutual") == "generic"
    assert carrier_bucket(None) == "generic"


def test_suggest_fixture_id_and_meta():
    assert suggest_fixture_id(
        policy_type="commercial_auto",
        source_filename="My Policy.PDF",
    ) == "commercial_auto_my_policy"
    assert suggest_fixture_id(
        policy_type="commercial_auto",
        source_filename="x.pdf",
        label="  Kimpho Memo  ",
    ) == "kimpho_memo"

    result = {
        "classification": {
            "document_type": "memorandum",
            "policy_type": "commercial_auto",
        },
        "policy": {"carrier_name": "GEICO"},
        "layout_fingerprint": "abc123",
    }
    meta = suggest_meta_from_extraction(
        result,
        source_filename="kimpho.pdf",
        user_policy_type="commercial_auto",
    )
    assert meta["carrier"] == "geico"
    assert meta["document_type"] == "memorandum"
    assert meta["policy_type"] == "commercial_auto"
    assert meta["fixture_id"] == "commercial_auto_kimpho"
    assert meta["layout_fingerprint"] == "abc123"


def test_save_fixture_pack_writes_pdf_and_raw(tmp_path: Path):
    raw = {
        "policy": {"carrier_name": "Progressive", "policy_number": "P-1"},
        "classification": {
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
        },
        "vehicles": [],
        "drivers": [],
        "coverages": [],
    }
    paths = save_fixture_pack(
        root=tmp_path,
        carrier="progressive",
        document_type="declarations_page",
        fixture_id="commercial_auto_sample",
        policy_type="commercial_auto",
        source_filename="sample.pdf",
        pdf_bytes=b"%PDF-1.4 fixture",
        raw=raw,
        notes="seed pack",
    )

    pdf_path = Path(paths["pdf"])
    raw_path = Path(paths["raw"])
    assert pdf_path.read_bytes() == b"%PDF-1.4 fixture"
    assert "corrected" not in paths

    payload = json.loads(raw_path.read_text(encoding="utf-8"))
    assert payload["policy"]["policy_number"] == "P-1"
    assert payload["_meta"]["carrier"] == "progressive"
    assert payload["_meta"]["document_type"] == "declarations_page"
    assert payload["_meta"]["policy_type"] == "commercial_auto"
    assert payload["_meta"]["fixture_id"] == "commercial_auto_sample"
    assert payload["_meta"]["source_filename"] == "sample.pdf"
    assert payload["_meta"]["notes"] == "seed pack"
    assert "correction_tag" not in payload["_meta"]

    expected_dir = fixture_dir(
        tmp_path,
        carrier="progressive",
        document_type="declarations_page",
        fixture_id="commercial_auto_sample",
    )
    assert Path(paths["dir"]) == expected_dir


def test_save_fixture_pack_with_corrected_and_tag(tmp_path: Path):
    raw = {"policy": {"insured_name": "Raw Name"}, "coverages": []}
    corrected = {"policy": {"insured_name": "Corrected Name"}, "coverages": []}
    paths = save_fixture_pack(
        root=tmp_path,
        carrier="generic",
        document_type="certificate_of_insurance",
        fixture_id="coi_seed",
        policy_type="commercial_auto",
        source_filename="coi.pdf",
        pdf_bytes=b"%PDF",
        raw=raw,
        corrected=corrected,
        correction_tag="reviewer_v1",
    )
    assert "corrected" in paths
    corr = json.loads(Path(paths["corrected"]).read_text(encoding="utf-8"))
    assert corr["policy"]["insured_name"] == "Corrected Name"
    assert corr["_meta"]["correction_tag"] == "reviewer_v1"
    assert "corrected_at" in corr["_meta"]

    raw_payload = json.loads(Path(paths["raw"]).read_text(encoding="utf-8"))
    assert raw_payload["policy"]["insured_name"] == "Raw Name"
    assert "correction_tag" not in raw_payload["_meta"]


def test_save_corrected_only_overwrites_tag(tmp_path: Path):
    first = save_corrected_only(
        root=tmp_path,
        carrier="geico",
        document_type="memorandum",
        fixture_id="kimpho",
        policy_type="commercial_auto",
        source_filename="k.pdf",
        corrected={"policy": {"insured_name": "A"}},
        correction_tag="first",
    )
    second = save_corrected_only(
        root=tmp_path,
        carrier="geico",
        document_type="memorandum",
        fixture_id="kimpho",
        policy_type="commercial_auto",
        source_filename="k.pdf",
        corrected={"policy": {"insured_name": "B"}},
        correction_tag="second",
    )
    assert first["corrected"] == second["corrected"]
    payload = json.loads(Path(second["corrected"]).read_text(encoding="utf-8"))
    assert payload["policy"]["insured_name"] == "B"
    assert payload["_meta"]["correction_tag"] == "second"
    assert payload["_meta"]["carrier"] == "geico"


def test_parse_multipart_file_and_fields():
    from tools.fixture_studio.server import parse_multipart

    boundary = "----FixtureBoundary7MA4YWxk"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="policy_type"\r\n\r\n'
        "commercial_auto\r\n"
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="pdf"; filename="demo.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
        "%PDF-bytes\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    form = parse_multipart(f"multipart/form-data; boundary={boundary}", body)
    assert form.values["policy_type"] == "commercial_auto"
    assert form.files["pdf"].filename == "demo.pdf"
    assert form.files["pdf"].data == b"%PDF-bytes"


def test_static_assets_exist():
    root = Path(__file__).resolve().parents[1] / "tools" / "fixture_studio"
    assert (root / "server.py").is_file()
    assert (root / "storage.py").is_file()
    assert (root / "static" / "index.html").is_file()
    assert (root / "static" / "styles.css").is_file()
    assert (root / "static" / "app.js").is_file()
    html = (root / "static" / "index.html").read_text(encoding="utf-8")
    assert "Fixture Studio" in html
    assert "Save PDF + raw.json" in html
    assert "Save corrected.json" in html


def test_server_meta_and_save_endpoints(tmp_path: Path, monkeypatch):
    import json as json_mod
    from io import BytesIO
    from tools.fixture_studio import server as studio_server

    monkeypatch.setenv("FIXTURE_STUDIO_ROOT", str(tmp_path))
    studio_server._JOBS.clear()

    class _Recorder:
        def __init__(self):
            self.status = None
            self.headers = {}
            self.body = b""

        def send_response(self, code):
            self.status = code

        def send_header(self, key, value):
            self.headers[key] = value

        def end_headers(self):
            return None

        def write(self, data):
            self.body += data

    def _run_get(path: str):
        handler = studio_server.FixtureStudioHandler
        # Build a minimal request object without binding a real socket.
        req = handler.__new__(handler)
        req.path = path
        req.headers = {}
        out = _Recorder()
        req.wfile = out
        req.send_response = out.send_response
        req.send_header = out.send_header
        req.end_headers = out.end_headers
        req.wfile.write = out.write
        req.log_message = lambda *a, **k: None
        req.do_GET()
        return out.status, json_mod.loads(out.body.decode("utf-8"))

    status, meta = _run_get("/api/meta")
    assert status == 200
    assert "commercial_auto" in meta["policy_types"]

    job_id = "job-test-1"
    studio_server._JOBS[job_id] = {
        "pdf_bytes": b"%PDF-fixture",
        "source_filename": "demo.pdf",
        "raw": {"policy": {"insured_name": "Raw"}},
    }

    payload = {
        "mode": "pack",
        "job_id": job_id,
        "fixture_id": "demo_pack",
        "carrier": "progressive",
        "document_type": "declarations_page",
        "policy_type": "commercial_auto",
        "raw": {"policy": {"insured_name": "Raw"}, "coverages": []},
        "corrected": {"policy": {"insured_name": "Fixed"}, "coverages": []},
        "include_corrected": False,
        "correction_tag": "human_corrected",
    }
    body = json_mod.dumps(payload).encode("utf-8")

    req = studio_server.FixtureStudioHandler.__new__(studio_server.FixtureStudioHandler)
    req.path = "/api/save"
    req.headers = {"Content-Length": str(len(body))}
    req.rfile = BytesIO(body)
    out = _Recorder()
    req.wfile = out
    req.send_response = out.send_response
    req.send_header = out.send_header
    req.end_headers = out.end_headers
    req.wfile.write = out.write
    req.log_message = lambda *a, **k: None
    req.do_POST()

    assert out.status == 200
    saved = json_mod.loads(out.body.decode("utf-8"))
    assert saved["ok"] is True
    assert Path(saved["paths"]["pdf"]).is_file()
    assert Path(saved["paths"]["raw"]).is_file()
    assert "corrected" not in saved["paths"]

    corr_body = json_mod.dumps(
        {
            "mode": "corrected",
            "fixture_id": "demo_pack",
            "carrier": "progressive",
            "document_type": "declarations_page",
            "policy_type": "commercial_auto",
            "corrected": {"policy": {"insured_name": "Fixed"}, "coverages": []},
            "correction_tag": "human_corrected",
        }
    ).encode("utf-8")
    req2 = studio_server.FixtureStudioHandler.__new__(studio_server.FixtureStudioHandler)
    req2.path = "/api/save"
    req2.headers = {"Content-Length": str(len(corr_body))}
    req2.rfile = BytesIO(corr_body)
    out2 = _Recorder()
    req2.wfile = out2
    req2.send_response = out2.send_response
    req2.send_header = out2.send_header
    req2.end_headers = out2.end_headers
    req2.wfile.write = out2.write
    req2.log_message = lambda *a, **k: None
    req2.do_POST()
    assert out2.status == 200
    corr_saved = json_mod.loads(out2.body.decode("utf-8"))
    corr_path = Path(corr_saved["paths"]["corrected"])
    assert corr_path.is_file()
    corr_json = json_mod.loads(corr_path.read_text(encoding="utf-8"))
    assert corr_json["policy"]["insured_name"] == "Fixed"
    assert corr_json["_meta"]["correction_tag"] == "human_corrected"