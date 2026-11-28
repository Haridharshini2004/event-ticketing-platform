FROM python:3.11-slim

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /usr/src/app
# Commit the image was built from; reported to Sentry as the release.
ARG GIT_SHA=dev
ENV GIT_SHA=$GIT_SHA
RUN addgroup --system app && adduser --system --group app

COPY requirements/ requirements/
RUN pip install --no-cache-dir -r requirements/prod.txt

COPY --chown=app:app . .
# app.log and celerybeat-schedule are written to the working directory.
# media/ holds event photos when S3 isn't configured (a volume in prod).
RUN mkdir -p /usr/src/app/media && chown app:app /usr/src/app /usr/src/app/media
USER app

EXPOSE 8000
# Only Caddy can reach port 8000, so its X-Forwarded-* headers are trusted.
# Stale metric files from a previous run would be summed in, so clear them.
CMD ["sh", "-c", "if [ -n \"$PROMETHEUS_MULTIPROC_DIR\" ]; then rm -rf \"$PROMETHEUS_MULTIPROC_DIR\" && mkdir -p \"$PROMETHEUS_MULTIPROC_DIR\"; fi; exec uvicorn src.main:app --host 0.0.0.0 --port 8000 --workers 2 --no-access-log --proxy-headers --forwarded-allow-ips='*'"]
