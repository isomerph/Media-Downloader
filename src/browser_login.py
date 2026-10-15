"""
In-app login browser: lets the user log into a site inside the app and
saves the resulting session cookies as a reusable Cookie Profile (see
dialogs.CookieProfileEditDialog / CookieProfilesDialog).

Kept in its own module since QtWebEngine is a heavy optional dependency
(bundles Chromium) - importing it only when this dialog opens, rather
than at options_panel.py's import time, keeps the rest of the app
working even where QtWebEngine isn't installed.
"""

import time
import os
import uuid
from typing import Optional
from urllib.parse import urlparse

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QMessageBox, QComboBox, QWidget, QInputDialog,
)

from constants import BROWSER_LOGIN_COOKIES_DIR, BROWSER_LOGIN_QUICK_SITES
from utils import sanitize_filename, write_netscape_cookiefile
from persistence import load_cookie_profiles, save_cookie_profiles
from i18n import tr


def webengine_available() -> bool:
    """options_panel.py checks this before showing the 'Log in and save
    cookies...' button, so the app degrades gracefully (button hidden,
    no crash) if QtWebEngine isn't installed in this environment."""
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
        return True
    except ImportError:
        return False


def _qcookie_to_dict(qcookie) -> dict:
    """Converts a QNetworkCookie to the plain-dict shape
    write_netscape_cookiefile() expects."""
    expiry_dt = qcookie.expirationDate()
    if qcookie.isSessionCookie() or not expiry_dt.isValid():
        expiry = 0
    else:
        expiry = int(expiry_dt.toSecsSinceEpoch())
    return {
        "domain": qcookie.domain(),
        "path": qcookie.path() or "/",
        "secure": qcookie.isSecure(),
        "expiry": expiry,
        "name": bytes(qcookie.name()).decode("utf-8", errors="replace"),
        "value": bytes(qcookie.value()).decode("utf-8", errors="replace"),
    }


