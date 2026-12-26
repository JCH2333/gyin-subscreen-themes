# -*- coding: utf-8 -*-
"""
1920×480 副屏统一无边框窗口宿主（PySide6 + QtWebEngineView）
=====================================================================
统一单入口启动，自动恢复上次使用的界面（「模拟飞行」或「AI 工作台」）：
  pythonw window_host.py                  # 自动打开上次使用的界面（默认 AI 工作台）
  pythonw window_host.py --theme flight   # 指定启动模拟飞行副屏
  pythonw window_host.py --theme ai       # 指定启动 AI 工作台副屏

特性：
  - 单实例保护：重复启动或切换界面时，先彻底关闭前一个窗口与后台采集，再打开新界面
  - 统一开机自启：两个界面共享并继承同一条开机自启开关（GyinSubscreen），开机恢复上次界面
  - 共享视觉与窗口状态：切换界面自动继承米白/暗黑背景、副屏/主屏预览、锁定与置顶状态
  - 快捷键：
      [S] 一键切换「模拟飞行 ↔ AI 工作台」（关闭当前，打开另一个）
      [C] 切换米白 / 暗黑背景
      [M] 在 1920×480 副屏贴合与主屏预览窗口之间切换
      [D] 演示数据 / 实时数据切换
      [F5] 立即刷新采集
      [L] 锁定位置 / 解锁左键拖动
      [T] 窗口置顶开关
      [Esc] 退出
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psutil

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget, QVBoxLayout

from backend.autostart import is_autostart_enabled, migrate_legacy_autostart, resolve_pythonw, set_autostart
from backend.server import EmbeddedTelemetryServer, load_config
from backend.state import clear_instance_info, load_state, read_instance_info, save_state, write_instance_info


def _close_existing_instances() -> None:
    """Ensure any previously running window_host.py instance is cleanly closed before opening."""
    my_pid = os.getpid()

    # 1. Try graceful HTTP /api/quit on recorded instance first
    info = read_instance_info()
    if info:
        old_pid = int(info.get("pid") or 0)
        old_port = int(info.get("port") or 0)
        if old_pid and old_pid != my_pid and psutil.pid_exists(old_pid):
            try:
                proc = psutil.Process(old_pid)
                cmdline = " ".join(proc.cmdline()).lower()
                if "window_host.py" in cmdline:
                    if old_port > 0:
                        try:
                            req = urllib.request.Request(
                                f"http://127.0.0.1:{old_port}/api/quit",
                                data=b"{}",
                                headers={"Content-Type": "application/json"},
                                method="POST",
                            )
                            urllib.request.urlopen(req, timeout=0.6).read()
                        except Exception:
                            pass
                    try:
                        proc.wait(timeout=2.2)
                    except psutil.TimeoutExpired:
                        proc.terminate()
                        try:
                            proc.wait(timeout=1.5)
                        except psutil.TimeoutExpired:
                            proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

    # 2. Catch any older/orphan window_host.py process that didn't write instance file
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = int(proc.info.get("pid") or 0)
            if not pid or pid == my_pid:
                continue
            name = (proc.info.get("name") or "").lower()
            if not name.startswith("python"):
                continue
            cmd = " ".join(proc.info.get("cmdline") or []).lower()
            if "window_host.py" in cmd and "-c" not in (proc.info.get("cmdline") or []):
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except psutil.TimeoutExpired:
                    proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue


def _spawn_theme_process(target: str, demo: bool = False, preview: bool = False) -> None:
    """Launch a fresh detached window_host.py process for the target theme (no console window)."""
    exe = resolve_pythonw() if sys.platform == "win32" else sys.executable
    args = [exe, str(ROOT_DIR / "window_host.py"), "--theme", target]
    if demo:
        args.append("--demo")
    if preview:
        args.append("--preview")

    kwargs: dict = {
        "cwd": str(ROOT_DIR),
        "close_fds": True,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    subprocess.Popen(args, **kwargs)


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
    switch_requested = Signal(str)
    quit_requested = Signal()

    def __init__(
        self,
        app: QApplication,
        server: EmbeddedTelemetryServer,
        theme: str,
        port: int,
        state: dict,
        demo: bool = False,
        preview: bool = False,
    ) -> None:
        super().__init__()
        self.app = app
        self.server = server
        self.theme = theme
        self.port = port
        self.demo_mode = demo
        self.locked = bool(state.get("locked", True))
        self.topmost = bool(state.get("topmost", True))
        self.preview_mode = preview
        self._color_mode = state.get("color_mode", "light")
        self._drag_pos: QPoint | None = None
        self._switching = False

        cfg = load_config().get("target_display", {})
        self.target_w = int(cfg.get("width", 1920))
        self.target_h = int(cfg.get("height", 480))

        self.setWindowTitle("模拟飞行副屏 — 1920×480" if theme == "flight" else "AI 工作台副屏 — 1920×480")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, True)
        self._apply_window_flags()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.web = QWebEngineView(self)
        # Disable unused heavy Chromium features to keep GPU & RAM minimal
        ws = self.web.settings()
        for attr_name in (
            "WebGLEnabled",
            "Accelerated2dCanvasEnabled",
            "PluginsEnabled",
            "PdfViewerEnabled",
            "FullScreenSupportEnabled",
            "ScreenCaptureEnabled",
            "DnsPrefetchEnabled",
        ):
            attr = getattr(QWebEngineSettings.WebAttribute, attr_name, None)
            if attr is not None:
                ws.setAttribute(attr, False)
        prof = self.web.page().profile()
        prof.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        prof.setHttpCacheMaximumSize(8 * 1024 * 1024)

        self.web.page().setBackgroundColor(QColor("#F2EDE2" if self._color_mode == "light" else "#080A0F"))
        self.web.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.web.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.web)

        self.web.installEventFilter(self)
        if self.web.focusProxy():
            self.web.focusProxy().installEventFilter(self)

        self.switch_requested.connect(self._perform_switch, Qt.ConnectionType.QueuedConnection)
        self.quit_requested.connect(self.close, Qt.ConnectionType.QueuedConnection)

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
        url = f"http://127.0.0.1:{self.port}/{page}?demo={1 if self.demo_mode else 0}&theme={self._color_mode}"
        self.web.setUrl(QUrl(url))

    def snap_to_subscreen(self) -> None:
        screen = _find_subscreen(self.app, self.target_w, self.target_h)
        if screen is None:
            self.move_to_preview()
            return
        self.preview_mode = False
        save_state(preview_mode=False)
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
        save_state(preview_mode=True, locked=False)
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
        save_state(locked=self.locked)
        self._sync_menu_checks()

    def toggle_topmost(self) -> None:
        self.topmost = not self.topmost
        save_state(topmost=self.topmost)
        self._apply_window_flags()
        self._sync_menu_checks()

    def toggle_color_theme(self) -> None:
        self.web.page().runJavaScript("window.toggleColorTheme && window.toggleColorTheme();")

    def toggle_autostart(self) -> None:
        target = not is_autostart_enabled()
        res = set_autostart(target)
        enabled = "true" if res.get("enabled") else "false"
        self.web.page().runJavaScript(f"window.syncAutostartUI && window.syncAutostartUI({enabled});")
        self._sync_menu_checks()

    def force_refresh(self) -> None:
        self.web.page().runJavaScript("fetch('/api/refresh').then(() => location.reload());")

    def request_switch(self, target: str | None = None) -> None:
        t = target if target in ("flight", "ai") else ("flight" if self.theme == "ai" else "ai")
        self.switch_requested.emit(t)

    def _perform_switch(self, target: str) -> None:
        """Close current window and stop its collector completely, then launch the target interface."""
        if self._switching or target not in ("flight", "ai") or target == self.theme:
            return
        self._switching = True
        save_state(
            last_theme=target,
            preview_mode=self.preview_mode,
            locked=self.locked,
            topmost=self.topmost,
        )
        # Close visual window & tray first
        try:
            self.tray.hide()
        except Exception:
            pass
        self.hide()
        self.app.processEvents()

        # Shut down current collector & local HTTP server cleanly before spawning next process
        clear_instance_info(os.getpid())
        try:
            self.server.stop()
        except Exception:
            pass

        _spawn_theme_process(target=target, demo=self.demo_mode, preview=self.preview_mode)
        self.close()

    # ------------------------------------------------------------------
    # Shortcuts, context menu & system tray
    # ------------------------------------------------------------------
    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("S"), self, self.request_switch)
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
        other_label = "切换到 模拟飞行副屏 (S)" if self.theme == "ai" else "切换到 AI 工作台副屏 (S)"
        act_switch = QAction(other_label, menu)
        act_switch.triggered.connect(lambda: self.request_switch())
        menu.addAction(act_switch)

        menu.addSeparator()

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

        act_auto = QAction("开机自动启动（双界面共享）", menu, checkable=True, checked=is_autostart_enabled())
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
        self.tray.setToolTip("模拟飞行副屏 (1920×480)" if self.theme == "flight" else "AI 工作台副屏 (1920×480)")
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
        try:
            self.tray.hide()
        except Exception:
            pass
        super().closeEvent(event)
        self.app.quit()


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified frameless 1920x480 sub-screen theme host")
    parser.add_argument("--theme", choices=("flight", "ai"), default=None, help="Theme to launch (defaults to last active)")
    parser.add_argument("--demo", action="store_true", help="Start in demo preview mode")
    parser.add_argument("--preview", action="store_true", help="Open on primary screen preview instead of sub-screen")
    args = parser.parse_args()

    # Seamlessly migrate any legacy split autostart keys to unified GyinSubscreen
    migrate_legacy_autostart()

    # Close any existing window instance before opening the new one
    _close_existing_instances()

    state = load_state()
    theme = args.theme if args.theme in ("flight", "ai") else state.get("last_theme", "ai")
    preview = True if args.preview else bool(state.get("preview_mode", False))
    save_state(last_theme=theme)

    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    # Zero-GPU low-CPU Chromium flags: never steal GPU/VRAM from MSFS 2024 or other 3D apps
    os.environ.setdefault(
        "QTWEBENGINE_CHROMIUM_FLAGS",
        "--disable-gpu --disable-gpu-compositing --disable-background-networking "
        "--disable-extensions --disable-sync --disable-component-update "
        "--disable-features=Translate,MediaRouter --autoplay-policy=no-user-gesture-required",
    )

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)

    win_holder: list[FramelessSubscreenWindow] = []

    def _on_switch(target: str) -> None:
        if win_holder:
            win_holder[0].switch_requested.emit(target)

    def _on_quit() -> None:
        if win_holder:
            win_holder[0].quit_requested.emit()

    server = EmbeddedTelemetryServer(mode=theme, port=0, on_switch=_on_switch, on_quit=_on_quit)
    port = server.start()
    write_instance_info(os.getpid(), port, theme)

    win = FramelessSubscreenWindow(app, server=server, theme=theme, port=port, state=state, demo=args.demo, preview=preview)
    win_holder.append(win)
    code = app.exec()

    clear_instance_info(os.getpid())
    server.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
