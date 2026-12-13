FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN pip install --no-cache-dir "aiohttp>=3.10,<4.0"

COPY server.py ./server.py
COPY static ./static

CMD ["python", "server.py"]
