FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEBAPP_HOST=0.0.0.0

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

COPY bot/ ./bot/

EXPOSE 8080

CMD ["uv", "run", "--no-sync", "python", "-m", "bot.main"]
