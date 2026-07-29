FROM python:3.11-slim

ENV APP_HOME=/app \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR $APP_HOME

RUN addgroup --system app \
    && adduser --system --ingroup app app \
    && mkdir -p /app/logs \
    && chown app:app /app/logs

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=app:app . ./

USER app

CMD ["sh", "scripts/railway-start.sh"]
