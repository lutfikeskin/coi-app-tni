#!/usr/bin/env python3
"""Normalize all vehicle records using refine_vehicle_type.

Default is dry-run. Pass --apply to commit changes.

NHTSA vPIC API calls run by default (rate-limit risk on large fleets).
Use --skip-nhtsa for WMI/keyword-only normalization without external requests.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.database import Vehicle, init_db  # noqa: E402
from utils.vehicle_display import map_legacy_vehicle_type, normalize_vehicle_record  # noqa: E402
from utils.vehicle_utils import parse_gvw_pounds  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402


def _vehicle_dict(v: Vehicle) -> dict:
    return {
        "year": v.year,
        "make": v.make,
        "model": v.model,
        "vin": v.vin,
        "gvw": v.gvw,
        "type": v.vehicle_type,
        "vehicle_type": v.vehicle_type,
        "chassis": v.chassis,
        "body": v.body,
    }


def normalize_vehicle(v: Vehicle, apply: bool, *, skip_nhtsa: bool = False) -> dict:
    before = _vehicle_dict(v)
    normalized = normalize_vehicle_record(before, skip_nhtsa=skip_nhtsa)
    changed = any(
        normalized.get(k) != before.get(k)
        for k in ("make", "model", "type", "vehicle_type", "chassis", "body", "gvw", "vin")
    )
    if changed and apply:
        v.make = normalized.get("make")
        v.model = normalized.get("model")
        v.vehicle_type = map_legacy_vehicle_type(normalized.get("vehicle_type"))
        v.chassis = normalized.get("chassis")
        v.body = normalized.get("body")
        v.gvw = normalized.get("gvw")
        v.vin = normalized.get("vin")
    return {
        "vehicle_id": v.id,
        "vin": v.vin,
        "changed": changed,
        "before_type": before.get("vehicle_type"),
        "after_type": normalized.get("vehicle_type"),
    }


def _has_unsane_gvw(gvw: int | None) -> bool:
    if gvw is None:
        return False
    return parse_gvw_pounds(gvw) != gvw


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="insurance_data.db", help="SQLite database path")
    parser.add_argument("--apply", action="store_true", help="Commit changes (default: dry-run)")
    parser.add_argument(
        "--skip-nhtsa",
        action="store_true",
        help="Skip NHTSA VIN decode; use WMI/keyword normalization only",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable report")
    parser.add_argument(
        "--overflow-gvw-only",
        action="store_true",
        help="Only normalize vehicles with out-of-range GVW (legacy overflow rows)",
    )
    args = parser.parse_args()

    engine = init_db(args.db)
    Session = sessionmaker(bind=engine)
    session = Session()

    rows = []
    try:
        vehicles = session.query(Vehicle).all()
        if args.overflow_gvw_only:
            vehicles = [v for v in vehicles if _has_unsane_gvw(v.gvw)]
        for v in vehicles:
            rows.append(normalize_vehicle(v, apply=args.apply, skip_nhtsa=args.skip_nhtsa))
        if args.apply:
            session.commit()
        else:
            session.rollback()
    finally:
        session.close()

    changed = [r for r in rows if r["changed"]]
    report = {
        "dry_run": not args.apply,
        "total": len(rows),
        "changed": len(changed),
        "vehicles": rows if args.json else None,
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        mode = "APPLY" if args.apply else "DRY-RUN"
        print(f"Vehicle normalization ({mode}) on {args.db}")
        print(f"  total: {len(rows)}")
        print(f"  changed: {len(changed)}")
        for r in changed[:15]:
            print(f"  - id={r['vehicle_id']} vin={r['vin']}: {r['before_type']} -> {r['after_type']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
