"""Where the daily summary reads the teams' sheets: their BigQuery copies."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class SheetsSettings:
    # No project means the sheets are not connected; the Bitrix parts still show.
    project: str = ""
    dataset: str = "lead_funnel"
    location: str = "EU"
    credentials_json: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SheetsSettings:
        source = env if env is not None else os.environ
        return cls(
            project=(source.get("LEAD_FUNNEL_BIGQUERY_PROJECT") or "").strip(),
            dataset=(source.get("LEAD_FUNNEL_BIGQUERY_DATASET") or "").strip() or "lead_funnel",
            location=(source.get("LEAD_FUNNEL_BIGQUERY_LOCATION") or "").strip() or "EU",
            credentials_json=(source.get("LEAD_FUNNEL_BIGQUERY_CREDENTIALS_JSON") or "").strip(),
        )


def funnel_client(settings: SheetsSettings):
    """BigQuery client for the copies of the agency's intake and sales sheets."""

    from core.application.errors import ResourceNotFoundError
    from integrations.bigquery import BigQueryClient, load_credentials

    if not settings.project:
        raise ResourceNotFoundError(
            "The sales sheets are not connected.", error_code="funnel.not_configured"
        )
    return BigQueryClient(
        settings.project,
        location=settings.location,
        credentials=load_credentials(settings.credentials_json),
    )
