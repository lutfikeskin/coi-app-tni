#!/bin/sh

set -eu

case "${SERVICE_ROLE:-web}" in
  web)
    exec python -m alembic upgrade head
    ;;
  worker|scheduler)
    echo "Skipping database migrations for SERVICE_ROLE=${SERVICE_ROLE}."
    ;;
  *)
    echo "Unsupported SERVICE_ROLE: ${SERVICE_ROLE}" >&2
    exit 64
    ;;
esac
