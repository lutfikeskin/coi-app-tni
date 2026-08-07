"""Request-scoped shared DocumentRepresentation parse for DI shadow runners."""

from __future__ import annotations

from typing import Callable

from core.document_intelligence_contracts import (
    DocumentRepresentation,
    SourceDocumentInput,
)
from modules.extraction.document_core_processor import process_document_core


def make_shared_process(
    inner: Callable[[SourceDocumentInput], DocumentRepresentation] = process_document_core,
) -> Callable[[SourceDocumentInput], DocumentRepresentation]:
    """Return a callable that parses once per source.sha256 for this request."""

    cache: dict[str, DocumentRepresentation] = {}

    def process(source_input: SourceDocumentInput) -> DocumentRepresentation:
        key = source_input.source.sha256.lower()
        cached = cache.get(key)
        if cached is not None:
            return cached
        representation = inner(source_input)
        cache[key] = representation
        return representation

    return process
