FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DATA_DIR=/data \
    CHROMIUM_NO_SANDBOX=1

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt
RUN python -m playwright install --with-deps chromium
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

COPY app ./app

# The app runs as a normal user, never root (the PDF browser runs inside this account).
# Render mounts the persistent disk at /data owned by root, so the container starts as root only to
# fix that folder's owner, then drops to "appuser" before the server starts.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data && chown -R appuser /data /srv \
    && chmod -R a+rX /ms-playwright
ENV HOME=/home/appuser

EXPOSE 8787
# --proxy-headers: behind the host's HTTPS proxy, use the real client IP (needed for rate limits)
# --ws-max-size: a single audio message can never be bigger than 2 MB
CMD ["sh", "-c", "chown -R appuser /data; exec setpriv --reuid=10001 --regid=10001 --init-groups uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8787} --proxy-headers --forwarded-allow-ips='*' --ws-max-size 2097152"]
