"""Skip the library tests that need the application when it is absent.

See ``tests/library/_isolation.py``. In the repository checkout these hooks
change nothing.
"""

from __future__ import annotations

import pytest

from tests.library._isolation import (
    APP_AVAILABLE,
    APP_MODULES,
    HERE,
    NEEDS_APP_MARKER,
    NEEDS_APP_REASON,
)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        f"{NEEDS_APP_MARKER}: needs the application or the repository checkout "
        "(skipped by the isolated library check)",
    )


class _ModuleNeedingTheApp(pytest.Module):
    """A test module that cannot be imported without the application."""

    def collect(self):
        pytest.skip(f"{self.path.name} {NEEDS_APP_REASON}")


def pytest_pycollect_makemodule(module_path, parent):
    if (
        not APP_AVAILABLE
        and module_path.parent.resolve() == HERE
        and module_path.name in APP_MODULES
    ):
        return _ModuleNeedingTheApp.from_parent(parent, path=module_path)
    return None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if APP_AVAILABLE:
        return
    skip = pytest.mark.skip(reason=NEEDS_APP_REASON)
    for item in items:
        if item.get_closest_marker(NEEDS_APP_MARKER) is not None:
            item.add_marker(skip)
