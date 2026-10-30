"""Count what Bitrix holds for the contacts on policies' linked deals.

Read-only discovery for the Bitrix servicing-contacts import. It reads local
policies inside a read-only transaction, closes it, then asks Bitrix for each
linked deal's contacts and those contacts' details. It prints aggregate counts
only: never names, phone numbers, email addresses, or record IDs.

Usage (BITRIX_WEBHOOK_URL must be set in the environment):
    python scripts/preview_bitrix_contacts.py --db-url <sqlalchemy-url>
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from core.database import Account, Policy
from core.db_config import engine_kwargs, is_postgres_url
from core.insured_entity import is_organization_name
from integrations.bitrix.client import BitrixApiError, BitrixClient

EXIT_COMPLETED = 0
EXIT_ABORTED = 2
EXIT_ENVIRONMENT = 3
PRIMARY_SAMPLE_SIZE = 20
SHARED_CONTACT_LIMIT = 5


@dataclass(frozen=True)
class LocalPolicy:
    assigned: bool
    deal_id: str | None
    account_type: str | None


def load_local_policies(session: Session) -> list[LocalPolicy]:
    """Read the fields discovery needs, inside a read-only transaction."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET TRANSACTION READ ONLY"))
    try:
        rows = session.execute(
            select(Policy.customer_id, Policy.bitrix_deal_id, Account.account_type).outerjoin(
                Account, Policy.account_id == Account.id
            )
        ).all()
    finally:
        session.rollback()
    return [
        LocalPolicy(
            assigned=customer_id is not None,
            deal_id=str(deal_id).strip() or None if deal_id is not None else None,
            account_type=account_type,
        )
        for customer_id, deal_id, account_type in rows
    ]


def _usable_name(contact) -> bool:
    if not contact.first_name or not contact.last_name:
        return False
    return not is_organization_name(f"{contact.first_name} {contact.last_name}")


def summarize(
    policies: list[LocalPolicy],
    client: BitrixClient,
    *,
    sample_size: int = PRIMARY_SAMPLE_SIZE,
) -> dict[str, object]:
    """Return ordered aggregate counts. Makes Bitrix calls; writes nothing."""
    counts: dict[str, object] = {}
    unassigned = [p for p in policies if not p.assigned]
    counts["policies"] = len(policies)
    counts["policies_with_deal"] = sum(1 for p in policies if p.deal_id)
    counts["unassigned"] = len(unassigned)
    counts["unassigned_with_deal"] = sum(1 for p in unassigned if p.deal_id)
    counts["unassigned_no_deal"] = sum(1 for p in unassigned if not p.deal_id)
    counts["unassigned_personal_account"] = sum(
        1 for p in unassigned if p.account_type == "personal"
    )
    counts["unassigned_personal_account_with_deal"] = sum(
        1 for p in unassigned if p.account_type == "personal" and p.deal_id
    )

    deal_ids = sorted({p.deal_id for p in policies if p.deal_id})
    links = client.deal_contact_links(deal_ids)
    counts["deals_requested"] = len(deal_ids)
    counts["deals_found"] = len(links)
    counts["deals_missing"] = len(deal_ids) - len(links)
    counts["deal_listing_complete"] = client.last_links_complete
    contact_counts = Counter(len(link.contact_ids) for link in links.values())
    counts["deals_with_0_contacts"] = contact_counts.get(0, 0)
    counts["deals_with_1_contact"] = contact_counts.get(1, 0)
    counts["deals_with_2+_contacts"] = sum(n for size, n in contact_counts.items() if size >= 2)
    counts["deals_with_company"] = sum(1 for link in links.values() if link.company_id)
    counts["distinct_companies"] = len(
        {link.company_id for link in links.values() if link.company_id}
    )

    checked = agree = disagree = no_flag = 0
    for deal_id in [d for d in deal_ids if d in links][:sample_size]:
        rows = client.call("crm.deal.contact.items.get", {"id": deal_id}).get("result") or []
        flagged = [
            str(row.get("CONTACT_ID"))
            for row in rows
            if isinstance(row, dict) and row.get("IS_PRIMARY") == "Y"
        ]
        checked += 1
        if not flagged:
            no_flag += 1
        elif flagged[0] == links[deal_id].primary_contact_id:
            agree += 1
        else:
            disagree += 1
    counts["primary_sample_checked"] = checked
    counts["primary_sample_agree"] = agree
    counts["primary_sample_disagree"] = disagree
    counts["primary_sample_no_flag"] = no_flag

    primary_ids = sorted(
        {link.primary_contact_id for link in links.values() if link.primary_contact_id}
    )
    contacts = client.contact_details(primary_ids)
    counts["primary_contacts_requested"] = len(primary_ids)
    counts["primary_contacts_found"] = len(contacts)
    counts["contacts_usable_name"] = sum(1 for c in contacts.values() if _usable_name(c))
    counts["contacts_missing_first_or_last"] = sum(
        1 for c in contacts.values() if not c.first_name or not c.last_name
    )
    counts["contacts_organization_shaped"] = sum(
        1
        for c in contacts.values()
        if c.first_name and c.last_name and is_organization_name(f"{c.first_name} {c.last_name}")
    )
    phones = [len(c.phones) for c in contacts.values()]
    emails = [len(c.emails) for c in contacts.values()]
    counts["contacts_with_phone"] = sum(1 for n in phones if n)
    counts["contacts_with_email"] = sum(1 for n in emails if n)
    counts["phones_per_contact_max"] = max(phones, default=0)
    counts["phones_per_contact_avg"] = round(sum(phones) / len(phones), 2) if phones else 0
    counts["emails_per_contact_max"] = max(emails, default=0)
    counts["emails_per_contact_avg"] = round(sum(emails) / len(emails), 2) if emails else 0

    policies_per_contact = Counter(
        links[p.deal_id].primary_contact_id
        for p in policies
        if p.deal_id in links and links[p.deal_id].primary_contact_id
    )
    counts["contacts_on_1_policy"] = sum(1 for n in policies_per_contact.values() if n == 1)
    counts["contacts_on_2_policies"] = sum(1 for n in policies_per_contact.values() if n == 2)
    counts["contacts_on_3_to_5_policies"] = sum(
        1 for n in policies_per_contact.values() if 3 <= n <= SHARED_CONTACT_LIMIT
    )
    counts["contacts_on_>5_policies"] = sum(
        1 for n in policies_per_contact.values() if n > SHARED_CONTACT_LIMIT
    )

    outcome: Counter[str] = Counter()
    for policy in unassigned:
        if not policy.deal_id:
            outcome["no_deal"] += 1
            continue
        link = links.get(policy.deal_id)
        if link is None:
            outcome["deal_missing_in_bitrix"] += 1
        elif not link.primary_contact_id:
            outcome["no_contact"] += 1
        elif policy.account_type != "commercial":
            outcome["account_not_commercial"] += 1
        elif link.primary_contact_id not in contacts:
            outcome["contact_missing_in_bitrix"] += 1
        elif not _usable_name(contacts[link.primary_contact_id]):
            outcome["contact_name_unusable"] += 1
        elif policies_per_contact[link.primary_contact_id] > SHARED_CONTACT_LIMIT:
            outcome["contact_shared"] += 1
        else:
            outcome["ready"] += 1
    for key in (
        "ready",
        "no_deal",
        "deal_missing_in_bitrix",
        "no_contact",
        "account_not_commercial",
        "contact_missing_in_bitrix",
        "contact_name_unusable",
        "contact_shared",
    ):
        counts[f"unassigned_outcome_{key}"] = outcome.get(key, 0)
    return counts


