"""Read-only Bitrix CRM client used by integration services."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Any

import requests


DEAL_ENTITY_TYPE_ID = 2
NEW_POLICY_NUMBER_FIELD = "ufCrm_1666791591446"
PREMIUM_PRICE_FIELD = "ufCrm_1676991837071"
NEW_EXPIRATION_DATE_FIELD = "ufCrm_1666791619566"
NEW_INSURANCE_COMPANY_FIELD = "ufCrm_1670578847414"
SOLD_STAGE_NAME_RE = re.compile(r"\b(sold|sold\s+aor)\b", re.IGNORECASE)


class BitrixApiError(RuntimeError):
    """Raised when Bitrix returns an HTTP or REST-level error."""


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


class BitrixClient:
    """Small wrapper around Bitrix inbound webhook REST calls."""

    def __init__(
        self,
        webhook_url: str,
        *,
        http_session: requests.Session | None = None,
        timeout: int = 30,
    ) -> None:
        clean_url = (webhook_url or "").strip().rstrip("/")
        if not clean_url:
            raise ValueError("Bitrix webhook URL is required.")
        if not clean_url.startswith("https://"):
            raise ValueError("Bitrix webhook URL must use https.")
        self.webhook_url = clean_url
        self.http = http_session or requests.Session()
        self.timeout = timeout

    def call(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.webhook_url}/{method}.json"
        try:
            response = self.http.post(url, json=payload or {}, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as exc:
            raise BitrixApiError(f"Bitrix request failed: {exc}") from exc
        except ValueError as exc:
            raise BitrixApiError("Bitrix returned a non-JSON response.") from exc
        if data.get("error"):
            message = data.get("error_description") or data.get("error") or "Unknown Bitrix error"
            raise BitrixApiError(str(message))
        return data

    def profile(self) -> dict[str, Any]:
        return self.call("profile").get("result") or {}

    def deal_fields(self) -> dict[str, Any]:
        result = self.call("crm.item.fields", {"entityTypeId": DEAL_ENTITY_TYPE_ID}).get("result") or {}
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

    def sold_stage_ids(self) -> list[str]:
        return [
            stage_id
            for stage_id, name in self.stage_options().items()
            if SOLD_STAGE_NAME_RE.search(name)
        ]

    def iter_deal_items(
        self,
        *,
        select: list[str],
        filter_: dict[str, Any] | None = None,
        order: dict[str, str] | None = None,
        page_size: int = 50,
        max_records: int | None = None,
    ):
        start: int | None = 0
        yielded = 0
        while start is not None:
            payload = {
                "entityTypeId": DEAL_ENTITY_TYPE_ID,
                "select": select,
                "filter": filter_ or {},
                "order": order or {"id": "DESC"},
                "start": start,
            }
            data = self.call("crm.item.list", payload)
            result = data.get("result") or {}
            for item in result.get("items") or []:
                yield item
                yielded += 1
                if max_records is not None and yielded >= max_records:
                    return
            next_start = data.get("next", result.get("next"))
            if next_start is None:
                return
            start = int(next_start)

    def fetch_premium_deals(
        self,
        *,
        max_records: int | None = 500,
        stage_ids: list[str] | None = None,
        require_premium: bool = True,
    ) -> list[dict[str, Any]]:
        fields = [
            "id",
            "title",
            "stageId",
            "categoryId",
            NEW_POLICY_NUMBER_FIELD,
            PREMIUM_PRICE_FIELD,
            NEW_EXPIRATION_DATE_FIELD,
            NEW_INSURANCE_COMPANY_FIELD,
        ]
        filter_: dict[str, Any] = {
            f"!{NEW_POLICY_NUMBER_FIELD}": "",
        }
        if require_premium:
            filter_[f"!{PREMIUM_PRICE_FIELD}"] = ""
        if stage_ids:
            filter_["@stageId"] = stage_ids
        return list(
            self.iter_deal_items(
                select=fields,
                filter_=filter_,
                max_records=max_records,
            )
        )
