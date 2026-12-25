"""Small read-only BigQuery client over the REST API (``jobs.query``).

Only aggregate queries are sent; rows come back as dicts of Python values. The
agency's sheets are Google Sheets with hourly native copies in BigQuery, and the
copies need only BigQuery permissions to read (the sheet-backed tables need
Google Drive access too, which a server account does not have).
"""

from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import requests

API = "https://bigquery.googleapis.com/bigquery/v2/projects"
# jobs.query does not accept bigquery.readonly; this is the narrowest scope it does
# (bigquery, cloud-platform or cloud-platform.read-only). The account's roles (BigQuery
# Data Viewer on the dataset, Job User on the project) still decide what it reads.
SCOPES = ("https://www.googleapis.com/auth/cloud-platform.read-only",)
DEFAULT_TIMEOUT_SECONDS = 20.0
# Per-request server wait (timeoutMs) and extra client socket slack so BigQuery can
# return jobComplete=false cleanly before the HTTP socket times out.
POLL_WAIT_SECONDS = 5.0
HTTP_TIMEOUT_SLACK_SECONDS = 5.0
# Rows one summary query may return; the summary's queries are grouped counts.
MAX_ROWS = 2000
# The keys taken as JSON text: a service account's, or a person's own Google login
# (the file ``gcloud auth application-default login`` writes). Never a configuration
# that makes the library fetch a token from somewhere else (external_account).
CREDENTIAL_TYPES = ("service_account", "authorized_user")


class BigQueryError(Exception):
    """A query that failed or did not finish; the message is safe to show."""


def load_credentials(credentials_json: str = ""):
    """Credentials from a key's JSON text (``CREDENTIAL_TYPES``), else Google's defaults.

    The defaults are a key named by GOOGLE_APPLICATION_CREDENTIALS, or the
    developer's own login after ``gcloud auth application-default login``.
    """

    import google.auth

    text = (credentials_json or "").strip()
    if text:
        try:
            info = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BigQueryError("The BigQuery key is not valid JSON.") from exc
        if not isinstance(info, dict) or info.get("type") not in CREDENTIAL_TYPES:
            raise BigQueryError(
                "The BigQuery key must be a service account key or a Google login file."
            )
        try:
            credentials, _ = google.auth.load_credentials_from_dict(info, scopes=SCOPES)
        except google.auth.exceptions.GoogleAuthError as exc:
            raise BigQueryError("The BigQuery key is missing some of its fields.") from exc
        return credentials
    try:
        credentials, _ = google.auth.default(scopes=SCOPES)
    except google.auth.exceptions.DefaultCredentialsError as exc:
        raise BigQueryError("No BigQuery credentials are configured.") from exc
    return credentials


class BigQueryClient:
    def __init__(
        self,
        project_id: str,
        *,
        location: str,
        credentials: Any = None,
        session: Any = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        clock=time.monotonic,
    ) -> None:
        if not project_id:
            raise ValueError("A BigQuery project id is required.")
        if session is None:
            from google.auth.transport.requests import AuthorizedSession

            session = AuthorizedSession(credentials)
        self.project_id = project_id
        self.location = location
        self.http = session
        self.timeout = timeout
        self._clock = clock

    def query(
        self, sql: str, params: dict[str, str | int | date | list] | None = None
    ) -> list[dict[str, Any]]:
        """Run one read-only query with named ``@params`` (a list is an ARRAY); every row, as dicts."""

        deadline = self._clock() + self.timeout
        initial_wait = min(self.timeout, POLL_WAIT_SECONDS)
        body: dict[str, Any] = {
            "query": sql,
            "useLegacySql": False,
            "location": self.location,
            "timeoutMs": max(1, int(initial_wait * 1000)),
            "maxResults": MAX_ROWS,
            "parameterMode": "NAMED",
            "queryParameters": [_parameter(name, value) for name, value in (params or {}).items()],
        }
        answer = self._send(
            "POST",
            f"{API}/{self.project_id}/queries",
            timeout=initial_wait + HTTP_TIMEOUT_SLACK_SECONDS,
            json=body,
        )
        job = (answer.get("jobReference") or {}).get("jobId")
        while not answer.get("jobComplete"):
            left = deadline - self._clock()
            if not job or left <= 0:
                raise BigQueryError("BigQuery did not finish the query in time.")
            wait = min(left, POLL_WAIT_SECONDS)
            answer = self._send(
                "GET",
                f"{API}/{self.project_id}/queries/{job}",
                timeout=wait + HTTP_TIMEOUT_SLACK_SECONDS,
                params={
                    "location": self.location,
                    "timeoutMs": max(1, int(wait * 1000)),
                    "maxResults": MAX_ROWS,
                },
            )
        if answer.get("pageToken"):
            raise BigQueryError("The query returned more rows than the summary reads.")
        fields = (answer.get("schema") or {}).get("fields") or []
        return [_row(fields, row) for row in answer.get("rows") or []]

    def _send(
        self, method: str, url: str, *, timeout: float | None = None, **kwargs
    ) -> dict[str, Any]:
        try:
            response = self.http.request(
                method, url, timeout=self.timeout if timeout is None else timeout, **kwargs
            )
        except requests.RequestException as exc:
            raise BigQueryError("BigQuery did not answer.") from exc
        except Exception as exc:  # google-auth raises its own errors while refreshing a token.
            raise BigQueryError("BigQuery refused the credentials.") from exc
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code >= 400:
            reason = ((payload.get("error") or {}).get("status")) or response.status_code
            raise BigQueryError(f"BigQuery refused the query ({reason}).")
        return payload


def _parameter(name: str, value: str | int | date | list) -> dict[str, Any]:
    if isinstance(value, list | tuple):
        # An ARRAY, which UNNEST(@name) needs; an empty list is an empty STRING array.
        items = [_parameter(name, item) for item in value]
        kind = items[0]["parameterType"] if items else {"type": "STRING"}
        return {
            "name": name,
            "parameterType": {"type": "ARRAY", "arrayType": kind},
            "parameterValue": {"arrayValues": [item["parameterValue"] for item in items]},
        }
    kind = "INT64" if isinstance(value, int) else "DATE" if isinstance(value, date) else "STRING"
    text = value.isoformat() if isinstance(value, date) else str(value)
    return {"name": name, "parameterType": {"type": kind}, "parameterValue": {"value": text}}


def _row(fields: list[dict[str, Any]], row: dict[str, Any]) -> dict[str, Any]:
    cells = row.get("f") or []
    return {
        field["name"]: _value(field.get("type"), cell.get("v"))
        for field, cell in zip(fields, cells, strict=False)
    }


def _value(kind: str | None, raw: Any) -> Any:
    if raw is None:
        return None
    if kind in {"INTEGER", "INT64"}:
        return int(raw)
    if kind in {"FLOAT", "FLOAT64"}:
        return float(raw)
    if kind in {"NUMERIC", "BIGNUMERIC"}:
        return Decimal(raw)
    if kind in {"BOOLEAN", "BOOL"}:
        return str(raw).lower() == "true"
    if kind == "DATE":
        return date.fromisoformat(raw)
    if kind == "TIMESTAMP":
        # BigQuery sends seconds since the epoch, as text.
        return datetime.fromtimestamp(float(raw), tz=UTC)
    return raw
