"""Safe post-login return paths. Rejects open redirects."""

from __future__ import annotations


def safe_return_target(value: str | None, *, fallback: str = "/dashboard") -> str:
    target = (value or "").strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return fallback
    return target
