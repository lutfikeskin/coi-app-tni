FROM python:3.12-slim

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

CMD ["sh", "scripts/railway-start.sh"]
