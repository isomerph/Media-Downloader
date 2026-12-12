#!/usr/bin/env bash
# Starts the image the way the compose file does and checks that it really serves: health, authentication, the version,
# the tools it promises, the unprivileged user, a writable downloads folder, the Docker health check, and a clean stop.
# Usage: docker_smoke.sh IMAGE [tls]
set -u
IMAGE="${1:?image name}"
MODE="${2:-plain}"
NAME="mdu-smoke-$MODE"
PORT=18765
TOKEN="smoke-test-token-0123456789"
FAILED=0
fail() { echo "FAIL: $*"; FAILED=1; }
ok() { echo "ok:   $*"; }

docker rm -f "$NAME" >/dev/null 2>&1 || true
ENV_ARGS=(-e "MDU_API_TOKEN=$TOKEN" -e "MDU_ALLOWED_HOSTS=localhost,127.0.0.1")
SCHEME=http
CURL=(curl -sS -m 5)
if [ "$MODE" = "tls" ]; then
  ENV_ARGS+=(-e MDU_TLS_SELF_SIGNED=1)
  SCHEME=https
  CURL=(curl -sS -m 5 -k)
fi
docker run -d --name "$NAME" -p "127.0.0.1:$PORT:8765" "${ENV_ARGS[@]}" \
  --health-interval=3s --health-timeout=4s --health-start-period=2s --health-retries=3 "$IMAGE" >/dev/null || { echo "FAIL: could not start"; exit 1; }

up=0
for _ in $(seq 1 40); do
  if "${CURL[@]}" -o /dev/null "$SCHEME://127.0.0.1:$PORT/v1/health" 2>/dev/null; then up=1; break; fi
  sleep 1
done
if [ "$up" = 1 ]; then ok "$MODE: /v1/health answers"; else fail "$MODE: no answer on /v1/health"; docker logs "$NAME" | tail -30; docker rm -f "$NAME" >/dev/null; exit 1; fi

code=$("${CURL[@]}" -o /dev/null -w '%{http_code}' "$SCHEME://127.0.0.1:$PORT/v1/status")
[ "$code" = 401 ] && ok "$MODE: status without a token is refused (401)" || fail "$MODE: status without a token gave $code"

body=$("${CURL[@]}" -H "Authorization: Bearer $TOKEN" "$SCHEME://127.0.0.1:$PORT/v1/status")
echo "$body" | grep -q '"counts"' && ok "$MODE: status with the token works" || fail "$MODE: status with the token gave: $body"
echo "$body" | grep -Eq '"version": "[0-9]+\.[0-9]+\.[0-9]+' && ok "$MODE: reports a real version" || fail "$MODE: version missing in: $body"

[ "$(docker exec "$NAME" id -u)" = 1000 ] && ok "$MODE: runs as an unprivileged user" || fail "$MODE: runs as root or another user"
docker exec "$NAME" sh -c 'touch /downloads/.w /config/.w && rm /downloads/.w /config/.w' && ok "$MODE: downloads and config are writable" || fail "$MODE: a volume is not writable"
docker exec "$NAME" sh -c 'command -v ffmpeg >/dev/null && (command -v 7z >/dev/null || command -v 7zz >/dev/null)' && ok "$MODE: ffmpeg and 7-Zip are installed" || fail "$MODE: ffmpeg or 7-Zip is missing"
docker exec "$NAME" python -c "import yt_dlp, libtorrent, py7zr, psutil" && ok "$MODE: Python packages import" || fail "$MODE: a Python package is missing"

healthy=0
for _ in $(seq 1 30); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$NAME")" = healthy ] && { healthy=1; break; }
  sleep 2
done
[ "$healthy" = 1 ] && ok "$MODE: Docker reports the container healthy" || fail "$MODE: Docker never reported healthy ($(docker inspect -f '{{.State.Health.Status}}' "$NAME"))"

docker stop -t 20 "$NAME" >/dev/null
exit_code=$(docker inspect -f '{{.State.ExitCode}}' "$NAME")
[ "$exit_code" = 0 ] && ok "$MODE: stops cleanly on SIGTERM (exit 0)" || fail "$MODE: exit code $exit_code after docker stop"
if docker logs "$NAME" 2>&1 | grep -q "Traceback"; then fail "$MODE: a traceback is in the log"; docker logs "$NAME" 2>&1 | tail -30; fi
docker rm -f "$NAME" >/dev/null
exit "$FAILED"
