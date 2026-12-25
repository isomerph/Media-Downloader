"""Controller for the part of the window that was `FallbacksMixin`."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QMessageBox,
)

from core.base import (
    tr,
)


class FallbacksController:
    """Moved out of the window mixin of the same name; the window forwards to it."""

    def __init__(self, window):
        self._w = window

    def _check_format_fallbacks(self) -> bool:
        """Item 2: before enqueue, verify each tab's *exact* format
        request is still present in its check_result. Show a dialog
        offering the closest available format when it isn't, and let
        the user pick "use closest", "skip this link", or "cancel
        the whole batch". Returns False only when the user cancels
        the batch entirely.

        Silently changing a requested format is what this is
        avoiding: the current post-download ``format_warning`` in
        ``_complete_download`` detects the mismatch *after* the file
        lands, which means the user waited for a download at the
        wrong quality and only learned about it afterwards. Detecting
        it here — while the check_result is still fresh and the user
        can act on it — is strictly better.

        Only exact-format requests are checked (``format_id`` or a
        selector whose video side is a specific ``format_id``). Simple
        mode's filter-based selectors fall back by design and are
        excluded: their "best matching" is the whole point."""
        from core.downloads.completion import _requested_video_format_id

        to_skip: set = set()
        for url, tab in list(self._w.video_tabs.items()):
            result = tab.check_result
            if not result or not result.get("valid"):
                continue
            selector = tab.preset_format_selector or ""
            wanted_id = _requested_video_format_id(selector)
            if not wanted_id:
                continue
            formats = result.get("formats") or []
            if not formats:
                continue
            if any(str(f.get("format_id")) == wanted_id for f in formats):
                continue  # exact match present - nothing to do

            # The exact format is gone. Find the closest substitute:
            # prefer same-codec same-height, then same-height any-codec,
            # then nearest height.
            def height_of(fmt):
                try:
                    return int(fmt.get("height") or 0)
                except (TypeError, ValueError):
                    return 0

            wanted_height = None
            wanted_codec_prefix = None
            # The wanted format_id isn't in formats anymore, so we
            # can't read its height from the result - it was removed
            # upstream. Best we can do is read it from the tab's
            # last-remembered video_format_map key (if the user
            # picked via Advanced mode) or fall back to nothing.
            vfm = tab.video_format_map or {}
            for _label, info in vfm.items():
                if str(info.get("format_id")) == wanted_id:
                    wanted_height = info.get("height")
                    vcodec_raw = str(info.get("vcodec") or "").lower()
                    for prefix in ("avc1", "hvc1", "hev1", "vp9", "av01"):
                        if vcodec_raw.startswith(prefix):
                            wanted_codec_prefix = prefix
                            break
                    break

            candidates = [f for f in formats if height_of(f) > 0]
            if not candidates:
                # No usable substitute at all - skip this link.
                to_skip.add(url)
                continue

            def sort_key(f, wanted_height=wanted_height, wanted_codec_prefix=wanted_codec_prefix):
                h = height_of(f)
                same_h = 0 if (wanted_height and h == wanted_height) else 1
                if wanted_height:
                    h_dist = abs(h - int(wanted_height))
                else:
                    h_dist = -h  # prefer highest if wanted_height unknown
                same_codec = 0
                if wanted_codec_prefix:
                    vc = str(f.get("vcodec") or "").lower()
                    same_codec = 0 if vc.startswith(wanted_codec_prefix) else 1
                return (same_h, h_dist, same_codec)

            best = min(candidates, key=sort_key)
            best_id = str(best.get("format_id") or "")
            best_label = ""
            for name, info in vfm.items():
                if str(info.get("format_id")) == best_id:
                    best_label = name
                    break
            if not best_label:
                h = height_of(best)
                best_label = f"{h}p" if h else best_id

            box = QMessageBox(self._w)
            box.setTextFormat(Qt.PlainText)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(tr("Requested format unavailable", "MainWindow"))
            box.setText(
                tr(
                    "This link's format {wanted} is no longer offered by "
                    "the source. The closest available format is {label}.",
                    "MainWindow",
                ).format(wanted=wanted_id, label=best_label)
            )
            use_btn = box.addButton(
                tr("Use closest format", "MainWindow"),
                QMessageBox.AcceptRole,
            )
            box.addButton(
                tr("Skip this link", "MainWindow"),
                QMessageBox.RejectRole,
            )
            cancel_btn = box.addButton(
                tr("Cancel batch", "MainWindow"),
                QMessageBox.DestructiveRole,
            )
            box.setDefaultButton(use_btn)
            box.exec()
            clicked = box.clickedButton()
            # L1: same Esc-handling fix as _check_filter_fallbacks.
            if clicked is None or clicked is cancel_btn:
                return False
            if clicked is use_btn:
                tab.apply_preset_format_selector(best_id)
                self._w.log(f"Format fallback: {url} - substituted {best_id} for missing {wanted_id}.")
                self._w._refresh_card_for_url(url)
            else:
                to_skip.add(url)

        for url in to_skip:
            self._w.log(f"Skipped {url}: requested format unavailable.")
            self._w._remove_video_tab(url)
        if to_skip:
            # N6: also take the link out of the URL box, or the next scan
            # adds it straight back.
            kept = [
                line
                for line in self._w.url_text.toPlainText().splitlines()
                if line.strip() not in to_skip and not (set(self._w._extract_url_candidates(line)) & to_skip)
            ]
            self._w.url_text.setPlainText("\n".join(kept))
        return True

    def _check_filter_fallbacks(self) -> bool:
        """Return False if the user cancels the batch.

        The exact-format prompt in `_check_format_fallbacks` fires only
        when a concrete `format_id` is missing. Simple-mode filters
        (fps / vcodec / acodec) use yt-dlp's `<=?` and `^=` clauses,
        which *fall back silently* when nothing matches. This prompts
        before enqueue so the user sees the mismatch while still able
        to change it - not after a file lands at a different quality.

        Skips:
          * non-video tabs,
          * tabs whose `_filters_active` is False (Advanced mode or
            audio - the friendly combos aren't consulted),
          * tabs with a `preset_format_selector` set - the override
            wins over filters, so a filter mismatch has no effect.
        """
        from core.utils import (
            available_acodec_labels,
            available_fps_values,
            available_vcodec_labels,
        )

        to_skip: set = set()
        for url, tab in list(self._w.video_tabs.items()):
            result = tab.check_result
            if not result or not result.get("valid"):
                continue
            if not tab.has_friendly_filters():
                continue
            if tab.preset_format_selector:
                continue
            fps, vcodec, acodec = tab.friendly_filters()
            if not any((fps, vcodec, acodec)):
                continue
            formats = result.get("formats") or []
            if not formats:
                continue

            mismatches = []
            if fps and fps not in available_fps_values(formats):
                mismatches.append((tr("FPS", "MainWindow"), str(fps)))
            if vcodec and vcodec not in available_vcodec_labels(formats):
                mismatches.append((tr("Video codec", "MainWindow"), vcodec))
            if acodec and acodec not in available_acodec_labels(formats):
                mismatches.append((tr("Audio codec", "MainWindow"), acodec))
            if not mismatches:
                continue

            labels = ", ".join(f"{label}={value}" for label, value in mismatches)
            box = QMessageBox(self._w)
            box.setTextFormat(Qt.PlainText)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(tr("Requested filter not available", "MainWindow"))
            box.setText(
                tr(
                    "This link doesn't offer any format matching the "
                    "selected filter(s): {filters}.\n\n"
                    "yt-dlp would fall back to the best available format, "
                    "which may not be what you picked.",
                    "MainWindow",
                ).format(filters=labels)
            )
            relax_btn = box.addButton(
                tr("Relax filters for this link", "MainWindow"),
                QMessageBox.AcceptRole,
            )
            box.addButton(
                tr("Skip this link", "MainWindow"),
                QMessageBox.RejectRole,
            )
            cancel_btn = box.addButton(
                tr("Cancel batch", "MainWindow"),
                QMessageBox.DestructiveRole,
            )
            box.setDefaultButton(relax_btn)
            box.exec()
            clicked = box.clickedButton()
            # L1: pressing Esc or closing the dialog returns None from
            # clickedButton(). Without the None check that fell into the
            # "Skip this link" branch below, silently dropping the user's
            # link on what they might have intended as "get me out of
            # here". Treat any non-explicit click as Cancel batch - the
            # user gets another chance to fix the filters.
            if clicked is None or clicked is cancel_btn:
                return False
            if clicked is relax_btn:
                any_label = tr("Any", "VideoTab")
                for label, _value in mismatches:
                    combo = {
                        tr("FPS", "MainWindow"): tab.fps_combo,
                        tr("Video codec", "MainWindow"): tab.vcodec_combo,
                        tr("Audio codec", "MainWindow"): tab.acodec_combo,
                    }[label]
                    combo.blockSignals(True)
                    combo.setCurrentText(any_label)
                    combo.blockSignals(False)
                tab.update_size_estimate(
                    self._w.options_panel.media_type(),
                    self._w.options_panel.advanced_formats(),
                )
                self._w._refresh_card_for_url(url)
                self._w._check_user_constraints_after_check(url, result)
                self._w.log(f"Filter fallback: {url} - relaxed {labels}")
            else:
                to_skip.add(url)

        for url in to_skip:
            self._w.log(f"Skipped {url}: requested filters unavailable.")
            self._w._remove_video_tab(url)
        if to_skip:
            # Same as the format-fallback skip: drop the line too, or the
            # next scan adds the link straight back.
            kept = [
                line
                for line in self._w.url_text.toPlainText().splitlines()
                if line.strip() not in to_skip and not (set(self._w._extract_url_candidates(line)) & to_skip)
            ]
            self._w.url_text.setPlainText("\n".join(kept))
        return True
