"""Platform runtime configuration and service factories."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.platform.config import RuntimeSettings
    from core.platform.runtime import AppRuntime
    from core.platform.unit_of_work import UnitOfWork

__all__ = ["AppRuntime", "RuntimeSettings", "UnitOfWork"]


def __getattr__(name: str):
    if name == "RuntimeSettings":
        from core.platform.config import RuntimeSettings

        return RuntimeSettings
    if name == "AppRuntime":
        from core.platform.runtime import AppRuntime

        return AppRuntime
    if name == "UnitOfWork":
        from core.platform.unit_of_work import UnitOfWork

        return UnitOfWork
    raise AttributeError(name)
