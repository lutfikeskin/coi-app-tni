"""Insurance document extraction library.

Quickstart (needs the ``gemini`` extra and an API key)::

    from policyextract import Extractor
    from policyextract.providers.gemini import GeminiProvider

    result = Extractor(GeminiProvider(api_key)).extract(pdf_bytes)
    print(result.disposition, result.routing.product, result.to_dict()["findings"])

The public names below are loaded on first use, so ``import policyextract`` stays
cheap and imports no provider SDK and none of the pipeline until a name is used.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

__version__ = "0.1.0"
LIBRARY_VERSION = __version__

_API = frozenset({"Extractor"})
_RESULT = frozenset(
    {
        "ContractIdentity",
        "Disposition",
        "ExtractionResult",
        "Finding",
        "RoutingInfo",
        "Usage",
        "result_json_schema",
    }
)
_CONFIG = frozenset({"ExtractorConfig"})
_ERRORS = frozenset(
    {
        "ExtractionError",
        "InvalidRequestError",
        "PageLimitExceeded",
        "ProviderBudgetExceeded",
        "ProviderError",
        "UnsafePdfError",
        "UnsupportedMediaError",
    }
)
_HOOKS = frozenset(
    {
        "DEFAULT_CACHE_TTL_HOURS",
        "FileResultCache",
        "InMemoryBudgetMeter",
        "NullObserver",
        "Pricing",
        "ResultCache",
        "RunInfo",
        "RunObserver",
        "UnlimitedUsageMeter",
        "UsageMeter",
        "token_cost_usd",
    }
)

# Kept equal to the groups above by tests/library/test_public_api.py.
__all__ = [
    "DEFAULT_CACHE_TTL_HOURS",
    "LIBRARY_VERSION",
    "ContractIdentity",
    "Disposition",
    "ExtractionError",
    "ExtractionResult",
    "Extractor",
    "ExtractorConfig",
    "FileResultCache",
    "Finding",
    "InMemoryBudgetMeter",
    "InvalidRequestError",
    "NullObserver",
    "PageLimitExceeded",
    "Pricing",
    "ProviderBudgetExceeded",
    "ProviderError",
    "ResultCache",
    "RoutingInfo",
    "RunInfo",
    "RunObserver",
    "UnlimitedUsageMeter",
    "UnsafePdfError",
    "UnsupportedMediaError",
    "Usage",
    "UsageMeter",
    "__version__",
    "result_json_schema",
    "token_cost_usd",
]


def __getattr__(name: str) -> Any:
    if name in _API:
        from policyextract import api as module
    elif name in _RESULT:
        from policyextract import result as module
    elif name in _CONFIG:
        from policyextract import config as module
    elif name in _ERRORS:
        from policyextract import errors as module
    elif name in _HOOKS:
        from policyextract import hooks as module
    else:
        raise AttributeError(f"module 'policyextract' has no attribute {name!r}")
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


if TYPE_CHECKING:
    from policyextract.api import Extractor
    from policyextract.config import ExtractorConfig
    from policyextract.errors import (
        ExtractionError,
        InvalidRequestError,
        PageLimitExceeded,
        ProviderBudgetExceeded,
        ProviderError,
        UnsafePdfError,
        UnsupportedMediaError,
    )
    from policyextract.hooks import (
        DEFAULT_CACHE_TTL_HOURS,
        FileResultCache,
        InMemoryBudgetMeter,
        NullObserver,
        Pricing,
        ResultCache,
        RunInfo,
        RunObserver,
        UnlimitedUsageMeter,
        UsageMeter,
        token_cost_usd,
    )
    from policyextract.result import (
        ContractIdentity,
        Disposition,
        ExtractionResult,
        Finding,
        RoutingInfo,
        Usage,
        result_json_schema,
    )
