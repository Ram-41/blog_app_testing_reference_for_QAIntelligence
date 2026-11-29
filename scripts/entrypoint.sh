#!/usr/bin/env sh
set -eu

# Run Alembic schema migrations automatically before starting the web server
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "[entrypoint] Running Alembic migrations (upgrade head)..."
  alembic upgrade head
fi

echo "[entrypoint] Starting Uvicorn on 0.0.0.0:${PORT:-8000}..."
exec uvicorn main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-1}" \
  --proxy-headers \
  --forwarded-allow-ips="*"
