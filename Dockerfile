# Media Downloader Ultra - headless server with the browser console on port 8765.
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates p7zip-full \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# The server's packages are the "server" group in pyproject.toml, locked in uv.lock (no Qt).
COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-default-groups --only-group server
ENV PATH="/app/.venv/bin:$PATH"

COPY src/core ./src/core
RUN useradd --create-home --uid 1000 mdu && mkdir -p /config /downloads && chown mdu /config /downloads
USER mdu

ENV XDG_CONFIG_HOME=/config \
    MDU_DOWNLOAD_DIR=/downloads \
    MDU_HOST=0.0.0.0 \
    PYTHONUNBUFFERED=1
VOLUME ["/config", "/downloads"]
EXPOSE 8765
# The check follows the transport: HTTPS when MDU_TLS_SELF_SIGNED or MDU_TLS_CERT is set (the certificate is not
# verified here: this only asks the server on 127.0.0.1 inside the container whether it is alive).
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,ssl,urllib.request as u; t=os.environ.get('MDU_TLS_SELF_SIGNED','').strip().lower() in ('1','true','yes','on') or bool(os.environ.get('MDU_TLS_CERT')); u.urlopen(('https' if t else 'http')+'://127.0.0.1:'+os.environ.get('MDU_PORT','8765')+'/v1/health', timeout=4, context=ssl._create_unverified_context() if t else None)" || exit 1

# Set MDU_API_TOKEN (16+ random characters; sample placeholders like "change-me" are refused) and MDU_ALLOWED_HOSTS (the name or IP you open it by) in compose or `docker run -e`.
CMD ["python", "src/core/system/integration.py", "serve"]
