FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY voice_platform ./voice_platform
RUN pip install --upgrade pip && pip install .

EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn voice_platform.app:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers"]
