"""Classify a document with closed questions instead of a generated answer.

An optional, faster replacement for ``routing.classify_policy``. It answers only when
it is sure: a low probability, an "unknown" or a provider without ``decide`` returns
None, and the caller asks the language model as before.
"""

from __future__ import annotations

from collections.abc import Callable

from policyextract.prompting.decision_questions import CLASSIFICATION_QUESTIONS
from policyextract.providers.base import (
    DecisionRequest,
    DecisionResult,
    OpaqueDocumentReference,
)

DECISION_MODEL = "gemini-decision-2"

# Titles, parties and the coverage schedule are on the first pages. Later pages hold
# forms and endorsements, which made the answers slower and no better.
DECISION_LAST_PAGE = 2

# Both answers must reach this probability. Probabilities are calibrated per model:
# measure again before using another DECISION_MODEL.
DECISION_MIN_CONFIDENCE = 0.85

# The PDF may travel inside the request. Sending a larger one could use up the call's
# deadline, so the routing model classifies it directly.
DECISION_MAX_DOCUMENT_BYTES = 5 * 1024 * 1024

DECISION_SIGNAL = "decision_classifier"

_UNKNOWN = "unknown"


def classify_by_decision(
    provider,
    *,
    uploaded_file: OpaqueDocumentReference | None,
    correlation_id: str | None = None,
    on_response: Callable[[DecisionResult], None] | None = None,
) -> dict | None:
    """The classification when both answers are certain enough, else None."""
    decide = getattr(provider, "decide", None)
    if not callable(decide) or uploaded_file is None:
        return None
    result = decide(
        DecisionRequest(
            model=DECISION_MODEL,
            questions=CLASSIFICATION_QUESTIONS,
            document=uploaded_file,
            last_page=DECISION_LAST_PAGE,
            correlation_id=correlation_id,
        )
    )
    if on_response is not None:
        on_response(result)
    for key, question in CLASSIFICATION_QUESTIONS.items():
        answer = result.answers[key]
        if answer.choice == _UNKNOWN or answer.choice not in question.options:
            return None
        if answer.confidence < DECISION_MIN_CONFIDENCE:
            return None
    return {
        **{key: result.answers[key].choice for key in CLASSIFICATION_QUESTIONS},
        "confidence": "high",
        "signals": [DECISION_SIGNAL],
    }
