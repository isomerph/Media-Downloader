"""
A QPlainTextEdit that accepts dropped URLs - dragging a link from a
browser tab, a bookmark, or a selection of plain text/URLs - and
inserts each one on its own line. Qt's drag-and-drop needs no optional
dependency (unlike the old app's tkinterdnd2), so this "just works" in
any PySide6 install.
"""

from pathlib import Path
from typing import List

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPlainTextEdit
from utils import extract_urls_from_text, normalize_url, validate_url


def _extract_urls_from_mime(mime) -> List[str]:
    urls: List[str] = []
    if mime.hasUrls():
        for qurl in mime.urls():
            if qurl.isLocalFile() and Path(qurl.toLocalFile()).suffix.lower() == ".txt":
                try:
                    text = Path(qurl.toLocalFile()).read_text(encoding="utf-8-sig", errors="ignore")
                except OSError:
                    continue
                urls.extend(extract_urls_from_text(text))
                for line in text.splitlines():
                    candidate = line.strip()
                    if validate_url(candidate)[0]:
                        urls.append(validate_url(candidate)[1])
                continue
            text = qurl.toString()
            if text:
                urls.append(text)
    if mime.hasText():
        extracted = extract_urls_from_text(mime.text())
        urls.extend(extracted)
        if not extracted:
            urls.extend(
                validate_url(line.strip())[1]
                for line in mime.text().splitlines()
                if validate_url(line.strip())[0]
            )

    # M19: normalize and validate each candidate, then keep the
    # *validated* form (which has trailing sentence punctuation
    # stripped and a scheme added) rather than the raw input. This
    # matches what main._extract_url_candidates already does for URLs
    # typed into the box, so a URL pasted via drag-and-drop ends up
    # in the same shape as one typed by hand.
    unique = []
    seen = set()
    for url in urls:
        ok, checked = validate_url(url)
        if not ok:
            continue
        key = normalize_url(checked)
        if key and key not in seen:
            seen.add(key)
            unique.append(checked)
    return unique


class UrlDropTextEdit(QPlainTextEdit):
    urls_dropped = Signal(list)  # emitted with the list[str] of dropped lines, after insertion

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        urls = _extract_urls_from_mime(event.mimeData())
        if not urls:
            super().dropEvent(event)
            return
        event.acceptProposedAction()

        existing = self.toPlainText()
        existing_lines = set(existing.splitlines())
        new_lines = [u for u in urls if u not in existing_lines]
        if new_lines:
            joined = "\n".join(new_lines)
            self.setPlainText((existing + "\n" + joined) if existing.strip() else joined)
        self.urls_dropped.emit(urls)