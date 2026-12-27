"""Read-only Bitrix CRM client used by integration services."""

from __future__ import annotations

import json
import re
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Self
from urllib.parse import urlparse

import requests

from integrations.bitrix.contacts import (
    BitrixContact,
    BitrixDealContacts,
    parse_contact_row,
    parse_deal_contacts,
)

DEAL_ENTITY_TYPE_ID = 2
NEW_POLICY_NUMBER_FIELD = "ufCrm_1666791591446"
PREMIUM_PRICE_FIELD = "ufCrm_1676991837071"
NEW_EXPIRATION_DATE_FIELD = "ufCrm_1666791619566"
NEW_INSURANCE_COMPANY_FIELD = "ufCrm_1670578847414"
# Bitrix's standard "Responsible" field, labeled "Sales manager" on the deal card.
SALES_MANAGER_FIELD = "assignedById"
RESPONSIBLE_AGENT_FIELD = "ufCrm_1671636465"
# "Responsible backoffice" on General pipeline deals (production portal, 2026-10-22).
BACK_OFFICE_FIELD = "ufCrm_1666878583"
# A deal's current policy: "Policy #" and "Expiration date". A renewal deal, copied
# about two months before expiration, carries these and no New policy # until a new
# policy is sold (production portal, 2026-10-22).
CURRENT_POLICY_NUMBER_FIELD = "ufCrm_1666787742492"
CURRENT_EXPIRATION_DATE_FIELD = "ufCrm_1666787756956"
# "Quoted [data/time]", set when a deal is quoted. The "Quoted" checkbox cannot be
# filtered on: every value matches every deal.
QUOTED_AT_FIELD = "ufCrm_1718092556"
# When a deal entered a General stage: the stage's [data/time] field, then its older
# [date] field (production portal, 2026-10-22). Stages not listed fall back to the
# deal's creation, which is when a renewal copy enters the Renewal stage.
STAGE_ENTERED_FIELDS = {
    "new": ("ufCrm_1718092358", "ufCrm_1673625123"),
    "need to call back": ("ufCrm_1718092376", "ufCrm_1673620966"),
    "did not answer": ("ufCrm_1718092392", "ufCrm_1673620983"),
    "collecting documents": ("ufCrm_1718092493", "ufCrm_1670236437"),
    "waiting for quote": ("ufCrm_1718092527", "ufCrm_1673622800"),
}
# Deal pipelines ("categories"). General holds one deal per policy; Customer
# Service holds one deal per customer request, carrying the related policy's
# New policy # and the same contact as its General deal.
GENERAL_CATEGORY_ID = 0
SERVICE_CATEGORY_ID = 6
SERVICE_SUBJECT_FIELD = "ufCrm_1760091956"
SERVICE_DESCRIPTION_FIELD = "ufCrm_1760092036"
SERVICE_SOURCE_FIELD = "ufCrm_1760093470920"
SERVICE_RESULT_FIELD = "ufCrm_1760093556607"
SERVICE_REFERENCE_FIELD = "ufCrm_1760619877"
# A service request's CSR is the deal's standard Responsible field; the "Responsible CSR"
# custom fields are empty or a copy of it (production portal, 2026-10-22).
SERVICE_RESPONSIBLE_FIELD = SALES_MANAGER_FIELD
CONTACT_LOOKUP_CHUNK = 50
# Deal fields every premium sync listing reads.
PREMIUM_DEAL_FIELDS = (
    "id",
    "title",
    "stageId",
    "categoryId",
    "updatedTime",
    NEW_POLICY_NUMBER_FIELD,
    PREMIUM_PRICE_FIELD,
    NEW_EXPIRATION_DATE_FIELD,
    NEW_INSURANCE_COMPANY_FIELD,
    "contactId",
    "contactIds",
    SALES_MANAGER_FIELD,
    RESPONSIBLE_AGENT_FIELD,
)
# Bitrix24 REST allows about 2 requests per second per portal and answers
# QUERY_LIMIT_EXCEEDED (HTTP 503) when the bucket is full. Stay under it and
# back off on throttling or transient gateway/network failures.
MIN_REQUEST_INTERVAL_SECONDS = 0.5
RETRY_DELAYS_SECONDS = (2.0, 5.0, 10.0)
RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503, 504})
RETRYABLE_ERROR_CODES = frozenset({"QUERY_LIMIT_EXCEEDED", "INTERNAL_SERVER_ERROR"})
SOLD_STAGE_NAME_RE = re.compile(r"\b(sold|sold\s+aor)\b", re.IGNORECASE)
CANCELED_STAGE_NAME_RE = re.compile(r"\bcancel+ed\b", re.IGNORECASE)
# Cancellation fields on the deal (production portal, 2026-09-29).
CANCELED_REASON_FIELD = "ufCrm_1783942300"  # enumeration "Canceled Reason"
CANCELED_REASON_TEXT_FIELD = "ufCrm_1674145782274"  # free text "Cancelled policy reason"
CANCELED_DATE_FIELD = "ufCrm_1674658090"  # date "Cancelled [date]"
# Bounds on what the configured endpoint may make us read or follow. Bitrix
# pages are ~50 deals; a real portal is far below either ceiling.
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
DEAL_LIST_MAX_PAGES = 2000
DEAL_LIST_MAX_RECORDS = 50_000
_RESPONSE_CHUNK_BYTES = 64 * 1024
USER_PROFILE_CACHE_MAX_ENTRIES = 512
USER_PROFILE_CACHE_TTL_SECONDS = 300.0
USER_PROFILE_NEGATIVE_TTL_SECONDS = 60.0


