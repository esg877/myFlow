"""Iniciar com o sistema — Windows (registro HKCU\\...\\Run) e Linux (.desktop XDG).

No Windows usa `pythonw.exe` (sem console). O `target` é o script a lançar.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _is_win() -> bool:
    return sys.platform == "win32"


def _launcher() -> str:
    exe = Path(sys.executable)
    if _is_win():
        pyw = exe.with_name("pythonw.exe")  # sem console
        return str(pyw if pyw.exists() else exe)
    return str(exe)


def _command(target: str) -> str:
    return f'"{_launcher()}" "{target}"'


def _desktop_path(app_name: str) -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "autostart" / f"{app_name.lower()}.desktop"


def _desktop_entry(app_name: str, target: str) -> str:
    return (
        "[Desktop Entry]\nType=Application\n"
        f"Name={app_name}\n"
        f'Exec={_launcher()} "{target}"\n'
        "X-GNOME-Autostart-enabled=true\n"
    )


def enable(app_name: str, target: str) -> None:
    target = str(Path(target).resolve())
    if _is_win():
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, app_name, 0, winreg.REG_SZ, _command(target))
    else:
        p = _desktop_path(app_name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_desktop_entry(app_name, target), encoding="utf-8")


def disable(app_name: str) -> None:
    if _is_win():
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, app_name)
        except FileNotFoundError:
            pass
    else:
        p = _desktop_path(app_name)
        if p.exists():
            p.unlink()


def is_enabled(app_name: str) -> bool:
    if _is_win():
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
                winreg.QueryValueEx(k, app_name)
                return True
        except FileNotFoundError:
            return False
    return _desktop_path(app_name).exists()


def refresh(app_name: str, target: str) -> None:
    """Re-registra o autostart se ele existe mas aponta para outro comando — ex.:
    a pasta do app (ou o Python) mudou de lugar. No-op se estiver desativado."""
    if not is_enabled(app_name):
        return
    target = str(Path(target).resolve())
    if _is_win():
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
                stored = winreg.QueryValueEx(k, app_name)[0]
        except FileNotFoundError:
            return
        if stored != _command(target):
            enable(app_name, target)
    else:
        p = _desktop_path(app_name)
        if p.exists() and p.read_text(encoding="utf-8") != _desktop_entry(app_name, target):
            enable(app_name, target)
