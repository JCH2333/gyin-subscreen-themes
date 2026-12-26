# -*- coding: utf-8 -*-
"""
轻量本地 HTTP 遥测与静态页面服务（仅绑定 127.0.0.1）
可嵌入单个无边框窗口（port=0 零端口冲突），支持跨界面共享状态、统一开机自启与切换控制。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .ai_collector import AICollector
from .autostart import is_autostart_enabled, set_autostart
from .flight_collector import FlightCollector
from .state import load_state, save_state


ROOT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT_DIR / "web"
CONFIG_PATH = ROOT_DIR / "config.json"
LOCAL_CONFIG_PATH = ROOT_DIR / "config.local.json"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    for p in (CONFIG_PATH, LOCAL_CONFIG_PATH):
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg = _deep_merge(cfg, loaded)
            except Exception:
                pass
    return cfg


class EmbeddedTelemetryServer:
    """In-process loopback HTTP server that serves static web assets + JSON APIs."""

    def __init__(
        self,
        mode: str = "both",
        port: int = 0,
        on_switch: Callable[[str], None] | None = None,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.cfg = load_config()
        self.mode = mode
        self.on_switch = on_switch
        self.on_quit = on_quit
        self.flight: FlightCollector | None = FlightCollector(self.cfg) if mode in ("flight", "both") else None
        self.ai: AICollector | None = AICollector(self.cfg) if mode in ("ai", "both") else None
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = port

    def start(self) -> int:
        if self.flight:
            self.flight.start()
        if self.ai:
            self.ai.start()

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, obj: Any, status: int = 200) -> None:
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def _read_json_body(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if 0 < length <= 8192:
                    try:
                        data = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
                        return data if isinstance(data, dict) else {}
                    except Exception:
                        return {}
                return {}

            def _serve_file(self, rel: str) -> None:
                clean = rel.lstrip("/") or "ai.html"
                target = (WEB_DIR / clean).resolve()
                if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
                    self.send_error(404, "Not Found")
                    return
                ctype, _ = mimetypes.guess_type(str(target))
                if target.suffix == ".js":
                    ctype = "application/javascript; charset=utf-8"
                elif target.suffix == ".css":
                    ctype = "text/css; charset=utf-8"
                elif target.suffix == ".html":
                    ctype = "text/html; charset=utf-8"
                elif target.suffix == ".svg":
                    ctype = "image/svg+xml"
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                demo = qs.get("demo", ["0"])[0] in ("1", "true", "yes")
                path = parsed.path

                if path == "/api/health":
                    self._send_json({"ok": True, "mode": parent.mode})
                elif path == "/api/flight":
                    if parent.flight is None:
                        self._send_json({"error": "flight collector disabled"}, 404)
                    else:
                        self._send_json(parent.flight.get_snapshot(demo=demo))
                elif path == "/api/ai":
                    if parent.ai is None:
                        self._send_json({"error": "ai collector disabled"}, 404)
                    else:
                        self._send_json(parent.ai.get_snapshot(demo=demo))
                elif path == "/api/autostart":
                    self._send_json({"ok": True, "enabled": is_autostart_enabled()})
                elif path == "/api/state":
                    st = load_state()
                    st["autostart"] = is_autostart_enabled()
                    st["mode"] = parent.mode
                    self._send_json({"ok": True, **st})
                elif path == "/api/refresh":
                    if parent.flight:
                        parent.flight.force_refresh()
                    if parent.ai:
                        parent.ai.force_refresh()
                    self._send_json({"ok": True})
                else:
                    self._serve_file(path)

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                body = self._read_json_body()

                if path == "/api/autostart":
                    if "enabled" in body:
                        target_enabled = bool(body["enabled"])
                    else:
                        target_enabled = not is_autostart_enabled()
                    res = set_autostart(target_enabled)
                    self._send_json(res, 200 if res.get("ok") else 400)
                elif path == "/api/state":
                    updates = {}
                    if body.get("color_mode") in ("light", "dark"):
                        updates["color_mode"] = body["color_mode"]
                    if body.get("last_theme") in ("flight", "ai"):
                        updates["last_theme"] = body["last_theme"]
                    st = save_state(**updates)
                    self._send_json({"ok": True, **st})
                elif path == "/api/switch":
                    target = str(body.get("target") or "").strip().lower()
                    if target not in ("flight", "ai"):
                        target = "flight" if parent.mode == "ai" else "ai"
                    save_state(last_theme=target)
                    host_switched = parent.on_switch is not None
                    self._send_json({"ok": True, "target": target, "host_switched": host_switched})
                    if parent.on_switch is not None:
                        threading.Thread(target=parent.on_switch, args=(target,), daemon=True).start()
                elif path == "/api/quit":
                    self._send_json({"ok": True})
                    if parent.on_quit is not None:
                        threading.Thread(target=parent.on_quit, daemon=True).start()
                else:
                    self.send_error(404, "Not Found")

        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="TelemetryHTTP", daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self.flight:
            self.flight.stop()
        if self.ai:
            self.ai.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sub-screen telemetry server")
    parser.add_argument("--mode", choices=("flight", "ai", "both"), default="both")
    parser.add_argument("--port", type=int, default=18480)
    args = parser.parse_args()
    srv = EmbeddedTelemetryServer(mode=args.mode, port=args.port)
    port = srv.start()
    print(f"Telemetry server listening on http://127.0.0.1:{port} (mode={args.mode})")
    try:
        while True:
            threading.Event().wait(1.0)
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
