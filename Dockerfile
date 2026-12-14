FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    VIDEO_CLIPPER_SOCIAL_ENABLED=false \
    VIDEO_CLIPPER_OUTPUT_DIR=/app/output \
    VIDEO_CLIPPER_CACHE_DIR=/app/.cache \
    VIDEO_CLIPPER_MODEL_DIR=/app/models

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md main.py ./
COPY src ./src
RUN python -m pip install . \
    && useradd --create-home --uid 10001 clipper \
    && mkdir -p /app/input /app/output /app/.cache /app/models /app/temp \
    && chown -R clipper:clipper /app

USER clipper
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/', timeout=3)" || exit 1

CMD ["python", "main.py", "web", "--host", "0.0.0.0", "--port", "7860", "--no-browser"]

