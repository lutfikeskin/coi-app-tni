#!/bin/sh

set -eu

: "${APP_ENV:?Set APP_ENV explicitly to production, development, or test}"

python -m core.platform.production

case "${SERVICE_ROLE:-web}" in
  web)
    exec uvicorn web.app:app \
      --host 0.0.0.0 \
      --port "${PORT:-8080}" \
      --workers "${WEB_UVICORN_WORKERS:-2}" \
      --proxy-headers \
      --forwarded-allow-ips="${WEB_FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --log-config deploy/uvicorn-logging.json
    ;;
  worker)
    exec celery -A worker.celery_app worker \
      --loglevel=INFO \
      --concurrency "${CELERY_WORKER_CONCURRENCY:-2}"
    ;;
  scheduler)
    exec celery -A worker.celery_app beat \
      --loglevel=INFO \
      --schedule /tmp/celerybeat-schedule \
      --pidfile /tmp/celerybeat.pid
    ;;
  bitrix-bot)
    # Exactly one instance: it polls the bot's Bitrix event queue.
    exec python -m worker.bitrix_bot
    ;;
  *)
    echo "Unsupported SERVICE_ROLE: ${SERVICE_ROLE}" >&2
    exit 64
    ;;
esac
