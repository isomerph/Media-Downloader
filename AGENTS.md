# Rules for coding agents (and people) working on Media Downloader Ultra

Read this, `docs/DEVELOPMENT.md` and the owning module's tests before editing. The plan is `ROADMAP.md` (the only
planning file); history is `Changelog.md`.

## Workflow
1. One bounded task per branch off `unstable`. Note the base commit and `git status` first. Two agents never share a checkout.
2. Run the relevant tests before you edit; record failures that were already there.
3. Smallest coherent change. No unrelated refactors, repository-wide formatting, new files outside the task, or scratch scripts in the repo.
4. A behaviour change needs a test that **fails first** on the old code. Show that.
5. Commit to `unstable`; never to `main`. Do not merge, tag or release: the owner merges the pull request and tags releases.
6. Name the task by its roadmap ID (for example `S3`, `P2`) in the commit message. IDs never change and are never reused; a new task takes the next free number of its letter (see the top of `ROADMAP.md`). Update `ROADMAP.md` (status plus the test that proves it) and `Changelog.md` in the same change.
7. Report: base commit, files changed and why, exact commands and outcomes, what you did not verify. Never write "all tests pass" unless you ran them.

## Checks (all must pass)
- Tests: `python tests/run_suite.py` (unittest, one process per file; this is what CI runs). Every test file must be a `unittest.TestCase` file (`tests/test_suite_contract.py` enforces it). One file: `cd src && QT_QPA_PLATFORM=offscreen python -X dev -W error -m unittest discover -s ../tests -p test_x.py`.
- `uv run ruff check src tests tools benchmarks`, `uv run ruff format --check src tests tools benchmarks`, `uv run mypy` (zero errors; checks `src/core`). Ruff and mypy are pinned in `pyproject.toml`; do not use floating versions.
- A first test failure fails the run. A retry is diagnosis, not a pass. Never skip, delete or weaken a test or a CI check to get green.

## Architecture
- `src/core` has no Qt and never imports `src/ui`. `src/ui` calls core services.
- Import from the module that owns a symbol. Do not add imports from `ui.main`, `main_parts`, `core.utils` or `core.base` in new code when a focused module exists. No wildcard imports, no new circular imports, no new `__getattr__` shortcuts.
- Do not add import-time side effects (threads, network, files, logging setup).
- Compatibility facades keep an explicit export list; do not remove an "unused" import from one before every user and test seam (`tests/main_patch.py`) is migrated.

## Code
- Public and cross-module functions have type annotations; keep `Any` at external boundaries. Every `noqa` and `type: ignore` is narrow and explains why; no file-wide suppressions in new code.
- Catch the narrowest exception. Chain with `raise ... from exc`. A broad `except Exception` is only for a deliberate fault boundary and must call `suppressed.note()` (`core.system.suppressed`), log, or return a typed failure; never a bare `pass` (`tests/test_no_silent_handlers.py` enforces it).
- Widgets only on the GUI thread; never block it on I/O, processes or joins. Every worker has an owner, a cancel path and a timeout. No lock held across network, disk or subprocess waits.
- Network: through the central policy, TLS verification on, timeouts and size limits, redirects revalidated, no credentials to other hosts. Subprocesses use argument lists, never a shell string.
- No secrets, tokens, cookies or full URLs with credentials in logs, tests, docs or error text.

## Dependencies
- No new or replaced library without a research note and the owner's approval (`docs/DEPENDENCIES.md`). Runtime dependencies must not contain test or lint tools; those go in the `dev` group. Update `uv.lock` (keep `revision = 5`) and `docs/THIRD_PARTY.md` (edit by hand; do not run `tools/third_party.py` blindly).
- Do not edit CI, `pyproject.toml` or `uv.lock` unless the task says so.

## Tests
- Offline and deterministic: local servers, fake executables, controlled clocks. Cover failure, cancellation, timeouts and partial writes as well as success.
- Docs, API table and links are checked by tests (`test_docs_links.py`, `test_api_docs.py`); keep them true.
