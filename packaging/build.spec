# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for Media Downloader Ultra.

Build:
    cd packaging
    pyinstaller build.spec

Output: packaging/dist/MediaDownloaderUltra/ (on macOS also MediaDownloaderUltra.app; a folder build, not
one-file, so bundled binaries stay inspectable and antivirus heuristics
are less likely to flag the exe). The folder holds TWO executables:

    MediaDownloaderUltra.exe   the GUI (no console window)
    mdu-cli.exe                the same program with a console, for
                               headless use:  mdu-cli.exe --url URL --folder PATH
                               (the GUI exe has no console, so --cli output
                               and --dry-run text would go nowhere there)

Before packaging:
  1. uv sync   (PyInstaller is one of the locked packages; then run `uv run pyinstaller build.spec` from packaging/)
  2. Optional - drop these into ../bin/ to bundle them:
        ffmpeg.exe, ffprobe.exe, aria2c.exe, deno.exe
     Without them the app still runs but post-processing fails until the
     user installs FFmpeg (Tools > Diagnostics guides them).
  3. Optional - create ../portable.flag to make the build portable
     (data stored in a data/ folder next to the exe).

Icon: ../assets/ICON.ico is used if it exists; otherwise the build
continues without an icon.
"""

import sys
from pathlib import Path

# --- Project layout ---------------------------------------------------
HERE = Path(SPECPATH).resolve()
PROJECT = HERE.parent
SRC = PROJECT / "src"
ASSETS = PROJECT / "assets"
BIN_DIR = PROJECT / "bin"
ICON = ASSETS / "ICON.ico"

# --- Bundle data ------------------------------------------------------
datas = []

# sigstore checks the signature on update checksums (core/system/release_signature.py). It imports lazily and ships
# its offline trust root (TUF root, trusted_root.json) as data files, which PyInstaller does not collect by itself.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules  # noqa: E402

datas += collect_data_files("sigstore")
if ASSETS.is_dir():
    for path in ASSETS.iterdir():
        if path.is_file():
            datas.append((str(path), "assets"))

# Browser extension (loaded unpacked from the install folder; see docs/BROWSER_EXTENSION.md).
EXTENSION = PROJECT / "extension"
if EXTENSION.is_dir():
    for path in EXTENSION.rglob("*"):
        if path.is_file():
            datas.append((str(path), str(Path("extension") / path.parent.relative_to(EXTENSION))))

# Binaries: bundle only what exists.
binaries = []
if BIN_DIR.is_dir():
    for name in ("ffmpeg", "ffprobe", "aria2c", "deno"):
        for ext in ("", ".exe"):
            candidate = BIN_DIR / (name + ext)
            if candidate.is_file():
                binaries.append((str(candidate), "bin"))
                break

# --- Hidden imports ---------------------------------------------------
# mutagen is imported inside functions (audio_processing, options_panel);
# plyer loads its platform backend dynamically, so PyInstaller cannot
# see it. Without the plyer entry, desktop notifications silently fail
# in the built exe.
hiddenimports = [
    "libtorrent",          # BitTorrent engine (core/downloads/torrent.py imports it inside a try, so it is not found by analysis)
    "core.downloads.torrent",
    # Split out of core/utils.py and loaded lazily by name (core.utils.__getattr__), so PyInstaller cannot see them.
    "core.net.url_ops",
    "core.downloads.filename_preview",
    "core.history.error_display",
    "core.history.error_actions",
    "core.history.command_search",
    "core.net.link_router",
    "core.formatting",
    "core.downloads.format_selection",
    "core.system.app_update",
    "core.history.error_classify",
    "core.processing.content_category",
    "core.history.extractor_info",
    "core.net.cookie_files",
    "core.net.netpolicy",
    "core.system.release_signature",
    "mutagen",
    "mutagen.mp4",
    "mutagen.id3",
    "mutagen.flac",
    "mutagen.ogg",
    "mutagen.oggopus",
    "mutagen.oggvorbis",
]
hiddenimports += collect_submodules("sigstore")
# Colour schemes are loaded by name (core/theme/dynamic_color.py), so analysis cannot see them; without
# these the Colour, Windows and Wallpaper accent sources silently do nothing in the built exe.
hiddenimports += collect_submodules("materialyoucolor")
if sys.platform.startswith("win"):
    hiddenimports.append("plyer.platforms.win.notification")
elif sys.platform == "darwin":
    hiddenimports.append("plyer.platforms.macosx.notification")
else:
    hiddenimports.append("plyer.platforms.linux.notification")

# --- Analysis (shared by both executables) ------------------------------
a = Analysis(
    [str(SRC / "ui" / "main.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # QtWebEngine (in-app login browser) is optional but heavy. Only
    # exclude it if you are sure you don't need it; the login browser
    # is then silently not offered.
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# The .ico is a Windows format; macOS needs .icns and Linux uses the desktop file, so only Windows gets one for now.
_icon = str(ICON) if ICON.is_file() and sys.platform.startswith("win") else None

# GUI: no console window. Set console=True temporarily to see startup
# errors from a customer, then flip it back before shipping.
exe_gui = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MediaDownloaderUltra",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=_icon,
)

# CLI: identical program, but with a console so --cli / --dry-run
# output and exit codes are visible in a terminal or script.
exe_cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="mdu-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=_icon,
)

coll = COLLECT(
    exe_gui,
    exe_cli,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MediaDownloaderUltra",
)

# macOS: also wrap the folder in a .app so it can be dragged to Applications. The console program stays reachable at
# MediaDownloaderUltra.app/Contents/MacOS/mdu-cli. Unsigned, so the first launch needs right-click > Open.
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="MediaDownloaderUltra.app",
        icon=None,
        bundle_identifier="io.github.isomerph.mediadownloaderultra",
        info_plist={
            "CFBundleName": "Media Downloader Ultra",
            "CFBundleDisplayName": "Media Downloader Ultra",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "CFBundleURLTypes": [{"CFBundleURLName": "Media Downloader Ultra link",
                                  "CFBundleURLSchemes": ["mdu"]}],
        },
    )
