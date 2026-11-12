# 02 — Module classification

| Module | Classification | Lines | QtWidgets | Signals | Bg work | Persists |
|---|---|---|---|---|---|---|
| `ui.audio_processing_dialog` | Mixed UI/backend | 556 | yes | 2 | 1 |  |
| `ui.dialogs` | Mixed UI/backend | 3,050 | yes | 4 | 5 |  |
| `ui.history_widget` | Mixed UI/backend | 1,416 | yes | 3 | 2 | yes |
| `ui.library_dialogs` | Mixed UI/backend | 411 | yes | 3 | 1 |  |
| `ui.main` | Mixed UI/backend | 8,696 | yes | 0 | 5 | yes |
| `ui.media_tools_dialog` | Mixed UI/backend | 779 | yes | 0 | 6 |  |
| `ui.onboarding` | Mixed UI/backend | 399 | yes | 0 | 0 | yes |
| `ui.options_panel` | Mixed UI/backend | 1,786 | yes | 4 | 1 |  |
| `ui.playlist_page` | Mixed UI/backend | 928 | yes | 2 | 1 |  |
| `ui.queue_widget` | Mixed UI/backend | 2,309 | yes | 8 | 0 |  |
| `ui.ui_screenshot` | Mixed UI/backend | 116 | yes | 0 | 0 | yes |
| `ui.update_checker` | Mixed UI/backend | 688 | yes | 0 | 5 |  |
| `ui.video_processing_dialog` | Mixed UI/backend | 919 | yes | 2 | 2 |  |
| `core.audio_processing` | Pure backend | 1,152 | no | 0 | 2 |  |
| `core.bandwidth_schedule` | Pure backend | 172 | no | 0 | 0 |  |
| `core.cli` | Pure backend | 113 | no | 0 | 0 |  |
| `core.command_search` | Pure backend | 86 | no | 0 | 0 |  |
| `core.comprehensive_export` | Pure backend | 203 | no | 0 | 0 |  |
| `core.constants` | Pure backend | 1,027 | no | 0 | 0 | yes |
| `core.design_tokens` | Pure backend | 116 | no | 0 | 0 |  |
| `core.download_job` | Pure backend | 59 | no | 0 | 0 |  |
| `core.download_service` | Pure backend | 316 | no | 0 | 0 |  |
| `core.dynamic_color` | Pure backend | 237 | no | 0 | 0 |  |
| `core.error_actions` | Pure backend | 72 | no | 0 | 0 |  |
| `core.error_display` | Pure backend | 100 | no | 0 | 0 |  |
| `core.events` | Pure backend | 38 | no | 0 | 0 |  |
| `core.filename_preview` | Pure backend | 98 | no | 0 | 0 |  |
| `core.format_choice` | Pure backend | 171 | no | 0 | 0 |  |
| `core.group_tracker` | Pure backend | 152 | no | 0 | 0 |  |
| `core.i18n` | Pure backend | 21 | no | 0 | 0 |  |
| `core.job_files` | Pure backend | 118 | no | 0 | 0 |  |
| `core.library` | Pure backend | 495 | no | 0 | 0 | yes |
| `core.library_thumbs` | Pure backend | 114 | no | 0 | 0 |  |
| `core.media_duplicates` | Pure backend | 287 | no | 0 | 0 |  |
| `core.media_metadata` | Pure backend | 172 | no | 0 | 0 |  |
| `core.media_probe` | Pure backend | 328 | no | 0 | 0 |  |
| `core.media_verify` | Pure backend | 449 | no | 0 | 0 |  |
| `core.output_paths` | Pure backend | 26 | no | 0 | 0 |  |
| `core.persistence` | Pure backend | 1,691 | no | 0 | 0 | yes |
| `core.playlist_selection` | Pure backend | 419 | no | 0 | 0 |  |
| `core.post_rules` | Pure backend | 302 | no | 0 | 0 |  |
| `core.queue_manager` | Pure backend | 3,743 | no | 0 | 4 | yes |
| `core.queue_report` | Pure backend | 153 | no | 0 | 0 | yes |
| `core.raw_options` | Pure backend | 252 | no | 0 | 0 |  |
| `core.scheduler` | Pure backend | 14 | no | 0 | 0 |  |
| `core.site_profiles` | Pure backend | 137 | no | 0 | 0 | yes |
| `core.stats_analytics` | Pure backend | 335 | no | 0 | 0 |  |
| `core.subscriptions` | Pure backend | 274 | no | 0 | 0 | yes |
| `core.timer` | Pure backend | 107 | no | 0 | 2 |  |
| `core.url_ops` | Pure backend | 85 | no | 0 | 0 |  |
| `core.utils` | Pure backend | 4,315 | no | 0 | 0 |  |
| `core.video_processing` | Pure backend | 1,274 | no | 0 | 0 |  |
| `core.workers` | Pure backend | 640 | no | 0 | 4 |  |
| `ui.theme` | Pure backend | 1,031 | no | 0 | 0 |  |
| `ui.qt_bridge` | Shared infrastructure (Qt, no widgets) | 93 | no | 17 | 1 |  |
| `core.diagnostics_bundle` | Shared infrastructure (Qt-aware core) | 164 | no | 0 | 0 |  |
| `ui.accessibility` | UI presentation | 186 | no | 0 | 0 |  |
| `ui.advanced_options_dialog` | UI presentation | 75 | yes | 1 | 0 |  |
| `ui.appearance` | UI presentation | 598 | yes | 0 | 0 |  |
| `ui.browser_login` | UI presentation | 444 | yes | 0 | 0 |  |
| `ui.card_nav` | UI presentation | 34 | no | 0 | 0 |  |
| `ui.command_palette` | UI presentation | 249 | yes | 0 | 0 |  |
| `ui.fonts` | UI presentation | 78 | no | 0 | 0 |  |
| `ui.format_dialog` | UI presentation | 350 | yes | 0 | 0 |  |
| `ui.history_card` | UI presentation | 266 | yes | 5 | 0 |  |
| `ui.i18n_qt` | UI presentation | 11 | no | 0 | 0 |  |
| `ui.icons` | UI presentation | 740 | yes | 0 | 0 |  |
| `ui.kit_base` | UI presentation | 245 | yes | 0 | 0 |  |
| `ui.kit_widgets` | UI presentation | 966 | yes | 5 | 0 |  |
| `ui.link_card` | UI presentation | 422 | yes | 4 | 0 |  |
| `ui.link_info_dialog` | UI presentation | 425 | yes | 0 | 0 |  |
| `ui.motion` | UI presentation | 130 | no | 0 | 0 |  |
| `ui.post_rules_dialog` | UI presentation | 264 | yes | 0 | 0 |  |
| `ui.sidebar_nav` | UI presentation | 283 | yes | 0 | 0 |  |
| `ui.simple_panel` | UI presentation | 168 | yes | 2 | 0 |  |
| `ui.stats_charts` | UI presentation | 610 | yes | 0 | 0 |  |
| `ui.stats_dashboard` | UI presentation | 377 | yes | 0 | 0 |  |
| `ui.status_widgets` | UI presentation | 212 | yes | 0 | 0 |  |
| `ui.subscriptions_dialog` | UI presentation | 266 | yes | 2 | 0 |  |
| `ui.surfaces` | UI presentation | 497 | yes | 1 | 0 |  |
| `ui.ui_gallery` | UI presentation | 255 | yes | 0 | 0 |  |
| `ui.ui_kit` | UI presentation | 449 | yes | 4 | 0 |  |
| `ui.url_drop_text_edit` | UI presentation | 126 | yes | 1 | 0 |  |
| `ui.video_tab` | UI presentation | 459 | yes | 1 | 0 |  |
