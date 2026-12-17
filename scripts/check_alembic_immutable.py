"""Fail if a migration that already exists on the base branch was edited.

Databases that already ran a migration never run it again, so editing one
leaves them silently out of step with the code. Schema changes belong in a
new migration. New migrations on the current branch may still be edited.

Usage:
    python scripts/check_alembic_immutable.py            # compare HEAD
    python scripts/check_alembic_immutable.py --staged   # compare the index (pre-commit)
    python scripts/check_alembic_immutable.py --base origin/main
"""

from __future__ import annotations

import argparse
import subprocess
import sys

VERSIONS_DIR = "alembic/versions"


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def changed_existing_migrations(base: str, *, staged: bool) -> list[str]:
    merge_base = _git("merge-base", base, "HEAD")
    diff_args = ["diff", "--name-only", "--diff-filter=MDRT"]
    if staged:
        diff_args.append("--cached")
    diff_args += [merge_base]
    if not staged:
        diff_args.append("HEAD")
    diff_args += ["--", VERSIONS_DIR]
    output = _git(*diff_args)
    return [line for line in output.splitlines() if line.endswith(".py")]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--staged", action="store_true")
    args = parser.parse_args()

    try:
        changed = changed_existing_migrations(args.base, staged=args.staged)
    except subprocess.CalledProcessError as exc:
        print(f"Could not compare against {args.base}: {exc.stderr.strip()}")
        return 0 if args.staged else 1

    if not changed:
        return 0
    print(f"These migrations already exist on {args.base} and were changed:")
    for path in changed:
        print(f"  {path}")
    print("Revert them and put the schema change in a new migration.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
