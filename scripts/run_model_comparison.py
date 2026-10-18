"""Run or view the private 25-PDF extraction model comparison."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))
from modules.extraction.evaluation.comparison import main

if __name__ == "__main__":
    raise SystemExit(main())
