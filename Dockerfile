# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Build dependencies into a venv in a separate stage, so the runtime image has no compiler.
FROM base AS deps
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM base AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    PORT=8000

# Unprivileged user; the container never runs as root.
RUN groupadd --system app && useradd --system --gid app --home /app app

COPY --from=deps /opt/venv /opt/venv
COPY sunfield ./sunfield
COPY alembic ./alembic
COPY alembic.ini ./
COPY deploy/entrypoint.sh ./deploy/entrypoint.sh
# App code stays owned by root, so the runtime user can read it but not change it.
RUN chmod 755 deploy/entrypoint.sh

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8000'), timeout=4)"

ENTRYPOINT ["./deploy/entrypoint.sh"]
