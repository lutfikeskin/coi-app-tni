"""Validated settings used only by the FastAPI presentation."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlsplit

from core.platform.config import parse_csv


@dataclass(frozen=True)
class WebSettings:
    environment: str
    public_origin: str
    allowed_hosts: tuple[str, ...]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "WebSettings":
        source = env if env is not None else os.environ
        environment = (source.get("APP_ENV") or "development").strip().lower()
        public_origin = (source.get("WEB_PUBLIC_ORIGIN") or "http://127.0.0.1:8080").rstrip("/")
        origin = urlsplit(public_origin)
        if origin.scheme not in {"http", "https"} or not origin.hostname:
            raise ValueError("WEB_PUBLIC_ORIGIN must be an absolute HTTP(S) origin.")
        if origin.path not in {"", "/"} or origin.query or origin.fragment:
            raise ValueError("WEB_PUBLIC_ORIGIN must not contain a path, query, or fragment.")
        if environment == "production" and origin.scheme != "https":
            raise ValueError("WEB_PUBLIC_ORIGIN must use HTTPS in production.")

        allowed_hosts = parse_csv(source.get("WEB_ALLOWED_HOSTS"))
        if not allowed_hosts:
            allowed_hosts = (origin.hostname,)
            if environment != "production":
                allowed_hosts += ("localhost", "testserver")
        return cls(
            environment=environment,
            public_origin=public_origin,
            allowed_hosts=allowed_hosts,
        )
