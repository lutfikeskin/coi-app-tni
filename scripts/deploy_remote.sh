#!/bin/sh

set -eu

: "${COI_APP_IMAGE:?Set COI_APP_IMAGE to the release image with a sha256 digest}"
: "${DEPLOY_HOST:?Set DEPLOY_HOST to the production SSH hostname}"

DEPLOY_USER=${DEPLOY_USER:-root}
DEPLOY_ROOT=${DEPLOY_ROOT:-/opt/coi-app-tni}
DEPLOY_WAIT_SECONDS=${DEPLOY_WAIT_SECONDS:-300}
DEPLOY_CONTEXT="coi-app-tni-${CI_PIPELINE_ID:-local}-$$"
DEPLOY_TARGET="${DEPLOY_USER}@${DEPLOY_HOST}"

if ! printf '%s\n' "${COI_APP_IMAGE}" | grep -Eq '@sha256:[0-9a-f]{64}$'; then
  echo "COI_APP_IMAGE must use an immutable sha256 digest." >&2
  exit 64
fi
if ! printf '%s\n' "${DEPLOY_HOST}" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9.-]*$'; then
  echo "DEPLOY_HOST must be a DNS hostname or IPv4 address." >&2
  exit 64
fi
if ! printf '%s\n' "${DEPLOY_USER}" | grep -Eq '^[A-Za-z_][A-Za-z0-9_-]*$'; then
  echo "DEPLOY_USER contains unsupported characters." >&2
  exit 64
fi
if ! printf '%s\n' "${DEPLOY_ROOT}" | grep -Eq '^/[A-Za-z0-9._/-]+$' \
  || [ "${DEPLOY_ROOT}" = "/" ] \
  || printf '%s\n' "${DEPLOY_ROOT}" | grep -Eq '(^|/)\.\.(/|$)'; then
  echo "DEPLOY_ROOT must be a narrow absolute path without parent traversal." >&2
  exit 64
fi

case "${DEPLOY_WAIT_SECONDS}" in
  *[!0-9]* | "")
    echo "DEPLOY_WAIT_SECONDS must be a positive integer." >&2
    exit 64
    ;;
esac
if [ "${DEPLOY_WAIT_SECONDS}" -eq 0 ]; then
  echo "DEPLOY_WAIT_SECONDS must be greater than zero." >&2
  exit 64
fi

cleanup() {
  docker context rm -f "${DEPLOY_CONTEXT}" >/dev/null 2>&1 || true
}
trap cleanup EXIT HUP INT TERM

ssh "${DEPLOY_TARGET}" "mkdir -p '${DEPLOY_ROOT}/deploy'"
scp deploy/docker-compose.production.yml deploy/Caddyfile \
  "${DEPLOY_TARGET}:${DEPLOY_ROOT}/deploy/"

docker context create "${DEPLOY_CONTEXT}" \
  --docker "host=ssh://${DEPLOY_TARGET}" >/dev/null
docker --context "${DEPLOY_CONTEXT}" pull "${COI_APP_IMAGE}"

ssh "${DEPLOY_TARGET}" sh -s -- \
  "${DEPLOY_ROOT}" "${COI_APP_IMAGE}" "${DEPLOY_WAIT_SECONDS}" <<'REMOTE_SCRIPT'
set -eu

deploy_root=$1
release_image=$2
wait_seconds=$3

cd "${deploy_root}"
if [ ! -f .env.production ]; then
  echo "Missing ${deploy_root}/.env.production on the deployment host." >&2
  exit 66
fi
chmod 600 .env.production

if [ -f .release.current ]; then
  cp .release.current .release.previous
fi
printf '%s\n' "${release_image}" > .release.candidate

export COI_APP_IMAGE="${release_image}"
export COI_APP_ENV_FILE="${deploy_root}/.env.production"

compose() {
  docker compose --project-name coi-app-tni \
    --env-file .env.production \
    -f deploy/docker-compose.production.yml "$@"
}

compose config --quiet
compose up -d --pull missing --wait --wait-timeout "${wait_seconds}" \
  postgres redis minio clamav
compose run --rm --no-deps minio-init
compose run --rm --no-deps migrate
compose up -d --no-deps web worker scheduler

deadline=$(($(date +%s) + wait_seconds))
until compose exec -T web python -c \
  "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health/ready', timeout=5)"; do
  if [ "$(date +%s)" -ge "${deadline}" ]; then
    echo "Web readiness did not succeed within ${wait_seconds} seconds." >&2
    exit 1
  fi
  sleep 2
done

compose ps --status running --services | grep -qx web
compose ps --status running --services | grep -qx worker
compose ps --status running --services | grep -qx scheduler
compose up -d --no-deps --remove-orphans caddy

mv .release.candidate .release.current
compose ps
REMOTE_SCRIPT
