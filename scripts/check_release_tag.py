"""Check that a release tag names the library's version.

Run by ``.github/workflows/library-release.yml`` before anything is built:

    python scripts/check_release_tag.py policyextract-v1.0.0

It exits 0 when the tag is exactly ``policyextract-v`` followed by
``policyextract.__version__``, and 1 with a message otherwise, so a tag that
names another version publishes nothing.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TAG_PREFIX = "policyextract-v"


def expected_tag() -> str:
    """Return the tag that releases the version in the source tree."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import policyextract

    return f"{TAG_PREFIX}{policyextract.__version__}"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python scripts/check_release_tag.py <tag>", file=sys.stderr)
        return 2
    tag, expected = args[0], expected_tag()
    if tag != expected:
        print(
            f"release tag {tag!r} does not name the library version; expected {expected!r}",
            file=sys.stderr,
        )
        return 1
    print(f"release tag {tag} names the library version")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
