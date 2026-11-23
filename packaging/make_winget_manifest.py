"""Write the three winget manifest files for one release.

    python packaging/make_winget_manifest.py --version 0.2.0 --url https://.../MediaDownloaderUltra-0.2.0-Setup.exe \
        --installer packaging/Output/MediaDownloaderUltra-0.2.0-Setup.exe --out packaging/winget

Submit the folder to https://github.com/microsoft/winget-pkgs as manifests/i/isomerph/MediaDownloaderUltra/<version>/.
The installer is Inno Setup, so winget's `inno` type and the standard silent switches apply; it installs per user.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

PACKAGE_ID = "isomerph.MediaDownloaderUltra"
MANIFEST_VERSION = "1.6.0"
HEADER = "# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind}.{ver}.schema.json\n"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def build(version: str, url: str, sha256: str, publisher: str = "isomerph", project: str = "https://github.com/isomerph/Media-Downloader") -> dict:
    def head(kind: str) -> str:
        return HEADER.format(kind=kind, ver=MANIFEST_VERSION)

    common = f"PackageIdentifier: {PACKAGE_ID}\nPackageVersion: {version}\n"
    tail = f"ManifestType: %s\nManifestVersion: {MANIFEST_VERSION}\n"
    return {
        f"{PACKAGE_ID}.yaml": head("version") + common + "DefaultLocale: en-US\n" + tail % "version",
        f"{PACKAGE_ID}.installer.yaml": head("installer") + common
        + "InstallerType: inno\nScope: user\nInstallModes:\n- interactive\n- silent\n- silentWithProgress\n"
        + "UpgradeBehavior: install\nInstallers:\n- Architecture: x64\n"
        + f"  InstallerUrl: {url}\n  InstallerSha256: {sha256.upper()}\n" + tail % "installer",
        f"{PACKAGE_ID}.locale.en-US.yaml": head("defaultLocale") + common
        + f"PackageLocale: en-US\nPublisher: {publisher}\nPackageName: Media Downloader Ultra\n"
        + f"PackageUrl: {project}\nLicense: See repository\n"
        + "ShortDescription: Download videos, files and torrents; opens magnet links and works with a browser extension.\n"
        + "Tags:\n- download-manager\n- yt-dlp\n- torrent\n" + tail % "defaultLocale",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--installer", required=True, help="the built Setup.exe, used to compute the SHA-256")
    parser.add_argument("--out", default="packaging/winget")
    args = parser.parse_args(argv)
    files = build(args.version, args.url, sha256_of(Path(args.installer)))
    out = Path(args.out) / args.version
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
        print(out / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
