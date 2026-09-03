"""Gemini-backed ad-hoc SQL questions. Not part of policy lookup."""

from __future__ import annotations

from google import genai
from google.genai import types
from sqlalchemy import text

from core.application.policy_normalization import SQL_SCHEMA_CONTEXT
from core.application.usage_service import UsageService
from core.extraction_contract import EXTRACTION_MODEL, THINKING_LEVEL


class PolicyAskService:
    def __init__(self, session) -> None:
        self.session = session

    def ask_your_data(self, user_query, api_key):
        if not api_key:
            return None, "API Key missing."

        client = genai.Client(api_key=api_key)

        try:
            response = client.models.generate_content(
                model=EXTRACTION_MODEL,
                contents=[
                    SQL_SCHEMA_CONTEXT,
                    f"User Question: {user_query}\nSQL:",
                ],
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    thinking_config=types.ThinkingConfig(
                        thinking_level=THINKING_LEVEL
                    ),
                ),
            )
            usage_md = getattr(response, "usage_metadata", None)
            if usage_md:
                UsageService(self.session).log_usage(
                    model_name=EXTRACTION_MODEL,
                    input_tokens=usage_md.prompt_token_count or 0,
                    output_tokens=usage_md.candidates_token_count or 0,
                    request_type="query_sql",
                )
            generated_sql = response.text.strip()

            generated_sql = generated_sql.replace("```sql", "").replace("```", "").strip()
            if generated_sql.endswith(";"):
                generated_sql = generated_sql[:-1].strip()

            if not generated_sql.lower().startswith("select"):
                return None, f"Safety Error: Only SELECT queries are allowed. Generated: {generated_sql}"
            if ";" in generated_sql:
                return None, f"Safety Error: Multiple statements (;) are not allowed. Generated: {generated_sql}"

            result = self.session.execute(text(generated_sql))
            columns = result.keys()
            rows = [dict(zip(columns, row)) for row in result.fetchall()]

            return rows, generated_sql

        except Exception as e:
            return None, f"Error: {e}"
