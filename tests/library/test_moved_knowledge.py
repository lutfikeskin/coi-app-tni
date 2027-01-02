"""Milestone 2 and 3b moves: packaged resources and what the application kept.

The carrier hints exist twice. Since Milestone 3b ``CarrierKnowledgeBase`` reads the
packaged copy ``policyextract/resources/carrier_hints.json``, which the contract
fingerprint also digests; ``data/carrier_hints.json`` stays until the maintainer
approves its removal. The two must stay byte-identical, so the app copy never drifts
from the hints the pipeline uses and the fingerprint describes.
"""

from __future__ import annotations

import ast
import hashlib
import logging
from importlib.resources import files
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.needs_app
def test_packaged_carrier_hints_match_the_app_copy_byte_for_byte() -> None:
    app_copy = (REPO_ROOT / "data" / "carrier_hints.json").read_bytes()
    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert packaged == app_copy


def test_carrier_hints_digest_reads_the_packaged_resource() -> None:
    from policyextract.contract import static_carrier_hints_digest

    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert static_carrier_hints_digest() == hashlib.sha256(packaged).hexdigest()[:12]


def test_unknown_coverage_code_logs_through_the_library_logger(caplog) -> None:
    from policyextract.ontology.normalization import enrich_coverage_from_registry

    row = {"coverage_code": "NOT_A_REGISTRY_CODE"}
    with caplog.at_level(logging.DEBUG, logger="policyextract"):
        assert enrich_coverage_from_registry(row) is row
    messages = [r.getMessage() for r in caplog.records if r.name == "policyextract"]
    assert messages == ["coverage_normalization: unknown_coverage_code"]
    assert all("NOT_A_REGISTRY_CODE" not in msg for msg in messages)


# --- Milestone 2, batch C: canonical content model and small utilities -------------


@pytest.mark.needs_app
def test_content_types_are_one_object_on_every_path() -> None:
    import core.canonical_policy as package
    from policyextract.model import _support, content

    for name in (
        "CanonicalAdditionalInterest",
        "CanonicalCoverage",
        "CanonicalDriver",
        "CanonicalNamedInsured",
        "CanonicalPolicyContent",
        "CanonicalPolicyIdentity",
        "CanonicalPolicyTerm",
        "CanonicalPremium",
        "CanonicalVehicle",
    ):
        assert getattr(package, name) is getattr(content, name), name
    assert package.CanonicalPolicyError is _support.CanonicalPolicyError


@pytest.mark.needs_app
def test_app_refine_vehicle_type_passes_the_patchable_nhtsa_decoder(monkeypatch) -> None:
    import utils.vehicle_utils as app_vehicle
    from policyextract._util import vehicle

    calls: list[str] = []

    def fake_decode(vin):
        calls.append(vin)
        return {"Make": "FORD", "Model": "TRANSIT", "Body Class": "Van"}

    monkeypatch.setattr(app_vehicle, "decode_vin_nhtsa", fake_decode)
    vin = "1HGCM82633A004352"

    refined = app_vehicle.refine_vehicle_type(2020, None, None, vin.lower())
    assert calls == [vin]
    assert (refined["make"], refined["model"], refined["final_type"]) == (
        "FORD",
        "TRANSIT",
        "Cargo Van",
    )

    # skip_nhtsa, an invalid VIN and the library default never decode.
    app_vehicle.refine_vehicle_type(2020, None, None, vin, skip_nhtsa=True)
    app_vehicle.refine_vehicle_type(2020, None, None, "not-a-vin")
    # Synthetic VIN with a WMI-mapped prefix: the make comes from the WMI table.
    offline = vehicle.refine_vehicle_type(2020, None, None, "1FT0000000A000001")
    assert calls == [vin]
    assert offline["make"] == "FORD"

    # As before the move, a GVW that cannot be parsed fails before any decode.
    try:
        app_vehicle.refine_vehicle_type(2020, None, None, vin, gvw=float("inf"))
    except OverflowError:
        pass
    else:  # pragma: no cover - the pre-move code raised here too
        raise AssertionError("expected OverflowError")
    assert calls == [vin]


