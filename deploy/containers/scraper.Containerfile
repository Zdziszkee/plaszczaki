# syntax=docker/dockerfile:1

FROM ghcr.io/astral-sh/uv:0.13 AS uv

# Python 3.14, not 3.15: duckdb publishes cp314 wheels but has no cp315
# wheels yet, so 3.15 would compile duckdb from source on every deploy (several
# minutes of C++ on a small VPS). The scraper only needs 3.14 syntax (PEP 758).
FROM docker.io/library/python:3.14-slim

COPY --from=uv /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
COPY config ./config
RUN uv sync --locked --no-dev --no-editable

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DATABASE_URL=/data/plaszczaki.db \
    PLASZCZAKI_CONFIG_DIR=/app/config \
    PLASZCZAKI_CACHE_DIR=/data/cache

# Scrapling's stealth fetcher is Patchright Chromium, not Playwright's Chromium.
# Install the matching browser and its system libraries at build time; the
# runtime is read-only and HOME=/tmp, so pin the browser cache explicitly.
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/patchright
RUN patchright install --with-deps chromium

ENTRYPOINT ["python", "-m", "plaszczaki_scraper"]
CMD ["watch", "--once", "--limit", "200"]
