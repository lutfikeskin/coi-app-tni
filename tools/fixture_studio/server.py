#!/usr/bin/env python3
"""Fixture Studio — stdlib HTTP server for PDF extract + fixture pack saves."""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import traceback
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.constants import POLICY_TYPES  # noqa: E402
from tools.fixture_studio.storage import (  # noqa: E402
    save_corrected_only,
    save_fixture_pack,
    suggest_meta_from_extraction,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

# Short-lived extract sessions: job_id -> {pdf_bytes, source_filename, raw}
_JOBS: dict[str, dict[str, Any]] = {}
_MAX_JOBS = 32


@dataclass
class FormFile:
    filename: str
    data: bytes


@dataclass
class MultipartForm:
    values: dict[str, str] = field(default_factory=dict)
    files: dict[str, FormFile] = field(default_factory=dict)


def _trim_jobs() -> None:
    while len(_JOBS) > _MAX_JOBS:
        oldest = next(iter(_JOBS))
        _JOBS.pop(oldest, None)


def _json_bytes(payload: Any, status: int = 200) -> tuple[int, bytes, str]:
    body = json.dumps(payload, indent=2, default=str).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def _header_map(part_headers: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in part_headers.decode("utf-8", errors="replace").split("\r\n"):
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    return headers


def _parse_content_disposition(value: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for chunk in value.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            out["type"] = chunk
            continue
        key, raw = chunk.split("=", 1)
        out[key.strip().lower()] = raw.strip().strip('"')
    return out


def parse_multipart(content_type: str, body: bytes) -> MultipartForm:
    """Parse multipart/form-data without the deprecated cgi module."""
    form = MultipartForm()
    match = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', content_type, flags=re.I)
    if not match:
        raise ValueError("multipart boundary missing")
    boundary = (match.group(1) or match.group(2)).encode("ascii", errors="ignore")
    delimiter = b"--" + boundary
    if body.startswith(delimiter):
        parts = body.split(delimiter)[1:]
    else:
        parts = body.split(delimiter)
    for part in parts:
        if not part or part in (b"--", b"--\r\n"):
            continue
        if part.startswith(b"--"):
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        if b"\r\n\r\n" not in part:
            continue
        header_bytes, payload = part.split(b"\r\n\r\n", 1)
        headers = _header_map(header_bytes)
        disposition = _parse_content_disposition(headers.get("content-disposition", ""))
        name = disposition.get("name")
        if not name:
            continue
        filename = disposition.get("filename")
        if filename is not None:
            form.files[name] = FormFile(filename=filename or "document.pdf", data=payload)
        else:
            form.values[name] = payload.decode("utf-8", errors="replace")
    return form


def _read_multipart(handler: BaseHTTPRequestHandler) -> MultipartForm:
    length = int(handler.headers.get("Content-Length") or 0)
    body = handler.rfile.read(length) if length else b""
    content_type = handler.headers.get("Content-Type", "")
    return parse_multipart(content_type, body)


def _form_value(form: MultipartForm, name: str, default: str = "") -> str:
    return form.values.get(name, default)


def _form_file(form: MultipartForm, name: str) -> tuple[bytes, str] | None:
    item = form.files.get(name)
    if item is None:
        return None
    return item.data, item.filename


def _decode_pdf_payload(body: dict[str, Any], job: dict[str, Any] | None) -> bytes | None:
    if job and isinstance(job.get("pdf_bytes"), (bytes, bytearray)):
        return bytes(job["pdf_bytes"])
    b64 = body.get("pdf_base64")
    if isinstance(b64, str) and b64.strip():
        raw = b64.strip()
        if "," in raw and raw.lower().startswith("data:"):
            raw = raw.split(",", 1)[1]
        return base64.b64decode(raw)
    return None


class FixtureStudioHandler(BaseHTTPRequestHandler):
    server_version = "FixtureStudio/1.0"

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        code, body, ctype = _json_bytes(payload, status)
        self._send(code, body, ctype)

    def _serve_static(self, rel: str) -> None:
        target = (STATIC_DIR / rel).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())):
            self._send_json({"error": "invalid path"}, 400)
            return
        if not target.is_file():
            self._send_json({"error": "not found"}, 404)
            return
        data = target.read_bytes()
        suffix = target.suffix.lower()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".ico": "image/x-icon",
        }.get(suffix, "application/octet-stream")
        self._send(200, data, ctype)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in {"/", "/index.html"}:
            self._serve_static("index.html")
            return
        if path.startswith("/static/"):
            self._serve_static(path[len("/static/") :])
            return
        if path == "/api/meta":
            self._send_json(
                {
                    "policy_types": list(POLICY_TYPES),
                    "default_correction_tag": "human_corrected",
                    "fixture_root_env": "FIXTURE_STUDIO_ROOT",
                }
            )
            return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/extract":
                self._handle_extract()
                return
            if path == "/api/save":
                self._handle_save()
                return
            self._send_json({"error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001 — surface tool errors to UI
            self._send_json(
                {
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                },
                500,
            )

    def _handle_extract(self) -> None:
        api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
        if not api_key:
            self._send_json({"error": "GEMINI_API_KEY is not set"}, 400)
            return

        form = _read_multipart(self)
        file_part = _form_file(form, "pdf")
        if not file_part:
            self._send_json({"error": "pdf file is required"}, 400)
            return
        pdf_bytes, source_filename = file_part
        if not pdf_bytes:
            self._send_json({"error": "pdf file is empty"}, 400)
            return

        policy_type = _form_value(form, "policy_type").strip() or None
        force_refresh = _form_value(form, "force_refresh", "false").lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

        from modules.extraction import process_pdf

        result, usage, error = process_pdf(
            pdf_bytes,
            api_key=api_key,
            user_policy_type=policy_type,
            force_refresh=force_refresh,
        )
        suggested = suggest_meta_from_extraction(
            result if isinstance(result, dict) else None,
            source_filename=source_filename,
            user_policy_type=policy_type,
        )
        job_id = uuid.uuid4().hex
        _JOBS[job_id] = {
            "pdf_bytes": pdf_bytes,
            "source_filename": source_filename,
            "raw": result if isinstance(result, dict) else None,
        }
        _trim_jobs()

        self._send_json(
            {
                "job_id": job_id,
                "raw": result,
                "usage": usage,
                "error": error,
                "suggested_meta": suggested,
                "source_filename": source_filename,
            }
        )

    def _handle_save(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw_body = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json({"error": "invalid JSON body"}, 400)
            return
        if not isinstance(body, dict):
            self._send_json({"error": "JSON object required"}, 400)
            return

        job_id = (body.get("job_id") or "").strip()
        job = _JOBS.get(job_id) if job_id else None

        fixture_id = (body.get("fixture_id") or "").strip()
        carrier = (body.get("carrier") or "").strip() or "generic"
        document_type = (body.get("document_type") or "").strip() or "unknown"
        policy_type = (body.get("policy_type") or "").strip() or "unknown"
        correction_tag = (body.get("correction_tag") or "human_corrected").strip()
        notes = body.get("notes")
        source_filename = (
            body.get("source_filename")
            or (job or {}).get("source_filename")
            or "document.pdf"
        )
        layout_fingerprint = body.get("layout_fingerprint") or ""

        mode = (body.get("mode") or "pack").strip().lower()
        raw = body.get("raw")
        corrected = body.get("corrected")

        if mode == "corrected":
            if not isinstance(corrected, dict):
                self._send_json({"error": "corrected JSON object is required"}, 400)
                return
            if not fixture_id:
                self._send_json({"error": "fixture_id is required"}, 400)
                return
            paths = save_corrected_only(
                carrier=carrier,
                document_type=document_type,
                fixture_id=fixture_id,
                policy_type=policy_type,
                source_filename=source_filename,
                corrected=corrected,
                correction_tag=correction_tag,
                notes=notes if isinstance(notes, str) else None,
                layout_fingerprint=layout_fingerprint
                if isinstance(layout_fingerprint, str)
                else None,
            )
            self._send_json({"ok": True, "paths": paths})
            return

        if not isinstance(raw, dict):
            self._send_json({"error": "raw JSON object is required"}, 400)
            return
        if not fixture_id:
            self._send_json({"error": "fixture_id is required"}, 400)
            return

        pdf_bytes = _decode_pdf_payload(body, job)
        if not pdf_bytes:
            self._send_json(
                {"error": "pdf missing — re-extract or include pdf_base64 / job_id"},
                400,
            )
            return

        include_corrected = body.get("include_corrected") is True and isinstance(
            corrected, dict
        )
        paths = save_fixture_pack(
            carrier=carrier,
            document_type=document_type,
            fixture_id=fixture_id,
            policy_type=policy_type,
            source_filename=source_filename,
            pdf_bytes=pdf_bytes,
            raw=raw,
            corrected=corrected if include_corrected else None,
            correction_tag=correction_tag,
            notes=notes if isinstance(notes, str) else None,
            layout_fingerprint=layout_fingerprint
            if isinstance(layout_fingerprint, str)
            else None,
        )
        self._send_json({"ok": True, "paths": paths})


def main() -> None:
    host = (os.getenv("FIXTURE_STUDIO_HOST") or DEFAULT_HOST).strip() or DEFAULT_HOST
    port = int(os.getenv("FIXTURE_STUDIO_PORT") or DEFAULT_PORT)
    if not (os.getenv("GEMINI_API_KEY") or "").strip():
        print(
            "Warning: GEMINI_API_KEY is not set; /api/extract will fail until it is.",
            file=sys.stderr,
        )
    server = ThreadingHTTPServer((host, port), FixtureStudioHandler)
    print(f"Fixture Studio listening on http://{host}:{port}")
    print(f"Static files: {STATIC_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.server_close()


if __name__ == "__main__":
    main()
