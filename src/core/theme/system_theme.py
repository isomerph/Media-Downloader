"""Ask the operating system whether it is in dark mode (no Qt)."""

from core.system import suppressed


def system_prefers_dark() -> bool | None:
    """True/False when the operating system says whether apps should be dark, None when it cannot tell."""
    try:
        import platform

        system = platform.system()
        if system == "Windows":
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return value == 0
        if system == "Darwin":
            import subprocess

            result = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            return "dark" in result.stdout.lower()
        if system == "Linux":
            # GNOME 42+ / KDE 5.24+ expose a color-scheme hint.
            # gsettings covers GNOME (and KDE if the shim is
            # installed); kreadconfig6 is the KDE-native query.
            import subprocess

            try:
                result = subprocess.run(
                    ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                )
                text = (result.stdout or "").lower()
                if "dark" in text:
                    return True
                if "light" in text or "default" in text:
                    return False
            except (OSError, subprocess.TimeoutExpired):
                pass
            try:
                result = subprocess.run(
                    ["kreadconfig6", "--group", "General", "--key", "ColorScheme"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                )
                return "dark" in (result.stdout or "").lower()
            except (OSError, subprocess.TimeoutExpired):
                pass
    except Exception:  # noqa: BLE001 - theme detection is best effort; fall back to "unknown"
        suppressed.note()
    return None
