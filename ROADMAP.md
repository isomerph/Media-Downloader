# Roadmap

The one plan for Media Downloader Ultra. It replaces `FEATURE_PLAN.md`, `UPGRADE_PLAN.md`, `UX_PLAN.md`,
`IMPROVEMENT_PLAN.md` and the old roadmap table (all still in git history). Items are ranked: do the top first.
Update this file when an item changes status. Tags: **(you)** needs the owner, **(win)** needs a real Windows or macOS
machine, **(decide)** needs a decision first (see the end).

## Done so far (short)

- Maintainability: `base.py` split (`subscriptions.py`, `site_profiles.py`); `torrents.py` and `options_panel.py` split
  into page, dialogs, widgets, values and settings I/O; one `unique_path`; typed `QueueItem` for the queue manager;
  Ruff `I`/`UP`/`S` on; code formatted with `ruff format`.
- Security passes 1–4: folder and path checks, Basic auth only over https, archive pre-checks and caps, proxy for RSS,
  `.torrent` and FTP probing, SSRF check on redirects, DPAPI prototypes and token ACL, short-lived pairing tokens,
  shutdown, thumbnails, `open_db`, and the rest of the review's Phase 2.
- Structure: `core/` and `ui/` are packages; `kit.py`, `utils.py`, `services.py`, `tools.py`, `panels.py` are facades;
  `QueueManager` split by composition; controllers started.
- Engines: BitTorrent (libtorrent, stages 1–3), FTP/FTPS, headless core, `serve` and `cli`, web console, LAN pairing.
- UX parts U1–U17: queue, torrents, history, settings, download page, tools cards, link-card chips, contrast and
  accessibility checks, finish toasts, pseudo-locale, error fixes, shortcuts editor, history paging, phone web console,
  screenshot baselines, help topics. Details in `Changelog.md` and `docs/ACCESSIBILITY.md`.

## P0. Release and trust (do first)

1. **Merge PR #18 and tag `v0.1.1`** (you). Later work stacks on it.
2. **Check CI on macOS and Windows** for the newest commits; fix anything red.
3. **Explain the `test_audit_fixes` crash.** One intermittent segfault, not reproduced. A flaky gate hides real failures.
4. **Signed update manifests and release signing** (you). Ed25519 signature over a release manifest, public key in the
   app, offline signing key, release workflow. Today the checksum comes from the same release as the file.
5. **Windows pass** (win): Mica/acrylic, title bar, 125–200% DPI, token file ACL, behaviour of everything verified only
   on Linux so far.
6. **Security leftovers:**
   - SSRF check at connect time (DNS-rebinding pinning) for the grabber and yt-dlp, and the initial host.
   - TLS for LAN pairing (the dialog already warns the link is not encrypted).
   - API request rate limiting.
   - RAR password still passed with `-p` (7-Zip is fixed).
   - Wrong-password retries.
   - OS keyring for saved logins on macOS/Linux (decide how migration and export work).

## P1. Prove what is already built

7. **Accessibility testing** (win): NVDA and Narrator, 200% text, Windows high contrast, a focus-order walk, dedicated
   tests for status glyphs and reduced motion. Also: Settings needs a horizontal scroll at 700 px.
8. **Performance measurements:** queue of 2,000 items, history of 50,000 rows; then card virtualisation or update
   throttling only if the numbers say so.
9. **Docker image built and tested in CI**, plus systemd and service docs. Dockerfile and compose exist but the image
   has never been built.
10. **Web console on a real phone** at 360 px.
11. **Screenshot gate:** decide whether it blocks (E4); baselines are Linux-font specific.

## P2. UX gaps (user-visible polish)

12. Undo for cancel (a cancelled item stays in the list).
13. "Reset this group" in Settings (needs controls that write on change, not on close).
14. Download page: "try as file download" fix for failed links; torrent links without their own button.
15. Inline warnings instead of a chain of dialogs before queuing.
16. Quick download on a link card; group-level controls in the queue; "Process / Edit" from History; non-modal
    processing dialogs. (Check which already exist before starting.)
17. Look: motion pass; dialogs and the first-run tour in card style; check the other colour presets by eye.
18. "?" help on every advanced-only control.
19. i18n groundwork: sentences built from joined pieces, locale-aware dates, sizes and numbers, RTL review.
20. UI gallery page in the screenshot set.

## P3. Features, by value for effort

21. **Browser extension:** send all open tabs, quality picker, Firefox build, store listings (`docs/STORE_LISTING.md`),
    capture while the app is closed. Also: `setTimeout` in the service worker, cancel after the native round trip.
22. **Web console:** history, torrent details, settings; live updates over SSE.
23. **CLI:** IDM-style switches, `mdu-cli doctor` / `--check`, JSON output.
24. **Per-download cookies and "refresh link"** for expired URLs.
25. **Torrent history rows and scan badge;** sequential mode and tracker list if missing.
26. **SHA-1/MD5** for Metalink and Digest logins.
27. **Per-download report:** why a link or file was blocked or flagged.
28. **Aggregate queue speed graph.**
29. **Per-device pairing management** and API rate/queue limits.
30. **Unified RSS feeds** for video and torrents.
31. **Background media-processing queue.**
32. **Hardware-encoder choice** (NVENC, Quick Sync, VAAPI) in presets and post rules, with software fallback.
33. **Batch with different logins** (pre-flight check).
34. **SFTP** (decide D1).
35. **Reproducible benchmarks.**

## P4. Large or decision-gated

36. Recursive and script-rendered site grabbing (decide D2).
37. Plugin interface (decide D3).
38. Cloud destinations.
39. Translation catalogues and a language selector (on hold, D4; U10 groundwork comes first).
40. SQL-backed history and statistics (measure first, item 8).

## P5. Maintainability (what is left)

41. Move the remaining 14 window mixins to controllers (4 done earlier, 3 more now: drop zone, completion,
    fallbacks). The recipe: a controller class holding `self._w`, and a thin forwarding mixin.
42. Split the settings groups out of `OptionsPanel._build` (about 830 lines); `torrents.py` page class is still
    about 1,200 lines.
43. Use `QueueItem` for the queue entries the UI and history code pass around (core queue manager is typed now).
44. Bots table: add `-W error` to the Windows test job and a coverage minimum. Both need a CI run to pick the
    values; branch protection is yours.

## Not planned

Mobile app, visual crop and trim editor, built-in torrent search. (`OPTIONS` returns 501 on purpose; HTTP and HTTPS
are treated as the same link for the duplicate warning on purpose.)

## Open decisions (defaults in use)

| ID | Question | Default |
|----|----------|---------|
| D1 | SFTP library | paramiko, optional |
| D2 | Site grabbing scope | depth only, no script rendering |
| D3 | Plugin model | in-process first |
| D4 | Translations | on hold |
| D5 | Docker | supported |
| E1 | UX decision 1 | yes |
| E2 | UX decision 2 | yes |
| E3 | Package name field | hide it, keep Private |
| E4 | Screenshot check in CI | informational only |