@pytest.mark.needs_app
def test_library_model_and_utils_hold_no_app_state() -> None:
    import utils.vehicle_utils as app_vehicle
    from policyextract._util import vehicle

    # NHTSA decoding, its cache and the VIN_DECODE_ENABLED switch stay in the app.
    for name in ("decode_vin_nhtsa", "_decode_vin_nhtsa_cached", "vin_decode_enabled", "logger"):
        assert hasattr(app_vehicle, name), name
        assert not hasattr(vehicle, name), name


# --- Milestone 3b, step 1: leaf pipeline helpers and the validation package ---------


def test_library_pipeline_package_init_imports_nothing() -> None:
    import policyextract.pipeline as package

    tree = ast.parse(Path(package.__file__).read_text(encoding="utf-8"))
    assert len(tree.body) == 1
    assert isinstance(tree.body[0], ast.Expr)
    assert isinstance(tree.body[0].value, ast.Constant)
    assert isinstance(tree.body[0].value.value, str)


# --- Milestone 3b, step 2: assembly, the legacy repairs and the VIN binding ---------


@pytest.mark.needs_app
def test_assembly_uses_the_library_vehicle_refinement_and_sole_vehicle_rule() -> None:
    import utils.vehicle_utils as app_vehicle
    from policyextract._util import vehicle
    from policyextract.pipeline import canonical, extraction_assembly

    # Assembly calls the offline library function (the call passes skip_nhtsa=True), not
    # the app wrapper that adds the NHTSA decoder; tests patch it on the library module.
    assert extraction_assembly.refine_vehicle_type is vehicle.refine_vehicle_type
    assert extraction_assembly.refine_vehicle_type is not app_vehicle.refine_vehicle_type
    assert extraction_assembly.assign_sole_vehicle is canonical.assign_sole_vehicle


@pytest.mark.needs_app
def test_core_extraction_canonical_keeps_its_canonicalization() -> None:
    import core.extraction_canonical as core_canonical

    assert core_canonical.canonicalize_extraction_payload.__module__ == "core.extraction_canonical"
    assert core_canonical.__all__ == ["canonicalize_extraction_payload"]
    payload = {
        "coverages": [{"family": "physical_damage"}],
        "vehicles": [{"vin": "1hgcm82633a004352"}],
        "policy": {},
    }
    canonical = core_canonical.canonicalize_extraction_payload(payload)
    assert "vehicle_vin" not in canonical["coverages"][0]
    assert "vehicle_vin" not in payload["coverages"][0]


# --- Milestone 3b, step 3: prompting, schemas, the product registry and Commercial Auto


def test_library_prompting_and_product_package_inits_import_nothing() -> None:
    import policyextract.products as products_package
    import policyextract.products.commercial_auto as commercial_auto_package
    import policyextract.prompting as prompting_package

    # An eager import in the Commercial Auto package would cycle through
    # policyextract.ontology.registry, which imports the product ontology.
    for package in (prompting_package, products_package, commercial_auto_package):
        tree = ast.parse(Path(package.__file__).read_text(encoding="utf-8"))
        assert len(tree.body) == 1, package.__name__
        assert isinstance(tree.body[0], ast.Expr), package.__name__
        assert isinstance(tree.body[0].value, ast.Constant), package.__name__
        assert isinstance(tree.body[0].value.value, str), package.__name__


