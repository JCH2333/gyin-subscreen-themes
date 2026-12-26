# -*- coding: utf-8 -*-
"""
生成可供他人直接下载解压使用的发行 ZIP 包（自动排除本地私有配置与缓存）。
输出：dist/gyin-subscreen-themes-<version>.zip
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent

INCLUDE_FILES = [
    "README.md",
    "LICENSE",
    "requirements.txt",
    "config.json",
    "window_host.py",
    "安装依赖.bat",
    "启动-副屏主题.bat",
    "backend/__init__.py",
    "backend/state.py",
    "backend/autostart.py",
    "backend/flight_collector.py",
    "backend/ai_collector.py",
    "backend/server.py",
    "web/common.css",
    "web/flight.html",
    "web/flight.js",
    "web/ai.html",
    "web/ai.js",
    "gyin_theme/WarmCream-Light-CN-1920x480.gyin",
    "gyin_theme/Obsidian-Dark-CN-1920x480.gyin",
    "gyin_theme/backdrop.html",
    "gyin_theme/build_gyin_theme.py",
    "docs/preview-light.png",
    "docs/preview-dark.png",
]


def build_zip(version: str) -> Path:
    dist_dir = ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    out = dist_dir / f"gyin-subscreen-themes-{version}.zip"
    prefix = f"gyin-subscreen-themes-{version}"
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE_FILES:
            src = ROOT / rel
            if not src.is_file():
                raise FileNotFoundError(f"Missing release asset: {src}")
            zf.write(src, f"{prefix}/{rel}")
    print(f"Created {out} ({out.stat().st_size:,} bytes)")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default="v1.0.0")
    args = parser.parse_args()
    build_zip(args.version)
