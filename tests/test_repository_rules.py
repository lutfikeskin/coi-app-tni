"""Repository rules that used to live only as prose in AGENTS.md.

Each test replaces a sentence an agent had to read and remember. A ratchet
(an allowlist or a count) records today's known exceptions: it may shrink,
never grow.
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _python_files(*roots: Path):
    for root in roots:
        yield from sorted(root.rglob("*.py"))


def _imported_modules(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.lineno, node.module


def _is_within(module: str, packages: tuple[str, ...]) -> bool:
    return any(module == package or module.startswith(f"{package}.") for package in packages)


def _tracked_files(*patterns: str) -> list[str]:
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("needs git and a git checkout of the repository")
    result = subprocess.run(
        [git, "ls-files", "-z", "--", *patterns],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    return sorted(path for path in result.stdout.decode().split("\0") if path)


# --- Tooling ---------------------------------------------------------------


LIBRARY_MANIFEST = "packaging/policyextract/pyproject.toml"


def test_ruff_is_the_only_python_lint_and_format_configuration():
    competing = ("setup.cfg", ".flake8", ".isort.cfg", "tox.ini", ".pylintrc")
    present = sorted(name for name in competing if (ROOT / name).exists())
    assert present == [], f"ruff.toml is the only lint/format config; remove {present}"
    pyprojects = _tracked_files("pyproject.toml", "*/pyproject.toml")
    assert pyprojects == [LIBRARY_MANIFEST], (
        "the library's packaging manifest is the only pyproject"
    )
    manifest = (ROOT / LIBRARY_MANIFEST).read_text(encoding="utf-8")
    assert "[tool.ruff" not in manifest, "configure Ruff only in ruff.toml"


# --- Layering --------------------------------------------------------------

FRAMEWORK_PACKAGES = ("fastapi", "starlette", "jinja2", "celery", "streamlit", "htmx")
# Known exceptions: a lazy import of Celery's soft time-limit exception inside a
# job body. Do not add to this list; pass the exception type in instead.
APPLICATION_FRAMEWORK_IMPORT_ALLOWLIST = {
    ("core/application/extraction_jobs.py", "celery.exceptions"),
    ("core/application/report_jobs.py", "celery.exceptions"),
}


def test_application_services_do_not_import_web_or_job_frameworks():
    offenders = []
    for path in _python_files(ROOT / "core" / "application"):
        rel = path.relative_to(ROOT).as_posix()
        for lineno, module in _imported_modules(path):
            if not _is_within(module, FRAMEWORK_PACKAGES):
                continue
            if (rel, module) not in APPLICATION_FRAMEWORK_IMPORT_ALLOWLIST:
                offenders.append(f"{rel}:{lineno}: {module}")
    assert offenders == [], "core/application must stay framework-free:\n" + "\n".join(offenders)


CANONICAL_WRITER_SOURCES = (
    ROOT / "core" / "canonical_policy",
    ROOT / "core" / "application" / "policy_drafts.py",
)
EXTRACTION_AND_PROVIDER_PACKAGES = (
    "google",
    "modules.extraction",
    "policyextract.providers",
    "policyextract.pipeline",
    "integrations",
)


def test_canonical_policy_writer_is_source_neutral():
    offenders = []
    for root in CANONICAL_WRITER_SOURCES:
        paths = [root] if root.is_file() else _python_files(root)
        for path in paths:
            for lineno, module in _imported_modules(path):
                if _is_within(module, EXTRACTION_AND_PROVIDER_PACKAGES):
                    offenders.append(f"{path.relative_to(ROOT).as_posix()}:{lineno}: {module}")
    assert offenders == [], (
        "The canonical writer must not depend on extraction or a provider:\n" + "\n".join(offenders)
    )


def test_assistant_core_keeps_model_sdks_in_its_integration():
    offenders = [
        f"{path.relative_to(ROOT).as_posix()}:{lineno}: {module}"
        for path in _python_files(ROOT / "core" / "application" / "agent")
        for lineno, module in _imported_modules(path)
        if _is_within(module, ("pydantic_ai", "google", "anthropic", "openai"))
    ]
    assert offenders == [], "model SDK types belong in integrations/agent/:\n" + "\n".join(
        offenders
    )


TRACEBACK_LOGGING = re.compile(r"logger\.exception\(|exc_info\s*=\s*True|\.opt\(exception")
# A traceback from assistant code can carry prompts, answers or tool results in
# its frames. These two log failed retention deletes, which carry none.
ASSISTANT_TRACEBACK_ALLOWLIST = {"core/application/agent/plugin.py": 2}


def test_assistant_code_does_not_log_tracebacks():
    counts = {}
    for directory in (ROOT / "core" / "application" / "agent", ROOT / "integrations" / "agent"):
        for path in _python_files(directory):
            found = len(TRACEBACK_LOGGING.findall(path.read_text(encoding="utf-8")))
            if found:
                counts[path.relative_to(ROOT).as_posix()] = found
    grown = {
        name: found
        for name, found in counts.items()
        if found > ASSISTANT_TRACEBACK_ALLOWLIST.get(name, 0)
    }
    assert grown == {}, f"log status and counts, not tracebacks, in assistant code: {grown}"


WEB_ADAPTERS = (ROOT / "web" / "routes", ROOT / "web" / "presenters")
ORM_MODULES = ("core.database", "core.agent_models", "core.bitrix_bot_models", "core.history_model")
# Routes and presenters that already read ORM models directly. Do not add more:
# return a DTO from an application service instead.
WEB_ORM_IMPORT_ALLOWLIST = {
    ("web/routes/assistant_admin.py", "core.agent_models"),
    ("web/routes/auth.py", "core.database"),
    ("web/routes/database.py", "core.database"),
    ("web/presenters/policy_cancellations.py", "core.database"),
}
# Routes that build an application service themselves instead of asking
# AppRuntime for it, with today's call counts. Do not add more: add an
# AppRuntime factory.
WEB_SERVICE_CONSTRUCTION_ALLOWLIST = {
    "web/routes/assistant_admin.py": 5,
    "web/routes/cancellation.py": 3,
    "web/routes/database.py": 1,
    "web/routes/document_verification.py": 1,
    "web/routes/no_loss.py": 3,
}


def test_web_adapters_do_not_import_more_orm_models():
    offenders = [
        f"{path.relative_to(ROOT).as_posix()}:{lineno}: {module}"
        for path in _python_files(*WEB_ADAPTERS)
        for lineno, module in _imported_modules(path)
        if _is_within(module, ORM_MODULES)
        and (path.relative_to(ROOT).as_posix(), module) not in WEB_ORM_IMPORT_ALLOWLIST
    ]
    assert offenders == [], "routes and presenters use service DTOs:\n" + "\n".join(offenders)


def _service_constructions(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id.endswith("Service")
    )


def test_routes_get_application_services_from_app_runtime():
    grown = {}
    for path in _python_files(*WEB_ADAPTERS):
        rel = path.relative_to(ROOT).as_posix()
        count = _service_constructions(path)
        if count > WEB_SERVICE_CONSTRUCTION_ALLOWLIST.get(rel, 0):
            grown[rel] = count
    assert grown == {}, (
        f"routes construct services directly (now {grown}, "
        f"allowed {WEB_SERVICE_CONSTRUCTION_ALLOWLIST}); add an AppRuntime factory"
    )


# --- Database --------------------------------------------------------------

# Foreign keys declared before this rule existed, per file. New foreign keys
# must say what happens on delete (ondelete="CASCADE" / "SET NULL" / "RESTRICT").
FOREIGN_KEYS_WITHOUT_ONDELETE = {
    "core/database.py": 37,
    "core/history_model.py": 1,
}


def _foreign_keys_without_ondelete(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if name == "ForeignKey" and not any(kw.arg == "ondelete" for kw in node.keywords):
            count += 1
    return count


def test_new_foreign_keys_declare_on_delete_behavior():
    grown = {}
    for path in _python_files(ROOT / "core", ROOT / "modules", ROOT / "integrations"):
        rel = path.relative_to(ROOT).as_posix()
        count = _foreign_keys_without_ondelete(path)
        if count > FOREIGN_KEYS_WITHOUT_ONDELETE.get(rel, 0):
            grown[rel] = count
    assert grown == {}, (
        f"Declare ondelete= on new ForeignKey columns (counts now {grown}, "
        f"allowed {FOREIGN_KEYS_WITHOUT_ONDELETE})"
    )


def _alembic_revisions():
    revisions = {}
    for path in sorted((ROOT / "alembic" / "versions").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        revision = re.search(
            r"^revision\s*(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", text, re.MULTILINE
        )
        down = re.search(r"^down_revision\s*(?::[^=]+)?=\s*(.+)$", text, re.MULTILINE)
        if revision and down:
            revisions[revision.group(1)] = re.findall(r"['\"]([^'\"]+)['\"]", down.group(1))
    return revisions


# The one historical merge of two parallel branches; new work stays linear.
ALEMBIC_MERGE_ALLOWLIST = {"d9e8f7a6b5c4"}


def test_alembic_history_has_one_head_and_no_new_merges():
    revisions = _alembic_revisions()
    assert revisions, "no Alembic revisions found"
    parents = {parent for downs in revisions.values() for parent in downs}
    heads = sorted(set(revisions) - parents)
    merges = {rev for rev, downs in revisions.items() if len(downs) > 1}
    assert len(heads) == 1, f"expected one Alembic head, found {heads}"
    assert merges <= ALEMBIC_MERGE_ALLOWLIST, f"rebase onto the head instead of merging: {merges}"


# --- Frontend --------------------------------------------------------------

TEMPLATES = ROOT / "web" / "templates"
FORM_TAG = re.compile(r"<form\b[^>]*>", re.DOTALL)


def test_native_forms_opt_out_of_navigation_boosting():
    # The shell boosts navigation; a native form must not be swapped as a page.
    # Auth pages extend auth/base.html, which does not boost.
    offenders = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        if path.relative_to(TEMPLATES).parts[0] == "auth":
            continue
        for match in FORM_TAG.finditer(path.read_text(encoding="utf-8")):
            tag = match.group(0)
            if 'hx-boost="false"' not in tag and "form_attrs(" not in tag:
                offenders.append(f"{path.relative_to(ROOT).as_posix()}: {tag[:80]}")
    assert offenders == [], 'add hx-boost="false" to these forms:\n' + "\n".join(offenders)


def test_auth_pages_do_not_boost_navigation():
    base = (TEMPLATES / "auth" / "base.html").read_text(encoding="utf-8")
    assert "hx-boost:inherited" not in base and 'hx-boost="true"' not in base


SCRIPT_SRC = re.compile(r"<script\b[^>]*\bsrc=([\"'])(.*?)\1", re.DOTALL)


def test_pages_load_only_the_vendored_pinned_htmx_runtime():
    htmx_sources = set()
    for path in sorted(TEMPLATES.rglob("*.html")):
        for _, src in SCRIPT_SRC.findall(path.read_text(encoding="utf-8")):
            assert "://" not in src and not src.startswith("//"), f"{path}: remote script {src}"
            if "htmx" in src.lower():
                htmx_sources.add(src)
    vendored = sorted(p.name for p in (ROOT / "web" / "static" / "vendor" / "htmx").glob("*.js"))
    assert len(vendored) == 1 and re.fullmatch(r"htmx-4\.\d+\.\d+\.min\.js", vendored[0])
    assert htmx_sources and all(vendored[0] in src for src in htmx_sources), htmx_sources


# HTMX 2 spellings: camelCase events and xhr-era event details.
HTMX2_EVENT = re.compile(r"htmx:[a-z]+[A-Z]\w*")
HTMX2_DETAIL = re.compile(r"\bdetail\.(xhr|elt|requestConfig|pathInfo|successful)\b")


def test_first_party_javascript_uses_htmx4_events_and_request_contexts():
    offenders = []
    for path in sorted((ROOT / "web" / "static" / "js").rglob("*.js")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in (*HTMX2_EVENT.finditer(line), *HTMX2_DETAIL.finditer(line)):
                offenders.append(f"{path.relative_to(ROOT).as_posix()}:{lineno}: {match.group(0)}")
    assert offenders == [], (
        "use HTMX 4 colon events (htmx:after:swap) and event.detail.ctx:\n" + "\n".join(offenders)
    )


# --- Data handling ---------------------------------------------------------

# Blank PDF form templates the generators fill. Customer and evaluation PDFs
# stay outside the repository.
TRACKED_PDF_DIRECTORIES = {"data"}


def test_no_customer_documents_are_tracked():
    tracked = _tracked_files("*.pdf", "*.PDF")
    misplaced = sorted(p for p in tracked if Path(p).parts[0] not in TRACKED_PDF_DIRECTORIES)
    assert misplaced == [], f"PDFs may only be tracked under {TRACKED_PDF_DIRECTORIES}: {misplaced}"


# --- Authorization and output safety ----------------------------------------

# Routes reachable without a capability: sign-in, health probes and redirects.
PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/auth/login"),
    ("GET", "/auth/callback"),
    ("POST", "/auth/local-login"),
    ("POST", "/auth/logout"),
    ("GET", "/health/live"),
    ("GET", "/health/ready"),
    ("GET", "/database"),
    ("GET", "/admin/document-verification"),
}
CAPABILITY_GUARDS = ("require_http_capability", "require_recent_http_capability")


def _route_modules():
    import importlib
    import pkgutil

    import web.routes

    for info in pkgutil.iter_modules(web.routes.__path__):
        module = importlib.import_module(f"web.routes.{info.name}")
        if getattr(module, "router", None) is not None:
            yield info.name, module.router


def _dependency_names(dependant):
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield getattr(sub.call, "__qualname__", "")
        yield from _dependency_names(sub)


def test_every_route_requires_a_capability_unless_public():
    from fastapi.routing import APIRoute

    unguarded = []
    for module, router in _route_modules():
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            guarded = any(
                name.startswith(CAPABILITY_GUARDS) for name in _dependency_names(route.dependant)
            )
            for method in route.methods:
                if not guarded and (method, route.path) not in PUBLIC_ROUTES:
                    unguarded.append(f"{module}: {method} {route.path}")
    assert unguarded == [], "add Depends(require_http_capability(...)) to:\n" + "\n".join(
        sorted(unguarded)
    )


def test_templates_never_bypass_autoescaping():
    offenders = [
        f"{path.relative_to(ROOT).as_posix()}:{lineno}"
        for path in sorted(TEMPLATES.rglob("*.html"))
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"\|\s*safe\b|autoescape\s+false", line)
    ]
    offenders += [
        f"{path.relative_to(ROOT).as_posix()}:{lineno}"
        for path in _python_files(ROOT / "web", ROOT / "core", ROOT / "modules")
        for lineno, module in _imported_modules(path)
        if module in {"markupsafe", "jinja2.utils"} and "Markup" in path.read_text(encoding="utf-8")
    ]
    assert offenders == [], "render escaped text instead:\n" + "\n".join(offenders)


# --- Configuration ------------------------------------------------------------

# Settings modules read the environment through helpers and mappings
# (source.get("X"), env["X"], _env_flag("X")), so in any module that touches
# os.environ, every UPPER_SNAKE string key counts as an environment variable.
READS_ENVIRONMENT = re.compile(r"os\.environ|getenv\(")
ENV_READ = re.compile(r"""(?:\.get\(|\[|getenv\(|_env\w*\()[ \t]*["']([A-Z][A-Z0-9_]{3,})["']""")
# Read only by tests, evaluation tooling or the local CI script.
UNDOCUMENTED_ENV_PREFIXES = ("ACCURACY_", "AGENT_EVAL_", "GMAIL_TEST_", "GMAIL_QA_", "PYTEST_")
UNDOCUMENTED_ENV = {"COI_POSTGRES_TESTS_ALLOW_ANY", "EVALUATION_CORPUS_REPO_ROOT", "HOME", "PATH"}


def test_environment_variables_read_by_the_app_are_documented():
    reference = ROOT / "docs" / "CONFIGURATION.md"
    if not reference.exists():
        pytest.skip("no configuration reference in this checkout")
    documented = reference.read_text(encoding="utf-8")
    roots = [ROOT / name for name in ("core", "web", "worker", "modules", "integrations", "utils")]
    missing = sorted(
        {
            name
            for path in _python_files(*roots)
            if READS_ENVIRONMENT.search(text := path.read_text(encoding="utf-8"))
            for name in ENV_READ.findall(text)
            if name not in documented
            and name not in UNDOCUMENTED_ENV
            and not name.startswith(UNDOCUMENTED_ENV_PREFIXES)
        }
    )
    assert missing == [], f"document these in docs/CONFIGURATION.md: {missing}"
