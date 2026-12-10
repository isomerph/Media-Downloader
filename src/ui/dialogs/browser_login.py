"""In-app login browser: lets the user log into a site inside the app and.

Split out of dialogs.py; everything here is still importable from dialogs."""

import os
import time
import uuid
from urllib.parse import urlparse

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.base import (
    BROWSER_LOGIN_COOKIES_DIR,
    BROWSER_LOGIN_QUICK_SITES,
    COOKIE_PROFILE_FILE_OPTION,
    load_cookie_profiles,
    save_cookie_profiles,
    tr,
)
from core.utils import (
    sanitize_filename,
    write_netscape_cookiefile,
)
from ui.toolkit import kit as ui_kit

# Item 17: palette-driven success color, replacing the hardcoded
# #146C2E. Imported as a module so theme_changed() can be connected
# below without a local binding that would defeat the shared signal.


def webengine_available() -> bool:
    """ui.pages.panels.py checks this before showing the 'Log in and save
    cookies...' button, so the app degrades gracefully (button hidden,
    no crash) if QtWebEngine isn't installed in this environment.

    L24: use importlib.util.find_spec instead of an import-and-discard.
    pyflakes ignores `# noqa` (unlike ruff/flake8), so the bare
    `import PySide6.QtWebEngineWidgets` was still flagged. find_spec
    does exactly what the probe wants — "is this module importable?" —
    without importing it, and returns None on a missing package."""
    import importlib.util

    return importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None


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

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Log In & Save Cookies", "LoginBrowser"))
        self.resize(900, 700)

        from PySide6.QtWebEngineCore import QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView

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
        # M16(a): disable the disk HTTP cache entirely. The off-the-
        # record constructor above already keeps cookies in memory, but
        # the default cache policy can still write a cache directory
        # under QStandardPaths::AppDataLocation. NoCache removes that
        # path so a login session leaves no page content on disk.
        try:
            from PySide6.QtWebEngineCore import QWebEngineProfile as _Prof

            self._qt_profile.setHttpCacheType(_Prof.HttpCacheType.NoCache)
        except (ImportError, AttributeError):
            pass
        self._collected_cookies: dict = {}  # keyed by (domain,path,name) to naturally de-dupe updates

        # Tracks the current site's domain and how many cookies have
        # landed for it - a "you're probably logged in" heuristic (see
        # _maybe_flag_login_success). Never blocks Save either way.
        self._target_domain: str | None = None
        self._target_domain_cookie_count = 0
        self._login_flagged = False

        self._qt_profile.cookieStore().cookieAdded.connect(self._on_cookie_added)
        # M16(b): keep the accumulated set in sync when the browser
        # removes a cookie. A re-login under the same (domain,path,name)
        # is a no-op here (the subsequent cookieAdded puts the fresh
        # value back). A real logout leaves the set with one fewer
        # cookie, matching what the browser actually holds - before
        # this, a logged-out session cookie was still exported with
        # the profile.
        self._qt_profile.cookieStore().cookieRemoved.connect(self._on_cookie_removed)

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
        self.address_edit.setPlaceholderText(
            tr("Enter a URL and press Enter, or pick a quick site above", "LoginBrowser")
        )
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
        # Item 17: re-tint the success hint (if any) when the theme
        # flips mid-session. The green is derived from the palette;
        # without this, opening the dialog in dark mode, switching to
        # light, then seeing "logged in" would leave a stale color on
        # the label until the dialog was reopened.
        ui_kit.theme_changed().connect(self._on_theme_changed)
        # L10: defer-free on close. The dialog is parented to
        # OptionsPanel and re-opened from the same button every time -
        # without this, every login session leaves a dead child QDialog
        # under the panel for the life of the process.
        self.finished.connect(self.deleteLater)

    def done(self, result) -> None:
        # Save / Close / Esc end the dialog through accept()/reject(), which never raise closeEvent,
        # so the cleanup has to hang on done() as well.
        self._discard_session()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._discard_session()
        super().closeEvent(event)

    def _discard_session(self) -> None:
        """M16: clear the profile's cookies when the dialog closes.

        Also fixes the "Release of profile requested but WebEnginePage
        still not deleted" warning: Python's GC doesn't respect Qt's
        page-before-profile destruction order, so the page must be
        deleted explicitly here, before the dialog (and its profile)
        goes away. Without this, closing the login browser prints the
        warning and can leave orphaned Chromium processes."""
        if getattr(self, "_session_discarded", False):
            return
        self._session_discarded = True
        # 1. Delete the page FIRST. This is what Qt requires: the page
        #    holds a reference to the profile, so the profile must
        #    outlive the page.
        try:
            if getattr(self, "page", None) is not None:
                self.page.deleteLater()
                self.page = None
        except (AttributeError, RuntimeError):
            pass
        # 2. Then clear cookies (the page is gone, so this is safe).
        try:
            self._qt_profile.cookieStore().deleteAllCookies()
        except (AttributeError, RuntimeError):
            pass

    def _on_quick_site_chosen(self, name: str) -> None:
        url = BROWSER_LOGIN_QUICK_SITES.get(name)
        if url:
            self._set_target_domain(url)
            self.view.setUrl(url)

    def _on_navigated(self, qurl) -> None:
        self._set_target_domain(qurl.toString())

    # M16(c): known multi-part public suffixes. Small, deliberate set -
    # the aim is to stop "bbc.co.uk" from being reduced to "co.uk", not
    # to be a full PSL. Every entry here turns a two-label suffix into
    # a three-label target; anything not listed falls back to the
    # last-two-labels behaviour, same as before.
    _MULTI_PART_SUFFIXES = frozenset(
        {
            "co.uk",
            "org.uk",
            "ac.uk",
            "gov.uk",
            "me.uk",
            "ltd.uk",
            "plc.uk",
            "com.au",
            "net.au",
            "org.au",
            "edu.au",
            "gov.au",
            "co.jp",
            "or.jp",
            "ne.jp",
            "ac.jp",
            "go.jp",
            "com.br",
            "net.br",
            "org.br",
            "gov.br",
            "co.nz",
            "net.nz",
            "org.nz",
            "govt.nz",
            "co.in",
            "net.in",
            "org.in",
            "gov.in",
            "com.cn",
            "net.cn",
            "org.cn",
            "gov.cn",
            "com.hk",
            "org.hk",
            "edu.hk",
            "gov.hk",
            "co.kr",
            "or.kr",
            "ne.kr",
            "go.kr",
            "com.mx",
            "net.mx",
            "org.mx",
            "gob.mx",
            "co.za",
            "net.za",
            "org.za",
            "gov.za",
            "com.sg",
            "net.sg",
            "org.sg",
            "gov.sg",
            "com.tw",
            "net.tw",
            "org.tw",
            "gov.tw",
            "co.il",
            "org.il",
            "net.il",
            "gov.il",
        }
    )

    def _set_target_domain(self, url: str) -> None:
        host = (urlparse(url).netloc or "").split("@")[-1].split(":")[0].lower()
        # Track the registrable "site", not the exact host - Google's
        # login flow (for the YouTube quick-site) redirects through
        # accounts.google.com before landing back on youtube.com, and
        # should still count as the same target. But reduce to the last
        # THREE labels when the last two form a known multi-part suffix,
        # so "bbc.co.uk" stays "bbc.co.uk" instead of collapsing to
        # "co.uk" (which would treat every .co.uk site as the same
        # target and export all their cookies as one profile).
        labels = [l for l in host.split(".") if l]
        if len(labels) >= 3:
            last_two = ".".join(labels[-2:])
            site = ".".join(labels[-3:]) if last_two in self._MULTI_PART_SUFFIXES else last_two
        elif len(labels) == 2:
            site = ".".join(labels)
        else:
            site = host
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
        if urlparse(text).scheme.lower() not in ("http", "https"):
            self.status_label.setText(tr("Only http and https addresses can be opened here.", "LoginBrowser"))
            return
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
        if self._target_domain and (domain == self._target_domain or domain.endswith("." + self._target_domain)):
            self._target_domain_cookie_count += 1
        if not self._login_flagged:
            self.status_label.setText(
                f"{len(self._collected_cookies)} cookies captured so far. Log in normally, then click Save."
            )
        self._maybe_flag_login_success()

    def _on_cookie_removed(self, qcookie) -> None:
        """M16(b): drop a removed cookie from the accumulated set."""
        cookie = _qcookie_to_dict(qcookie)
        key = (cookie["domain"], cookie["path"], cookie["name"])
        if key in self._collected_cookies:
            del self._collected_cookies[key]
            if not self._login_flagged:
                self.status_label.setText(
                    f"{len(self._collected_cookies)} cookies captured so far. Log in normally, then click Save."
                )

    def _success_color(self) -> str:
        """Item 17: success color for the login-hint stylesheet.

        Reads from the current palette instead of a hardcoded hex.
        Before this fix the light theme's success green was baked in
        as a literal - it matched the light theme perfectly and
        became hard to read against the dark theme's surface. Reading
        from ui_kit.palette()["success"] gives each theme its own
        legible green.

        Kept as a method (not a module constant) so a theme flip
        between dialog-open and _maybe_flag_login_success produces
        the right color at call time."""
        return ui_kit.palette()["success"]

    def _apply_login_success_style(self) -> None:
        color = self._success_color()
        self.status_label.setStyleSheet(f"font-weight: 600; color: {color};")
        self.save_btn.setStyleSheet(f"QPushButton {{ border: 2px solid {color}; }}")

    def _on_theme_changed(self, _name: str) -> None:
        """Item 17: re-apply the palette-derived success style when
        the theme flips mid-dialog."""
        if self._login_flagged:
            self._apply_login_success_style()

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
        self._apply_login_success_style()

    def _reset_status_style(self) -> None:
        self.status_label.setStyleSheet("")
        self.save_btn.setStyleSheet("")

    def _save_as_profile(self) -> None:
        if not self._collected_cookies:
            QMessageBox.information(
                self,
                tr("No cookies yet", "LoginBrowser"),
                tr("No cookies have been captured yet - log into the site first, then save.", "LoginBrowser"),
            )
            return

        # A handful of stray cookies (analytics/consent banners) can
        # accumulate without a real login - confirm before saving that
        # as a "profile".
        if len(self._collected_cookies) < 3:
            proceed = QMessageBox.question(
                self,
                tr("Very few cookies captured", "LoginBrowser"),
                tr(
                    "Only {count} cookie(s) were captured, which usually means the login "
                    "didn't fully complete. Save this as a profile anyway?",
                    "LoginBrowser",
                ).format(count=len(self._collected_cookies)),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if proceed != QMessageBox.Yes:
                return

        name, ok = QInputDialog.getText(
            self, tr("Save Cookie Profile", "LoginBrowser"), tr("Name this profile:", "LoginBrowser")
        )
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
            "source": COOKIE_PROFILE_FILE_OPTION,
            "file_path": str(file_path),
        }
        profiles = load_cookie_profiles()
        profiles.append(profile)
        if not save_cookie_profiles(profiles):
            QMessageBox.warning(
                self,
                tr("Saved, But...", "LoginBrowser"),
                tr(
                    "The cookie file itself was written to {path}, but registering it as a "
                    "reusable profile failed (disk full, permissions, or similar). You can still "
                    "point Options at that file manually via 'Cookies file...'.",
                    "LoginBrowser",
                ).format(path=file_path),
            )
            self.accept()
            return

        QMessageBox.information(
            self,
            tr("Saved", "LoginBrowser"),
            tr(
                "Saved {count} cookies as profile '{name}'. You can pick it from the cookie "
                "profile dropdown in Options.",
                "LoginBrowser",
            ).format(count=len(self._collected_cookies), name=name),
        )
        self.accept()
