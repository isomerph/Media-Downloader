"""Registers the native-messaging host with Chrome, Edge, Brave and Firefox (Windows registry; manifest files elsewhere).

Nothing here needs administrator rights: everything goes under the current user."""
import hashlib
import base64
import json
import sys
from pathlib import Path
from typing import Dict, List

from core.native_host import HOST_NAME

FIREFOX_ID = "mdu@isomerph.github.io"
CHROMIUM_KEYS = {
    "Chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "Edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
    "Brave": r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
    "Firefox": r"Software\Mozilla\NativeMessagingHosts",
}


def extension_dir() -> Path:
    """The unpacked extension that ships next to the app."""
    here = Path(__file__).resolve()
    for base in (here.parents[2], Path(getattr(sys, "_MEIPASS", here.parents[2])), Path(sys.executable).parent):
        if (base / "extension" / "manifest.json").exists():
            return base / "extension"
    return here.parents[2] / "extension"


def extension_id(manifest_key_b64: str) -> str:
    """Chromium derives an extension's id from its public key: sha256, first 16 bytes, hex digits -> a..p."""
    digest = hashlib.sha256(base64.b64decode(manifest_key_b64)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def chromium_extension_id() -> str:
    manifest = json.loads((extension_dir() / "manifest.json").read_text(encoding="utf-8"))
    return extension_id(manifest["key"])


def host_command() -> List[str]:
    """How the browser should start the host."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--native-host"]
    main_py = Path(__file__).resolve().parents[1] / "ui" / "main.py"
    return [sys.executable, str(main_py), "--native-host"]


def write_launcher(directory: Path) -> Path:
    """A tiny .cmd (Windows) / shell script that starts the host; browsers need a single executable path."""
    directory.mkdir(parents=True, exist_ok=True)
    cmd = host_command()
    if sys.platform == "win32":
        path = directory / "mdu_native_host.cmd"
        path.write_text("@echo off\r\n" + " ".join(f'"{c}"' for c in cmd) + "\r\n", encoding="utf-8")
    else:
        path = directory / "mdu_native_host.sh"
        path.write_text("#!/bin/sh\nexec " + " ".join(f"'{c}'" for c in cmd) + "\n", encoding="utf-8")
        path.chmod(0o755)
    return path


def host_manifest(launcher: Path, chromium: bool, ext_id: str = "") -> Dict:
    base = {"name": HOST_NAME, "description": "Media Downloader Ultra browser integration",
            "path": str(launcher), "type": "stdio"}
    if chromium:
        base["allowed_origins"] = [f"chrome-extension://{ext_id}/"]
    else:
        base["allowed_extensions"] = [FIREFOX_ID]
    return base


def install(data_dir: Path) -> Dict[str, str]:
    """Write the manifests and (on Windows) the registry entries. Returns {browser: manifest path}."""
    data_dir = Path(data_dir)
    launcher = write_launcher(data_dir / "native_host")
    ext_id = chromium_extension_id()
    written: Dict[str, str] = {}
    for browser in CHROMIUM_KEYS:
        firefox = browser == "Firefox"
        manifest_path = data_dir / "native_host" / f"{HOST_NAME}.{'firefox' if firefox else 'chromium'}.json"
        manifest_path.write_text(json.dumps(host_manifest(launcher, not firefox, ext_id), indent=2), encoding="utf-8")
        written[browser] = str(manifest_path)
        if sys.platform == "win32":
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CHROMIUM_KEYS[browser] + "\\" + HOST_NAME) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))
    return written


def uninstall() -> None:
    if sys.platform != "win32":
        return
    import winreg
    for sub in CHROMIUM_KEYS.values():
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub + "\\" + HOST_NAME)
        except OSError:
            pass