def test_moved_prompting_and_product_modules_keep_their_lazy_imports_lazy() -> None:
    # Each import that broke a cycle in the app package stays inside its function and
    # now names the library module.
    from policyextract.products.commercial_auto import profile
    from policyextract.products.personal_auto import profile as personal_auto_profile
    from policyextract.prompting import prompts, schemas

    # Milestone 3d step 3 moved Personal Auto's profile, and its lazy validator
    # import, from product_profiles to the Personal Auto package. The generic
    # fallback that imported policyextract.validation for other policy types went
    # with it: only personal_auto ever constructed that profile. The same step gave
    # schemas.py two more lazy imports: the product profiles, which own each
    # registered product's schema, and the Personal Auto schema module behind the
    # PERSONAL_AUTO_* names. Milestone 4 (maintainer answer 2) points the profile's
    # lazy validator import at the package's validators module instead of the old
    # library path, policyextract.validation.personal_auto, now a removable shim.
    expected = {
        schemas: {
            "policyextract.products.commercial_auto.schema",
            "policyextract.products.product_profiles",
            "policyextract.products.personal_auto",
        },
        prompts: {"policyextract.products.product_profiles"},
        personal_auto_profile: {"policyextract.products.personal_auto.validators"},
        profile: {"policyextract.prompting.prompts"},
    }
    for module, lazy_targets in expected.items():
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        top_level = {
            node.module
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.level == 0
        }
        nested = {
            node.module
            for function in ast.walk(tree)
            if isinstance(function, ast.FunctionDef)
            for node in ast.walk(function)
            if isinstance(node, ast.ImportFrom)
        }
        assert lazy_targets <= nested, (module.__name__, nested)
        assert not lazy_targets & top_level, (module.__name__, top_level)


# --- Milestone 3b, step 4: routing, the carrier knowledge base, hints and invocation


def test_moved_routing_keeps_the_product_registry_import_lazy() -> None:
    from policyextract import routing

    tree = ast.parse(Path(routing.__file__).read_text(encoding="utf-8"))
    top_level = {
        node.module for node in tree.body if isinstance(node, ast.ImportFrom) and node.level == 0
    }
    nested = {
        node.module
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.ImportFrom)
    }
    assert "policyextract.products.product_profiles" in nested
    assert "policyextract.products.product_profiles" not in top_level


def test_carrier_knowledge_base_defaults_to_the_packaged_hints(tmp_path, monkeypatch) -> None:
    import json

    from policyextract.prompting.knowledge_base import CarrierKnowledgeBase

    # A working directory without data/: the old default path created data/ there and
    # wrote DEFAULT_HINTS into it. The packaged default reads and writes nothing.
    monkeypatch.chdir(tmp_path)
    kb = CarrierKnowledgeBase()
    packaged = files("policyextract.resources").joinpath("carrier_hints.json").read_bytes()
    assert kb.kb_path is None
    assert kb.hints == json.loads(packaged)
    assert list(tmp_path.iterdir()) == []


def test_carrier_knowledge_base_loads_through_load_hints(monkeypatch) -> None:
    from policyextract.prompting.knowledge_base import CarrierKnowledgeBase

    # The replay oracle swaps the hints in memory by patching _load_hints, so the
    # packaged default must go through it.
    sentinel = {"EXAMPLE MUTUAL": ["Synthetic hint."]}
    monkeypatch.setattr(CarrierKnowledgeBase, "_load_hints", lambda self: sentinel)
    assert CarrierKnowledgeBase().hints is sentinel
    assert CarrierKnowledgeBase("unused.json").hints is sentinel


def test_carrier_knowledge_base_reads_an_explicit_path_without_writing(
    tmp_path, monkeypatch
) -> None:
    import json

    from policyextract.prompting.knowledge_base import DEFAULT_HINTS, CarrierKnowledgeBase

    monkeypatch.chdir(tmp_path)
    hints_path = tmp_path / "hints.json"
    hints_path.write_text(json.dumps({"EXAMPLE MUTUAL": ["Synthetic hint."]}), encoding="utf-8")
    assert CarrierKnowledgeBase(str(hints_path)).hints == {"EXAMPLE MUTUAL": ["Synthetic hint."]}

    # A missing explicit file falls back to DEFAULT_HINTS, as before, but nothing is
    # created: no data/ directory and no hints file.
    missing = tmp_path / "data" / "carrier_hints.json"
    assert CarrierKnowledgeBase(str(missing)).hints is DEFAULT_HINTS
    assert sorted(p.name for p in tmp_path.iterdir()) == ["hints.json"]


# --- Milestone 3b, step 5a: the runner's app-side helpers ------------------------


def test_library_correlation_id_keeps_its_format() -> None:
    import re

    from policyextract._util.ids import new_correlation_id

    assert re.fullmatch(r"extract_[0-9a-f]{12}", new_correlation_id("extract"))
    assert re.fullmatch(r"evt_[0-9a-f]{12}", new_correlation_id())
    assert new_correlation_id("llm") != new_correlation_id("llm")


