"""Preview Bitrix premium matches against the local policy database.

Set BITRIX_WEBHOOK_URL before running. The script does not write local policy rows.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.platform import AppRuntime, RuntimeSettings


def _mask(value: str | None) -> str:
    text = str(value or "").strip()
    if len(text) <= 4:
        return "*" * len(text)
    return f"{text[:2]}{'*' * (len(text) - 4)}{text[-2:]}"


def main() -> int:
    runtime = AppRuntime(settings=RuntimeSettings.from_env())
    if not runtime.settings.bitrix_webhook_url:
        raise SystemExit("BITRIX_WEBHOOK_URL is required.")
    client = runtime.bitrix_client()
    with runtime.session_scope() as session:
        matches = runtime.bitrix_premium_import(session).fetch_preview(client, max_records=500)
    counts = Counter(match.status for match in matches)
    print(
        "Bitrix premium preview: "
        f"{len(matches)} fetched, "
        f"{counts.get('auto_match', 0)} auto_match, "
        f"{counts.get('needs_review', 0)} needs_review, "
        f"{counts.get('no_match', 0)} no_match"
    )
    ordered = sorted(
        matches,
        key=lambda match: (
            {"auto_match": 0, "needs_review": 1, "no_match": 2}.get(match.status, 9),
            not match.premium_changed,
            match.local_policy_number or match.bitrix.policy_number,
        ),
    )
    for match in ordered[:20]:
        print(
            " - "
            f"{match.status}: policy={_mask(match.local_policy_number or match.bitrix.policy_number)} "
            f"local={match.local_premium or ''} bitrix={match.bitrix.premium} "
            f"changed={match.premium_changed} reason={match.reason}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
