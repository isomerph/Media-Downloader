# Contributing

Thanks for helping. Bug reports, ideas, translations and code are all welcome.

## Before you start

- Search the [issues](../../issues) and `ROADMAP.md` first. For a big change, open an issue to agree on the approach.
- Security problems go through the private route in [SECURITY.md](SECURITY.md), not a public issue.

## Set up

```bash
git clone https://github.com/isomerph/Media-Downloader.git
cd Media-Downloader
uv sync --python 3.13        # Python 3.13 and the locked packages, in .venv
uv run python src/ui/main.py
```

New to uv or on Linux? [docs/RUN_FROM_SOURCE.md](docs/RUN_FROM_SOURCE.md) explains each step, including FFmpeg and the system libraries Qt needs.

[uv](https://docs.astral.sh/uv/), Node.js (checks the browser extension rules) and FFmpeg/FFprobe on your PATH are needed for the full test suite.

## How the code is laid out

- `src/core/` holds all logic and **must not import Qt**. If it can be tested without a window, it belongs here.
- `src/ui/` is the PySide6 interface only. Large windows are split into mixins; `main.py`, `kit.py`,
  `dialogs_basic.py` and `lists_queue.py` re-export from their parts.
- Qt `Signal`s stay on the `QObject` subclass, not in a plain mixin.
- `tests/` mirrors the modules. See `project_structure.txt` for the full map.

## Before you open a pull request

Run these from the repository root; CI runs the same:

```bash
uvx ruff check src tests
uv run --with mypy mypy             # must report no issues (the CI baseline is 0)
uv run python -m pytest tests/test_<area>.py -q       # the tests you touched (run from the repository root)
uv run python tests/run_suite.py                       # the whole suite, one process per file (what CI runs)
```

Rules the tests enforce, and the usual causes of review comments:

- **Text shown to the user:** never put dynamic text in a rich-text label or in `QMessageBox.warning(...)`.
  Build a `QMessageBox`, call `setTextFormat(Qt.PlainText)`, then `exec()`.
- **Numbers from files, the web or settings:** reject `NaN`/`inf`, and never use `x or default` where `0` is valid.
- **Digits:** `isdigit()` must be paired with `isascii()`.
- **URLs:** allow only `http`, `https`, `ftp` and `magnet` unless a feature needs more.
- **Tests:** add or update a test for every behaviour change. Tests that touch the network or the real home folder are not accepted.
- **User data:** never write outside the data and download folders; use the helpers in `core/`.

## Pull requests

- Branch from `main`; change dependencies with `uv add` / `uv remove` and commit `pyproject.toml` and `uv.lock` together; one change per pull request. `main` is protected, so changes arrive through a pull request with passing checks.
- Title: starts with a capital letter and describes the change (8+ characters).
- Fill in the pull request template, update `Changelog.md`, and `ROADMAP.md` when a roadmap item changes.
- Say what you could not test (for example Windows, macOS or a real server).

## Commit messages

A short summary line in the imperative ("Fix queue crash on empty URL"), then a paragraph on why if it is not obvious.

## Translations and accessibility

Both are open roadmap items. Open an issue first so work is not duplicated.

## Licence

By contributing you agree your work is released under the repository's [LICENSE](LICENSE).
