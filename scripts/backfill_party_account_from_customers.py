"""Report legacy party/account identity inconsistencies without changing data."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.database import Account, AccountPartyRole, Customer, Party, Policy
from scripts._backfill_cli import run_backfill_main


def _normalized_name(value: str | None) -> str:
    return " ".join(str(value or "").casefold().split())


def _is_commercial_policy(policy: Policy) -> bool:
    account_type = str(policy.account_type or "").strip().casefold()
    policy_type = str(policy.policy_type or "").strip().casefold()
    return account_type == "commercial" or "commercial" in policy_type


def _finding_sort_key(finding: dict) -> tuple:
    values = []
    for key in sorted(key for key in finding if key != "code"):
        value = finding[key]
        values.append(tuple(value) if isinstance(value, list) else value)
    return (finding["code"], *values)


def diagnose_party_accounts(session) -> dict:
    """Return deterministic, ID-only identity findings and never mutate rows."""
    customers = session.query(Customer).order_by(Customer.id).all()
    policies = session.query(Policy).order_by(Policy.id).all()
    accounts = session.query(Account).order_by(Account.id).all()
    parties = session.query(Party).order_by(Party.id).all()
    roles = session.query(AccountPartyRole).order_by(AccountPartyRole.id).all()

    findings: list[dict] = []

    def add(code: str, **ids) -> None:
        finding = {"code": code}
        finding.update({key: value for key, value in ids.items() if value is not None})
        findings.append(finding)

    for customer in customers:
        if customer.party_id is None:
            add("customer_missing_party", customer_id=customer.id)
            continue
        party = customer.party
        if party is None or party.party_type != "person" or party.status != "active":
            add(
                "customer_party_not_active_person",
                customer_id=customer.id,
                party_id=customer.party_id,
            )

    accounts_by_id = {account.id: account for account in accounts}
    parties_by_id = {party.id: party for party in parties}
    active_named_insured_accounts = set()
    for role in roles:
        account = accounts_by_id.get(role.account_id)
        party = parties_by_id.get(role.party_id)
        if (
            role.role_code == "named_insured"
            and role.ended_at is None
            and account is not None
            and party is not None
            and role.tenant_id == account.tenant_id == party.tenant_id
        ):
            active_named_insured_accounts.add(role.account_id)
    for policy in policies:
        if not _is_commercial_policy(policy):
            continue
        if policy.customer_id is None:
            add("commercial_policy_missing_customer", policy_id=policy.id)
        if policy.account_id is None:
            add("commercial_policy_missing_account", policy_id=policy.id)
        elif policy.account_id not in active_named_insured_accounts:
            add(
                "commercial_account_missing_named_insured_role",
                policy_id=policy.id,
                account_id=policy.account_id,
            )
        if (
            policy.policy_master is not None
            and policy.policy_master.account_id is not None
            and policy.account_id != policy.policy_master.account_id
        ):
            add(
                "policy_master_account_mismatch",
                policy_id=policy.id,
                account_id=policy.account_id,
                policy_master_id=policy.policy_master_id,
                policy_master_account_id=policy.policy_master.account_id,
            )

    for role in roles:
        account = accounts_by_id.get(role.account_id)
        party = parties_by_id.get(role.party_id)
        if (
            account is not None
            and party is not None
            and (
                role.tenant_id != account.tenant_id
                or role.tenant_id != party.tenant_id
            )
        ):
            add(
                "cross_tenant_account_party_role",
                role_id=role.id,
                account_id=role.account_id,
                party_id=role.party_id,
            )

    party_name_groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for party in parties:
        normalized = _normalized_name(party.legal_name)
        if normalized:
            party_name_groups[(party.party_type, normalized)].append(party.id)
    for (party_type, _), party_ids in sorted(party_name_groups.items()):
        if len(party_ids) < 2:
            continue
        code = (
            "same_name_person_party_candidates"
            if party_type == "person"
            else "same_name_organization_party_candidates"
        )
        add(code, party_ids=sorted(party_ids))

    account_name_groups: dict[str, list[int]] = defaultdict(list)
    for account in accounts:
        normalized = _normalized_name(account.display_name)
        if normalized:
            account_name_groups[normalized].append(account.id)
    for _, account_ids in sorted(account_name_groups.items()):
        if len(account_ids) > 1:
            add("same_name_account_candidates", account_ids=sorted(account_ids))

    findings.sort(key=_finding_sort_key)
    counts = Counter(finding["code"] for finding in findings)
    return {
        "read_only": True,
        "customers_total": len(customers),
        "policies_total": len(policies),
        "finding_count": len(findings),
        "counts": dict(sorted(counts.items())),
        "findings": findings,
    }


def backfill_party_accounts(session, *, apply: bool = False) -> dict:
    """Compatibility wrapper for the former backfill entry point."""
    if apply:
        raise ValueError("Party/account identity reconciliation is read-only.")
    return diagnose_party_accounts(session)


def main() -> None:
    run_backfill_main(
        "Diagnose party/account identity links",
        backfill_party_accounts,
        allow_apply=False,
    )


if __name__ == "__main__":
    main()
