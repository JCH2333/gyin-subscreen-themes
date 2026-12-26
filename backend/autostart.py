# -*- coding: utf-8 -*-
"""
Windows 统一开机自启管理（HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run）
=====================================================================
模拟飞行与 AI 工作台共用同一条开机自启开关（互相继承）：
  - 注册表项统一为 GyinSubscreen，启动 window_host.py（自动恢复上次打开的界面）
  - 自动兼容并清理旧版分开的 GyinSubscreenFlight / GyinSubscreenAI 项，防止开机弹出双窗口
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNIFIED_REG_NAME = "GyinSubscreen"
LEGACY_REG_NAMES = ("GyinSubscreenFlight", "GyinSubscreenAI")

ROOT_DIR = Path(__file__).resolve().parent.parent
HOST_SCRIPT = ROOT_DIR / "window_host.py"


def resolve_pythonw() -> str:
    exe = Path(sys.executable)
    sibling = exe.with_name("pythonw.exe")
    if sibling.is_file():
        return str(sibling)
    found = shutil.which("pythonw")
    if found and "WindowsApps" not in found:
        return found
    return str(exe)


def build_startup_command() -> str:
    pythonw = resolve_pythonw()
    return f'"{pythonw}" "{HOST_SCRIPT}"'


def _read_reg_value(key, name: str) -> str:
    import winreg

    try:
        val, _ = winreg.QueryValueEx(key, name)
        return str(val).strip()
    except FileNotFoundError:
        return ""
    except OSError:
        return ""


def is_autostart_enabled(_theme: str | None = None) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            if _read_reg_value(key, UNIFIED_REG_NAME):
                return True
            for legacy in LEGACY_REG_NAMES:
                if _read_reg_value(key, legacy):
                    return True
            return False
    except OSError:
        return False


def migrate_legacy_autostart() -> None:
    """If either legacy per-theme key exists, migrate cleanly to unified GyinSubscreen."""
    if sys.platform != "win32":
        return
    try:
        import winreg

        has_legacy = False
        has_unified = False
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
            has_unified = bool(_read_reg_value(key, UNIFIED_REG_NAME))
            has_legacy = any(bool(_read_reg_value(key, n)) for n in LEGACY_REG_NAMES)
        if has_legacy:
            set_autostart(True if (has_unified or has_legacy) else False)
    except OSError:
        pass


def set_autostart(enabled: bool, _theme: str | None = None) -> dict:
    if sys.platform != "win32":
        return {"ok": False, "enabled": False, "error": "windows only"}

    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            # Always clean legacy split entries so two windows never boot simultaneously
            for legacy in LEGACY_REG_NAMES:
                try:
                    winreg.DeleteValue(key, legacy)
                except FileNotFoundError:
                    pass
            if enabled:
                winreg.SetValueEx(key, UNIFIED_REG_NAME, 0, winreg.REG_SZ, build_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, UNIFIED_REG_NAME)
                except FileNotFoundError:
                    pass
        actual = is_autostart_enabled()
        return {"ok": True, "enabled": actual}
    except OSError as e:
        return {"ok": False, "enabled": is_autostart_enabled(), "error": str(e)}