class LoginBrowserDialog(QDialog):
    """A minimal browser (address bar + quick-site picker + back/forward/
    reload) backed by its own isolated QWebEngineProfile, so cookies set
    here never mix with any other browser session on the machine. Cookies
    are accumulated via cookieStore().cookieAdded (QtWebEngine has no
    synchronous "give me everything" call); "Save as Cookie Profile"
    writes the accumulated set to a Netscape cookie file and registers
    it as a reusable profile.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Log In & Save Cookies", "LoginBrowser"))
        self.resize(900, 700)

        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWebEngineCore import QWebEngineProfile

        # An off-the-record profile: QWebEngineProfile(parent) with no
        # storage name keeps cookies and cache in memory only, and
        # discards them when the dialog (and this profile object) is
        # destroyed. Passing a name here - which is what the previous
        # code did, with a fresh "login-<hex>" on every open - silently
        # selects the *persistent* constructor instead, writing a new
        # profile directory under QStandardPaths::AppDataLocation on
        # every login session and leaving the resulting session cookies
        # on disk forever. Nothing in the UI ever cleaned those up.
        self._qt_profile = QWebEngineProfile(self)
        self._collected_cookies: dict = {}  # keyed by (domain,path,name) to naturally de-dupe updates

        # Tracks the current site's domain and how many cookies have
        # landed for it - a "you're probably logged in" heuristic (see
        # _maybe_flag_login_success). Never blocks Save either way.
        self._target_domain: Optional[str] = None
        self._target_domain_cookie_count = 0
        self._login_flagged = False

        self._qt_profile.cookieStore().cookieAdded.connect(self._on_cookie_added)

        layout = QVBoxLayout(self)

        top_row = QHBoxLayout()
        quick_sites_label = QLabel(tr("Quick sites:", "LoginBrowser"))
        top_row.addWidget(quick_sites_label)
        self.site_combo = QComboBox()
        self.site_combo.addItem("(choose a site)")
        self.site_combo.addItems(list(BROWSER_LOGIN_QUICK_SITES.keys()))
        self.site_combo.currentTextChanged.connect(self._on_quick_site_chosen)
        quick_sites_label.setBuddy(self.site_combo)
        top_row.addWidget(self.site_combo)
        top_row.addStretch(1)
        layout.addWidget(QWidget())  # spacer for layout stability across platforms
        layout.addLayout(top_row)

        nav_row = QHBoxLayout()
        back_btn = QPushButton("\u2190")
        back_btn.setFixedWidth(36)
        back_btn.setToolTip(tr("Back", "LoginBrowser"))
        back_btn.setAccessibleName(tr("Back", "LoginBrowser"))
        nav_row.addWidget(back_btn)
        fwd_btn = QPushButton("\u2192")
        fwd_btn.setFixedWidth(36)
        fwd_btn.setToolTip(tr("Forward", "LoginBrowser"))
        fwd_btn.setAccessibleName(tr("Forward", "LoginBrowser"))
        nav_row.addWidget(fwd_btn)
        reload_btn = QPushButton("\u21bb")
        reload_btn.setFixedWidth(36)
        reload_btn.setToolTip(tr("Reload", "LoginBrowser"))
        reload_btn.setAccessibleName(tr("Reload", "LoginBrowser"))
        nav_row.addWidget(reload_btn)
        self.address_edit = QLineEdit()
        self.address_edit.setPlaceholderText(tr("Enter a URL and press Enter, or pick a quick site above", "LoginBrowser"))
        self.address_edit.returnPressed.connect(self._navigate_to_address_bar)
        nav_row.addWidget(self.address_edit, 1)
        go_btn = QPushButton(tr("Go", "LoginBrowser"))
        go_btn.clicked.connect(self._navigate_to_address_bar)
        nav_row.addWidget(go_btn)
        layout.addLayout(nav_row)

        self.view = QWebEngineView()
        from PySide6.QtWebEngineCore import QWebEnginePage
        self.page = QWebEnginePage(self._qt_profile, self.view)
        self.view.setPage(self.page)
        self.view.urlChanged.connect(lambda url: self.address_edit.setText(url.toString()))
        self.view.urlChanged.connect(self._on_navigated)
        layout.addWidget(self.view, 1)

        back_btn.clicked.connect(self.view.back)
        fwd_btn.clicked.connect(self.view.forward)
        reload_btn.clicked.connect(self.view.reload)

        self.status_label = QLabel(tr("0 cookies captured so far. Log in normally, then click Save.", "LoginBrowser"))
        self.status_label.setProperty("role", "muted")
        layout.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton(tr("Close without saving", "LoginBrowser"))
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        self.save_btn = QPushButton(tr("Save as Cookie Profile...", "LoginBrowser"))
        self.save_btn.setProperty("variant", "accent")
        self.save_btn.clicked.connect(self._save_as_profile)
        btn_row.addWidget(self.save_btn)
        layout.addLayout(btn_row)

    def _on_quick_site_chosen(self, name: str) -> None:
        url = BROWSER_LOGIN_QUICK_SITES.get(name)
        if url:
            self._set_target_domain(url)
            self.view.setUrl(url)

    def _on_navigated(self, qurl) -> None:
        self._set_target_domain(qurl.toString())

    def _set_target_domain(self, url: str) -> None:
        host = (urlparse(url).netloc or "").split("@")[-1].split(":")[0].lower()
        # Track the registrable "site" (last two labels), not the exact
        # host - Google's login flow (for the YouTube quick-site)
        # redirects through accounts.google.com before landing back on
        # youtube.com, and should still count as the same target.
        site = ".".join(host.split(".")[-2:]) if host.count(".") >= 1 else host
        if site and site != self._target_domain:
            self._target_domain = site
            self._target_domain_cookie_count = 0
            self._login_flagged = False
            self._reset_status_style()

    def _navigate_to_address_bar(self) -> None:
        text = self.address_edit.text().strip()
        if not text:
            return
        if "://" not in text:
            text = "https://" + text
        self.view.setUrl(text)

    def _on_cookie_added(self, qcookie) -> None:
        cookie = _qcookie_to_dict(qcookie)
        key = (cookie["domain"], cookie["path"], cookie["name"])
        self._collected_cookies[key] = cookie

        domain = cookie["domain"].lstrip(".").lower()
        # Label-boundary suffix check, not a bare endswith.
        # "notyoutube.com".endswith("youtube.com") is True and would
        # have been counted as a cookie for the target - the same bug
        # class as the URL-host-rule matcher in utils. Requiring the
        # character before the suffix to be a dot (or the domain to be
        # an exact match) keeps "www.youtube.com" and "youtube.com"
        # both matching, while "notyoutube.com" doesn't.
        if self._target_domain and (
            domain == self._target_domain
            or domain.endswith("." + self._target_domain)
        ):
            self._target_domain_cookie_count += 1
        if not self._login_flagged:
            self.status_label.setText(
                f"{len(self._collected_cookies)} cookies captured so far. Log in normally, then click Save."
            )
        self._maybe_flag_login_success()

    def _maybe_flag_login_success(self) -> None:
        """Heuristic only: several cookies landing for the current site
        very likely means the user just logged in, so nudge them toward
        Save. Waits for more than one or two, since stray cookies
        (consent banners/analytics) can appear before any real login."""
        if self._login_flagged or self._target_domain_cookie_count < 3:
            return
        self._login_flagged = True
        self.status_label.setText(
            f"\u2713 Looks like you're logged in ({len(self._collected_cookies)} cookies captured). "
            "Click \u201cSave as Cookie Profile...\u201d when ready."
        )
        self.status_label.setStyleSheet("font-weight: 600; color: #146C2E;")
        self.save_btn.setStyleSheet(
            "QPushButton { border: 2px solid #146C2E; }"
        )

    def _reset_status_style(self) -> None:
        self.status_label.setStyleSheet("")
        self.save_btn.setStyleSheet("")

    def _save_as_profile(self) -> None:
        if not self._collected_cookies:
            QMessageBox.information(
                self, tr("No cookies yet", "LoginBrowser"),
                tr("No cookies have been captured yet - log into the site first, then save.", "LoginBrowser"),
            )
            return

        # A handful of stray cookies (analytics/consent banners) can
        # accumulate without a real login - confirm before saving that
        # as a "profile".
        if len(self._collected_cookies) < 3:
            proceed = QMessageBox.question(
                self, tr("Very few cookies captured", "LoginBrowser"),
                tr(
                    "Only {count} cookie(s) were captured, which usually means the login "
                    "didn't fully complete. Save this as a profile anyway?", "LoginBrowser",
                ).format(count=len(self._collected_cookies)),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if proceed != QMessageBox.Yes:
                return

        name, ok = QInputDialog.getText(self, tr("Save Cookie Profile", "LoginBrowser"), tr("Name this profile:", "LoginBrowser"))
        name = (name or "").strip()
        if not ok or not name:
            return

        BROWSER_LOGIN_COOKIES_DIR.mkdir(parents=True, exist_ok=True)
        # Best-effort: keep the folder itself owner-only too, not just
        # each file (see write_netscape_cookiefile's docstring for the
        # same no-op-on-Windows caveat).
        try:
            os.chmod(BROWSER_LOGIN_COOKIES_DIR, 0o700)
        except OSError:
            pass
        filename = f"{sanitize_filename(name)}_{int(time.time())}.txt"
        file_path = BROWSER_LOGIN_COOKIES_DIR / filename

        try:
            write_netscape_cookiefile(list(self._collected_cookies.values()), str(file_path))
        except OSError as e:
            QMessageBox.critical(self, tr("Save failed", "LoginBrowser"), str(e))
            return

        profile = {
            "id": uuid.uuid4().hex[:12],
            "name": name,
            "source": "Cookies file...",
            "file_path": str(file_path),
        }
        profiles = load_cookie_profiles()
        profiles.append(profile)
        if not save_cookie_profiles(profiles):
            QMessageBox.warning(
                self, tr("Saved, But...", "LoginBrowser"),
                tr(
                    "The cookie file itself was written to {path}, but registering it as a "
                    "reusable profile failed (disk full, permissions, or similar). You can still "
                    "point Options at that file manually via 'Cookies file...'.", "LoginBrowser",
                ).format(path=file_path),
            )
            self.accept()
            return

        QMessageBox.information(
            self, tr("Saved", "LoginBrowser"),
            tr(
                "Saved {count} cookies as profile '{name}'. You can pick it from the cookie "
                "profile dropdown in Options.", "LoginBrowser",
            ).format(count=len(self._collected_cookies), name=name),
        )
        self.accept()