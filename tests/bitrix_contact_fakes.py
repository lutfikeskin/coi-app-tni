"""In-memory Bitrix answering deal contact links and contact details for tests."""

from __future__ import annotations

import json
from typing import ClassVar

from integrations.bitrix.client import BitrixClient

WEBHOOK = "https://tni.bitrix24.com/rest/7/secret-token/"


class _FakeResponse:
    headers: ClassVar[dict] = {}
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=None):
        body = json.dumps(self._payload).encode("utf-8")
        return iter([body])

    def close(self):
        return None


class FakeBitrixContacts:
    """Deals and contacts keyed by ID; records every call it answers.

    ``deals`` maps deal ID to ``{"contactId": ..., "contactIds": [...], "companyId": ...}``.
    ``contacts`` maps contact ID to a ``crm.contact.list`` row without ``ID``.
    Set ``fail_methods`` to make a method answer with a REST error.
    """

    def __init__(self, deals=None, contacts=None, *, on_call=None):
        self.deals = dict(deals or {})
        self.contacts = dict(contacts or {})
        self.fail_methods: set[str] = set()
        self.calls: list[tuple[str, dict]] = []
        self.on_call = on_call

    def post(self, url, json=None, timeout=None, **kwargs):
        method = url.rsplit("/", 1)[-1].removesuffix(".json")
        self.calls.append((method, json))
        if self.on_call is not None:
            self.on_call(method, json)
        if method in self.fail_methods:
            return _FakeResponse({"error": "ACCESS_DENIED", "error_description": "denied"})
        return _FakeResponse(self.answer(method, json or {}))

    def answer(self, method: str, payload: dict):
        if method == "crm.item.list":
            wanted = [str(deal_id) for deal_id in (payload.get("filter") or {}).get("@id", [])]
            items = [
                {"id": int(deal_id), **self.deals[deal_id]}
                for deal_id in wanted
                if deal_id in self.deals
            ]
            return {"result": {"items": items}}
        if method == "crm.contact.list":
            wanted = [
                str(contact_id) for contact_id in (payload.get("filter") or {}).get("@ID", [])
            ]
            rows = [{"ID": cid, **self.contacts[cid]} for cid in wanted if cid in self.contacts]
            return {"result": rows}
        if method == "crm.deal.contact.items.get":
            deal = self.deals.get(str(payload.get("id"))) or {}
            primary = str(deal.get("contactId") or "")
            return {
                "result": [
                    {"CONTACT_ID": int(cid), "IS_PRIMARY": "Y" if str(cid) == primary else "N"}
                    for cid in deal.get("contactIds") or []
                ]
            }
        raise AssertionError(f"unexpected Bitrix method {method}")

    def client(self) -> BitrixClient:
        return BitrixClient(WEBHOOK, http_session=self, sleep=lambda _seconds: None, min_interval=0)
