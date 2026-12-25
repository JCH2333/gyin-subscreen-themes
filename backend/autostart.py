# -*- coding: utf-8 -*-
"""
Windows 开机自启管理（HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run）
无需管理员权限，支持分别为「模拟飞行副屏」与「AI 工作台副屏」独立开关开机自启。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
REG_NAMES = {
    "flight": "GyinSubscreenFlight",
    "ai": "GyinSubscreenAI",
}
ROOT_DIR = Path(__file__).resolve().parent.parent
HOST_SCRIPT = ROOT_DIR / "window_host.py"


def _resolve_pythonw() -> str:
    exe = Path(sys.executable)
    sibling = exe.with_name("pythonw.exe")
    if sibling.is_file():
        return str(sibling)
    found = shutil.which("pythonw")
    if found:
        return found
    return str(exe)


def build_startup_command(theme: str) -> str:
    pythonw = _resolve_pythonw()
    return f'"{pythonw}" "{HOST_SCRIPT}" --theme {theme}'


def is_autostart_enabled(theme: str) -> bool:
    name = REG_NAMES.get(theme)
    if not name or sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart(theme: str, enabled: bool) -> dict:
    name = REG_NAMES.get(theme)
    if not name:
        return {"ok": False, "theme": theme, "enabled": False, "error": "invalid theme"}
    if sys.platform != "win32":
        return {"ok": False, "theme": theme, "enabled": False, "error": "windows only"}

    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                cmd = build_startup_command(theme)
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
        actual = is_autostart_enabled(theme)
        return {"ok": True, "theme": theme, "enabled": actual}
    except OSError as e:
        return {"ok": False, "theme": theme, "enabled": is_autostart_enabled(theme), "error": str(e)}