@pytest.mark.needs_app
def test_library_result_cache_key_matches_the_app_cache_key() -> None:
    from modules.extraction.extraction_local_cache import ExtractionCache
    from policyextract.pipeline.cache_keys import extraction_result_cache_scope, result_cache_key
    from policyextract.pipeline.cache_version import CACHE_VERSION

    file_hash = "a" * 64
    for policy_type, document_type in (
        (None, None),
        ("commercial_auto", None),
        (None, "declarations_page"),
        ("personal_auto", "coi"),
    ):
        scope = extraction_result_cache_scope(policy_type, document_type)
        expected = ExtractionCache._result_storage_key(file_hash, scope)
        assert result_cache_key(CACHE_VERSION, scope, file_hash) == expected


@pytest.mark.needs_app
def test_soft_time_limit_is_one_object_across_the_app_extraction_modules() -> None:
    import inspect

    from modules.extraction import host_config, host_hooks, pipeline

    soft_limit = host_config.SoftTimeLimitExceeded
    assert soft_limit.__name__ == "SoftTimeLimitExceeded"
    assert "SoftTimeLimitExceeded" in host_config.__all__
    assert pipeline.SoftTimeLimitExceeded is soft_limit
    assert host_hooks.SoftTimeLimitExceeded is soft_limit
    reraise = inspect.signature(host_hooks.DatabaseRunObserver).parameters["reraise"]
    assert reraise.default == (soft_limit,)
    assert host_config.app_extractor_config({}).reraise == (soft_limit,)


@pytest.mark.needs_app
def test_host_config_and_host_hooks_do_not_import_the_pipeline() -> None:
    from modules.extraction import host_config, host_hooks

    for module in (host_config, host_hooks):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        assert "modules.extraction.pipeline" not in imported, module.__name__


@pytest.mark.needs_app
def test_extraction_context_carries_an_optional_run_handle() -> None:
    from policyextract.pipeline.extraction_types import ExtractionContext

    ctx = ExtractionContext(file_bytes=b"%PDF", file_hash="h")
    assert ctx.run_handle is None
    handle = object()
    assert ExtractionContext(file_bytes=b"", file_hash="h", run_handle=handle).run_handle is handle


# --- Milestone 3b, step 5b: the runner, its outcomes and the cache version ----------


def test_cache_version_hashes_only_files_inside_the_package() -> None:
    import policyextract
    from policyextract.pipeline import cache_version

    package_root = Path(policyextract.__file__).resolve().parent
    hashed = cache_version._ASSEMBLY_HASH_FILES + cache_version._VERIFICATION_HASH_FILES
    for path in hashed:
        assert path.is_relative_to(package_root), path
        assert path.is_file(), path
    # The runner replaced modules/extraction/pipeline.py in place, second in the list.
    assert cache_version._ASSEMBLY_HASH_FILES[1] == package_root / "pipeline" / "runner.py"


@pytest.mark.needs_app
def test_app_pipeline_is_the_application_subclass_of_the_library_runner() -> None:
    from modules.extraction import extraction_local_cache, host_config, pdf_ops
    from modules.extraction import pipeline as adapter
    from policyextract.pdf import ops
    from policyextract.pipeline import runner

    assert adapter.ExtractionPipeline is not runner.ExtractionPipeline
    assert issubclass(adapter.ExtractionPipeline, runner.ExtractionPipeline)
    # The adapter builds the application's reader and cache from these module names,
    # which the pipeline tests patch.
    assert adapter.PdfProcessor is pdf_ops.PdfProcessor
    assert issubclass(adapter.PdfProcessor, ops.PdfProcessor)
    assert adapter.ExtractionCache is extraction_local_cache.ExtractionCache
    assert adapter.SoftTimeLimitExceeded is host_config.SoftTimeLimitExceeded
    assert not hasattr(runner, "SoftTimeLimitExceeded")
    assert not hasattr(runner, "process_pdf")
    assert callable(adapter.process_pdf)


