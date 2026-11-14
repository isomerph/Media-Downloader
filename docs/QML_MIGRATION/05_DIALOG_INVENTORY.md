# Dialog, setting and popup inventory (Phase 7)

Every classic dialog and where it stands in the QML interface. "Engine" means it runs on the shared editor
dialog (`application/editors.py` + `EditorDialog.qml`), which keeps the classic dialog's validation messages.

| Classic dialog | Status | Where in QML |
|---|---|---|
| Settings (all ~100 scalar settings, every checkbox/combo/spin) | Done | Settings page, generated from `SettingsService.SPECS`; search, advanced filter, dependent rows, reset |
| Advanced download options | Done | Same registry (advanced rows) |
| Bandwidth schedule (time + per-site) | Done | Engine: `bandwidth` |
| Site profiles | Done | Engine: `site_profiles` |
| Subtitle languages | Done | Engine: `subtitle_languages` |
| URL allowlist / blocklist | Done | Engine: `url_rules` |
| Ignored links | Done | Engine: `ignored_links` |
| Cookie profiles (+ edit) | Done | Engine: `cookie_profiles` |
| Download profiles | Done | Engine: `download_profiles` |
| After-download rules | Done | Engine: `post_rules` |
| Message boxes / input prompts (QMessageBox, QInputDialog) | Done | `DialogBridge` + `MessageHost.qml` |
| Playlist download picker | Done | Analyze card |
| Storage dashboard, folder integrity, subscriptions (basic) | Done | Tools page |
| Statistics dashboard | Todo | |
| Dependency dialog | Todo | |
| Supported sites | Todo | |
| Search sites | Todo | |
| URL preview, link info | Todo | |
| Format explorer, format dialog (advanced format picker) | Todo | |
| Storage cleanup wizard | Todo | |
| Verification history | Todo | |
| Preview dialog | Todo | |
| Thumbnail embed choice | Todo | |
| Media tools (file picker, duplicate files, metadata editor) | Todo | |
| Video processing, audio processing | Todo | |
| First-run wizard, What's new | Todo | |
| Browser login (needs QtWebEngine) | Todo | |
| Expressive dialog (generic wrapper) | Replaced | `AppDialog` / `MessageHost` |
