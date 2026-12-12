FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AGENTVCS_DATABASE_PATH=/data/agentvcs.db

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 agentvcs \
    && useradd --system --uid 10001 --gid agentvcs --home-dir /app agentvcs \
    && mkdir -p /app /data \
    && chown -R agentvcs:agentvcs /app /data \
    && chmod 700 /data

ARG AGENTVCS_EXTRAS=""

WORKDIR /app
COPY --chown=agentvcs:agentvcs . .
RUN python -m pip install --no-cache-dir ".${AGENTVCS_EXTRAS}"

USER 10001:10001
EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=2)"

CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "15"]