@pytest.mark.needs_app
def test_app_pipeline_wires_the_application_hooks() -> None:
    from unittest.mock import MagicMock

    from core.application.usage_service import UsageService
    from modules.extraction import pipeline as adapter
    from modules.extraction.host_config import SoftTimeLimitExceeded, app_extractor_config
    from modules.extraction.host_hooks import DatabaseRunObserver, DatabaseUsageMeter

    session = MagicMock()
    pipeline = adapter.ExtractionPipeline(session, provider=MagicMock())
    assert pipeline.session is session
    assert isinstance(pipeline.usage_service, UsageService)
    assert pipeline._config == app_extractor_config()
    assert pipeline._reraise == (SoftTimeLimitExceeded,)
    assert isinstance(pipeline._observer, DatabaseRunObserver)
    assert pipeline._observer.session is session
    # One source for the soft limit: the observer re-raises the config's tuple.
    assert pipeline._observer.reraise == pipeline._config.reraise
    assert isinstance(pipeline._usage_meter, DatabaseUsageMeter)
    assert pipeline._usage_meter.usage_service is pipeline.usage_service
    assert pipeline._cache is None

    service = MagicMock()
    assert (
        adapter.ExtractionPipeline(
            session, provider=MagicMock(), usage_service=service
        )._usage_meter.usage_service
        is service
    )


@pytest.mark.needs_app
def test_app_pipeline_reads_through_the_application_reader_and_cache(monkeypatch) -> None:
    from unittest.mock import MagicMock

    from modules.extraction import pipeline as adapter

    pipeline = adapter.ExtractionPipeline(MagicMock(), provider=MagicMock())
    processor_cls = MagicMock()
    cache_cls = MagicMock()
    monkeypatch.setattr(adapter, "PdfProcessor", processor_cls)
    monkeypatch.setattr(adapter, "ExtractionCache", cache_cls)

    document = object()
    assert pipeline._open_pdf(b"%PDF", document) is processor_cls.return_value
    processor_cls.assert_called_once_with(b"%PDF", document=document, config=pipeline._config)
    cache = pipeline._open_result_cache()
    assert cache is cache_cls.return_value
    pipeline._cache_get(cache, "h" * 64, "auto")
    cache.get.assert_called_once_with("h" * 64, "auto")
    pipeline._cache_put(cache, "h" * 64, "auto", {"k": 1})
    cache.save.assert_called_once_with("h" * 64, {"k": 1}, "auto")


@pytest.mark.needs_app
def test_app_pipeline_imports_no_gemini_adapter_or_redaction() -> None:
    from modules.extraction import pipeline as adapter

    tree = ast.parse(Path(adapter.__file__).read_text(encoding="utf-8"))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not any(name.endswith("gemini_transport") for name in imported), imported
    assert "policyextract._redaction" not in imported


def test_library_runner_defaults_to_in_process_hooks() -> None:
    from unittest.mock import MagicMock

    from policyextract.config import ExtractorConfig
    from policyextract.hooks import NullObserver, UnlimitedUsageMeter
    from policyextract.pipeline.runner import ExtractionPipeline

    provider = MagicMock()
    pipeline = ExtractionPipeline(provider)
    assert pipeline._provider is provider
    assert isinstance(pipeline._observer, NullObserver)
    assert isinstance(pipeline._usage_meter, UnlimitedUsageMeter)
    assert pipeline._cache is None
    assert pipeline._config == ExtractorConfig()
    assert pipeline._reraise == ()
    assert pipeline._open_result_cache() is None
    assert pipeline._cache_get(None, "h", "auto") is None
    assert pipeline._cache_put(None, "h", "auto", {}) is None


