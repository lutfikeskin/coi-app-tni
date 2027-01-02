"""Child process of ``policyextract.pdf.sandbox``: read one PDF under OS limits.

Run as ``python -I -B _sandbox_child.py '<json options>'`` with the PDF on stdin,
started by file path so it runs the same from a source checkout and from an
installed wheel (``-I`` ignores ``PYTHONPATH`` and the working directory, so
``-m`` would only work once the package is installed). It writes one JSON
header to stdout, followed by the PDF bytes for a slice. It imports only the standard library and pypdf: never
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
# Memory the parsed character maps kept for the document may take, so a PDF with
# many large maps is not pushed over the memory limit by the cache. One mapping
# takes about 200 bytes: a full 16-bit map is about 13 MB, and 15 of them fit.
_CMAP_CACHE_BYTES = 200 * 1024 * 1024
_CMAP_BYTES_PER_MAPPING = 200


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


def _parse_character_maps_once() -> None:
    """Make pypdf parse each distinct ``/ToUnicode`` map once in this process.

    pypdf builds a page's fonts from scratch for every page and form, and has no
    option to keep them. A map that covers all 16-bit codes takes about 50 ms, so a
    few pages with twenty such fonts took seconds. The parse depends only on the
    stream's decoded bytes, which are the cache key, so equal maps of different
    font objects are parsed once too. Pages share the parsed map, which text
    extraction only reads: copies would raise the peak memory of a page with many
    large maps, which is already close to the limit.

    ``_parse_to_unicode`` is private to pypdf. If a later version drops it or
    changes its arguments or result, the text is read without the cache. The wrapper
    must not raise on its own: pypdf drops a font whose parse ends in a TypeError.
    """
    from pypdf import _cmap

    parse = getattr(_cmap, "_parse_to_unicode", None)
    if parse is None:
        return
    cache: dict = {}
    free_bytes = _CMAP_CACHE_BYTES

    def parse_once(*args, **kwargs):
        nonlocal free_bytes
        if len(args) != 1 or kwargs:
            return parse(*args, **kwargs)
        font = args[0]
        # No stream (no map, a predefined name) or an unreadable one: pypdf decides.
        data = _or_default(lambda: font["/ToUnicode"].get_data(), None)
        if not isinstance(data, bytes):
            return parse(font)
        if data not in cache:
            parsed = parse(font)
            match parsed:
                case (dict(), list() as codes):
                    size = len(data) + len(codes) * _CMAP_BYTES_PER_MAPPING
                case _:
                    return parsed
            if size > free_bytes:
                return parsed
            free_bytes -= size
            cache[data] = parsed
        return cache[data]

    _cmap._parse_to_unicode = parse_once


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


class _BoundedPdf(io.BytesIO):
    """Stop the writer before it can buffer or emit an oversized slice."""

    def __init__(self, limit: int):
        super().__init__()
        self.limit = limit

    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > self.limit:
            raise OverflowError("PDF slice exceeds byte limit")
        return super().write(data)


def _slice(reader, indices: list[int], max_file_bytes: int) -> dict:
    import pypdf

    if not indices or any(type(i) is not int or not 0 <= i < len(reader.pages) for i in indices):
        return {"status": "invalid_selection"}
    writer = pypdf.PdfWriter()
    for index in indices:
        writer.add_page(reader.pages[index])
    output = _BoundedPdf(max_file_bytes)
    writer.write(output)
    output.seek(0)
    count = len(pypdf.PdfReader(output).pages)
    if count != len(indices):
        return {"status": "count_mismatch"}
    return {"status": "ok", "page_count": count, "slice": output.getvalue()}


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
    if "page_indices" in options:
        return _slice(reader, options["page_indices"], options["max_file_bytes"])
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
        _or_default(_parse_character_maps_once, None)
        result = read(content, options)
    except (MemoryError, RecursionError, OverflowError):
        sys.stdout.write('{"status": "resource_limit"}')
        return EXIT_RESOURCE_LIMIT
    output = result.pop("slice", b"")
    sys.stdout.buffer.write(json.dumps(result).encode("ascii") + b"\n")
    sys.stdout.buffer.write(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