class _UsageError(Exception):
    """Internal signal replacing argparse's default stderr echo."""


class _SanitizedArgumentParser(argparse.ArgumentParser):
    """Parser that never echoes user-supplied values (such as a URL) on errors."""

    def error(self, message):
        raise _UsageError()


def build_parser() -> argparse.ArgumentParser:
    parser = _SanitizedArgumentParser(
        description="Read-only count of Bitrix deal contacts. Prints counts only."
    )
    parser.add_argument(
        "--db-url",
        default=None,
        help="Explicit SQLAlchemy URL. Required; there is no environment default.",
    )
    return parser


def main(argv: list[str] | None = None, *, client: BitrixClient | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except _UsageError:
        print("error: invalid command-line arguments", file=sys.stderr)
        return EXIT_ENVIRONMENT
    url = (args.db_url or "").strip()
    if not url:
        print("error: an explicit --db-url target is required", file=sys.stderr)
        return EXIT_ENVIRONMENT
    if not is_postgres_url(url) and not url.startswith("sqlite"):
        print("error: unsupported target database URL scheme", file=sys.stderr)
        return EXIT_ENVIRONMENT
    webhook = (os.environ.get("BITRIX_WEBHOOK_URL") or "").strip()
    if client is None and not webhook:
        print("error: BITRIX_WEBHOOK_URL is required", file=sys.stderr)
        return EXIT_ENVIRONMENT
    try:
        engine = create_engine(url, **engine_kwargs(url))
        client = client or BitrixClient(webhook)
    except Exception:
        # Driver and client errors can embed the URL or the webhook token.
        print("error: unable to set up the database engine or Bitrix client", file=sys.stderr)
        return EXIT_ENVIRONMENT
    try:
        with Session(engine) as session:
            policies = load_local_policies(session)
        counts = summarize(policies, client)
    except BitrixApiError:
        print("error: a Bitrix request failed; no counts were produced", file=sys.stderr)
        return EXIT_ABORTED
    except Exception:
        # No exception text: driver messages can embed connection strings or rows.
        print("error: discovery aborted by an unexpected failure", file=sys.stderr)
        return EXIT_ABORTED
    finally:
        engine.dispose()
    width = max(len(key) for key in counts)
    for key, value in counts.items():
        print(f"{key:<{width}}  {value}")
    return EXIT_COMPLETED


if __name__ == "__main__":
    raise SystemExit(main())
