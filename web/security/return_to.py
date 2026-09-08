"""Safe post-login return paths. Rejects open redirects."""

from __future__ import annotations

from urllib.parse import urlsplit


def safe_return_target(value: str | None, *, fallback: str = "/dashboard") -> str:
    target = (value or "").strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return fallback
    return target


def extract_safe_path(value: str | None, *, allowed_origins: tuple[str, ...]) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.startswith("/") and not raw.startswith("//") and "\\" not in raw:
        return safe_return_target(raw)
    parsed = urlsplit(raw)
    if not parsed.scheme or not parsed.netloc:
        return None
    origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    allowed = {item.rstrip("/") for item in allowed_origins if item}
    if origin not in allowed:
        return None
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return safe_return_target(path)
