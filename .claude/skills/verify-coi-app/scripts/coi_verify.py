#!/usr/bin/env python3
"""Launch, check, drive and stop a disposable COI app instance for verification.

Usage (run from the checkout's root with the repository's virtualenv Python):

    python .claude/skills/verify-coi-app/scripts/coi_verify.py launch
    python .claude/skills/verify-coi-app/scripts/coi_verify.py doctor [--run DIR]
    python .claude/skills/verify-coi-app/scripts/coi_verify.py drive JOURNEY [--run DIR] [--headed]
    python .claude/skills/verify-coi-app/scripts/coi_verify.py stop [--run DIR]
    python .claude/skills/verify-coi-app/scripts/coi_verify.py journeys

Every instance gets its own SQLite database, artifact store and port in a
temporary directory, seeded with the browser suite's synthetic data, and an
allowlisted environment: no `.env`, database URL, S3, Redis, provider, Bitrix
or Google settings reach the server. Evidence goes to
`artifacts/verify-coi-app/<run>/` (git-ignored) and survives `stop`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import urlopen

CHECKOUT = Path(__file__).resolve().parents[4]
E2E_DIR = CHECKOUT / "tests" / "e2e"
RUNS = CHECKOUT / "artifacts" / "verify-coi-app"
# The server and the seed import the application from this checkout, never
# from an installed copy.
for entry in (str(E2E_DIR), str(CHECKOUT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

# Extra fixtures on top of the browser suite's seed. The Create COI and
# Database edit journeys need a revision-backed policy, as the e2e tests do.
VERIFY_POLICY = "VERIFY-COI-1"
VERIFY_INSURED = "Verify Insured Example"
VERIFY_HOLDER = "Verify Holder Example"
SEED_POLICY = "E2E-COI-1"
SEED_INSURED = "Ada Lovelace"
# Never inherited by the server, whatever the shell carries.
FORBIDDEN_ENV = (
    "DATABASE_URL",
    "REDIS_URL",
    "WEB_S3_",
    "GEMINI_API_KEY",
    "BITRIX_",
    "GOOGLE_",
    "GMAIL_",
    "TELEMETRY_",
    "ANTHROPIC_",
    "OPENAI_",
)
# Paths whose edits do not change what the running server loads.
FINGERPRINT_IGNORED = (".claude/", "docs/", "tests/", "artifacts/", "README.md", "AGENTS.md")


# --- small helpers ---------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC).astimezone()


def _say(status: str, check: str, detail: str = "") -> None:
    print(f"{status:<4} {check}" + (f": {detail}" if detail else ""), flush=True)


def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=CHECKOUT, capture_output=True, check=True, text=False
    )
    return result.stdout.decode("utf-8", errors="replace")


def code_fingerprint() -> dict[str, str]:
    """HEAD plus the content of every uncommitted file the server could load."""
    head = _git("rev-parse", "HEAD").strip()
    digest = hashlib.sha256(head.encode())
    dirty = []
    for entry in _git("status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0"):
        path = entry[3:]
        if not path or path.startswith(FINGERPRINT_IGNORED):
            continue
        dirty.append(path)
        digest.update(entry.encode())
        file = CHECKOUT / path
        if file.is_file():
            digest.update(file.read_bytes())
    return {"head": head, "fingerprint": digest.hexdigest()[:16], "dirty_files": str(len(dirty))}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http(url: str, timeout: float = 3.0) -> tuple[int, str]:
    try:
        with urlopen(url, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except (URLError, OSError, TimeoutError) as exc:
        return 0, str(exc)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _command_line(pid: int) -> str:
    result = subprocess.run(
        ["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    return result.stdout.strip()


def _process_env_names(pid: int) -> set[str] | None:
    """Environment variable names of a process we own, or None when unreadable."""
    proc = Path(f"/proc/{pid}/environ")
    if proc.exists():
        raw = proc.read_bytes().split(b"\0")
        return {item.split(b"=", 1)[0].decode() for item in raw if b"=" in item}
    if sys.platform == "darwin":
        result = subprocess.run(
            ["ps", "-E", "-ww", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        tail = result.stdout.replace(_command_line(pid), "", 1)
        return {token.split("=", 1)[0] for token in tail.split() if "=" in token}
    return None


def _process_cwd(pid: int) -> str | None:
    proc = Path(f"/proc/{pid}/cwd")
    if proc.exists():
        return os.readlink(proc)
    if shutil.which("lsof"):
        result = subprocess.run(
            ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in result.stdout.splitlines():
            if line.startswith("n"):
                return line[1:]
    return None


def _port_listeners(port: int) -> set[int] | None:
    if not shutil.which("lsof"):
        return None
    result = subprocess.run(
        ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
        capture_output=True,
        text=True,
        check=False,
    )
    return {int(line) for line in result.stdout.split() if line.strip().isdigit()}


# --- run directories -------------------------------------------------------


def _state_path(run: Path) -> Path:
    return run / "state.json"


def _load_state(run: Path) -> dict:
    return json.loads(_state_path(run).read_text(encoding="utf-8"))


def _save_state(run: Path, state: dict) -> None:
    _state_path(run).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _resolve_run(arg: str | None, *, running_only: bool = True) -> Path | None:
    if arg:
        run = Path(arg).resolve()
        return run if _state_path(run).exists() else None
    if not RUNS.exists():
        return None
    for run in sorted(RUNS.iterdir(), reverse=True):
        if not _state_path(run).exists():
            continue
        if running_only and _load_state(run).get("stopped_at"):
            continue
        return run
    return None


# --- launch ----------------------------------------------------------------


def _seed_verify_fixtures(database_url: str) -> dict[str, int]:
    """A revision-backed policy and a holder, as the e2e Create COI tests seed."""
    from sqlalchemy import create_engine

    from core import business_time
    from core.database import CoiHolder, Coverage, Policy
    from core.platform.unit_of_work import UnitOfWork
    from tests.baseline_fixtures import seed_policy_master_term_and_baseline

    engine = create_engine(database_url)
    try:
        with UnitOfWork(engine) as uow:
            customer_id = (
                uow.session.query(Policy.customer_id)
                .filter(Policy.policy_number == SEED_POLICY)
                .scalar()
            )
            policy = Policy(
                policy_number=VERIFY_POLICY,
                insured_name=VERIFY_INSURED,
                policy_type="commercial_auto",
                status="active",
                carrier_name="Example Mutual",
                premium="$1,000.00",
                customer_id=customer_id,
                insured_address="1 Example Way",
                insured_city="Austin",
                insured_state_code="TX",
                insured_zip="78701",
                effective_date=business_time.today(),
                expiration_date=business_time.today() + timedelta(days=365),
            )
            policy.coverages.append(
                Coverage(coverage_code="AUTO_LIAB_CSL", combined_single_limit=1_000_000)
            )
            uow.session.add(policy)
            uow.session.flush()
            seed_policy_master_term_and_baseline(uow.session, policy)
            uow.session.add(
                CoiHolder(
                    tenant_id=1,
                    name=VERIFY_HOLDER,
                    name_key=VERIFY_HOLDER.casefold(),
                    address="2 Example Way",
                    city="Austin",
                    state="TX",
                    zip="78701",
                )
            )
            policy_id = int(policy.id)
            uow.commit()
    finally:
        engine.dispose()
    return {"verify_policy_id": policy_id}


def cmd_launch(args: argparse.Namespace) -> int:
    from support.seed import LOCAL_ADMIN_EMAIL, LOCAL_PASSWORD, seed_e2e_database
    from support.server_env import server_env

    run_id = _now().strftime("%Y%m%d-%H%M%S")
    run = RUNS / run_id
    run.mkdir(parents=True, exist_ok=False)
    scratch = Path(tempfile.mkdtemp(prefix=f"coi-verify-{run_id}-"))
    db_path = scratch / "verify.db"
    artifact_dir = scratch / "artifacts"
    holders_path = scratch / "coi_holders.json"
    holders_path.write_text("[]", encoding="utf-8")
    log_path = scratch / "uvicorn.log"
    print(f"RUN {run}", flush=True)

    seed = seed_e2e_database(db_path=db_path, artifact_dir=artifact_dir)
    extra = _seed_verify_fixtures(f"sqlite:///{db_path}")

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = server_env(
        APP_ENV="development",
        APP_PASSWORD=LOCAL_PASSWORD,
        WEB_PUBLIC_ORIGIN=base_url,
        WEB_EXTRACTION_JOBS_INLINE="1",
        WEB_REPORT_JOBS_INLINE="1",
        WEB_ARTIFACT_DIR=str(artifact_dir),
        COI_HOLDERS_PATH=str(holders_path),
        WEB_LOCAL_ADMIN_EMAIL=LOCAL_ADMIN_EMAIL,
        WEB_MUTATION_RATE_LIMIT="1000",
        SQLITE_DB_PATH=str(db_path),
    )
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "web.app:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=str(CHECKOUT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    state = {
        "run_id": run_id,
        "pid": process.pid,
        "port": port,
        "base_url": base_url,
        "checkout": str(CHECKOUT),
        "python": sys.executable,
        "scratch": str(scratch),
        "db_path": str(db_path),
        "artifact_dir": str(artifact_dir),
        "log_path": str(log_path),
        "policy_id": seed.policy_id,
        "cancellation_policy_id": seed.cancellation_policy_id,
        "review_job_uuid": seed.review_job_uuid,
        **extra,
        **code_fingerprint(),
        "launched_at": _now().isoformat(timespec="seconds"),
    }
    _save_state(run, state)

    deadline = time.time() + args.timeout
    ready = False
    while time.time() < deadline and process.poll() is None:
        status, body = _http(f"{base_url}/health/ready")
        if status == 200 and '"ok"' in body:
            page_status, page = _http(f"{base_url}/")
            if page_status == 200 and "Sign in locally" in page:
                ready = True
                break
        time.sleep(0.25)
    if not ready:
        print(f"FAIL launch: server not usable at {base_url} within {args.timeout}s", flush=True)
        print(log_path.read_text(encoding="utf-8", errors="replace")[-4000:], flush=True)
        _stop(run, state)
        return 1
    print(f"READY {base_url} pid={process.pid} run={run}", flush=True)
    return 0


# --- doctor ----------------------------------------------------------------


def _check_prerequisites() -> list[str]:
    failures = []
    try:
        import web

        location = Path(web.__file__).resolve()
        if CHECKOUT not in location.parents:
            failures.append("imports")
            _say("FAIL", "imports", f"web loads from {location}, not {CHECKOUT}")
        else:
            _say("ok", "imports", f"application code from {CHECKOUT}")
    except ImportError as exc:
        failures.append("imports")
        _say("FAIL", "imports", f"{exc}; use the repository virtualenv's python")
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(**_browser_options(headed=False))
            version = browser.version
            browser.close()
        _say("ok", "chromium", version)
    except Exception as exc:
        failures.append("chromium")
        _say(
            "FAIL", "chromium", f"{type(exc).__name__}; run `python -m playwright install chromium`"
        )
    return failures


def cmd_doctor(args: argparse.Namespace) -> int:
    failures = _check_prerequisites()
    run = _resolve_run(args.run)
    if run is None:
        print("NOT RUNNING: no live run under artifacts/verify-coi-app; run `launch`", flush=True)
        return 1
    state = _load_state(run)
    pid, port, base_url = int(state["pid"]), int(state["port"]), state["base_url"]
    _say("ok", "run", str(run))
    if state.get("stopped_at"):
        print(f"NOT RUNNING: run stopped at {state['stopped_at']}", flush=True)
        return 1

    def check(name: str, passed: bool, detail: str) -> None:
        _say("ok" if passed else "FAIL", name, detail)
        if not passed:
            failures.append(name)

    command = _command_line(pid) if _alive(pid) else ""
    check(
        "process",
        "web.app:create_app" in command and f"--port {port}" in command,
        f"pid {pid}" + ("" if command else " is not running"),
    )
    cwd = _process_cwd(pid) if command else None
    check(
        "checkout",
        cwd is not None and Path(cwd).resolve() == CHECKOUT,
        f"server cwd {cwd}",
    )
    listeners = _port_listeners(port)
    if listeners is None:
        _say("skip", "port", "lsof unavailable; port ownership not checked")
    else:
        check("port", pid in listeners, f"{port} listened on by {sorted(listeners) or 'nobody'}")
    names = _process_env_names(pid) if command else None
    if names is None or "SQLITE_DB_PATH" not in names:
        # Positive control: launch sets SQLITE_DB_PATH, so a read that misses it
        # saw nothing, and "no forbidden settings" would prove nothing.
        _say("skip", "environment", "server environment not readable; settings not checked")
    else:
        leaked = sorted(name for name in names if name.upper().startswith(FORBIDDEN_ENV))
        check(
            "environment", not leaked, f"forbidden settings {leaked}" if leaked else "allowlisted"
        )
    status, body = _http(f"{base_url}/health/ready")
    check("ready", status == 200 and '"ok"' in body, f"/health/ready -> {status}")
    status, body = _http(f"{base_url}/")
    check("sign-in", status == 200 and "Sign in locally" in body, f"sign-in page -> {status}")
    check("database", Path(state["db_path"]).is_file(), state["db_path"])
    current = code_fingerprint()
    check(
        "code",
        current["fingerprint"] == state["fingerprint"],
        f"launched at {state['head'][:10]}/{state['fingerprint']}, checkout now "
        f"{current['head'][:10]}/{current['fingerprint']}"
        + ("" if current["fingerprint"] == state["fingerprint"] else " -> stop and launch again"),
    )
    if failures:
        print(f"NOT READY: {', '.join(failures)}", flush=True)
        return 1
    print(f"READY {base_url}", flush=True)
    return 0


# --- stop ------------------------------------------------------------------


def _stop(run: Path, state: dict) -> bool:
    pid, port = int(state["pid"]), int(state["port"])
    command = _command_line(pid) if _alive(pid) else ""
    if command and "web.app:create_app" in command and f"--port {port}" in command:
        os.kill(pid, signal.SIGTERM)
        deadline = time.time() + 10
        while _alive(pid) and time.time() < deadline:
            time.sleep(0.2)
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)
    elif command:
        _say("FAIL", "stop", f"pid {pid} is no longer this run's server ({command[:80]}); left it")
    scratch = Path(state["scratch"])
    log = Path(state["log_path"])
    if log.exists():
        shutil.copyfile(log, run / "server.log")
    if scratch.exists() and scratch.name.startswith("coi-verify-"):
        shutil.rmtree(scratch)
    state["stopped_at"] = _now().isoformat(timespec="seconds")
    _save_state(run, state)
    listeners = _port_listeners(port)
    port_free = not listeners if listeners is not None else _http(f"{state['base_url']}/")[0] == 0
    _say(
        "ok" if port_free else "FAIL", "port", f"{port} " + ("free" if port_free else "still taken")
    )
    return port_free and not _alive(pid)


def cmd_stop(args: argparse.Namespace) -> int:
    run = _resolve_run(args.run, running_only=not args.run)
    if run is None:
        print("NOTHING TO STOP: no live run under artifacts/verify-coi-app", flush=True)
        return 0
    state = _load_state(run)
    if state.get("stopped_at") and not Path(state["scratch"]).exists():
        print(f"ALREADY STOPPED {run}", flush=True)
        return 0
    ok = _stop(run, state)
    evidence = sorted(path.name for path in run.iterdir())
    print(f"STOPPED {run}; evidence kept: {', '.join(evidence)}", flush=True)
    return 0 if ok else 1


# --- drive -----------------------------------------------------------------


class JourneyFailure(AssertionError):
    pass


class Journal:
    """Numbered steps, screenshots and ARIA snapshots for one journey."""

    def __init__(self, folder: Path, page) -> None:
        self.folder = folder
        self.page = page
        self.step = 0
        self.lines: list[str] = []
        self.console_errors: list[str] = []
        page.on("console", self._console)

    def _console(self, message) -> None:
        text = message.text
        source = (message.location or {}).get("url") or "?"
        # Only the favicon is ignored: any other failed asset is a regression to report.
        if message.type == "error" and not source.endswith("/favicon.ico"):
            self.console_errors.append(f"{text[:160]} @ {source} (page {self.page.url})")

    def note(self, text: str) -> None:
        self.lines.append(f"     {text}")
        print(f"     {text}", flush=True)

    def capture(self, name: str, detail: str) -> None:
        self.step += 1
        stem = f"{self.step:02d}-{name}"
        # caret="initial": Playwright's default caret-hiding <style> is blocked by the
        # app's CSP, and the next HTMX swap logs that block as console errors.
        # The app scrolls inside its own pane, so a full-page shot only adds blank
        # space; the ARIA snapshot below records the whole page.
        self.page.screenshot(path=str(self.folder / f"{stem}.png"), caret="initial")
        aria = self.page.locator("body").aria_snapshot()
        (self.folder / f"{stem}.aria.yml").write_text(aria, encoding="utf-8")
        line = f"{self.step:02d} {name}: {detail} [{self.page.url}]"
        self.lines.append(line)
        print(line, flush=True)

    def require(self, condition: bool, message: str) -> None:
        if not condition:
            raise JourneyFailure(message)
        self.note(f"checked: {message}")

    def write(self, outcome: str) -> None:
        if self.console_errors:
            self.lines.append(f"console errors: {self.console_errors}")
        self.lines.append(outcome)
        (self.folder / "journal.txt").write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def _browser_options(*, headed: bool) -> dict:
    channel = (os.environ.get("PLAYWRIGHT_BROWSER_CHANNEL") or "").strip().lower()
    options: dict = {"headless": not headed}
    if channel and channel not in {"none", "bundled", "chromium", "auto"}:
        options["channel"] = channel
    return options


def _pdf_text(content: bytes) -> str:
    from pypdf import PdfReader

    # The certificate's signature font makes pypdf warn about fontTools; the text is fine.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    pages = PdfReader(BytesIO(content)).pages
    return " ".join(" ".join(page.extract_text() for page in pages).split())


def _engine(state: dict):
    from sqlalchemy import create_engine

    return create_engine(f"sqlite:///{state['db_path']}")


def _sign_in(page, journal: Journal, base_url: str) -> None:
    from playwright.sync_api import expect
    from support.seed import LOCAL_PASSWORD

    page.goto(f"{base_url}/")
    page.locator("#password").fill(LOCAL_PASSWORD)
    page.get_by_role("button", name="Sign in locally").click()
    page.wait_for_url("**/dashboard")
    expect(page.get_by_role("heading", name="Portfolio health")).to_be_visible()
    journal.capture("signed-in", "local password sign-in reached the dashboard")


def journey_create_coi(page, journal: Journal, state: dict, folder: Path) -> None:
    """Choose policy and holder, preview, download, and confirm the issuance rows."""
    from playwright.sync_api import expect

    from core.database import AdditionalInterest, DocumentIssuance
    from core.platform.unit_of_work import UnitOfWork

    base_url = state["base_url"]
    engine = _engine(state)
    with UnitOfWork(engine) as uow:
        issued_before = uow.session.query(DocumentIssuance).count()

    page.goto(f"{base_url}/coi/create")
    expect(page.get_by_role("heading", name="Create Certificate of Insurance")).to_be_visible()
    expect(page.get_by_text("Step 1 of 3", exact=True)).to_be_visible()
    journal.capture("create-coi-empty", "Create COI opened at step 1")

    page.locator("#create-coi-query").fill(VERIFY_POLICY)
    results = page.locator("#create-coi-search-results")
    expect(results).to_contain_text(VERIFY_POLICY)
    results.locator(".coi-combobox-option", has_text=VERIFY_POLICY).first.click()
    expect(page.locator(".coi-selected-value")).to_contain_text(VERIFY_POLICY)
    expect(page.locator('[name="has_general_liability"]')).not_to_be_checked()
    expect(page.locator(".coi-insurer-letter")).to_have_text("Insurer A")
    journal.capture("policy-chosen", f"policy combobox chose {VERIFY_POLICY}")

    holder = page.locator("#coi-holder-query")
    holder.click()
    with page.expect_response(lambda r: "/coi/create/preview" in r.url) as preview_response:
        holder.fill(VERIFY_HOLDER)
        option = page.locator("#coi-holder-options .coi-combobox-option", has_text=VERIFY_HOLDER)
        expect(option).to_be_visible()
        option.click()
    journal.require(preview_response.value.status == 200, "preview request returned 200")
    viewer = page.locator('#create-coi-preview-panel iframe[title="Draft certificate preview"]')
    expect(viewer).to_be_visible()
    expect(page.locator("#coi-selected-holder")).to_contain_text(VERIFY_HOLDER)
    journal.capture("preview", f"holder {VERIFY_HOLDER} chosen and the draft preview rendered")
    src = urljoin(page.url, viewer.get_attribute("src").split("#")[0])
    preview_pdf = page.request.get(src).body()
    (folder / "preview.pdf").write_bytes(preview_pdf)
    preview_text = _pdf_text(preview_pdf)
    journal.require(
        VERIFY_INSURED in preview_text and VERIFY_HOLDER in preview_text,
        "preview PDF names the insured and the holder",
    )

    with page.expect_download(lambda item: "/coi/create/jobs/" in item.url) as download:
        page.get_by_role("button", name="Download PDF", exact=True).click()
    saved = folder / "certificate.pdf"
    download.value.save_as(saved)
    text = _pdf_text(saved.read_bytes())
    (folder / "certificate.txt").write_text(text + "\n", encoding="utf-8")
    journal.capture("downloaded", f"Download PDF saved {saved.name}")
    journal.require(
        VERIFY_INSURED in text and VERIFY_HOLDER in text,
        "downloaded certificate names the insured and the holder",
    )

    with UnitOfWork(engine) as uow:
        interests = [
            row.name
            for row in uow.session.query(AdditionalInterest).filter_by(
                policy_id=state["verify_policy_id"]
            )
        ]
        issued = (
            uow.session.query(DocumentIssuance)
            .filter_by(policy_id=state["verify_policy_id"])
            .order_by(DocumentIssuance.id.desc())
            .first()
        )
        issued_after = uow.session.query(DocumentIssuance).count()
        record = {
            "additional_interests": interests,
            "issuances_before": issued_before,
            "issuances_after": issued_after,
            "latest_issuance": None
            if issued is None
            else {
                "document_kind": issued.document_kind,
                "holder_name": issued.holder_name,
                "delivery_channel": issued.delivery_channel,
                "slots": [line.slot for line in issued.coi_policies],
            },
        }
    engine.dispose()
    (folder / "db.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    journal.require(
        VERIFY_HOLDER in interests, "holder recorded as the policy's additional interest"
    )
    journal.require(issued_after == issued_before + 1, "exactly one document issuance recorded")
    latest = record["latest_issuance"] or {}
    journal.require(latest.get("slots") == ["auto"], "one Auto coverage snapshot recorded")
    journal.require(
        latest.get("document_kind") == "certificate_of_insurance"
        and latest.get("holder_name") == VERIFY_HOLDER,
        "the new issuance is a certificate of insurance for the holder",
    )


def journey_dashboard(page, journal: Journal, state: dict, folder: Path) -> None:
    """Look up a policy from the dashboard and jump to Create COI."""
    from playwright.sync_api import expect

    base_url = state["base_url"]
    page.goto(f"{base_url}/dashboard")
    page.locator("#dashboard-query").fill(SEED_POLICY)
    page.get_by_role("button", name="Search").click()
    expect(page.get_by_role("link", name=SEED_POLICY, exact=True)).to_be_visible()
    open_coi = page.get_by_role("link", name="Open Create COI", exact=True)
    expect(open_coi).to_be_visible()
    journal.capture("lookup", f"dashboard lookup found {SEED_POLICY}")
    open_coi.click()
    page.wait_for_url("**/coi/create**")
    expect(page.locator(".coi-selected-value")).to_contain_text(SEED_POLICY)
    journal.capture("open-create-coi", "Open Create COI arrived with the policy chosen")


def journey_database(page, journal: Journal, state: dict, folder: Path) -> None:
    """Find, open and edit a policy record; read the saved value back."""
    from playwright.sync_api import expect

    from core.database import Policy
    from core.platform.unit_of_work import UnitOfWork

    base_url = state["base_url"]
    page.goto(f"{base_url}/database/policies")
    expect(page.get_by_role("heading", name="Database")).to_be_visible()
    ledger = page.locator("#policy-results")
    expect(ledger.get_by_role("link", name=SEED_POLICY, exact=True)).to_be_visible()
    journal.capture("policies", f"Policies ledger lists {SEED_POLICY}")

    page.get_by_role("link", name="Customers", exact=True).click()
    expect(page.locator("#customer-results")).to_be_visible()
    expect(page.locator('#database-tabs a[aria-current="page"]')).to_have_text("Customers")
    expect(page.locator("#customer-results")).to_contain_text(SEED_INSURED)
    journal.capture("customers", f"Customers tab lists {SEED_INSURED}")

    page.goto(f"{base_url}/database/reports?report=search")
    page.get_by_label("Search term").fill(SEED_POLICY)
    expect(page.locator("#report-results")).to_contain_text(SEED_POLICY)
    expect(page.locator("#report-summary")).to_contain_text("1 rows")
    journal.capture("search", f"report search for {SEED_POLICY} returned one row")

    page.goto(f"{base_url}/database/policies")
    with page.expect_response(lambda r: "/database/policies?" in r.url and "query=" in r.url):
        page.get_by_role("searchbox", name="Search policies").fill(VERIFY_POLICY)
    ledger = page.locator("#policy-results")
    expect(ledger.get_by_role("link", name=VERIFY_POLICY, exact=True)).to_be_visible()
    expect(ledger.get_by_role("link", name=SEED_POLICY, exact=True)).to_have_count(0)
    expect(page).to_have_url(re.compile(rf"/database/policies\?query={VERIFY_POLICY}(&|$)"))
    journal.capture("ledger-search", f"ledger search narrowed the Policies list to {VERIFY_POLICY}")

    ledger.get_by_role("link", name=VERIFY_POLICY, exact=True).click()
    expect(page.get_by_role("heading", name=VERIFY_POLICY)).to_be_visible()
    journal.capture("detail", f"opened {VERIFY_POLICY} from the search result")

    details = page.locator("#policy-details")
    details.get_by_role("link", name="Edit policy details").click()
    details.locator('[name="premium"]').fill("$1,234.00")
    expect(details.locator("[data-section-changes]")).to_have_text("1 change")
    with page.expect_response(
        lambda r: (
            r.request.method == "POST"
            and r.url.endswith(f"/database/policies/{state['verify_policy_id']}")
        )
    ) as saved:
        details.get_by_role("button", name="Save details").click()
    journal.require(saved.value.status == 200, "Save details returned 200")
    expect(details.locator(".policy-section-saved")).to_be_visible()
    expect(page.locator("#policy-hero")).to_contain_text("$1,234.00")
    journal.capture("saved", "premium edited to $1,234.00 and saved")

    page.reload()
    expect(page.locator("#policy-details")).to_contain_text("$1,234.00")
    journal.capture("reloaded", "premium still $1,234.00 after a reload")
    engine = _engine(state)
    with UnitOfWork(engine) as uow:
        premium = uow.session.get(Policy, state["verify_policy_id"]).premium
    engine.dispose()
    (folder / "db.json").write_text(json.dumps({"premium": premium}) + "\n", encoding="utf-8")
    journal.require("1,234" in str(premium), f"stored premium is {premium}")


def journey_letters(page, journal: Journal, state: dict, folder: Path) -> None:
    """No Loss: preview on request, download, issuance row. Cancellation: preview."""
    from playwright.sync_api import expect

    from core.database import DocumentIssuance, LetterPreview
    from core.platform.unit_of_work import UnitOfWork

    base_url = state["base_url"]
    engine = _engine(state)
    for kind, path, panel_id in (
        ("no_loss", "/no-loss/create", "#create-no-loss-preview-panel"),
        ("cancellation", "/cancellation/create", "#create-cancellation-preview-panel"),
    ):
        page.goto(f"{base_url}{path}?policy_id={state['policy_id']}")
        panel = page.locator(panel_id)
        expect(panel.get_by_text("choose Preview")).to_be_visible()
        expect(panel.locator("iframe")).to_have_count(0)
        journal.capture(f"{kind}-opened", "letter page opened with no preview yet")
        with page.expect_response(lambda r, p=path: r.url.endswith(f"{p}/preview")) as done:
            panel.get_by_role("button", name="Preview", exact=True).click()
        journal.require(done.value.status == 200, f"{kind} preview returned 200")
        expect(panel.locator("iframe")).to_have_count(1)
        link = panel.get_by_role("link", name="Download PDF")
        expect(link).to_be_visible()
        journal.capture(f"{kind}-preview", "preview rendered with a Download PDF link")
        if kind != "no_loss":
            continue
        preview_uuid = link.get_attribute("href").split("/")[-2]
        with page.expect_download() as download:
            link.click()
        saved = folder / "no-loss.pdf"
        download.value.save_as(saved)
        text = _pdf_text(saved.read_bytes())
        (folder / "no-loss.txt").write_text(text + "\n", encoding="utf-8")
        journal.require(SEED_INSURED in text, "No Loss letter names the insured")
        with UnitOfWork(engine) as uow:
            row = (
                uow.session.query(LetterPreview)
                .filter_by(kind=kind, preview_uuid=preview_uuid)
                .one_or_none()
            )
            issued = row is not None and row.issued_at is not None
            issuances = (
                uow.session.query(DocumentIssuance)
                .filter_by(correlation_id=row.correlation_id)
                .count()
                if row is not None
                else 0
            )
        (folder / "db.json").write_text(
            json.dumps({"no_loss_issued": issued, "issuances": issuances}) + "\n",
            encoding="utf-8",
        )
        journal.require(issued and issuances == 1, "No Loss download recorded one issuance")
    engine.dispose()


def journey_review(page, journal: Journal, state: dict, folder: Path) -> None:
    """Open the seeded extraction review, save it, and find the new policy."""
    from playwright.sync_api import expect

    from core.database import Policy
    from core.platform.unit_of_work import UnitOfWork

    base_url = state["base_url"]
    page.goto(f"{base_url}/policies/process/jobs/{state['review_job_uuid']}/review")
    expect(page.locator("#review-pdf-viewer")).to_be_visible()
    insured = page.locator('input[name="insured_name"]')
    expect(insured).to_have_value(SEED_INSURED)
    save = page.get_by_role("button", name="Save to the Database")
    expect(save).to_be_visible()
    journal.capture("review", "seeded review shows the PDF, the editors and Save")
    with page.expect_response(lambda r: r.url.endswith("/save")) as saved:
        save.click()
    journal.note(f"save answered {saved.value.status}")
    page.wait_for_url("**/policies/process?saved=1*")
    journal.capture("after-save", "Save to the Database returned to Process Policies, saved=1")
    engine = _engine(state)
    with UnitOfWork(engine) as uow:
        policy = uow.session.query(Policy).filter_by(policy_number="E2E-SAVE-1").one_or_none()
        record = None if policy is None else {"id": policy.id, "insured": policy.insured_name}
    engine.dispose()
    (folder / "db.json").write_text(json.dumps({"saved_policy": record}) + "\n", encoding="utf-8")
    journal.require(record is not None, "the reviewed policy E2E-SAVE-1 is in the database")


JOURNEYS: dict[str, Callable] = {
    "create-coi": journey_create_coi,
    "dashboard-lookup": journey_dashboard,
    "database": journey_database,
    "letters": journey_letters,
    "review": journey_review,
}


def cmd_drive(args: argparse.Namespace) -> int:
    from playwright.sync_api import sync_playwright

    run = _resolve_run(args.run)
    if run is None:
        print("NOT RUNNING: launch an instance first", flush=True)
        return 1
    state = _load_state(run)
    folder = run / args.journey
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    code = 1
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**_browser_options(headed=args.headed))
        context = browser.new_context(
            accept_downloads=True, viewport={"width": 1365, "height": 900}
        )
        context.set_default_timeout(20_000)
        page = context.new_page()
        journal = Journal(folder, page)
        try:
            _sign_in(page, journal, state["base_url"])
            JOURNEYS[args.journey](page, journal, state, folder)
            journal.require(not journal.console_errors, "no browser console errors")
            outcome, code = f"PASS {args.journey}", 0
        except Exception as exc:
            try:
                journal.capture("failure", f"{type(exc).__name__}")
            except Exception:
                journal.note("failure screenshot unavailable")
            outcome = f"FAIL {args.journey}: {type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        finally:
            journal.write(outcome)
            context.close()
            browser.close()
    with (run / "summary.txt").open("a", encoding="utf-8") as summary:
        summary.write(f"{args.journey} exit={code} {_now().isoformat(timespec='seconds')}\n")
    print(outcome, flush=True)
    print(f"EVIDENCE {folder}", flush=True)
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    launch = sub.add_parser("launch", help="seed and start a disposable instance")
    launch.add_argument("--timeout", type=float, default=60.0)
    for name in ("doctor", "stop"):
        sub.add_parser(name).add_argument("--run", help="run directory (default: latest live run)")
    drive = sub.add_parser("drive", help="drive one journey in headless Chromium")
    drive.add_argument("journey", choices=sorted(JOURNEYS))
    drive.add_argument("--run", help="run directory (default: latest live run)")
    drive.add_argument("--headed", action="store_true", help="show the browser window")
    sub.add_parser("journeys", help="list the journeys")
    args = parser.parse_args(argv)
    if args.command == "journeys":
        for name, journey in sorted(JOURNEYS.items()):
            print(f"{name:<18} {journey.__doc__}")
        return 0
    return {"launch": cmd_launch, "doctor": cmd_doctor, "drive": cmd_drive, "stop": cmd_stop}[
        args.command
    ](args)


if __name__ == "__main__":
    sys.exit(main())