@pytest.mark.needs_app
def test_library_runner_cache_key_matches_the_app_cache_key() -> None:
    from unittest.mock import MagicMock

    from modules.extraction.extraction_local_cache import ExtractionCache
    from policyextract.pipeline.runner import ExtractionPipeline

    class DictCache:
        def __init__(self) -> None:
            self.store: dict[str, dict] = {}

        def get(self, key: str) -> dict | None:
            return self.store.get(key)

        def put(self, key: str, value: dict) -> None:
            self.store[key] = value

    cache = DictCache()
    pipeline = ExtractionPipeline(MagicMock(), cache=cache)
    assert pipeline._open_result_cache() is cache
    file_hash = "b" * 64
    for scope in ("auto", "manual_commercial_auto", "manual_auto_declarations_page"):
        pipeline._cache_put(cache, file_hash, scope, {"scope": scope})
        assert ExtractionCache._result_storage_key(file_hash, scope) in cache.store
        assert pipeline._cache_get(cache, file_hash, scope) == {"scope": scope}


def test_library_runner_re_raises_only_the_configured_types() -> None:
    from unittest.mock import MagicMock

    import pytest

    from policyextract.config import ExtractorConfig
    from policyextract.pipeline.runner import ExtractionPipeline

    class HostLimit(Exception):
        pass

    pipeline = ExtractionPipeline(MagicMock(), config=ExtractorConfig(reraise=(HostLimit,)))
    assert pipeline._reraise == (HostLimit,)
    with pipeline._best_effort():
        raise RuntimeError("bookkeeping failed")
    with pytest.raises(HostLimit), pipeline._best_effort():
        raise HostLimit()
    with ExtractionPipeline(MagicMock())._best_effort():
        raise HostLimit()


def test_moved_runner_modules_hold_no_app_persistence() -> None:
    from policyextract.pipeline import cache_version, extraction_outcomes, runner

    for module in (runner, extraction_outcomes, cache_version):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for word in (
            "SoftTimeLimitExceeded",
            "ExtractionRunService",
            "persist_event",
            "UsageService",
            "session",
            "celery",
        ):
            assert word not in source, (module.__name__, word)


# --- Milestone 3c: the Gemini adapter --------------------------------------------------


@pytest.mark.needs_app
def test_gemini_transport_is_the_application_subclass_of_the_library_provider() -> None:
    from unittest.mock import MagicMock

    from core.constants import GEMINI_MAX_OUTPUT_TOKENS
    from modules.extraction import gemini_transport
    from modules.extraction.host_hooks import DatabaseUsageMeter
    from policyextract import errors
    from policyextract.providers import gemini

    assert issubclass(gemini_transport.GeminiTransport, gemini.GeminiProvider)
    assert gemini_transport.GeminiTransport is not gemini.GeminiProvider
    assert gemini_transport.__all__ == ["GeminiTransport"]
    # Run records and job logs store the class name; a budget refusal is still
    # recorded as GeminiTransportError.
    assert gemini.GeminiTransportError.__name__ == "GeminiTransportError"
    assert issubclass(gemini.GeminiTransportError, errors.ProviderBudgetExceeded)
    assert not issubclass(gemini.GeminiTransportError, errors.UnsupportedMediaError)

    usage_service = MagicMock()
    transport = gemini_transport.GeminiTransport(client=object(), usage_service=usage_service)
    assert transport.usage_service is usage_service
    assert isinstance(transport._usage_meter, DatabaseUsageMeter)
    assert transport._usage_meter.usage_service is usage_service
    assert transport._daily_budget_usd == transport._usage_meter.daily_limit
    assert transport._max_output_tokens == GEMINI_MAX_OUTPUT_TOKENS


# The older guards (tests/test_architecture_boundaries.py, tests/test_extraction_strategy.py
# and test_app_pipeline_imports_no_gemini_adapter_or_redaction above) match the old module
# name ``gemini_transport`` and the class ``GeminiTransport``. This one also names the
# adapter's new home, so the runner, the strategy selector and the application pipeline
# adapter stay free of the Gemini adapter after the move.
_GEMINI_ADAPTER_FREE_FILES = (
    "policyextract/pipeline/runner.py",
    "policyextract/pipeline/strategy.py",
    "modules/extraction/pipeline.py",
)
_GEMINI_ADAPTER_MODULES = ("policyextract.providers.gemini", "modules.extraction.gemini_transport")
_GEMINI_ADAPTER_CLASSES = frozenset({"GeminiProvider", "GeminiTransport"})


