FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    CHROMIUM_NO_SANDBOX=1 \
    PDF_BROWSER_PATH=/usr/bin/chromium

WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data && chown -R appuser /data /srv
ENV HOME=/home/appuser

EXPOSE 8787
CMD ["sh", "-c", "chown -R appuser /data; exec setpriv --reuid=10001 --regid=10001 --init-groups uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8787} --proxy-headers --forwarded-allow-ips='*' --ws-max-size 2097152"]