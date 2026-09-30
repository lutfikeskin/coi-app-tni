"""Register originals privately without provider calls or golden creation."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.application.evaluation_collection import import_collection
from core.application.evaluation_corpus import private_corpus_root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    if args.env_file:
        from dotenv import dotenv_values

        configured = dotenv_values(args.env_file).get("EXTRACTION_PRIVATE_ACCURACY_ROOT")
        if configured:
            os.environ.setdefault("EXTRACTION_PRIVATE_ACCURACY_ROOT", configured)
    os.umask(0o077)
    root = private_corpus_root().resolve()
    if any(
        root.is_relative_to(path.resolve())
        for path in (Path(tempfile.gettempdir()), Path("/tmp"), Path("/var/tmp"))
    ):
        parser.error(
            "A persistent private corpus root is required; temporary storage is not allowed"
        )
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    print(json.dumps(import_collection(args.source, args.collection), sort_keys=True))


if __name__ == "__main__":
    main()
