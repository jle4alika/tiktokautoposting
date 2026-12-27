FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 TZ=Europe/Moscow PLAYWRIGHT_BROWSERS_PATH=/ms-playwright TIKTOK_BROWSER=chromium TIKTOK_HEADLESS=1
WORKDIR /app
COPY requirements-server.txt pyproject.toml README.md ./
COPY tiktok_auto ./tiktok_auto
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements-server.txt && pip install --no-cache-dir --no-deps . && python -m playwright install --with-deps chromium && useradd --create-home --uid 10001 planner
USER planner
CMD ["weeek-tiktok", "run"]
