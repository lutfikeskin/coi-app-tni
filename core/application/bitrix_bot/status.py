"""Map assistant tool activity to Bitrix24 Chatbots 2.0 input-action status codes."""

from __future__ import annotations

from integrations.bitrix.bot_client import THINKING_STATUS

SEARCHING_STATUS = "IMBOT_AGENT_ACTION_SEARCHING"
READING_DOCS_STATUS = "IMBOT_AGENT_ACTION_READING_DOCS"
CALCULATING_STATUS = "IMBOT_AGENT_ACTION_CALCULATING"
ANALYZING_STATUS = "IMBOT_AGENT_ACTION_ANALYZING"
COMPOSING_STATUS = "IMBOT_AGENT_ACTION_COMPOSING"

_EXACT = {
    **dict.fromkeys(("policy_get", "coi_job_list", "skill_load"), READING_DOCS_STATUS),
    "business_overview": CALCULATING_STATUS,
    **dict.fromkeys(("customer_get", "fmcsa_carrier"), SEARCHING_STATUS),
}
_SUFFIXES = (
    (("_prepare", "_add", "_update", "_propose"), COMPOSING_STATUS),
    (("_counts",), CALCULATING_STATUS),
    (("_compare", "_summary"), ANALYZING_STATUS),
    (("_history",), READING_DOCS_STATUS),
    (("_search", "_list", "_expiring"), SEARCHING_STATUS),
)
_FEATURES = {
    **dict.fromkeys(("customer_read", "fmcsa_read"), SEARCHING_STATUS),
    "documents": COMPOSING_STATUS,
    "daily_summary": ANALYZING_STATUS,
}


def status_for_tool(
    tool_name: str | None, *, feature: str | None = None, effect: str | None = None
) -> str:
    name = (tool_name or "").strip()
    if name in _EXACT:
        return _EXACT[name]
    if effect == "prepare":
        return COMPOSING_STATUS
    if hit := next((c for sfx, c in _SUFFIXES if name.endswith(sfx)), None):
        return hit
    if name.startswith("crm_"):
        return SEARCHING_STATUS
    return _FEATURES.get(feature or "", THINKING_STATUS)
