# Research notes for the four open features

Written 2026-12-21. Nothing here is built. Each needs the owner's decision first, because each adds either a new
library, a new outside tool, or a promise about stability. Recommendations are mine; the choice is yours.

## SFTP destination (send finished files to a server over SSH)

| Option | New code dependency | Notes |
|---|---|---|
| Windows' own OpenSSH client (`sftp.exe`/`scp.exe`) | none | Present on current Windows 10 and 11 and on macOS and Linux. The app would run it from an argument list, like ffmpeg. Key files and the SSH agent work as usual. Password prompts cannot be answered from a background process, so key-based login only. |
| `paramiko` | new Python library | Pure Python, widely used, LGPL. Supports passwords. Larger attack surface inside the app, and one more thing to keep updated. |
| `asyncssh` | new Python library | Modern, async. Same trade-offs. |

Recommendation: the system OpenSSH client, key login only, with a "Test connection" button and host-key checking left on
(never `StrictHostKeyChecking=no`). No library to approve. Risk: behaviour depends on the user's OpenSSH version.

## Cloud destinations (Drive, OneDrive, Dropbox, S3 and so on)

Writing our own connectors means one OAuth flow and one API per service, and we would store refresh tokens. The usual
answer is `rclone`: one external program that already speaks about every service and keeps its own credentials in its own
config. The app would call `rclone copyto` after a download, the same way it calls ffmpeg, and the first-run helper-tool
wizard could offer to install it (winget id `Rclone.Rclone`).

Recommendation: rclone as an optional helper tool, with a destination picker that lists the remotes the user has already
set up with `rclone config`. The app never sees a cloud password or token. Needs your approval to add rclone to the
helper tools and the third-party list (MIT licence).

## Translation catalogues and a language selector

No new library is needed. Qt's own translator and the `pyside6-lupdate` / `pyside6-lrelease` tools ship with PySide6.
The app already routes every visible string through `tr(text, context)`. What is missing is a build step that extracts
the strings into `.ts` files, loads the chosen `.qm` file at start, and a language box in Settings. The real cost is
translators, not code. Right-to-left layout is already handled by the layout-direction setting.

Recommendation: build the extraction and the selector with English only, then add one language you can check yourself
before adding more. Machine translation of all strings is possible but would need your review per language.

## Plugin interface

A plugin means third-party code running with the app's permissions: it can read cookies, history and downloaded files.
The threat model (`docs/THREAT_MODEL.md`) would need a new section. A stable interface is also a promise to keep it
working across releases.

Recommendation: wait. If you want a first step with no such promise, a documented "post-download command" already
exists (Settings > Automation) and covers most uses. If you still want plugins, start with a folder of Python files that
the user places there on purpose, loaded only after an explicit "I trust this folder" switch, with three hooks (a link is
found, a file is finished, a download fails) and a version number the app refuses to load a mismatch of.
