# Run the server at boot with systemd

`mdu serve` runs the app without a window: the queue, the web console and the API. This page sets it up as a service
on Linux. (Docker users: see `docker-compose.yml` instead.)

## 1. Install

Install [uv](https://docs.astral.sh/uv/) first (`curl -LsSf https://astral.sh/uv/install.sh | sh`). The full source setup is in [RUN_FROM_SOURCE.md](RUN_FROM_SOURCE.md).

```
git clone https://github.com/isomerph/Media-Downloader /opt/media-downloader
cd /opt/media-downloader
uv sync --python 3.13 --no-default-groups --only-group server   # the server needs no Qt
```

FFmpeg must be on the `PATH` of the service (install it with your package manager).

## 2. Settings file

Create `~/.config/mdu/serve.env` (mode 600; it holds the token):

```
MDU_API_TOKEN=put-a-long-random-token-here-16-characters-or-more
MDU_PORT=8765
MDU_HOST=127.0.0.1
MDU_DOWNLOAD_DIR=/home/you/Downloads
# Only to reach it from other computers (then use HTTPS or a trusted network):
# MDU_HOST=0.0.0.0
# MDU_ALLOWED_HOSTS=nas.local,192.168.1.20
# MDU_TLS_SELF_SIGNED=1
```

Make a token with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. The server refuses to start with
a token shorter than 16 characters.

## 3. Install the unit

As a user service (starts when you log in; run `loginctl enable-linger $USER` to start it at boot):

```
mkdir -p ~/.config/systemd/user
cp packaging/systemd/mdu-serve.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now mdu-serve
```

Check it: `systemctl --user status mdu-serve`, `journalctl --user -u mdu-serve -f`, and
`curl http://127.0.0.1:8765/v1/health`.

As a system service, copy the file to `/etc/systemd/system/`, add `User=` and `Group=` lines, replace `%h` with the
user's home folder, and use `systemctl` without `--user`.

## Notes

- Stopping the service sends SIGTERM; the server drains requests and saves the queue. `TimeoutStopSec=30` leaves room
  for that.
- The unit makes most of the system read-only for the service. If you save downloads somewhere else, add that folder to
  `ReadWritePaths=`.
- Updating: `git pull && uv sync --python 3.13 --no-default-groups --only-group server && systemctl --user restart mdu-serve`.
