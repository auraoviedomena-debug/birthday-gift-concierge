FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    OTEL_SDK_DISABLED=false \
    OTEL_TRACES_EXPORTER=google_cloud_trace \
    OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT

WORKDIR /srv/app

RUN groupadd --system appuser && useradd --system --gid appuser appuser

COPY pyproject.toml README.md LICENSE ./
COPY app ./app

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && mkdir -p /srv/app/data/runtime \
    && chown -R appuser:appuser /srv/app

USER appuser

EXPOSE 8080

CMD ["uvicorn", "app.server:fastapi_app", "--host", "0.0.0.0", "--port", "8080"]
