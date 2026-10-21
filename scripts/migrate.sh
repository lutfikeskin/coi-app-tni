#!/bin/sh

set -eu

: "${APP_ENV:?Set APP_ENV explicitly to production, development, or test}"

python -m core.platform.production

case "${SERVICE_ROLE:-web}" in
  web)
    exec python -m alembic upgrade head
    ;;
  worker|scheduler|bitrix-bot)
    echo "Skipping database migrations for SERVICE_ROLE=${SERVICE_ROLE}."
    ;;
  *)
    echo "Unsupported SERVICE_ROLE: ${SERVICE_ROLE}" >&2
    exit 64
    ;;
esac
