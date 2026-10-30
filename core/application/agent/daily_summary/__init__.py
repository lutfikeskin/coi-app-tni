"""The daily summary: an optional assistant feature with its own chart page.

Deleting this package removes the daily_summary tool and the bot's /summary
command; the rest of the assistant keeps working (see the registry).
"""

from core.application.agent.daily_summary.feature import FEATURE

__all__ = ["FEATURE"]
