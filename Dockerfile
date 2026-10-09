ARG PYTHON_IMAGE=python:3.12-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f
FROM ${PYTHON_IMAGE}

ARG BUILD_DATE=""
ARG VCS_REF=""

LABEL org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.source="https://gitlab.rhinocodes.com/devops/coi-app-tni"

ENV APP_HOME=/app \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR $APP_HOME

RUN addgroup --system app \
    && adduser --system --ingroup app app \
    && mkdir -p /app/logs \
    && chown app:app /app/logs

COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -c requirements.lock -r requirements.txt

COPY --chown=app:app . ./

USER app

CMD ["sh", "scripts/start.sh"]
