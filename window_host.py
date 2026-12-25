# -*- coding: utf-8 -*-
"""
1920×480 副屏原生无边框窗口宿主（PySide6 + QtWebEngineView）
=====================================================================
每个窗口完全独立运行，内嵌仅绑定 127.0.0.1 的按需遥测服务（port=0 零端口冲突）：
  pythonw window_host.py --theme flight   # 模拟飞行副屏无边框窗口
  pythonw window_host.py --theme ai       # AI 监控副屏无边框窗口

特性：
  - 自动定位 1920×480 副屏（优先非主屏、4:1 宽屏，如 \\\\.\\DISPLAY28），精确像素吸附
  - 无边框、无任务栏图标占位（系统托盘控制）、默认置顶、混合 DPI 自动适配
  - 支持右键菜单与快捷键：
      [D] 演示数据 / 实时数据切换
      [F5] 立即刷新采集
      [L] 锁定位置 / 解锁左键拖动
      [T] 窗口置顶开关
      [M] 在 1920×480 副屏 与 主屏预览窗口（960×240）之间一键切换
      [Esc] 退出
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget, QVBoxLayout

from backend.autostart import is_autostart_enabled, set_autostart
from backend.server import EmbeddedTelemetryServer, load_config


def _make_tray_icon(hex_color: str, letter: str) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#0D1118"))
    p.setPen(QColor(hex_color))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setPen(QColor("#F1F5FB"))
    font = p.font()
    font.setFamily("DIN Next LT Pro")
    font.setPointSize(26)
    font.setBold(True)
    p.setFont(font)
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, letter)
    p.end()
    return QIcon(pix)


def _find_subscreen(app: QApplication, target_w: int = 1920, target_h: int = 480):
    screens = app.screens()
    primary = app.primaryScreen()

    def score(s) -> int:
        g = s.geometry()
        dpr = s.devicePixelRatio() or 1.0
        pw, ph = round(g.width() * dpr), round(g.height() * dpr)
        sc = 0
        if s != primary:
            sc += 40
        if (g.width() == target_w and g.height() == target_h) or (pw == target_w and ph == target_h):
            sc += 100
        elif g.height() > 0 and (g.width() / g.height()) >= 3.2:
            sc += 60
        return sc

    ranked = sorted(screens, key=score, reverse=True)
    if ranked and score(ranked[0]) >= 60:
        return ranked[0]
    return None


class FramelessSubscreenWindow(QWidget):
    def __init__(self, app: QApplication, theme: str, port: int, demo: bool = False, preview: bool = False) -> None:
        super().__init__()
        self.app = app
        self.theme = theme
        self.port = port
        self.demo_mode = demo
        self.locked = True
        self.topmost = True
        self.preview_mode = preview
        self._drag_pos: QPoint | None = None

        cfg = load_config().get("target_display", {})
        self.target_w = int(cfg.get("width", 1920))
        self.target_h = int(cfg.get("height", 480))

        self.setWindowTitle("Flight Deck — 1920×480" if theme == "flight" else "AI Studio — 1920×480")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        self._apply_window_flags()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.web = QWebEngineView(self)
        self.web.page().setBackgroundColor(QColor("#F2EDE2"))
        self.web.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.web.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.web)

        # Install event filter on WebEngine focus proxy to allow dragging when unlocked
        self.web.installEventFilter(self)
        if self.web.focusProxy():
            self.web.focusProxy().installEventFilter(self)

        self._setup_shortcuts()
        self._setup_tray()
        self._load_page()

        if preview:
            self.move_to_preview()
        else:
            self.snap_to_subscreen()

    def _apply_window_flags(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self.topmost:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_visible = self.isVisible()
        geom = self.geometry()
        self.setWindowFlags(flags)
        if was_visible:
            self.setGeometry(geom)
            self.show()

    def _load_page(self) -> None:
        page = "flight.html" if self.theme == "flight" else "ai.html"
        url = f"http://127.0.0.1:{self.port}/{page}?demo={1 if self.demo_mode else 0}"
        self.web.setUrl(QUrl(url))

    def snap_to_subscreen(self) -> None:
        screen = _find_subscreen(self.app, self.target_w, self.target_h)
        if screen is None:
            self.move_to_preview()
            return
        self.preview_mode = False
        g: QRect = screen.geometry()
        self.setGeometry(g)
        self.show()
        if self.windowHandle() is not None:
            self.windowHandle().setScreen(screen)
            self.setGeometry(g)
        self.raise_()

    def move_to_preview(self) -> None:
        self.preview_mode = True
        self.locked = False
        primary = self.app.primaryScreen()
        g = primary.availableGeometry() if primary else QRect(0, 0, 1920, 1080)
        w = min(1280, max(960, int(g.width() * 0.65)))
        h = int(round(w / 4.0))
        x = g.left() + (g.width() - w) // 2
        y = g.bottom() - h - 48
        self.setGeometry(x, y, w, h)
        self.show()
        self.raise_()

    def toggle_screen_mode(self) -> None:
        if self.preview_mode:
            self.snap_to_subscreen()
        else:
            self.move_to_preview()

    def toggle_demo(self) -> None:
        self.demo_mode = not self.demo_mode
        self.web.page().runJavaScript(f"window.setDemoMode && window.setDemoMode({'true' if self.demo_mode else 'false'});")
        self._sync_menu_checks()

    def toggle_lock(self) -> None:
        self.locked = not self.locked
        self._sync_menu_checks()

    def toggle_topmost(self) -> None:
        self.topmost = not self.topmost
        self._apply_window_flags()
        self._sync_menu_checks()

    def toggle_color_theme(self) -> None:
        self.web.page().runJavaScript("window.toggleColorTheme && window.toggleColorTheme();")

    def toggle_autostart(self) -> None:
        target = not is_autostart_enabled(self.theme)
        res = set_autostart(self.theme, target)
        enabled = "true" if res.get("enabled") else "false"
        self.web.page().runJavaScript(f"window.syncAutostartUI && window.syncAutostartUI({enabled});")
        self._sync_menu_checks()

    def force_refresh(self) -> None:
        self.web.page().runJavaScript("fetch('/api/refresh').then(() => location.reload());")

    # ------------------------------------------------------------------
    # Shortcuts, context menu & system tray
    # ------------------------------------------------------------------
    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("C"), self, self.toggle_color_theme)
        QShortcut(QKeySequence("D"), self, self.toggle_demo)
        QShortcut(QKeySequence("L"), self, self.toggle_lock)
        QShortcut(QKeySequence("T"), self, self.toggle_topmost)
        QShortcut(QKeySequence("M"), self, self.toggle_screen_mode)
        QShortcut(QKeySequence("F5"), self, self.force_refresh)
        QShortcut(QKeySequence("Escape"), self, self.close)

    def _build_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background:#0F141D; color:#F1F5FB; border:1px solid #263042; padding:6px; border-radius:8px; }"
            "QMenu::item { padding:6px 18px; border-radius:4px; }"
            "QMenu::item:selected { background:#1D2738; }"
            "QMenu::separator { height:1px; background:#232C3D; margin:5px 8px; }"
        )
        act_sub = QAction("贴合 1920×480 副屏 (M)", menu)
        act_sub.triggered.connect(self.snap_to_subscreen)
        menu.addAction(act_sub)

        act_prev = QAction("移至主屏预览窗口", menu)
        act_prev.triggered.connect(self.move_to_preview)
        menu.addAction(act_prev)

        menu.addSeparator()

        act_color = QAction("切换米白 / 暗黑背景 (C)", menu)
        act_color.triggered.connect(self.toggle_color_theme)
        menu.addAction(act_color)

        act_demo = QAction("演示数据模式 (D)", menu, checkable=True, checked=self.demo_mode)
        act_demo.triggered.connect(self.toggle_demo)
        menu.addAction(act_demo)

        act_top = QAction("窗口保持置顶 (T)", menu, checkable=True, checked=self.topmost)
        act_top.triggered.connect(self.toggle_topmost)
        menu.addAction(act_top)

        act_lock = QAction("锁定窗口位置 (L)", menu, checkable=True, checked=self.locked)
        act_lock.triggered.connect(self.toggle_lock)
        menu.addAction(act_lock)

        act_auto = QAction("开机自动启动", menu, checkable=True, checked=is_autostart_enabled(self.theme))
        act_auto.triggered.connect(self.toggle_autostart)
        menu.addAction(act_auto)

        act_ref = QAction("立即刷新数据 (F5)", menu)
        act_ref.triggered.connect(self.force_refresh)
        menu.addAction(act_ref)

        menu.addSeparator()

        act_quit = QAction("退出副屏窗口 (Esc)", menu)
        act_quit.triggered.connect(self.close)
        menu.addAction(act_quit)
        return menu

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = self._build_menu()
        menu.exec(self.web.mapToGlobal(pos))

    def _setup_tray(self) -> None:
        color = "#38BDF8" if self.theme == "flight" else "#A58BFF"
        letter = "F" if self.theme == "flight" else "A"
        self.tray = QSystemTrayIcon(_make_tray_icon(color, letter), self)
        self.tray.setToolTip("模拟飞行副屏 (1920×480)" if self.theme == "flight" else "AI 监控副屏 (1920×480)")
        self._tray_menu = self._build_menu()
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(self._on_tray_click)
        self.tray.show()

    def _sync_menu_checks(self) -> None:
        self._tray_menu = self._build_menu()
        self.tray.setContextMenu(self._tray_menu)

    def _on_tray_click(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.snap_to_subscreen()

    def eventFilter(self, obj, event) -> bool:
        if not self.locked:
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            elif event.type() == QEvent.Type.MouseMove and self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
                self.move(event.globalPosition().toPoint() - self._drag_pos)
            elif event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_pos = None
        return super().eventFilter(obj, event)

    def closeEvent(self, event) -> None:
        self.tray.hide()
        super().closeEvent(event)
        self.app.quit()


def main() -> int:
    parser = argparse.ArgumentParser(description="Frameless 1920x480 sub-screen theme host")
    parser.add_argument("--theme", choices=("flight", "ai"), required=True)
    parser.add_argument("--demo", action="store_true", help="Start in demo preview mode")
    parser.add_argument("--preview", action="store_true", help="Open on primary screen preview instead of sub-screen")
    args = parser.parse_args()

    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu-vsync --autoplay-policy=no-user-gesture-required")

    server = EmbeddedTelemetryServer(mode=args.theme, port=0)
    port = server.start()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)

    win = FramelessSubscreenWindow(app, theme=args.theme, port=port, demo=args.demo, preview=args.preview)
    code = app.exec()
    server.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
