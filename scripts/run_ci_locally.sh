#!/usr/bin/env bash
# Run the CI jobs on this machine, the way GitHub Actions runs them. On GitHub,
# library runs only for pull requests that touch the library, and
# library-latest-dependencies only weekly and on demand.
#
#   scripts/run_ci_locally.sh                  # every job
#   scripts/run_ci_locally.sh ruff provider-free
#   scripts/run_ci_locally.sh --sync           # first bring the venv to requirements.lock
#
# Jobs: ruff, provider-free, chromium-e2e, postgresql, library,
# library-latest-dependencies, image-smoke.
#
# Needs, like CI: Python 3.12 with requirements.lock installed (CI_VENV,
# default <main checkout>/.venv-ci; create it with --sync), Playwright's
# Chromium for that Playwright, a local PostgreSQL server reachable as the
# current user (PG_ADMIN_URL), and Docker for image-smoke. A job whose tool is
# missing is reported as SKIPPED, never as passed. On Windows, run it from Git Bash.
set -uo pipefail

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT" || exit 2
MAIN_CHECKOUT="$(cd "$(git rev-parse --git-common-dir)/.." && pwd)"
CI_VENV="${CI_VENV:-$MAIN_CHECKOUT/.venv-ci}"
# A POSIX venv keeps bin/python; one made by Windows Python (uv under Git Bash or
# Cygwin) keeps Scripts/python.exe. Use whichever exists, else the platform's.
PY="$CI_VENV/bin/python"
if [ ! -x "$PY" ]; then
  case "$(uname -s)" in
    MINGW* | MSYS* | CYGWIN*) PY="$CI_VENV/Scripts/python.exe" ;;
  esac
fi
BASE_REF="${BASE_REF:-main}"
PG_ADMIN_URL="${PG_ADMIN_URL:-postgresql+psycopg2://$(whoami)@localhost/postgres}"
PG_TEST_DB="coi_ci_local"
ALL_JOBS=(ruff provider-free chromium-e2e postgresql library library-latest-dependencies image-smoke)

SYNC=0
JOBS=()
for arg in "$@"; do
  case "$arg" in
    --sync) SYNC=1 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) JOBS+=("$arg") ;;
  esac
