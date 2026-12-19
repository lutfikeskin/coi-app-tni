"""Build the policyextract wheel and source distribution.

Deletes and recreates ``artifacts/library-build/``, copies ``policyextract/``
(without ``__pycache__``, bytecode or hidden files) and the packaging files from
``packaging/policyextract/`` (``pyproject.toml``, ``README.md``, ``LICENSE``) into
it with a local ``.gitignore``, runs ``python -m build --wheel --sdist`` there and
prints the wheel's path. Nothing outside ``artifacts/library-build/`` is written, so it can be rerun freely.

    python scripts/build_library.py

Needs ``build`` (requirements-dev.txt); ``build`` installs the hatchling backend
into an isolated environment from the package index.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LIBRARY_SOURCE = REPO_ROOT / "policyextract"
PACKAGING_DIR = REPO_ROOT / "packaging" / "policyextract"
PACKAGING_FILES = ("pyproject.toml", "README.md", "LICENSE", "CHANGELOG.md")
BUILD_DIR = REPO_ROOT / "artifacts" / "library-build"
DIST_DIR = BUILD_DIR / "dist"
# hatchling looks for a .gitignore from the build folder up to the repository root,
# applies it and copies it into the sdist. This one, in the build folder, stops that
# search, so the repository's .gitignore neither filters nor ships.
LOCAL_GITIGNORE = "# Written by scripts/build_library.py.\ndist/\n"


def is_shipped_source(relative: Path) -> bool:
    """A file of ``policyextract/`` that goes into the build: no caches or hidden files.

    The same rule as the product digests' ``_is_package_file`` in
    ``policyextract/pipeline/cache_version.py``, so the wheel holds every file a
    digest hashes.
    """
    if relative.suffix in {".pyc", ".pyo"}:
        return False
    return not any(part == "__pycache__" or part.startswith(".") for part in relative.parts)


def library_source_files(source: Path = LIBRARY_SOURCE) -> list[str]:
    """Paths, relative to the repository root, of every file the wheel must ship."""
    return sorted(
        f"{source.name}/{path.relative_to(source).as_posix()}"
        for path in source.rglob("*")
        if path.is_file() and is_shipped_source(path.relative_to(source))
    )


def remove_tree(path: Path) -> None:
    """Delete ``path`` if it exists."""
    if path.exists():
        shutil.rmtree(path)


def stage_sources(build_dir: Path = BUILD_DIR) -> None:
    """Recreate ``build_dir`` with the library and the packaging files in it."""
    remove_tree(build_dir)
    build_dir.mkdir(parents=True)
    for relative in library_source_files():
        target = build_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / relative, target)
    for name in PACKAGING_FILES:
        shutil.copy2(PACKAGING_DIR / name, build_dir / name)
    (build_dir / ".gitignore").write_bytes(LOCAL_GITIGNORE.encode("utf-8"))


def build_library(python: str = sys.executable) -> Path:
    """Build the wheel and sdist under ``artifacts/library-build/dist`` and return the wheel."""
    stage_sources()
    subprocess.run(
        [python, "-m", "build", "--wheel", "--sdist", "--outdir", str(DIST_DIR), str(BUILD_DIR)],
        cwd=BUILD_DIR,
        check=True,
    )
    wheels = sorted(DIST_DIR.glob("policyextract-*-py3-none-any.whl"))
    sdists = sorted(DIST_DIR.glob("policyextract-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit(f"expected one wheel and one sdist in {DIST_DIR}, found {wheels + sdists}")
    return wheels[0]


def main() -> int:
    print(build_library())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
