"""Child process of ``policyextract.pdf.sandbox``: read one PDF under OS limits.

Run as ``python -I -B _sandbox_child.py '<json options>'`` with the PDF on stdin,
started by file path so it runs the same from a source checkout and from an
installed wheel (``-I`` ignores ``PYTHONPATH`` and the working directory, so
``-m`` would only work once the package is installed). It writes one JSON
object to stdout and imports only the standard library and pypdf: never
library or application code, settings or secrets.

Statuses: ``ok`` (page count, and page text and size unless the page cap was
exceeded), ``encrypted``, ``unparseable``, and ``resource_limit`` (memory or
recursion ran out). CPU and memory limits are applied before the PDF is read;
the parent's wall-clock deadline covers platforms without them.
"""

from __future__ import annotations

import io
import json
import logging
import sys
import warnings

EXIT_RESOURCE_LIMIT = 3
_METADATA_MAX_KEYS = 32
_METADATA_MAX_CHARS = 256


def _apply_limits(cpu_seconds: int, memory_bytes: int) -> None:
    try:
        import resource
    except ImportError:  # Windows: the parent's deadline is the only bound.
        return
    # Past the CPU soft limit the kernel sends SIGXCPU, which ends the process.
    if cpu_seconds > 0:
        _lower_soft_limit(resource, resource.RLIMIT_CPU, cpu_seconds)
    # Past the address-space limit allocations fail with MemoryError. macOS
    # accepts but does not enforce RLIMIT_AS, so it is set on Linux only.
    if memory_bytes > 0 and sys.platform.startswith("linux"):
        _lower_soft_limit(resource, resource.RLIMIT_AS, memory_bytes)


def _lower_soft_limit(resource, kind: int, value: int) -> None:
    _, hard = resource.getrlimit(kind)
    if hard != resource.RLIM_INFINITY:
        value = min(value, hard)
    try:
        resource.setrlimit(kind, (value, hard))
    except (ValueError, OSError):
        pass


def _or_default(read, default):
    """An unreadable part reads as blank, as it did in process; running out of
    memory or recursion is the document's fault and ends the read."""
    try:
        return read()
    except (MemoryError, RecursionError):
        raise
    except Exception:
        return default


def _metadata(reader) -> dict[str, str]:
    items = _or_default(lambda: list((reader.metadata or {}).items())[:_METADATA_MAX_KEYS], [])
    return {
        str(key)[:_METADATA_MAX_CHARS]: str(value)[:_METADATA_MAX_CHARS] for key, value in items
    }


def _page(reader, index: int, page_chars: int) -> dict:
    page = _or_default(lambda: reader.pages[index], None)
    if page is None:
        return {"text": "", "width": 0.0, "height": 0.0}
    text = _or_default(lambda: page.extract_text() or "", "")
    width, height = _or_default(
        lambda: (float(page.mediabox.width), float(page.mediabox.height)), (0.0, 0.0)
    )
    return {"text": text[:page_chars], "width": width, "height": height}


def read(content: bytes, options: dict) -> dict:
    import pypdf

    try:
        reader = pypdf.PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            return {"status": "encrypted"}
        page_count = len(reader.pages)
    except (MemoryError, RecursionError):
        raise
    except Exception:
        return {"status": "unparseable"}
    result: dict = {"status": "ok", "page_count": page_count, "pages": [], "metadata": {}}
    max_pages = options.get("max_pages")
    if page_count < 1 or (max_pages is not None and page_count > int(max_pages)):
        # The parent refuses this document; reading its pages is wasted work.
        return result
    text_pages = options.get("text_pages")
    limit = page_count if text_pages is None else min(page_count, int(text_pages))
    page_chars = int(options["page_chars"])
    result["pages"] = [_page(reader, index, page_chars) for index in range(limit)]
    result["metadata"] = _metadata(reader)
    return result


def main() -> int:
    options = json.loads(sys.argv[1])
    _apply_limits(int(options.get("cpu_seconds") or 0), int(options.get("memory_bytes") or 0))
    # pypdf reports damaged structure through logging and warnings; none of it
    # may reach the parent's logs, since it can quote document content.
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    content = sys.stdin.buffer.read()
    try:
        result = read(content, options)
    except (MemoryError, RecursionError):
        sys.stdout.write('{"status": "resource_limit"}')
        return EXIT_RESOURCE_LIMIT
    sys.stdout.write(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
