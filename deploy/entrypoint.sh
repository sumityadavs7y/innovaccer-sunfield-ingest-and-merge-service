#!/bin/sh
# Container entrypoint: apply migrations, then start the Sunfield API.
# Migrations run in the API container so a schema change ships with the code
# that needs it. A failed migration exits non-zero and the container restarts
# instead of serving against a half-migrated schema.
set -eu

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  alembic upgrade head
fi

exec uvicorn sunfield.api.app:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
  --no-server-header \
  --no-access-log
