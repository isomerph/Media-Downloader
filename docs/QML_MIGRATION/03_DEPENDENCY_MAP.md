# 03 — Dependency map

## Most depended-on modules

| Module | Imported by |
|---|---|
| `core.utils` | 36 |
| `core.i18n` | 34 |
| `core.constants` | 24 |
| `core.persistence` | 14 |
| `ui.ui_kit` | 14 |
| `ui.kit_base` | 9 |
| `ui.qt_bridge` | 9 |
| `ui.motion` | 7 |
| `core.design_tokens` | 6 |
| `core.workers` | 6 |
| `ui.icons` | 6 |
| `ui.kit_widgets` | 6 |
| `ui.surfaces` | 5 |
| `core.error_display` | 4 |
| `core.media_probe` | 4 |

## Import cycles

None found among local modules.

## Does core depend on the UI?

No: nothing under `src/core` imports `src/ui`.

## Full local import list

- `core.audio_processing` → `core.utils`
- `core.comprehensive_export` → `core.constants`, `core.persistence`, `core.site_profiles`
- `core.diagnostics_bundle` → `core.constants`, `core.persistence`, `core.utils`
- `core.download_service` → `core.constants`, `core.persistence`, `core.utils`
- `core.error_actions` → `core.utils`
- `core.error_display` → `core.constants`, `core.i18n`
- `core.format_choice` → `core.utils`
- `core.job_files` → `core.persistence`
- `core.library` → `core.media_verify`
- `core.library_thumbs` → `core.constants`, `core.media_probe`, `core.utils`
- `core.media_duplicates` → `core.i18n`, `core.utils`
- `core.media_metadata` → `core.i18n`, `core.utils`
- `core.media_probe` → `core.i18n`, `core.utils`
- `core.media_verify` → `core.constants`, `core.i18n`, `core.media_duplicates`, `core.media_probe`, `core.queue_report`, `core.utils`
- `core.persistence` → `core.bandwidth_schedule`, `core.constants`, `core.post_rules`, `core.utils`
- `core.playlist_selection` → `core.i18n`, `core.utils`
- `core.post_rules` → `core.audio_processing`, `core.media_probe`, `core.utils`
- `core.queue_manager` → `core.constants`, `core.error_actions`, `core.events`, `core.group_tracker`, `core.i18n`, `core.media_verify`, `core.persistence`, `core.post_rules`, `core.scheduler`, `core.timer`, `core.utils`, `core.workers`
- `core.site_profiles` → `core.constants`, `core.persistence`
- `core.subscriptions` → `core.constants`, `core.persistence`, `core.utils`
- `core.timer` → `core.scheduler`
- `core.url_ops` → `core.utils`
- `core.utils` → `core.constants`
- `core.video_processing` → `core.audio_processing`, `core.utils`
- `core.workers` → `core.events`, `core.scheduler`, `core.utils`
- `ui.advanced_options_dialog` → `core.i18n`, `ui.options_panel`
- `ui.appearance` → `core.constants`, `core.design_tokens`, `core.i18n`, `ui.kit_base`, `ui.kit_widgets`, `ui.motion`, `ui.surfaces`
- `ui.audio_processing_dialog` → `core.audio_processing`, `core.i18n`, `core.output_paths`
- `ui.browser_login` → `core.constants`, `core.i18n`, `core.persistence`, `core.utils`, `ui.ui_kit`
- `ui.command_palette` → `core.i18n`, `ui.icons`, `ui.kit_base`, `ui.kit_widgets`, `ui.surfaces`
- `ui.dialogs` → `core.bandwidth_schedule`, `core.constants`, `core.i18n`, `core.persistence`, `core.site_profiles`, `core.utils`, `ui.qt_bridge`, `ui.ui_kit`
- `ui.fonts` → `core.constants`
- `ui.format_dialog` → `core.constants`, `core.i18n`, `core.utils`, `ui.dialogs`
- `ui.history_card` → `core.i18n`, `core.library`, `core.utils`, `ui.ui_kit`
- `ui.history_widget` → `core.constants`, `core.error_display`, `core.i18n`, `core.media_verify`, `core.persistence`, `core.queue_report`, `core.utils`, `core.workers`, `ui.history_card`, `ui.library_dialogs`, `ui.qt_bridge`, `ui.ui_kit`
- `ui.kit_base` → `core.design_tokens`, `ui.motion`, `ui.ui_kit`
- `ui.kit_widgets` → `core.design_tokens`, `ui.icons`, `ui.kit_base`, `ui.motion`, `ui.ui_kit`
- `ui.library_dialogs` → `core.i18n`, `core.utils`, `core.workers`, `ui.qt_bridge`
- `ui.link_card` → `core.error_actions`, `core.error_display`, `core.i18n`, `core.utils`, `ui.card_nav`, `ui.motion`
- `ui.link_info_dialog` → `core.i18n`, `core.utils`
- `ui.main` → `core.bandwidth_schedule`, `core.cli`, `core.comprehensive_export`, `core.constants`, `core.diagnostics_bundle`, `core.download_job`, `core.download_service`, `core.i18n`, `core.job_files`, `core.media_verify`, `core.persistence`, `core.queue_manager`, `core.queue_report`, `core.site_profiles`, `core.subscriptions`, `core.url_ops`, `core.utils`, `core.workers`, `ui.advanced_options_dialog`, `ui.appearance`, `ui.audio_processing_dialog`, `ui.browser_login`, `ui.command_palette`, `ui.dialogs`, `ui.format_dialog`, `ui.history_widget`, `ui.icons`, `ui.kit_base`, `ui.link_card`, `ui.link_info_dialog`, `ui.media_tools_dialog`, `ui.onboarding`, `ui.options_panel`, `ui.playlist_page`, `ui.post_rules_dialog`, `ui.qt_bridge`, `ui.queue_widget`, `ui.sidebar_nav`, `ui.simple_panel`, `ui.stats_dashboard`, `ui.subscriptions_dialog`, `ui.surfaces`, `ui.theme`, `ui.ui_kit`, `ui.update_checker`, `ui.url_drop_text_edit`, `ui.video_processing_dialog`, `ui.video_tab`
- `ui.media_tools_dialog` → `core.i18n`, `core.media_duplicates`, `core.media_metadata`, `core.media_probe`, `core.utils`, `core.workers`, `ui.qt_bridge`
- `ui.motion` → `core.design_tokens`, `ui.accessibility`
- `ui.onboarding` → `core.constants`, `core.i18n`, `core.utils`
- `ui.options_panel` → `core.constants`, `core.filename_preview`, `core.i18n`, `core.persistence`, `core.utils`, `ui.browser_login`, `ui.dialogs`, `ui.qt_bridge`
- `ui.playlist_page` → `core.i18n`, `core.utils`, `ui.kit_base`, `ui.kit_widgets`, `ui.qt_bridge`, `ui.surfaces`, `ui.ui_kit`
- `ui.post_rules_dialog` → `core.i18n`, `core.post_rules`
- `ui.qt_bridge` → `core.queue_manager`, `core.scheduler`
- `ui.queue_widget` → `core.constants`, `core.error_actions`, `core.error_display`, `core.i18n`, `core.persistence`, `core.queue_manager`, `core.utils`, `ui.card_nav`, `ui.status_widgets`, `ui.theme`, `ui.ui_kit`
- `ui.sidebar_nav` → `ui.kit_base`, `ui.motion`
- `ui.simple_panel` → `core.i18n`, `ui.kit_widgets`, `ui.ui_kit`
- `ui.stats_charts` → `core.i18n`, `core.stats_analytics`, `ui.ui_kit`
- `ui.stats_dashboard` → `core.i18n`, `core.persistence`, `core.stats_analytics`, `core.utils`, `ui.stats_charts`, `ui.status_widgets`, `ui.ui_kit`
- `ui.status_widgets` → `ui.kit_base`, `ui.kit_widgets`, `ui.motion`
- `ui.subscriptions_dialog` → `core.i18n`, `core.subscriptions`
- `ui.surfaces` → `core.design_tokens`, `ui.icons`, `ui.kit_base`, `ui.motion`, `ui.ui_kit`
- `ui.theme` → `core.constants`, `core.design_tokens`, `ui.fonts`
- `ui.ui_gallery` → `ui.icons`, `ui.kit_base`, `ui.kit_widgets`, `ui.sidebar_nav`, `ui.surfaces`, `ui.theme`, `ui.ui_kit`
- `ui.ui_kit` → `core.constants`, `core.i18n`, `ui.accessibility`, `ui.icons`, `ui.theme`
- `ui.ui_screenshot` → `ui.main`
- `ui.update_checker` → `core.constants`, `core.i18n`, `core.utils`, `ui.qt_bridge`
- `ui.url_drop_text_edit` → `core.utils`
- `ui.video_processing_dialog` → `core.i18n`, `core.output_paths`, `core.video_processing`, `core.workers`, `ui.qt_bridge`
- `ui.video_tab` → `core.error_display`, `core.i18n`, `core.utils`, `ui.dialogs`
