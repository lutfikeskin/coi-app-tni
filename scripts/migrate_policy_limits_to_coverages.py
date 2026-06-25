#!/usr/bin/env python3
"""Migrate legacy policy string limits into structured coverage rows.

Default is dry-run. Pass --apply to commit changes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_synthesize_missing_coverages():
    """Load backfill helper without importing modules.extraction (google dep)."""
    import importlib.util

    path = ROOT / "modules" / "extraction" / "coverage_backfill.py"
    spec = importlib.util.spec_from_file_location("coverage_backfill", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.synthesize_missing_coverages


from core.coverage_persistence import append_coverage_from_dict, coverage_to_dict  # noqa: E402
from core.database import Policy, init_db  # noqa: E402
from core.policy_limits import derive_coverage_flags  # noqa: E402
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker  # noqa: E402


CARGO_CODE_ALIASES = {"CARGO": "CARGO_LEGAL_LIAB"}
LEGACY_FLAT_COLUMNS = (
    "liability_limit",
    "general_liability_limit",
    "cargo_limit",
    "cargo_deductible",
    "um_uim_limit",
    "med_pay_limit",
    "pip_limit",
    "comp_deductible",
    "coll_deductible",
)


def _policy_flat_dict(session, policy: Policy) -> dict:
    try:
        cols = ", ".join(LEGACY_FLAT_COLUMNS)
        row = session.execute(
            text(f"SELECT {cols} FROM policies WHERE id = :pid"),
            {"pid": policy.id},
        ).mappings().first()
        if row:
            return dict(row)
    except OperationalError:
        return {col: None for col in LEGACY_FLAT_COLUMNS}
    except Exception as exc:
        raise RuntimeError(f"Failed to read legacy limit columns for policy {policy.id}") from exc
    return {col: None for col in LEGACY_FLAT_COLUMNS}


def migrate_policy(session, policy: Policy, apply: bool) -> dict:
    result = {
        "policy_number": policy.policy_number,
        "action": "skipped",
        "added": 0,
        "fixed_codes": 0,
        "notes": [],
    }

    for cov in list(policy.coverages or []):
        code = cov.coverage_code
        if code in CARGO_CODE_ALIASES:
            result["fixed_codes"] += 1
            if apply:
                cov.coverage_code = CARGO_CODE_ALIASES[code]

    existing_codes = {c.coverage_code for c in policy.coverages if c.coverage_code}
    flat = _policy_flat_dict(session, policy)
    has_flat = any(flat.values())
    has_coverages = bool(policy.coverages)

    if has_coverages and not has_flat:
        result["action"] = "ok_existing"
        return result

    synth = _load_synthesize_missing_coverages()(
        existing=[coverage_to_dict(c) for c in policy.coverages],
        flat=flat,
        policy_type=policy.policy_type,
    )
    new_entries = [e for e in synth if e.get("coverage_code") not in existing_codes]

    if not new_entries and result["fixed_codes"] == 0:
        if not has_coverages and has_flat:
            result["action"] = "manual_review"
            result["notes"].append("flat limits present but could not synthesize coverages")
        return result

    result["action"] = "migrated"
    result["added"] = len(new_entries)

    if apply:
        for entry in new_entries:
            entry.pop("_backfill_source", None)
            append_coverage_from_dict(policy, entry, {})
        derive_coverage_flags(policy)

    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="insurance_data.db", help="SQLite database path")
    parser.add_argument("--apply", action="store_true", help="Commit changes (default: dry-run)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable report")
    args = parser.parse_args()

    engine = init_db(args.db)
    Session = sessionmaker(bind=engine)
    session = Session()

    report = {"dry_run": not args.apply, "policies": [], "summary": {}}
    counts = {"migrated": 0, "ok_existing": 0, "skipped": 0, "manual_review": 0}

    try:
        policies = session.query(Policy).all()
        for policy in policies:
            row = migrate_policy(session, policy, apply=args.apply)
            report["policies"].append(row)
            counts[row["action"]] = counts.get(row["action"], 0) + 1

        if args.apply:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    report["summary"] = counts
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        mode = "APPLY" if args.apply else "DRY-RUN"
        print(f"Migration ({mode}) on {args.db}")
        for key, val in counts.items():
            print(f"  {key}: {val}")
        review = [p for p in report["policies"] if p["action"] == "manual_review"]
        if review:
            print(f"\nManual review ({len(review)}):")
            for p in review[:20]:
                print(f"  - {p['policy_number']}: {', '.join(p['notes'])}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
