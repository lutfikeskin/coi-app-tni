from __future__ import annotations

from pathlib import Path


def test_backend_layers_do_not_import_streamlit():
    root = Path(__file__).resolve().parents[1]
    checked_roots = [
        root / "core" / "application",
        root / "core" / "platform",
        root / "modules",
    ]
    checked_files = [
        root / "core" / "services.py",
    ]
    offenders: list[str] = []
    for checked_root in checked_roots:
        for path in checked_root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "import streamlit" in text or "from streamlit" in text:
                offenders.append(str(path.relative_to(root)))
    for path in checked_files:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if "import streamlit" in text or "from streamlit" in text:
            offenders.append(str(path.relative_to(root)))

    assert offenders == []
