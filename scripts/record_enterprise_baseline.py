"""Record enterprise database evolution baseline counts (M0)."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine

from core.database import init_db


def _count(conn: sqlite3.Connection, query: str) -> int:
    return conn.execute(query).fetchone()[0]


def record_baseline(db_path: Path, baseline_db: Path, counts_path: Path) -> dict:
    root = Path(__file__).resolve().parents[1]
    source = db_path if db_path.is_file() else root / "insurance_data.db"
    baseline_db.parent.mkdir(parents=True, exist_ok=True)

    if source.is_file():
        shutil.copy2(source, baseline_db)
    elif not baseline_db.is_file():
        engine = create_engine(f"sqlite:///{baseline_db}")
        init_db(engine)

    conn = sqlite3.connect(baseline_db)
    try:
        counts = {
            "policies": _count(conn, "SELECT COUNT(*) FROM policies"),
            "customers": _count(conn, "SELECT COUNT(*) FROM customers"),
            "orphan_policies": _count(conn, "SELECT COUNT(*) FROM policies WHERE customer_id IS NULL"),
            "needs_real_name_entry": _count(
                conn, "SELECT COUNT(*) FROM customers WHERE needs_real_name_entry = 1"
            ),
            "commercial_auto": _count(
                conn, "SELECT COUNT(*) FROM policies WHERE policy_type = 'commercial_auto'"
            ),
        }
    finally:
        conn.close()

    counts_path.write_text(json.dumps(counts, indent=2), encoding="utf-8")
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Record enterprise DB baseline counts")
    parser.add_argument("--db", type=Path, default=Path("insurance_data.db"))
    parser.add_argument(
        "--baseline-db",
        type=Path,
        default=Path("backups/enterprise_db_baseline.db"),
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=Path("backups/enterprise_db_baseline_counts.json"),
    )
    args = parser.parse_args()
    counts = record_baseline(args.db, args.baseline_db, args.json_out)
    print(json.dumps(counts, indent=2))


if __name__ == "__main__":
    main()