def portal_base_url(webhook_url: str) -> str:
    """Return the portal origin of a webhook URL; never the path, which holds the token."""
    parsed = urlparse((webhook_url or "").strip())
    if parsed.scheme != "https" or not parsed.netloc:
        return ""
    return f"https://{parsed.netloc}"


def deal_url(portal_url: str, deal_id: str | None) -> str:
    deal = str(deal_id or "").strip()
    if not portal_url or not deal.isdigit():
        return ""
    return f"{portal_url}/crm/deal/details/{deal}/"


def stage_status(name: str, semantics: str) -> str:
    """A deal stage as open, won, lost or canceled.

    Canceled is an "apology" stage named canceled (``canceled_stage_ids``); other
    failure and apology stages are lost, even when named sold ("Not Sold"). Won is
    a stage Bitrix calls a success or one named sold (``sold_stage_ids``, which the
    premium sync reads, goes by the name alone).
    """
    if semantics == "apology" and CANCELED_STAGE_NAME_RE.search(name):
        return "canceled"
    if semantics in ("failure", "apology"):
        return "lost"
    if SOLD_STAGE_NAME_RE.search(name) or semantics == "success":
        return "won"
    return "open"


def user_display_name(row: dict[str, Any], *, middle: bool = False) -> str:
    """A Bitrix user's first and last name, whitespace collapsed; ``middle`` adds SECOND_NAME."""

    keys = ("NAME", "SECOND_NAME", "LAST_NAME") if middle else ("NAME", "LAST_NAME")
    return " ".join(" ".join(str(row.get(key) or "") for key in keys).split())


def _unique_ids(values: Iterable[Any]) -> list[str]:
    seen: dict[str, None] = {}
    for value in values:
        text = str(value or "").strip()
        if text.isdigit() and text != "0":
            seen.setdefault(text, None)
    return list(seen)


