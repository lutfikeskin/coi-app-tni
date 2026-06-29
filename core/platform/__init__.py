"""Platform runtime configuration and service factories."""

from core.platform.config import RuntimeSettings

__all__ = ["AppRuntime", "RuntimeSettings"]


def __getattr__(name: str):
    if name == "AppRuntime":
        from core.platform.runtime import AppRuntime

        return AppRuntime
    raise AttributeError(name)
