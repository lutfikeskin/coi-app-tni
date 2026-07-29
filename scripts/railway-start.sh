#!/bin/sh

set -eu

case "${SERVICE_ROLE:-web}" in
  web)
    exec uvicorn web.app:app \
      --host 0.0.0.0 \
      --port "${PORT:-8080}" \
      --proxy-headers \
      --forwarded-allow-ips='*'
    ;;
  worker)
    exec celery -A worker.celery_app worker --loglevel=INFO
    ;;
  scheduler)
    exec celery -A worker.celery_app beat --loglevel=INFO
    ;;
  *)
    echo "Unsupported SERVICE_ROLE: ${SERVICE_ROLE}" >&2
    exit 64
    ;;
esac
