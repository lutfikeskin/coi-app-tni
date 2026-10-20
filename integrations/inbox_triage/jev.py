"""TypeSafe Jev adapter: is this email a COI request?

Jev is a "System One" model: it answers typed questions with probabilities
and writes no text. One request per email asks four questions. Email text is
customer-controlled, so it only ever goes in ``state``; it never changes the
questions, and the answers only feed thresholds in code.
"""

from __future__ import annotations

from typing import Any

import requests

from core.application.inbox_triage.contracts import GateResult, InboxMessage, InboxProviderError

STATE_MAX_CHARS = 4000

QUESTIONS: dict[str, dict[str, Any]] = {
    "is_coi_request": {
        "type": "noul",
        "instructions": (
            "The email asks an insurance agency to issue, send, resend or update a "
            "Certificate of Insurance (COI), or to put a company on a certificate as "
            "certificate holder, additional insured or lienholder."
        ),
    },
    "is_endorsement_request": {
        "type": "noul",
        "instructions": (
            "The email asks to change an insurance policy: add or remove a driver, "
            "vehicle or trailer, or change a coverage or limit."
        ),
    },
    "is_automated": {
        "type": "noul",
        "instructions": (
            "The email was sent by an automated system (newsletter, notification, "
            "receipt, marketing or no-reply sender) rather than written by a person."
        ),
    },
    "urgency": {
        "type": "score",
        "instructions": "How soon the sender needs what they ask for.",
        "criteria": [
            "No deadline mentioned",
            "Needed within a day or two",
            "Needed right now, today, or a load or job is waiting on it",
        ],
    },
}


def build_state(message: InboxMessage) -> str:
    text = f"From: {message.sender}\nSubject: {message.subject}\n\n{message.body}"
    return text[:STATE_MAX_CHARS]


class JevGate:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: int = 30,
        http: Any = None,
    ) -> None:
        self.api_key = api_key
        self.url = f"{base_url.rstrip('/')}/systemone"
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.http = http or requests

    def assess(self, message: InboxMessage) -> GateResult:
        try:
            response = self.http.post(
                self.url,
                json={"model": self.model, "state": build_state(message), "questions": QUESTIONS},
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            raise InboxProviderError("jev_timeout") from exc
        except requests.RequestException as exc:
            raise InboxProviderError("jev_unreachable") from exc
        if response.status_code == 429:
            raise InboxProviderError("jev_rate_limited")
        if response.status_code in {401, 403}:
            raise InboxProviderError("jev_unauthorized")
        if response.status_code >= 400:
            raise InboxProviderError(f"jev_http_{int(response.status_code)}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise InboxProviderError("jev_bad_response") from exc
        return parse_answers(payload)


def parse_answers(payload: Any) -> GateResult:
    answers = payload.get("answers") if isinstance(payload, dict) else None
    if not isinstance(answers, dict):
        raise InboxProviderError("jev_bad_response")
    coi = _noul(answers, "is_coi_request")
    if coi is None:
        raise InboxProviderError("jev_bad_response")
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    return GateResult(
        coi_probability=coi,
        endorsement_probability=_noul(answers, "is_endorsement_request"),
        automated_probability=_noul(answers, "is_automated"),
        urgency_level=_urgency(answers.get("urgency")),
        input_tokens=_int(usage.get("input_tokens")),
    )


def _noul(answers: dict, key: str) -> float | None:
    answer = answers.get(key)
    if not isinstance(answer, dict):
        return None
    value = answer.get("noul")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return min(max(float(value), 0.0), 1.0)


def _urgency(answer: Any) -> int | None:
    if not isinstance(answer, dict):
        return None
    score = answer.get("score")
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return None
    return min(max(round(float(score)), 0), 2)


def _int(value: Any) -> int:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0