def _imported_and_called_names(path: Path) -> tuple[set[str], set[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            imported.add(module)
            # ``from policyextract.providers import gemini`` imports the adapter too.
            imported.update(f"{module}.{alias.name}" for alias in node.names)
            called.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called.add(node.func.attr)
    return imported, called


@pytest.mark.needs_app
def test_runner_strategy_and_app_pipeline_neither_import_nor_build_the_gemini_adapter() -> None:
    for relative in _GEMINI_ADAPTER_FREE_FILES:
        path = REPO_ROOT / relative
        assert path.is_file(), relative
        imported, called = _imported_and_called_names(path)
        adapter_imports = sorted(
            name
            for name in imported
            if any(
                name == module or name.startswith(f"{module}.")
                for module in _GEMINI_ADAPTER_MODULES
            )
            or name.endswith(("gemini", "gemini_transport"))
        )
        assert not adapter_imports, (relative, adapter_imports)
        assert not sorted(called & _GEMINI_ADAPTER_CLASSES), relative


# --- Replacements for the identity tests the shim layer needed ------------------------


def test_commercial_auto_constraint_is_one_object_in_the_registry() -> None:
    from policyextract.ontology.registry import POLICY_TYPE_CONSTRAINTS
    from policyextract.products.commercial_auto.ontology import COMMERCIAL_AUTO_CONSTRAINT

    assert POLICY_TYPE_CONSTRAINTS["commercial_auto"] is COMMERCIAL_AUTO_CONSTRAINT


@pytest.mark.needs_app
def test_policy_limits_exposes_only_the_orm_helpers() -> None:
    import core.policy_limits as app_limits
    from policyextract.ontology import limits

    app_only = {
        "COI_ROW_FLAT_LIMIT_KEYS",
        "build_limit_field_diff_changes",
        "derive_coverage_flags",
        "overlay_coi_policy_row",
    }
    assert set(app_limits.__all__) == app_only
    for name in app_only:
        assert not hasattr(limits, name), name


def test_the_providers_package_exports_the_provider_contract() -> None:
    from policyextract import providers
    from policyextract.providers import base

    for name in base.__all__:
        assert getattr(providers, name) is getattr(base, name), name
    assert base.TokenUsage.__module__ == "policyextract.providers.base"


@pytest.mark.needs_app
def test_the_application_keeps_its_pdf_reader_and_error_classes() -> None:
    import core.platform.pdf_sandbox as app_sandbox
    import modules.extraction.pdf_ops as app_ops
    from policyextract import errors as library_errors
    from policyextract import pdf
    from policyextract.pdf import ops, sandbox

    for name in ("PAGE_TEXT_CHAR_BUDGET", "UNSAFE_PDF_MESSAGE", "PdfPage", "SandboxedPdf"):
        assert getattr(pdf, name) is getattr(sandbox, name), name
    assert sandbox._CHILD_SCRIPT.name == "_sandbox_child.py"
    assert sandbox._CHILD_SCRIPT.parent == Path(sandbox.__file__).parent
    assert pdf.PdfProcessor is ops.PdfProcessor
    assert sandbox.SandboxedPdf.__module__ == "policyextract.pdf.sandbox"
    # The application keeps its reader (PDF_SANDBOX_* limits, whitelisted child
    # environment) and its error classes, which the library cannot import.
    assert app_ops.PdfProcessor is not ops.PdfProcessor
    assert issubclass(app_ops.PdfProcessor, ops.PdfProcessor)
    assert app_sandbox.read_pdf is not sandbox.read_pdf
    assert app_sandbox.UnsafePdfError is not library_errors.UnsafePdfError
    assert issubclass(app_sandbox.UnsafePdfError, library_errors.UnsafePdfError)
    assert not (REPO_ROOT / "core" / "platform" / "pdf_sandbox_child.py").exists()


def test_the_validation_package_shares_the_library_code_registry() -> None:
    from policyextract import validation
    from policyextract.validation import result

    assert validation.registered_validation_codes is result.registered_validation_codes
    assert validation.register_validation_code is result.register_validation_code


def test_the_product_registry_resolves_to_the_commercial_auto_profile() -> None:
    from policyextract.products import product_profiles
    from policyextract.products.commercial_auto import profile

    assert product_profiles._PROFILES["commercial_auto"] is profile.COMMERCIAL_AUTO_PROFILE
    assert product_profiles.COMMERCIAL_AUTO_PROFILE is profile.COMMERCIAL_AUTO_PROFILE
    assert (
        product_profiles.get_product_profile("commercial_auto") is profile.COMMERCIAL_AUTO_PROFILE
    )


def test_the_complete_policy_schema_stays_lazy_and_is_the_commercial_auto_schema() -> None:
    from policyextract.products.commercial_auto.schema import COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    from policyextract.prompting import schemas

    assert schemas.COMPLETE_POLICY_SCHEMA is COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    assert "COMPLETE_POLICY_SCHEMA" in dir(schemas)
    assert schemas.build_complete_policy_schema("commercial_auto") is (
        COMMERCIAL_AUTO_FULL_POLICY_SCHEMA
    )
    assert schemas.build_complete_policy_schema("personal_auto") is (
        schemas.PERSONAL_AUTO_POLICY_SCHEMA
    )


def test_compact_registry_json_keeps_one_lru_cache() -> None:
    from policyextract.prompting.coverage_registry_minify import get_cached_registry_json

    before = get_cached_registry_json.cache_info()
    first = get_cached_registry_json("commercial_auto")
    second = get_cached_registry_json("commercial_auto")
    after = get_cached_registry_json.cache_info()
    assert first is second
    assert after.hits + after.misses == before.hits + before.misses + 2


def test_the_cache_scope_names_the_manual_selection() -> None:
    from policyextract.pipeline.cache_keys import extraction_result_cache_scope as scope

    assert scope(None) == "auto"
    assert scope(None, None) == "auto"
    assert scope("commercial_auto") == "manual_commercial_auto"
    assert scope(None, "declarations_page") == "manual_auto_declarations_page"
    assert scope("personal_auto", "coi") == "manual_personal_auto_coi"


# --- Milestone 9: the shim layer is gone ---------------------------------------------

_APP_ROOTS = ("core", "modules", "utils")


def _app_python_files() -> list[Path]:
    return sorted(
        path
        for root in _APP_ROOTS
        for path in (REPO_ROOT / root).rglob("*.py")
        if "__pycache__" not in path.parts
    )


def _is_pure_policyextract_re_export(tree: ast.Module) -> bool:
    """True for a module whose body is a docstring, imports of policyextract and ``__all__``."""
    imports_the_library = False
    for index, node in enumerate(tree.body):
        if (
            index == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            continue
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.split(".")[0] != "policyextract":
                return False
            imports_the_library = True
            continue
        if isinstance(node, ast.Import) and all(
            alias.name.split(".")[0] == "policyextract" for alias in node.names
        ):
            imports_the_library = True
            continue
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "__all__"
        ):
            continue
        return False
    return imports_the_library


@pytest.mark.needs_app
def test_no_application_file_carries_a_milestone_9_marker() -> None:
    marked = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in _app_python_files()
        if "Milestone 9" in path.read_text(encoding="utf-8")
    ]
    assert not marked, marked


@pytest.mark.needs_app
def test_no_application_module_is_a_pure_re_export_of_the_library() -> None:
    re_exports = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in _app_python_files()
        if _is_pure_policyextract_re_export(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert not re_exports, re_exports


def test_the_pure_re_export_detector_flags_a_shim_and_spares_application_code() -> None:
    shim = '"""Doc."""\nfrom policyextract.x import a\n\n__all__ = ["a"]\n'
    wrapper = '"""Doc."""\nfrom policyextract.x import a\n\n\ndef b():\n    return a()\n'
    mixed = '"""Doc."""\nimport os\nfrom policyextract.x import a\n\n__all__ = ["a"]\n'
    assert _is_pure_policyextract_re_export(ast.parse(shim))
    assert not _is_pure_policyextract_re_export(ast.parse(wrapper))
    assert not _is_pure_policyextract_re_export(ast.parse(mixed))
    assert not _is_pure_policyextract_re_export(ast.parse('"""Doc only."""\n'))