class BitrixApiError(RuntimeError):
    """Raised when Bitrix returns an HTTP or REST-level error.

    ``code`` is Bitrix's own error code (``ACCESS_DENIED``, ``CHAT_NOT_FOUND``...)
    when Bitrix answered and refused the call. It is None for timeouts, gateway
    errors and rate limits, where the same call may succeed later.
    """

    def __init__(self, message: str = "", *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class _RetryableBitrixError(BitrixApiError):
    """Throttling or a transient failure; the same call may succeed later."""


class _RefusedBitrixError(_RetryableBitrixError):
    """Bitrix refused the call for its rate limit, so the method did not run."""


@dataclass(frozen=True)
class BitrixMoney:
    amount: Decimal
    currency: str

    @property
    def display(self) -> str:
        if self.currency.upper() == "USD":
            return f"${self.amount:,.2f}"
        return f"{self.amount:,.2f} {self.currency.upper()}"


def parse_bitrix_money(value: Any) -> BitrixMoney | None:
    """Parse Bitrix money fields, usually shaped like '31525|USD'."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    amount_text, _, currency = text.partition("|")
    amount_text = amount_text.replace("$", "").replace(",", "").strip()
    try:
        amount = Decimal(amount_text)
    except (InvalidOperation, ValueError):
        return None
    return BitrixMoney(amount=amount, currency=(currency or "USD").strip() or "USD")


@dataclass(frozen=True)
class BitrixUserProfile:
    name: str
    email: str


class BitrixRateLimiter:
    """Thread-safe per-webhook rate limiter that reserves strictly spaced slots."""

    def __init__(
        self,
        min_interval: float = MIN_REQUEST_INTERVAL_SECONDS,
        *,
        clock=time.monotonic,
        sleep=time.sleep,
    ) -> None:
        self.min_interval = float(min_interval)
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_slot: float | None = None

    def wait(self, *, min_interval: float | None = None, sleep=None) -> float:
        """Reserve the next request slot atomically, then sleep outside the lock."""
        interval = self.min_interval if min_interval is None else float(min_interval)
        sleep_fn = self._sleep if sleep is None else sleep
        with self._lock:
            now = self._clock()
            if interval <= 0:
                return now
            if self._next_slot is None or now >= self._next_slot:
                slot = now
                wait_seconds = 0.0
            else:
                slot = self._next_slot
                wait_seconds = slot - now
            self._next_slot = slot + interval
        if wait_seconds > 0:
            sleep_fn(wait_seconds)
        return slot


class BitrixUserProfileCache:
    """Bounded, thread-safe, TTL-expiring cache for Bitrix user profiles."""

    def __init__(
        self,
        *,
        max_entries: int = USER_PROFILE_CACHE_MAX_ENTRIES,
        ttl_seconds: float = USER_PROFILE_CACHE_TTL_SECONDS,
        negative_ttl_seconds: float = USER_PROFILE_NEGATIVE_TTL_SECONDS,
        clock=time.monotonic,
    ) -> None:
        self.max_entries = int(max_entries)
        self.ttl_seconds = float(ttl_seconds)
        self.negative_ttl_seconds = float(negative_ttl_seconds)
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[BitrixUserProfile, float]] = OrderedDict()

    def get(self, user_id: str) -> BitrixUserProfile | None:
        with self._lock:
            entry = self._entries.get(user_id)
            if entry is None:
                return None
            profile, expires_at = entry
            if self._clock() >= expires_at:
                self._entries.pop(user_id, None)
                return None
            self._entries.move_to_end(user_id)
            return profile

    def set(self, user_id: str, profile: BitrixUserProfile) -> None:
        ttl = (
            self.negative_ttl_seconds
            if not profile.name and not profile.email
            else self.ttl_seconds
        )
        if self.max_entries <= 0 or ttl <= 0:
            return
        with self._lock:
            now = self._clock()
            self._entries[user_id] = (profile, now + ttl)
            self._entries.move_to_end(user_id)
            if len(self._entries) > self.max_entries:
                expired = [k for k, (_, exp) in self._entries.items() if now >= exp]
                for key in expired:
                    self._entries.pop(key, None)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def __len__(self) -> int:
        with self._lock:
            now = self._clock()
            expired = [k for k, (_, exp) in self._entries.items() if now >= exp]
            for key in expired:
                self._entries.pop(key, None)
            return len(self._entries)


def _close_http_sessions(sessions: list[requests.Session], lock: threading.Lock) -> None:
    with lock:
        owned = list(sessions)
        sessions.clear()
    for session in owned:
        with suppress(Exception):
            session.close()


class BitrixClient:
    """Small wrapper around Bitrix inbound webhook REST calls."""

    def __init__(
        self,
        webhook_url: str,
        *,
        http_session: requests.Session | None = None,
        timeout: int = 30,
        min_interval: float | None = None,
        retry_delays: tuple[float, ...] = RETRY_DELAYS_SECONDS,
        sleep=None,
        clock=time.monotonic,
        rate_limiter: BitrixRateLimiter | None = None,
        profile_cache: BitrixUserProfileCache | None = None,
    ) -> None:
        clean_url = (webhook_url or "").strip().rstrip("/")
        if not clean_url:
            raise ValueError("Bitrix webhook URL is required.")
        if not clean_url.startswith("https://"):
            raise ValueError("Bitrix webhook URL must use https.")
        self.webhook_url = clean_url
        self.timeout = timeout
        effective_interval = (
            float(min_interval)
            if min_interval is not None
            else (
                rate_limiter.min_interval
                if rate_limiter is not None
                else MIN_REQUEST_INTERVAL_SECONDS
            )
        )
        effective_sleep = (
            sleep
            if sleep is not None
            else (rate_limiter._sleep if rate_limiter is not None else time.sleep)
        )
        self.min_interval = effective_interval
        self.retry_delays = tuple(retry_delays)
        self._sleep = effective_sleep
        self._clock = clock
        self._rate_limiter = (
            rate_limiter
            if rate_limiter is not None
            else BitrixRateLimiter(effective_interval, clock=clock, sleep=effective_sleep)
        )
        self._profile_cache = (
            profile_cache if profile_cache is not None else BitrixUserProfileCache(clock=clock)
        )
        self._state = threading.local()
        self._external_http_session = http_session
        self._owned_sessions: list[requests.Session] = []
        self._owned_sessions_lock = threading.Lock()
        self._http_finalizer = (
            weakref.finalize(
                self, _close_http_sessions, self._owned_sessions, self._owned_sessions_lock
            )
            if http_session is None
            else None
        )

    @property
    def http(self) -> requests.Session:
        if self._external_http_session is not None:
            return self._external_http_session
        session = getattr(self._state, "http_session", None)
        if session is None:
            session = requests.Session()
            self._state.http_session = session
            with self._owned_sessions_lock:
                self._owned_sessions.append(session)
        return session

    @property
    def last_list_truncated(self) -> bool:
        return bool(getattr(self._state, "last_list_truncated", False))

    @last_list_truncated.setter
    def last_list_truncated(self, value: bool) -> None:
        self._state.last_list_truncated = bool(value)

    @property
    def last_links_complete(self) -> bool:
        return bool(getattr(self._state, "last_links_complete", True))

    @last_links_complete.setter
    def last_links_complete(self, value: bool) -> None:
        self._state.last_links_complete = bool(value)

    def close(self) -> None:
        if hasattr(self._state, "http_session"):
            delattr(self._state, "http_session")
        if self._external_http_session is None:
            _close_http_sessions(self._owned_sessions, self._owned_sessions_lock)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        retry_refused_only: bool = False,
        retry: bool = True,
    ) -> dict[str, Any]:
        """Call ``method``, retrying transient failures unless ``retry=False``.

        ``retry_refused_only`` is for calls that must not run twice (posting a
        chat message): they are retried only when Bitrix refused them for its
        rate limit, never after a timeout or a gateway error, when the first
        attempt may already have taken effect.
        """
        delays = self.retry_delays if retry else ()
        for delay in (*delays, None):
            try:
                return self._call_once(method, payload)
            except _RetryableBitrixError as exc:
                refused = isinstance(exc, _RefusedBitrixError)
                if delay is None or (retry_refused_only and not refused):
                    raise BitrixApiError(str(exc)) from None
                self._sleep(delay)
        raise AssertionError("unreachable")

    def _throttle(self) -> float:
        return self._rate_limiter.wait(min_interval=self.min_interval, sleep=self._sleep)

    def _call_once(self, method: str, payload: dict[str, Any] | None) -> dict[str, Any]:
        # The request URL carries the webhook token; never put it in a message.
        url = f"{self.webhook_url}/{method}.json"
        self._throttle()
        try:
            response = self.http.post(url, json=payload or {}, timeout=self.timeout, stream=True)
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise _RetryableBitrixError(
                f"Bitrix {method} request failed: {type(exc).__name__}"
            ) from None
        except requests.RequestException as exc:
            raise BitrixApiError(f"Bitrix {method} request failed: {type(exc).__name__}") from None
        status = getattr(response, "status_code", None)
        try:
            data = self._read_json_body(method, response)
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
        error_code = str(data.get("error") or "") if isinstance(data, dict) else ""
        if status == 429 or error_code == "QUERY_LIMIT_EXCEEDED":
            detail = error_code or f"HTTP {status}"
            raise _RefusedBitrixError(f"Bitrix {method} request failed: {detail}")
        if status in RETRYABLE_HTTP_STATUSES or error_code in RETRYABLE_ERROR_CODES:
            detail = error_code or f"HTTP {status}"
            raise _RetryableBitrixError(f"Bitrix {method} request failed: {detail}")
        try:
            response.raise_for_status()
        except requests.RequestException:
            detail = error_code or f"HTTP {status}"
            raise BitrixApiError(
                f"Bitrix {method} request failed: {detail}", code=error_code or None
            ) from None
        if not isinstance(data, dict):
            raise BitrixApiError("Bitrix returned a non-JSON response.")
        if data.get("error"):
            message = data.get("error_description") or data.get("error") or "Unknown Bitrix error"
            raise BitrixApiError(str(message), code=str(data["error"]))
        return data

    @staticmethod
    def _read_json_body(method: str, response: Any) -> Any:
        """Decode the body after reading at most MAX_RESPONSE_BYTES of it."""
        headers = getattr(response, "headers", None) or {}
        declared = str(headers.get("Content-Length") or "").strip()
        if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            raise BitrixApiError(f"Bitrix {method} response exceeded {MAX_RESPONSE_BYTES} bytes.")
        chunks: list[bytes] = []
        total = 0
        try:
            for chunk in response.iter_content(chunk_size=_RESPONSE_CHUNK_BYTES):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise BitrixApiError(
                        f"Bitrix {method} response exceeded {MAX_RESPONSE_BYTES} bytes."
                    )
                chunks.append(chunk)
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise _RetryableBitrixError(
                f"Bitrix {method} request failed: {type(exc).__name__}"
            ) from None
        body = b"".join(chunks)
        if not body:
            return None
        try:
            return json.loads(body)
        except ValueError:
            return None

    def profile(self) -> dict[str, Any]:
        return self.call("profile").get("result") or {}

    def deal_fields(self) -> dict[str, Any]:
        result = (
            self.call("crm.item.fields", {"entityTypeId": DEAL_ENTITY_TYPE_ID}).get("result") or {}
        )
        return result.get("fields") or {}

    def enum_options(self, field_name: str) -> dict[str, str]:
        field = self.deal_fields().get(field_name) or {}
        items = field.get("items") or []
        return {
            str(item.get("ID")): str(item.get("VALUE") or "").strip()
            for item in items
            if item.get("ID") is not None and str(item.get("VALUE") or "").strip()
        }

    def stage_options(self) -> dict[str, str]:
        result = self.call("crm.status.list").get("result") or []
        return {
            str(row.get("STATUS_ID")): str(row.get("NAME") or "").strip()
            for row in result
            if str(row.get("ENTITY_ID") or "").startswith("DEAL_STAGE")
            and row.get("STATUS_ID") is not None
            and str(row.get("NAME") or "").strip()
        }

    def deal_stage_semantics(self) -> dict[str, str]:
        """Stage id to Bitrix's meaning: process (open), success, failure or apology."""

        result = self.call("crm.status.list").get("result") or []
        return {
            str(row.get("STATUS_ID")): str((row.get("EXTRA") or {}).get("SEMANTICS") or "process")
            for row in result
            if str(row.get("ENTITY_ID") or "").startswith("DEAL_STAGE")
            and row.get("STATUS_ID") is not None
        }

    def deal_stages(self) -> list[dict[str, Any]]:
        """Every deal stage from one request: id, name, Bitrix meaning and pipeline id.

        Bitrix lists the General pipeline's stages as ``DEAL_STAGE`` and another
        pipeline's as ``DEAL_STAGE_<category id>``.
        """
        stages = []
        for row in self.call("crm.status.list").get("result") or []:
            entity = str(row.get("ENTITY_ID") or "")
            if not entity.startswith("DEAL_STAGE") or row.get("STATUS_ID") is None:
                continue
            suffix = entity.removeprefix("DEAL_STAGE").removeprefix("_")
            category = int(suffix) if suffix.isdigit() else None
            stages.append(
                {
                    "id": str(row.get("STATUS_ID")),
                    "name": str(row.get("NAME") or "").strip(),
                    "semantics": str((row.get("EXTRA") or {}).get("SEMANTICS") or "process"),
                    "category_id": GENERAL_CATEGORY_ID if not suffix else category,
                    "sort": int(row["SORT"]) if str(row.get("SORT") or "").isdigit() else 0,
                }
            )
        return stages

    def sold_stage_ids(self) -> list[str]:
        return [
            stage_id
            for stage_id, name in self.stage_options().items()
            if SOLD_STAGE_NAME_RE.search(name)
        ]

    def canceled_stage_ids(self) -> list[str]:
        """Deal stages that mean a canceled policy: Bitrix "apology" stages named canceled."""
        names = self.stage_options()
        return [
            stage_id
            for stage_id, meaning in self.deal_stage_semantics().items()
            if meaning == "apology" and CANCELED_STAGE_NAME_RE.search(names.get(stage_id, ""))
        ]

    def fetch_canceled_deals(self, stage_ids: list[str]) -> list[dict[str, Any]]:
        """Every deal in the given canceled stages, with the fields the import reads."""
        if not stage_ids:
            return []
        return list(
            self.iter_deal_items(
                select=[
                    "id",
                    "stageId",
                    NEW_POLICY_NUMBER_FIELD,
                    CANCELED_REASON_FIELD,
                    CANCELED_REASON_TEXT_FIELD,
                    CANCELED_DATE_FIELD,
                    "comments",
                ],
                filter_={"@stageId": stage_ids},
            )
        )

    def iter_deal_items(
        self,
        *,
        select: list[str],
        filter_: dict[str, Any] | None = None,
        order: dict[str, str] | None = None,
        page_size: int = 50,
        max_records: int | None = None,
        max_pages: int = DEAL_LIST_MAX_PAGES,
    ):
        start: int | None = 0
        yielded = 0
        pages = 0
        seen_starts: set[int] = set()
        # Callers asking for "everything" still get a ceiling; the endpoint is
        # configuration, not a trusted party.
        record_cap = (
            DEAL_LIST_MAX_RECORDS
            if max_records is None
            else min(int(max_records), DEAL_LIST_MAX_RECORDS)
        )
        self.last_list_truncated = False
        while start is not None:
            if pages >= max_pages or start in seen_starts:
                self.last_list_truncated = True
                return
            seen_starts.add(start)
            pages += 1
            payload = {
                "entityTypeId": DEAL_ENTITY_TYPE_ID,
                "select": select,
                "filter": filter_ or {},
                "order": order or {"id": "DESC"},
                "start": start,
            }
            data = self.call("crm.item.list", payload)
            result = data.get("result") or {}
            items = result.get("items") or []
            next_start = data.get("next", result.get("next"))
            for index, item in enumerate(items):
                yield item
                yielded += 1
                if yielded >= record_cap:
                    # Truncated only when deals remain; a cap that lands on the
                    # last deal of the last page still covers the full listing.
                    more_on_page = index + 1 < len(items)
                    self.last_list_truncated = more_on_page or next_start is not None
                    return
            if next_start is None:
                return
            try:
                next_value = int(next_start)
            except (TypeError, ValueError):
                self.last_list_truncated = True
                return
            if not items or next_value <= start:
                # A cursor that does not advance, or a page with no deals but
                # a "next" cursor, would loop forever on a hostile endpoint.
                self.last_list_truncated = True
                return
            start = next_value

    def collect_deal_items(
        self,
        *,
        select: list[str],
        filter_: dict[str, Any] | None = None,
        order: dict[str, str] | None = None,
        page_size: int = 50,
        max_records: int | None = None,
        max_pages: int = DEAL_LIST_MAX_PAGES,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Collect deal items and return ``(items, truncated)`` as operation-local state."""
        items = list(
            self.iter_deal_items(
                select=select,
                filter_=filter_,
                order=order,
                page_size=page_size,
                max_records=max_records,
                max_pages=max_pages,
            )
        )
        return items, self.last_list_truncated

    def fetch_premium_deals(
        self,
        *,
        max_records: int | None = 500,
        stage_ids: list[str] | None = None,
        require_premium: bool = True,
    ) -> list[dict[str, Any]]:
        filter_: dict[str, Any] = {
            f"!{NEW_POLICY_NUMBER_FIELD}": "",
        }
        if require_premium:
            filter_[f"!{PREMIUM_PRICE_FIELD}"] = ""
        if stage_ids:
            filter_["@stageId"] = stage_ids
        return list(
            self.iter_deal_items(
                select=list(PREMIUM_DEAL_FIELDS),
                filter_=filter_,
                max_records=max_records,
            )
        )

    def fetch_changed_deals(self, since: str) -> list[dict[str, Any]]:
        """Deals modified after ``since`` (ISO 8601), in any stage, with or without a number.

        The caller also sees deals that left the eligible stages or lost their
        policy number, so it can drop them from the deal index.
        """
        return list(
            self.iter_deal_items(
                select=list(PREMIUM_DEAL_FIELDS),
                filter_={">updatedTime": since},
            )
        )

    def fetch_deals_by_ids(self, deal_ids: Iterable[Any]) -> list[dict[str, Any]]:
        """Deals by ID, in chunks of 50, with the premium sync's fields."""
        ids = _unique_ids(deal_ids)
        items: list[dict[str, Any]] = []
        complete = True
        for index in range(0, len(ids), CONTACT_LOOKUP_CHUNK):
            chunk = ids[index : index + CONTACT_LOOKUP_CHUNK]
            items.extend(
                self.iter_deal_items(
                    select=list(PREMIUM_DEAL_FIELDS),
                    filter_={"@id": [int(deal_id) for deal_id in chunk]},
                    max_records=len(chunk),
                )
            )
            complete = complete and not self.last_list_truncated
        self.last_list_truncated = not complete
        return items

    def contact_emails(self, contact_ids: Iterable[Any]) -> dict[str, str]:
        """Map contact ID to its first email address."""
        ids = _unique_ids(contact_ids)
        emails: dict[str, str] = {}
        for index in range(0, len(ids), CONTACT_LOOKUP_CHUNK):
            chunk = ids[index : index + CONTACT_LOOKUP_CHUNK]
            data = self.call(
                "crm.contact.list",
                {"filter": {"@ID": chunk}, "select": ["ID", "EMAIL"]},
            )
            for row in data.get("result") or []:
                for entry in row.get("EMAIL") or []:
                    value = str((entry or {}).get("VALUE") or "").strip()
                    if value:
                        emails[str(row.get("ID"))] = value
                        break
        return emails

    def fetch_deal_contact_links(
        self, deal_ids: Iterable[Any]
    ) -> tuple[dict[str, BitrixDealContacts], bool]:
        """Map deal ID to contacts and company, returning ``(links, complete)``."""
        ids = _unique_ids(deal_ids)
        links: dict[str, BitrixDealContacts] = {}
        complete = True
        for index in range(0, len(ids), CONTACT_LOOKUP_CHUNK):
            chunk = ids[index : index + CONTACT_LOOKUP_CHUNK]
            chunk_items, truncated = self.collect_deal_items(
                select=["id", "contactId", "contactIds", "companyId"],
                filter_={"@id": [int(deal_id) for deal_id in chunk]},
                max_records=len(chunk),
            )
            for item in chunk_items:
                parsed = parse_deal_contacts(item)
                if parsed is not None and parsed.deal_id in chunk:
                    links[parsed.deal_id] = parsed
            complete = complete and not truncated
        self.last_links_complete = complete
        return links, complete

    def deal_contact_links(self, deal_ids: Iterable[Any]) -> dict[str, BitrixDealContacts]:
        """Map deal ID to its primary contact, all contacts, and company.

        Sets ``last_links_complete`` to False when any chunk could not be read
        in full; deals missing from the result were then not proven absent.
        """
        links, _ = self.fetch_deal_contact_links(deal_ids)
        return links

    def contact_details(self, contact_ids: Iterable[Any]) -> dict[str, BitrixContact]:
        """Map contact ID to its name, job title, phones, and emails."""
        ids = _unique_ids(contact_ids)
        contacts: dict[str, BitrixContact] = {}
        for index in range(0, len(ids), CONTACT_LOOKUP_CHUNK):
            chunk = ids[index : index + CONTACT_LOOKUP_CHUNK]
            data = self.call(
                "crm.contact.list",
                {
                    "filter": {"@ID": chunk},
                    "select": ["ID", "NAME", "LAST_NAME", "POST", "PHONE", "EMAIL"],
                },
            )
            for row in data.get("result") or []:
                parsed = parse_contact_row(row) if isinstance(row, dict) else None
                if parsed is not None and parsed.contact_id in chunk:
                    contacts[parsed.contact_id] = parsed
        return contacts

    def user_profiles(self, user_ids: Iterable[Any]) -> dict[str, BitrixUserProfile]:
        """Map Bitrix user ID to name and email. Needs the user_basic webhook scope.

        Profiles are cached in a bounded TTL cache, so repeated lookups for the
        same users share one ``user.get`` call while missing lookups still expire.
        """
        profiles: dict[str, BitrixUserProfile] = {}
        for user_id in _unique_ids(user_ids):
            cached = self._profile_cache.get(user_id)
            if cached is None:
                data = self.call("user.get", {"ID": user_id})
                found: BitrixUserProfile | None = None
                for row in data.get("result") or []:
                    row_id = str(row.get("ID") or "").strip()
                    email = str(row.get("EMAIL") or "").strip().lower()
                    profile = BitrixUserProfile(user_display_name(row), email)
                    if row_id:
                        self._profile_cache.set(row_id, profile)
                        if row_id == user_id:
                            found = profile
                if found is None:
                    found = BitrixUserProfile("", "")
                    self._profile_cache.set(user_id, found)
                cached = found
            profiles[user_id] = cached
        return profiles

    def user_names(self, user_ids: Iterable[Any]) -> dict[str, str]:
        """Map Bitrix user ID to display name. Needs the user_basic webhook scope."""
        return {uid: p.name for uid, p in self.user_profiles(user_ids).items() if p.name}

    def user_emails(self, user_ids: Iterable[Any]) -> dict[str, str]:
        """Map Bitrix user ID to lowercased email. Needs the user_basic webhook scope."""
        return {uid: p.email for uid, p in self.user_profiles(user_ids).items() if p.email}

    def find_users(self, text: str) -> dict[str, str]:
        """Map Bitrix user ID to display name for active staff found by ``text``.

        ``user.search`` FIND matches the start of words in a user's name, position
        or department, so callers still check the names. Names include the middle
        name, so a search with it still matches. Reads the first 50 matches. Needs
        the user_basic webhook scope.
        """
        data = self.call(
            "user.search",
            {"FILTER": {"FIND": text, "ACTIVE": True, "USER_TYPE": "employee"}},
        )
        return _user_rows(data.get("result") or [], middle=True)

    def active_staff(self, *, max_records: int = 200) -> dict[str, str]:
        """Map Bitrix user ID to display name for active staff, 50 a page, at most ``max_records``.

        Needs the user_basic webhook scope.
        """
        names: dict[str, str] = {}
        start = 0
        while len(names) < max_records:
            data = self.call(
                "user.get",
                {"FILTER": {"ACTIVE": True, "USER_TYPE": "employee"}, "start": start},
            )
            rows = data.get("result") or []
            names |= _user_rows(rows)
            try:
                next_start = int(data.get("next"))
            except (TypeError, ValueError):
                break
            if not rows or next_start <= start:
                break
            start = next_start
        return dict(list(names.items())[:max_records])


def _user_rows(rows: list[dict[str, Any]], *, middle: bool = False) -> dict[str, str]:
    names: dict[str, str] = {}
    for row in rows:
        uid, name = str(row.get("ID") or "").strip(), user_display_name(row, middle=middle)
        if uid.isdigit() and uid != "0" and name:
            names[uid] = name
    return names
