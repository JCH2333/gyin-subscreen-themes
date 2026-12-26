# -*- coding: utf-8 -*-
"""
统一副屏状态持久化（.subscreen_state.json）与单实例记录（.subscreen_instance.json）
=====================================================================
用于保证「模拟飞行」与「AI 工作台」两个界面之间：
  - 记住上次打开的界面（供单启动入口与开机自启使用）
  - 共享米白/暗黑配色、预览/副屏模式、锁定与置顶状态
  - 切换或重新启动时可安全关闭前一个实例，避免双窗口重叠
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT_DIR / ".subscreen_state.json"
INSTANCE_PATH = ROOT_DIR / ".subscreen_instance.json"

DEFAULT_STATE: dict[str, Any] = {
    "last_theme": "ai",
    "color_mode": "light",
    "preview_mode": False,
    "locked": True,
    "topmost": True,
}

_STATE_LOCK = threading.Lock()


def load_state() -> dict[str, Any]:
    with _STATE_LOCK:
        state = dict(DEFAULT_STATE)
        if STATE_PATH.is_file():
            try:
                raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if raw.get("last_theme") in ("flight", "ai"):
                        state["last_theme"] = raw["last_theme"]
                    if raw.get("color_mode") in ("light", "dark"):
                        state["color_mode"] = raw["color_mode"]
                    for bkey in ("preview_mode", "locked", "topmost"):
                        if isinstance(raw.get(bkey), bool):
                            state[bkey] = raw[bkey]
            except Exception:
                pass
        return state


def save_state(**updates: Any) -> dict[str, Any]:
    with _STATE_LOCK:
        state = dict(DEFAULT_STATE)
        if STATE_PATH.is_file():
            try:
                raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    state.update(raw)
            except Exception:
                pass
        for k, v in updates.items():
            if k == "last_theme" and v in ("flight", "ai"):
                state[k] = v
            elif k == "color_mode" and v in ("light", "dark"):
                state[k] = v
            elif k in ("preview_mode", "locked", "topmost") and isinstance(v, bool):
                state[k] = v
        try:
            tmp = STATE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(STATE_PATH)
        except Exception:
            pass
        return state


def write_instance_info(pid: int, port: int, theme: str) -> None:
    payload = {"pid": int(pid), "port": int(port), "theme": theme, "started_at": time.time()}
    try:
        tmp = INSTANCE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(INSTANCE_PATH)
    except Exception:
        pass


def read_instance_info() -> dict[str, Any] | None:
    if not INSTANCE_PATH.is_file():
        return None
    try:
        data = json.loads(INSTANCE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def clear_instance_info(expected_pid: int | None = None) -> None:
    if not INSTANCE_PATH.is_file():
        return
    if expected_pid is not None:
        info = read_instance_info()
        if info and info.get("pid") != expected_pid:
            return
    try:
        os.remove(INSTANCE_PATH)
    except OSError:
        pass
