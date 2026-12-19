FROM node:24-bookworm-slim AS frontend
WORKDIR /app
ENV CYPRESS_INSTALL_BINARY=0
COPY dashboard/package.json dashboard/package-lock.json ./dashboard/
RUN npm ci --prefix dashboard --no-audit --no-fund
COPY dashboard/ ./dashboard/
RUN npm run build --prefix dashboard && \
    test -s cockpit/static/dashboard/agency.html && \
    test -s cockpit/static/dashboard/handoff.html

FROM python:3.11-slim
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check

# Only application inputs are allowed into the runtime image.
COPY engine/ ./engine/
COPY cockpit/ ./cockpit/
COPY chrome-extension/ ./chrome-extension/
COPY asgi.py celery_worker.py ./
COPY --from=frontend /app/cockpit/static/dashboard/ ./cockpit/static/dashboard/
RUN python -m compileall -q engine cockpit asgi.py celery_worker.py && \
    DATABASE_URL=sqlite:///:memory: AUTOREACH_DISABLE_TELEMETRY=1 LITELLM_LOCAL_MODEL_COST_MAP=True \
    python -c "import asgi, celery_worker; assert 'engine.tick_all_active' in celery_worker.celery_app.tasks"

ENV PYTHONUNBUFFERED=1 \
    PORT=8080 \
    WEB_CONCURRENCY=2
EXPOSE 8080

# Web default: bind 0.0.0.0:$PORT via gunicorn uvicorn.workers.UvicornWorker (Azure ingress targetPort=8080).
# Worker/beat override command+args to celery — this entrypoint is not used there.
COPY scripts/web_entrypoint.sh /web_entrypoint.sh
RUN chmod +x /web_entrypoint.sh
ENTRYPOINT ["/web_entrypoint.sh"]