done
[ ${#JOBS[@]} -eq 0 ] && JOBS=("${ALL_JOBS[@]}")

if [ "$SYNC" = 1 ] || [ ! -x "$PY" ]; then
  echo "==> Preparing $CI_VENV (Python 3.12, requirements.lock)"
  command -v uv >/dev/null || { echo "uv is required for --sync"; exit 2; }
  [ -x "$PY" ] || uv venv --python 3.12 "$CI_VENV" || exit 2
  VIRTUAL_ENV="$CI_VENV" uv pip install -q -c requirements.lock -r requirements-dev.txt || exit 2
  "$PY" -m playwright install chromium >/dev/null || exit 2
fi
if ! "$PY" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
  echo "CI runs Python 3.12; $PY is $("$PY" -V). Recreate it or set CI_VENV." >&2
  exit 2
fi

declare -a SUMMARY=()
FAILED=0
record() { SUMMARY+=("$(printf '%-14s %s' "$1" "$2")"); [ "$2" = FAILED ] && FAILED=1; }

run_ruff() {
  git fetch -q origin "$BASE_REF" 2>/dev/null || true
  local files=()
  while IFS= read -r file; do files+=("$file"); done < <(
    git diff --name-only --diff-filter=ACMR "origin/$BASE_REF...HEAD" -- '*.py'
    git diff --name-only --diff-filter=ACMR HEAD -- '*.py'
    git ls-files --others --exclude-standard -- '*.py'
  )
  if [ ${#files[@]} -eq 0 ]; then echo "No Python files changed."; return 0; fi
  local unique=()
  while IFS= read -r file; do unique+=("$file"); done < <(printf '%s\n' "${files[@]}" | sort -u)
  files=("${unique[@]}")
  local ruff
  ruff="$(grep '^ruff==' requirements.lock)"
  uvx "$ruff" check --force-exclude "${files[@]}" && uvx "$ruff" format --check --force-exclude "${files[@]}"
}

run_provider_free() {
  env -u DATABASE_URL "$PY" -m pytest -n auto tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e
}

run_chromium_e2e() {
  env -u DATABASE_URL PLAYWRIGHT_BROWSER_CHANNEL=none \
    "$PY" -m pytest -q tests/e2e -m e2e --browser chromium
}

run_postgresql() {
  local psql
  psql="$(command -v psql || ls /opt/homebrew/opt/libpq*/bin/psql 2>/dev/null | head -1)"
  [ -n "$psql" ] || { echo "psql not found"; return 3; }
  local admin="${PG_ADMIN_URL/+psycopg2/}"
  "$psql" "$admin" -qc "SELECT 1" >/dev/null 2>&1 || { echo "No PostgreSQL at PG_ADMIN_URL"; return 3; }
  "$psql" "$admin" -qc "DROP DATABASE IF EXISTS $PG_TEST_DB WITH (FORCE)" >/dev/null &&
    "$psql" "$admin" -qc "CREATE DATABASE $PG_TEST_DB" >/dev/null || return 1
  local url="${PG_ADMIN_URL%/*}/$PG_TEST_DB"
  local status=0
  DATABASE_URL="$url" POSTGRES_ADMIN_URL="$PG_ADMIN_URL" "$PY" -m alembic upgrade head &&
    DATABASE_URL="$url" POSTGRES_ADMIN_URL="$PG_ADMIN_URL" "$PY" -m pytest -q \
      tests/test_postgres_integration.py \
      tests/test_identity_assignment_postgres.py \
      tests/test_job_concurrency_postgres.py \
      tests/test_policy_revision_backfill_postgres.py \
      tests/test_canonical_policy_writer_postgres.py \
      "tests/test_extraction_jobs.py::test_postgres_failure_before_disposition_rolls_back_entire_job_save" \
      tests/test_postgres_lifecycle.py || status=1
  "$psql" "$admin" -qc "DROP DATABASE IF EXISTS $PG_TEST_DB WITH (FORCE)" >/dev/null
  return $status
}

# CI runs this on Python 3.11, 3.12 and 3.13, on Linux and Windows; here only on
# the venv's 3.12. It needs the package index (hatchling and the wheel's
# dependencies).
run_library() {
  "$PY" scripts/check_library_isolated.py
}

# CI runs this on Python 3.13 on Linux; here on the venv's 3.12. Without the lock:
# the newest dependency versions the wheel allows.
run_library_latest_dependencies() {
  "$PY" scripts/check_library_isolated.py --unconstrained
}

run_image_smoke() {
  command -v docker >/dev/null && docker info >/dev/null 2>&1 || { echo "Docker is not running"; return 3; }
  docker build -t coi-image-smoke . || return 1
  docker run --rm coi-image-smoke python -c 'import worker.celery_app; import web.app' || return 1
  docker rm -f coi-image-smoke >/dev/null 2>&1
  # Git Bash would rewrite the container's /tmp path into a Windows one.
  MSYS_NO_PATHCONV=1 docker run -d --name coi-image-smoke -p 127.0.0.1:18080:8080 \
    -e APP_ENV=development -e SERVICE_ROLE=web \
    -e SQLITE_DB_PATH=/tmp/coi-image-smoke.db \
    -e WEB_UVICORN_WORKERS=1 coi-image-smoke >/dev/null || return 1
  local status=0
  if ! curl --fail --silent --retry 20 --retry-all-errors --retry-delay 1 --max-time 3 \
    http://127.0.0.1:18080/health/ready >/dev/null; then
    docker logs coi-image-smoke
    status=1
  fi
  docker rm -f coi-image-smoke >/dev/null
  return $status
}

for job in "${JOBS[@]}"; do
  fn="run_${job//-/_}"
  if ! declare -F "$fn" >/dev/null; then
    echo "Unknown job: $job (jobs: ${ALL_JOBS[*]})" >&2
    exit 2
  fi
  echo
  echo "==> $job"
  start=$SECONDS
  "$fn"
  code=$?
  took="$((SECONDS - start))s"
  case $code in
    0) record "$job" "passed ($took)" ;;
    3) record "$job" SKIPPED ;;
    *) record "$job" FAILED ;;
  esac
done

echo
echo "==> Summary"
printf '%s\n' "${SUMMARY[@]}"
exit $FAILED
