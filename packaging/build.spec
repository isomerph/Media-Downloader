# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for Media Downloader Ultra.

Build:
    cd packaging
    pyinstaller build.spec

Output lands in packaging/dist/MediaDownloaderUltra/ (a folder build -
not one-file - so bundled binaries under bin/ stay inspectable and
antivirus heuristics are less likely to flag the exe).

Before packaging:
  1. Install dependencies:  pip install -r ../requirements.txt pyinstaller
  2. Optional - drop these into ../bin/ if you want them bundled:
        ffmpeg.exe, ffprobe.exe, aria2c.exe, deno.exe
     Without them the app still runs but post-processing will fail
     until the user installs FFmpeg separately. The Diagnostics Center
     (Tools menu) guides them through it.
  3. Optionally create ../portable.flag to make the built app run in
     portable mode (data stored next to the exe).

Icon: ../assets/ICON.ico must exist. If it doesn't, remove the icon
lines below or the build fails.
"""

import os
from pathlib import Path

# --- Project layout ---------------------------------------------------
HERE = Path(SPECPATH).resolve()
PROJECT = HERE.parent
SRC = PROJECT / "src"
ASSETS = PROJECT / "assets"
BIN_DIR = PROJECT / "bin"
ICON = ASSETS / "ICON.ico"

# --- Bundle data ------------------------------------------------------
# Assets: always bundled (icon, any future images).
datas = []
if ASSETS.is_dir():
    for path in ASSETS.iterdir():
        if path.is_file():
            datas.append((str(path), "assets"))

# Binaries: bundle only what exists. Missing entries are simply not
# bundled - the app's Diagnostics Center tells the user what to install.
binaries = []
if BIN_DIR.is_dir():
    for name in ("ffmpeg", "ffprobe", "aria2c", "deno"):
        for ext in ("", ".exe"):
            candidate = BIN_DIR / (name + ext)
            if candidate.is_file():
                binaries.append((str(candidate), "bin"))
                break

# --- Analysis ---------------------------------------------------------
a = Analysis(
    [str(SRC / "main.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    # mutagen is imported inside a function in audio_processing; older
    # PyInstaller versions sometimes miss these. Listing it explicitly
    # is a harmless safeguard.
    hiddenimports=[
        "mutagen",
        "mutagen.mp4",
        "mutagen.id3",
        "mutagen.flac",
        "mutagen.ogg",
        "mutagen.oggopus",
        "mutagen.oggvorbis",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # QtWebEngine (in-app login browser) is optional but heavy. Leave
    # it in the exclusion list ONLY if you're sure you don't need it;
    # the login browser will silently not be offered if it's excluded.
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MediaDownloaderUltra",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # Console=True makes a black console window appear. Set to False
    # for a "clean" GUI experience; set to True if you want to see
    # startup errors from a customer (temporary - flip back before
    # shipping).
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON) if ICON.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MediaDownloaderUltra",
)