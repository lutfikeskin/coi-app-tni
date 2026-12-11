"""Public extraction entrypoints.

``process_pdf`` stays importable from this package, but it is resolved
lazily so a product-module leaf import cannot initialize the pipeline
and re-enter ``policyextract.ontology.registry``.
"""

__all__ = ["process_pdf"]


def __getattr__(name: str):
    if name == "process_pdf":
        from .entry import process_pdf

        return process_pdf
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
