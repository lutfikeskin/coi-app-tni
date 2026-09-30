from __future__ import annotations

import ast
import re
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
    }
    offenders: list[str] = []
    for path in _python_files(ROOT / "modules" / "extraction"):
        if path in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name == "google.genai" for alias in node.names):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom) and (
                node.module == "google.genai"
                or (node.module == "google" and any(alias.name == "genai" for alias in node.names))
            ):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")

    assert offenders == []


def test_extraction_openai_sdk_is_confined_to_the_adapter():
    allowed = {ROOT / "modules" / "extraction" / "openai_transport.py"}
    offenders: list[str] = []
    for path in _python_files(ROOT / "modules" / "extraction"):
        if path in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.split(".")[0] == "openai" for alias in node.names):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "openai":
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")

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
    assert not any(module.endswith("openai_transport") for module in imported_modules)
    assert "GeminiTransport" not in constructed_names
    assert "OpenAITransport" not in constructed_names


def test_backend_layers_do_not_import_streamlit():
    checked_roots = [
        ROOT / "core",
        ROOT / "modules",
        ROOT / "web",
        ROOT / "worker",
    ]
    offenders: list[str] = []
    for path in _python_files(*checked_roots):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "streamlit" or alias.name.startswith("streamlit."):
                        offenders.append(str(path.relative_to(ROOT)))
            elif isinstance(node, ast.ImportFrom) and (
                node.module == "streamlit" or (node.module or "").startswith("streamlit.")
            ):
                offenders.append(str(path.relative_to(ROOT)))

    assert offenders == []


def test_streamlit_presentation_is_not_on_main():
    leftover = []
    if (ROOT / "app.py").exists():
        leftover.append("app.py")
    if (ROOT / "views").exists():
        leftover.append("views/")
    if (ROOT / "core" / "platform" / "streamlit_adapter.py").exists():
        leftover.append("core/platform/streamlit_adapter.py")
    assert leftover == []


def test_requirements_do_not_include_streamlit():
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    offenders = [
        line.strip()
        for line in requirements.splitlines()
        if line.strip()
        and not line.lstrip().startswith("#")
        and line.split(">", 1)[0]
        .split("=", 1)[0]
        .split("<", 1)[0]
        .strip()
        .lower()
        .startswith("streamlit")
    ]
    assert offenders == []


def test_docs_do_not_contain_generated_pdf_outputs():
    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "docs").rglob("*.pdf")
        if "execplans" not in path.parts
    ]

    assert offenders == []


def test_production_code_does_not_define_or_import_policy_service_facade():
    offenders: list[str] = []
    for path in _python_files(ROOT / "core", ROOT / "web"):
        text = path.read_text(encoding="utf-8")
        rel = str(path.relative_to(ROOT))
        if "class PolicyService" in text:
            offenders.append(f"{rel}: defines PolicyService")
        if "from core.services import PolicyService" in text:
            offenders.append(f"{rel}: imports PolicyService from core.services")
    assert offenders == []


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
                        offenders.append(
                            f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}"
                        )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module in forbidden_modules:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: from {module}")
    assert offenders == []


def test_web_routes_pass_the_request_context_to_the_admin_service():
    # require_capability refuses a missing context, so an admin service built
    # without one would reject every call.
    offenders = []
    for path in _python_files(ROOT / "web"):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"runtime\.admin\((?P<args>[^)]*)\)", text):
            if "context=" not in match.group("args"):
                offenders.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
    assert offenders == []
