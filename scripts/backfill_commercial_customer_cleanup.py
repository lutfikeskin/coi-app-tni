"""Clear stale needs_real_name_entry flags and fix org entity types on legacy customers."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.database import Customer, init_db
from core.insured_entity import is_organization_name


def backfill_commercial_customer_cleanup(session, *, apply: bool) -> dict:
    summary = {
        "customers_total": 0,
        "cleared_needs_real_name": 0,
        "fixed_entity_types": 0,
        "skipped": 0,
    }
    customers = session.query(Customer).order_by(Customer.id).all()
    summary["customers_total"] = len(customers)

    for customer in customers:
        party = customer.party
        is_org = is_organization_name(customer.full_name) or (
            party is not None and (party.party_type or "").lower() == "organization"
        )
        if not is_org:
            summary["skipped"] += 1
            continue

        changed = False
        if customer.needs_real_name_entry:
            customer.needs_real_name_entry = False
            summary["cleared_needs_real_name"] += 1
            changed = True

        for entity in customer.entities or []:
            if entity.is_primary and (entity.entity_type or "").lower() == "personal":
                entity.entity_type = "organization"
                summary["fixed_entity_types"] += 1
                changed = True

        if not changed:
            summary["skipped"] += 1

    if apply:
        session.commit()
    else:
        session.rollback()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill commercial customer identity cleanup")
    parser.add_argument("--db", type=Path, default=Path("insurance_data.db"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    engine = create_engine(f"sqlite:///{args.db.resolve()}")
    init_db(str(args.db.resolve()))
    session = sessionmaker(bind=engine)()
    try:
        summary = backfill_commercial_customer_cleanup(session, apply=args.apply)
    finally:
        session.close()

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(("APPLY" if args.apply else "DRY-RUN"), summary)


if __name__ == "__main__":
    main()
