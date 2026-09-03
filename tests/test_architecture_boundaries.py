from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _python_files(*roots: Path):
    for root in roots:
        if root.is_file():
            yield root
        elif root.exists():
            yield from root.rglob("*.py")


def test_extraction_gemini_sdk_is_confined_to_the_adapter():
    allowed = {
        ROOT / "modules" / "extraction" / "gemini_transport.py",
        ROOT / "core" / "application" / "policy_ask.py",
    }
    offenders: list[str] = []
    checked = [
        *list(_python_files(ROOT / "modules" / "extraction")),
        ROOT / "core" / "application" / "policy_ask.py",
    ]
    for path in checked:
        if path in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name == "google.genai" for alias in node.names):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "google.genai" or (
                    node.module == "google"
                    and any(alias.name == "genai" for alias in node.names)
                ):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")

    # policy_ask.py is an explicit, independent direct-Gemini exception for
    # this milestone; it is intentionally outside the extraction pipeline.
    assert offenders == []


def test_extraction_pipeline_does_not_import_or_construct_gemini_adapter():
    path = ROOT / "modules" / "extraction" / "pipeline.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported_modules: list[str] = []
    constructed_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.append(node.module or "")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                constructed_names.append(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                constructed_names.append(node.func.attr)

    assert not any(module.endswith("gemini_transport") for module in imported_modules)
    assert "GeminiTransport" not in constructed_names


def test_views_do_not_construct_migrated_backend_services_directly():
    forbidden_calls = {
        "PolicyService",
        "PolicyQueryService",
        "PolicyPersistenceService",
        "TelemetryQueryService",
        "COIDraftOperationService",
        "GmailCredentialService",
        "ExtractionService",
        "AuditService",
        "TelemetryService",
        "append_coi_holder",
        "load_coi_holders",
    }
    offenders: list[str] = []
    for path in _python_files(ROOT / "views", ROOT / "app.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else None
            if name in forbidden_calls:
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: {name}()")

    assert offenders == []


def test_views_do_not_use_hidden_app_runtime_session_state_lookup():
    offenders: list[str] = []
    for path in _python_files(ROOT / "views"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript):
                if ast.unparse(node.value) == "st.session_state" and ast.unparse(node.slice) in {
                    "'_app_runtime'",
                    '"_app_runtime"',
                }:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if ast.unparse(node.func.value) == "st.session_state" and node.func.attr == "get":
                    if node.args and ast.unparse(node.args[0]) in {"'_app_runtime'", '"_app_runtime"'}:
                        offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")

    assert offenders == []


def test_views_do_not_call_log_event_directly():
    offenders: list[str] = []
    for path in _python_files(ROOT / "views", ROOT / "app.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "log_event":
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: log_event()")

    assert offenders == []


def test_backend_layers_do_not_import_streamlit():
    checked_roots = [
        ROOT / "core" / "application",
        ROOT / "core" / "platform",
        ROOT / "modules",
    ]
    checked_files = [ROOT / "core" / "services.py"]
    offenders: list[str] = []
    for path in _python_files(*checked_roots, *checked_files):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "streamlit" or alias.name.startswith("streamlit."):
                        offenders.append(str(path.relative_to(ROOT)))
            elif isinstance(node, ast.ImportFrom):
                if node.module == "streamlit" or (node.module or "").startswith("streamlit."):
                    offenders.append(str(path.relative_to(ROOT)))

    assert offenders == []


def test_docs_do_not_contain_generated_pdf_outputs():
    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "docs").rglob("*.pdf")
        if "execplans" not in path.parts
    ]

    assert offenders == []


_CUSTOMER_RESOLVER_ALLOWLIST = {
    ROOT / "views" / "process_policies_review.py",
    ROOT / "views" / "process_policies_review_form.py",
    ROOT / "views" / "process_policies_review_duplicate.py",
}

_GET_SESSION_ALLOWLIST = {
    ROOT / "views" / "create_coi.py",
    ROOT / "views" / "process_policies.py",
    ROOT / "views" / "process_policies_review.py",
    ROOT / "views" / "process_policies_review_form.py",
    ROOT / "views" / "process_policies_review_duplicate.py",
    ROOT / "views" / "process_policies_endorsement.py",
    ROOT / "views" / "process_policies_extraction.py",
    ROOT / "views" / "coi" / "bulk_ui.py",
    ROOT / "views" / "coi" / "gmail_draft_ui.py",
    ROOT / "views" / "coi" / "holder_ui.py",
    ROOT / "views" / "coi" / "preview_ui.py",
}


def test_views_do_not_construct_customer_resolver_outside_review_modules():
    offenders: list[str] = []
    for path in _python_files(ROOT / "views", ROOT / "app.py"):
        if path in _CUSTOMER_RESOLVER_ALLOWLIST:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id == "CustomerResolver":
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: CustomerResolver()")

    assert offenders == []


def test_views_use_get_session_only_in_documented_coi_and_review_modules():
    offenders: list[str] = []
    for path in _python_files(ROOT / "views", ROOT / "app.py"):
        if path in _GET_SESSION_ALLOWLIST:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id == "get_session":
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: get_session()")

    assert offenders == []


def test_views_do_not_import_integration_sync_run():
    offenders: list[str] = []
    for path in _python_files(ROOT / "views", ROOT / "app.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.endswith("IntegrationSyncRun"):
                        offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                for alias in node.names:
                    if alias.name == "IntegrationSyncRun":
                        offenders.append(
                            f"{path.relative_to(ROOT)}:{node.lineno}: from {module} import IntegrationSyncRun"
                        )

    assert offenders == []


def test_views_do_not_import_gmail_or_telemetry_directly():
    forbidden_modules = {
        "core.gmail_service",
        "core.telemetry",
        "core.coi_draft_operations",
    }
    offenders: list[str] = []
    for path in _python_files(ROOT / "views", ROOT / "app.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in forbidden_modules:
                        offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module in forbidden_modules:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: from {module}")

    assert offenders == []


def test_production_code_does_not_define_or_import_policy_service_facade():
    offenders: list[str] = []
    for path in _python_files(ROOT / "core", ROOT / "web", ROOT / "views", ROOT / "app.py"):
        text = path.read_text(encoding="utf-8")
        rel = str(path.relative_to(ROOT))
        if "class PolicyService" in text:
            offenders.append(f"{rel}: defines PolicyService")
        if "from core.services import PolicyService" in text:
            offenders.append(f"{rel}: imports PolicyService from core.services")
    assert offenders == []


def test_policy_query_does_not_own_ask_your_data():
    from core.application.policy_query import PolicyQueryService

    assert not hasattr(PolicyQueryService, "ask_your_data")


def test_web_routes_and_presenters_do_not_import_identity_or_provider_adapters():
    forbidden_modules = {
        "core.customer_resolver",
        "modules.coi.generator",
        "core.gmail_service",
    }
    offenders: list[str] = []
    for path in _python_files(ROOT / "web" / "routes", ROOT / "web" / "presenters"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in forbidden_modules:
                        offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module in forbidden_modules:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: from {module}")
    assert offenders == []
