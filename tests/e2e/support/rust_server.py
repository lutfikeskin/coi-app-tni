"""Start the Rust strangler web binary for Playwright smoke tests.

Python uvicorn E2E (`tests/e2e/conftest.py`) remains the default suite on a free
port. This helper boots `tni-web` instead so Rust coexistence on :8081 (or a free
port) can be exercised without removing Python capabilities.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from support.seed import LOCAL_PASSWORD

REPO_ROOT = Path(__file__).resolve().parents[3]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_health(base_url: str, *, timeout_seconds: float = 90.0) -> None:
    deadline = time.time() + timeout_seconds
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urlopen(f"{base_url}/health/live", timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, OSError, TimeoutError) as exc:
            last_error = exc
            time.sleep(0.25)
    raise RuntimeError(f"Rust web server did not become ready at {base_url}: {last_error}")


def cargo_executable() -> str:
    cargo = shutil.which("cargo")
    if cargo:
        return cargo
    candidate = Path.home() / ".cargo" / "bin" / ("cargo.exe" if os.name == "nt" else "cargo")
    if candidate.is_file():
        return str(candidate)
    raise RuntimeError("cargo not found on PATH; install Rust or add ~/.cargo/bin")


def start_rust_web(*, work: Path, prefer_port: int | None = 8081) -> dict[str, object]:
    """Launch `cargo run -p tni-web` with SQLite + APP_PASSWORD for local login."""

    db_path = work / "rust-e2e.db"
    log_path = work / "tni-web.log"
    static_dir = REPO_ROOT / "web" / "static"
    if not static_dir.is_dir():
        raise RuntimeError(f"shared static tree missing: {static_dir}")

    port = prefer_port if prefer_port is not None else free_port()
    # Prefer 8081 for docs/coexistence, but fall back when busy.
    if prefer_port is not None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", prefer_port))
            except OSError:
                port = free_port()

    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    # Keep the developer shell from injecting Redis/S3/provider secrets into smoke.
    for key in list(env):
        upper = key.upper()
        if upper.startswith(("WEB_S3_", "GEMINI_", "ANTHROPIC_", "OPENAI_", "BITRIX_")):
            env.pop(key, None)
    env.pop("REDIS_URL", None)
    env.pop("DATABASE_URL", None)

    cargo_bin = Path.home() / ".cargo" / "bin"
    path = env.get("PATH", "")
    if str(cargo_bin) not in path:
        env["PATH"] = f"{cargo_bin}{os.pathsep}{path}"

    env.update(
        {
            "APP_ENV": "development",
            "APP_PASSWORD": LOCAL_PASSWORD,
            "WEB_LOCAL_ADMIN_EMAIL": "local-admin@localhost",
            "TNI_HTTP_HOST": "127.0.0.1",
            "TNI_HTTP_PORT": str(port),
            "WEB_PUBLIC_ORIGIN": base_url,
            "SQLITE_DB_PATH": str(db_path),
            "TNI_STATIC_DIR": str(static_dir),
            "WEB_MUTATION_RATE_LIMIT": "1000",
            "WEB_AUTH_RATE_LIMIT": "1000",
            "RUST_LOG": "info,tower_http=info",
        }
    )

    log_handle = log_path.open("wb")
    process = subprocess.Popen(
        [
            cargo_executable(),
            "run",
            "-p",
            "tni-web",
            "--manifest-path",
            str(REPO_ROOT / "rust" / "Cargo.toml"),
            "--quiet",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_health(base_url, timeout_seconds=120.0)
    except Exception:
        log_handle.flush()
        process.kill()
        process.wait(timeout=10)
        log_handle.close()
        raise RuntimeError(
            "Failed to start Rust E2E server.\n"
            + log_path.read_text(encoding="utf-8", errors="replace")[-8000:]
        ) from None

    return {
        "base_url": base_url,
        "process": process,
        "log_path": log_path,
        "log_handle": log_handle,
        "db_path": db_path,
        "port": port,
    }


def stop_rust_web(handle: dict[str, object]) -> None:
    process = handle["process"]
    log_handle = handle["log_handle"]
    assert isinstance(process, subprocess.Popen)
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    log_handle.close()
