"""Automated smoke for Rebber memorandum vehicle editor path."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pyarrow as pa

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.vehicle_utils import refine_vehicle_type, sanitize_vehicle_editor_rows

CACHE = ROOT / ".cache/extraction_cache"
REBBER_SHA = "09a641c608b5da8beb7fe60bd60fc9d750fa3db30433c714145e54c714fc60ec"


def main() -> int:
    matches = list(CACHE.glob(f"*{REBBER_SHA}.json"))
    if not matches:
        print("SKIP: Rebber cache fixture not found")
        return 0

    data = json.loads(matches[0].read_text(encoding="utf-8"))
    vehicles = data.get("vehicles") or []
    cleaned = sanitize_vehicle_editor_rows(vehicles)
    v_df = pd.DataFrame(cleaned)
    pa.Table.from_pandas(v_df)
    print("pyarrow OK for", len(cleaned), "vehicles")

    promaster = refine_vehicle_type(2020, "RAM", "PROMASTER 3500", "3C6URVJG1LE140982")
    assert promaster["gvw"] == 9001, promaster
    assert promaster["final_type"] == "Cargo Van", promaster
    print("ProMaster classification OK:", promaster["final_type"], "gvw=", promaster["gvw"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
