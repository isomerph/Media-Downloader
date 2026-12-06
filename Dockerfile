# Media Downloader Ultra - headless server with the browser console on port 8765.
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates p7zip-full \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt

COPY src/core ./src/core
RUN useradd --create-home --uid 1000 mdu && mkdir -p /config /downloads && chown mdu /config /downloads
USER mdu

ENV XDG_CONFIG_HOME=/config \
    MDU_DOWNLOAD_DIR=/downloads \
    MDU_HOST=0.0.0.0 \
    PYTHONUNBUFFERED=1
VOLUME ["/config", "/downloads"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8765/v1/health', timeout=4)" || exit 1

# Set MDU_API_TOKEN (16+ characters) and MDU_ALLOWED_HOSTS (the name or IP you open it by) in compose or `docker run -e`.
CMD ["python", "src/core/system/integration.py", "serve"]
