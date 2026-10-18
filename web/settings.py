"""Validated settings used only by the FastAPI presentation."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from core.extraction_contract import ExtractionModelConfig, get_extraction_config
from core.gmail_service import GmailOAuthConfig
from core.platform.config import parse_csv
from core.platform.production import application_environment

_ASSET_VERSION_MAX_LEN = 64
_ASSET_VERSION_EXTRA = frozenset("._-")


def _asset_version_token(value: str) -> str:
    token = value.strip()
    if not token or len(token) > _ASSET_VERSION_MAX_LEN:
        return ""
    if not all(ch.isalnum() or ch in _ASSET_VERSION_EXTRA for ch in token):
        return ""
    return token


@dataclass(frozen=True)
class WebSettings:
    environment: str
    public_origin: str
    allowed_hosts: tuple[str, ...]
    session_absolute_hours: int = 8
    session_idle_minutes: int = 60
    # How often an open, visible tab refreshes the notification bell.
    notification_poll_seconds: int = 120
    recent_auth_minutes: int = 15
    redis_url: str = ""
    mutation_rate_limit: int = 60
    auth_rate_limit: int = 20
    require_google_auth_time: bool = False
    report_sync_row_limit: int = 500
    report_sync_byte_limit: int = 5_000_000
    report_jobs_inline_enabled: bool = False
    report_jobs_celery_enabled: bool = False
    extraction_jobs_inline_enabled: bool = False
    extraction_jobs_celery_enabled: bool = False
    extraction_upload_max_bytes: int = 25 * 1024 * 1024
    max_request_bytes: int = 1024 * 1024
    artifact_dir: str = ""
    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    s3_prefix: str = "artifacts"
    local_password: str = ""
    local_admin_email: str = "local-admin@localhost"
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    gmail_redirect_uri: str = ""
    gmail_token_encryption_key: str = ""
    gemini_api_key: str = ""
    openai_api_key: str = ""
    extraction_config: ExtractionModelConfig = field(default_factory=get_extraction_config)
    asset_version: str = "dev"

    def __post_init__(self) -> None:
        if self.report_sync_row_limit < 1 or self.report_sync_row_limit > 100_000:
            raise ValueError("report_sync_row_limit must be between 1 and 100000.")
        if self.report_sync_byte_limit < 1 or self.report_sync_byte_limit > 100_000_000:
            raise ValueError("report_sync_byte_limit must be between 1 and 100000000.")
        if (
            self.extraction_upload_max_bytes < 1
            or self.extraction_upload_max_bytes > 100 * 1024 * 1024
        ):
            raise ValueError("extraction_upload_max_bytes must be between 1 and 104857600.")
        if self.max_request_bytes < 1 or self.max_request_bytes > 100 * 1024 * 1024:
            raise ValueError("max_request_bytes must be between 1 and 104857600.")

    @property
    def gmail_oauth_config(self) -> GmailOAuthConfig | None:
        if not (
            self.google_client_id
            and self.google_client_secret
            and self.gmail_redirect_uri
            and self.gmail_token_encryption_key
        ):
            return None
        return GmailOAuthConfig(
            client_id=self.google_client_id,
            client_secret=self.google_client_secret,
            redirect_uri=self.gmail_redirect_uri,
        )

    @property
    def session_cookie_name(self) -> str:
        return "__Host-coi_session" if self.is_production else "coi_session"

    @property
    def session_cookie_secure(self) -> bool:
        return self.is_production

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def report_jobs_enabled(self) -> bool:
        return self.report_jobs_inline_enabled or self.report_jobs_celery_enabled

    @property
    def extraction_jobs_enabled(self) -> bool:
        return self.extraction_jobs_inline_enabled or self.extraction_jobs_celery_enabled

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> WebSettings:
        source = env if env is not None else os.environ
        environment = application_environment(source)
        public_origin = (source.get("WEB_PUBLIC_ORIGIN") or "http://127.0.0.1:8080").rstrip("/")
        origin = urlsplit(public_origin)
        if origin.scheme not in {"http", "https"} or not origin.hostname:
            raise ValueError("WEB_PUBLIC_ORIGIN must be an absolute HTTP(S) origin.")
        if origin.path not in {"", "/"} or origin.query or origin.fragment:
            raise ValueError("WEB_PUBLIC_ORIGIN must not contain a path, query, or fragment.")
        if environment == "production" and origin.scheme != "https":
            raise ValueError("WEB_PUBLIC_ORIGIN must use HTTPS in production.")
        local_password = (source.get("APP_PASSWORD") or "").strip()
        if environment == "production" and local_password:
            raise ValueError("APP_PASSWORD local login is not allowed in production.")
        gemini_api_key = (source.get("GEMINI_API_KEY") or "").strip()
        openai_api_key = (source.get("OPENAI_API_KEY") or "").strip()

        explicit_version = (source.get("WEB_ASSET_VERSION") or "").strip()
        if explicit_version:
            asset_version = _asset_version_token(explicit_version) or "dev"
        else:
            railway_sha = (source.get("RAILWAY_GIT_COMMIT_SHA") or "").strip()
            asset_version = _asset_version_token(railway_sha[:12]) or "dev"

        allowed_hosts = parse_csv(source.get("WEB_ALLOWED_HOSTS"))
        if not allowed_hosts:
            allowed_hosts = (origin.hostname,)
            if environment != "production":
                allowed_hosts += ("localhost", "testserver")
        return cls(
            environment=environment,
            public_origin=public_origin,
            allowed_hosts=allowed_hosts,
            session_absolute_hours=_bounded_duration(
                source.get("WEB_SESSION_ABSOLUTE_HOURS"), 8, maximum=168
            ),
            session_idle_minutes=_bounded_duration(
                source.get("WEB_SESSION_IDLE_MINUTES"), 60, maximum=1440
            ),
            recent_auth_minutes=_bounded_duration(
                source.get("WEB_RECENT_AUTH_MINUTES"), 15, maximum=120
            ),
            notification_poll_seconds=_notification_poll_seconds(
                source.get("WEB_NOTIFICATION_POLL_SECONDS")
            ),
            redis_url=(source.get("REDIS_URL") or "").strip(),
            mutation_rate_limit=_bounded_duration(
                source.get("WEB_MUTATION_RATE_LIMIT"), 60, maximum=10_000
            ),
            auth_rate_limit=_bounded_duration(
                source.get("WEB_AUTH_RATE_LIMIT"), 20, maximum=10_000
            ),
            require_google_auth_time=(
                (source.get("WEB_REQUIRE_GOOGLE_AUTH_TIME") or "").strip().lower()
                in {"1", "true", "yes", "on"}
            ),
            report_sync_row_limit=_bounded_setting(
                source.get("WEB_REPORT_SYNC_ROW_LIMIT"),
                500,
                maximum=100_000,
                name="WEB_REPORT_SYNC_ROW_LIMIT",
            ),
            report_sync_byte_limit=_bounded_setting(
                source.get("WEB_REPORT_SYNC_BYTE_LIMIT"),
                5_000_000,
                maximum=100_000_000,
                name="WEB_REPORT_SYNC_BYTE_LIMIT",
            ),
            report_jobs_inline_enabled=(
                environment != "production"
                and (source.get("WEB_REPORT_JOBS_INLINE") or "").strip().lower()
                in {"1", "true", "yes", "on"}
            ),
            report_jobs_celery_enabled=(
                (source.get("WEB_REPORT_JOBS_CELERY") or "").strip().lower()
                in {"1", "true", "yes", "on"}
            ),
            extraction_jobs_inline_enabled=(
                environment != "production"
                and (source.get("WEB_EXTRACTION_JOBS_INLINE") or "").strip().lower()
                in {"1", "true", "yes", "on"}
            ),
            extraction_jobs_celery_enabled=(
                (source.get("WEB_EXTRACTION_JOBS_CELERY") or "").strip().lower()
                in {"1", "true", "yes", "on"}
            ),
            extraction_upload_max_bytes=_bounded_setting(
                source.get("WEB_EXTRACTION_UPLOAD_MAX_BYTES"),
                25 * 1024 * 1024,
                maximum=100 * 1024 * 1024,
                name="WEB_EXTRACTION_UPLOAD_MAX_BYTES",
            ),
            max_request_bytes=_bounded_setting(
                source.get("WEB_MAX_REQUEST_BYTES"),
                1024 * 1024,
                maximum=100 * 1024 * 1024,
                name="WEB_MAX_REQUEST_BYTES",
            ),
            artifact_dir=(source.get("WEB_ARTIFACT_DIR") or "").strip(),
            s3_bucket=(source.get("WEB_S3_BUCKET") or "").strip(),
            s3_endpoint_url=(source.get("WEB_S3_ENDPOINT_URL") or "").strip(),
            s3_access_key=(source.get("WEB_S3_ACCESS_KEY") or "").strip(),
            s3_secret_key=(source.get("WEB_S3_SECRET_KEY") or "").strip(),
            s3_region=(source.get("WEB_S3_REGION") or "us-east-1").strip() or "us-east-1",
            s3_prefix=(source.get("WEB_S3_PREFIX") or "artifacts").strip() or "artifacts",
            local_password=local_password,
            local_admin_email=(source.get("WEB_LOCAL_ADMIN_EMAIL") or "local-admin@localhost")
            .strip()
            .lower(),
            google_client_id=(source.get("GOOGLE_OAUTH_CLIENT_ID") or "").strip(),
            google_client_secret=(source.get("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip(),
            google_redirect_uri=(source.get("GOOGLE_OAUTH_REDIRECT_URI") or "").strip(),
            gmail_redirect_uri=(source.get("GMAIL_OAUTH_REDIRECT_URI") or "").strip(),
            gmail_token_encryption_key=(source.get("GMAIL_TOKEN_ENCRYPTION_KEY") or "").strip(),
            gemini_api_key=gemini_api_key,
            openai_api_key=openai_api_key,
            extraction_config=get_extraction_config(source),
            asset_version=asset_version,
        )


def _bounded_setting(
    value: str | None,
    default: int,
    *,
    maximum: int,
    name: str,
) -> int:
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer.") from exc
    if parsed <= 0 or parsed > maximum:
        raise ValueError(f"{name} must be between 1 and {maximum}.")
    return parsed


def _notification_poll_seconds(value: str | None) -> int:
    parsed = _bounded_setting(value, 120, maximum=3600, name="WEB_NOTIFICATION_POLL_SECONDS")
    if parsed < 30:
        raise ValueError("WEB_NOTIFICATION_POLL_SECONDS must be between 30 and 3600.")
    return parsed


def _bounded_duration(value: str | None, default: int, *, maximum: int) -> int:
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError("Web session durations must be integers.") from exc
    if parsed <= 0 or parsed > maximum:
        raise ValueError(f"Web session duration must be between 1 and {maximum}.")
    return parsed
