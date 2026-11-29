# Production Multi-Stage Dockerfile for AWS App Runner / Amazon ECS (linux/amd64)
FROM ghcr.io/astral-sh/uv:0.6.14 AS uv_bin

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    PORT=8000

WORKDIR /app

# Copy uv binary from official image
COPY --from=uv_bin /uv /uvx /bin/

# Install only production dependencies first (maximizes Docker layer cache)
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

# Copy application code, migrations, templates, and static assets
COPY alembic.ini ./
COPY alembic ./alembic
COPY routers ./routers
COPY static ./static
COPY templates ./templates
COPY auth.py config.py database.py email_utils.py image_utils.py main.py models.py schemas.py ./
COPY scripts/entrypoint.sh ./scripts/entrypoint.sh

# Normalize line endings (protects against Windows CRLF) and create non-root user
RUN sed -i 's/\r$//' /app/scripts/entrypoint.sh \
    && chmod +x /app/scripts/entrypoint.sh \
    && useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

ENTRYPOINT ["/app/scripts/entrypoint.sh"]
