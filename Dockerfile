FROM node:24-bookworm-slim AS frontend
WORKDIR /app
ENV CYPRESS_INSTALL_BINARY=0
COPY dashboard/package.json dashboard/package-lock.json ./dashboard/
RUN npm ci --prefix dashboard --no-audit --no-fund
COPY dashboard/ ./dashboard/
RUN npm run build --prefix dashboard && \
    test -s cockpit/static/dashboard/agency.html && \
    test -s cockpit/static/dashboard/handoff.html && \
    test -s cockpit/static/dashboard/market/technology.json && \
    test -s cockpit/static/dashboard/market/cordis.json && \
    test -s cockpit/static/dashboard/assets/Market-*.js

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
COPY scripts/web_entrypoint.sh /web_entrypoint.sh
# Beat writes its schedule under the working directory. Leave installed
# packages and the source files root-owned and run all services as the app user.
RUN python -m compileall -q engine cockpit asgi.py celery_worker.py && \
    groupadd --gid 10001 attainly && \
    useradd --uid 10001 --gid attainly --create-home --shell /usr/sbin/nologin attainly && \
    chown attainly:attainly /app && chmod +x /web_entrypoint.sh
USER 10001:10001
RUN test -x /web_entrypoint.sh && \
    DATABASE_URL=sqlite:///:memory: AUTOREACH_DISABLE_TELEMETRY=1 LITELLM_LOCAL_MODEL_COST_MAP=True \
    python -c "import os, tempfile, asgi, celery_worker; from celery.beat import PersistentScheduler; \
    from cockpit.api.market import _index, _technology; assert _index()[1] and _technology()['companies']; \
    app = celery_worker.celery_app; assert os.getuid() == 10001 and 'engine.tick_all_active' in app.tasks; \
    d = tempfile.TemporaryDirectory(dir='.'); scheduler = PersistentScheduler(app=app, schedule_filename=d.name + '/schedule'); \
    assert 'tick-all-active' in scheduler.schedule; scheduler.close(); d.cleanup()"

ENV PYTHONUNBUFFERED=1 \
    PORT=8080 \
    WEB_CONCURRENCY=2
EXPOSE 8080

# Web default: bind 0.0.0.0:$PORT via gunicorn uvicorn.workers.UvicornWorker (Azure ingress targetPort=8080).
# Worker/beat override command+args to celery — this entrypoint is not used there.
ENTRYPOINT ["/web_entrypoint.sh"]
