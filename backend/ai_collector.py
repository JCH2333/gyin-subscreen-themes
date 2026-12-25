# -*- coding: utf-8 -*-
"""
AI 监控副屏数据采集器（DSH / Codex / Claude / Antigravity）
=====================================================================
100% 合法只读，复用用户现有 QuotaCard（collect.py）与本地用量账本（sources.js）接口：
  1. DSH (DeepSeek Harness):
     - 用量：复用 quotacard config.json 的 opendesign http-json 接口（5h / 7d 额度与重置时间）
             + 本地 ~/.dsh/dsh-usage/usage-ledger.json 今日调用统计
     - 状态：检测 DeepSeek Harness 进程 + ~/.dsh/sessions/**/*.jsonl* 近期写入时间 + 窗口标题
  2. Codex (OpenAI):
     - 用量：本地 ~/.codex/sessions/**/rollout-*.jsonl 尾部 rate_limits（含耗尽窗口历史回溯）
     - 状态：检测 codex.exe 进程 + 会话 JSONL 写入活跃度
  3. Claude (Anthropic):
     - 用量：优先 ~/.claude/plugins/store/usage-band_*.json & token-weather-usage_inline-*.json；
             若缺失则回退读取本机 %LOCALAPPDATA%\\Claude-Data\\claude_*\\plan-usage-history.json
     - 状态：检测 claude/Claude 进程 + ~/.claude/projects 与 Claude-Data 会话活跃度
  4. Antigravity (Google Gemini):
     - 用量：本地 %LOCALAPPDATA%\\AntigravityContextMeter\\accounts_v1.json（5h / 7d 池与重置倒计时）
     - 状态：检测 Antigravity.exe 进程 + ~/.gemini/antigravity/brain/* transcript.jsonl 写入活跃度
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psutil


HOME = Path.home()


def _num(v: Any, default: float | None = None) -> float | None:
    try:
        if v is None or isinstance(v, bool):
            return default
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return default
        return f
    except (TypeError, ValueError):
        return default


def _iso_to_epoch(s: Any) -> int | None:
    if not s:
        return None
    txt = str(s).strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        d = dt.datetime.fromisoformat(txt)
    except ValueError:
        try:
            d = dt.datetime.strptime(txt[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return int(d.timestamp())


def _pick_win(seconds: float | None) -> tuple[str | None, str | None]:
    if seconds is None:
        return None, None
    if abs(seconds - 18000) <= 90:
        return "five_hour", "5H"
    if abs(seconds - 604800) <= 3600:
        return "seven_day", "7D"
    if seconds >= 86400:
        return f"w{int(seconds)}", f"{round(seconds / 86400)}D"
    return f"w{int(seconds)}", f"{round(seconds / 3600)}H"


def _dig(obj: Any, path: str | None, default: Any = None) -> Any:
    if not path:
        return default
    cur = obj
    for seg in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(seg)
        elif isinstance(cur, list):
            try:
                cur = cur[int(seg)]
            except (ValueError, IndexError):
                return default
        else:
            return default
        if cur is None:
            return default
    return cur


def _format_reset_left(resets_at: int | None, now: float) -> str:
    if not resets_at:
        return "—"
    d = int(resets_at - now)
    if d <= 0:
        return "已重置"
    days = d // 86400
    hrs = (d % 86400) // 3600
    mins = (d % 3600) // 60
    if days > 0:
        return f"{days}天{hrs}时"
    if hrs > 0:
        return f"{hrs}时{mins:02d}分"
    return f"{mins}分"


def _newest_mtime(patterns: list[str]) -> tuple[float, str]:
    best_t = 0.0
    best_p = ""
    for pat in patterns:
        for p in glob.glob(pat, recursive=True):
            try:
                mt = os.path.getmtime(p)
                if mt > best_t:
                    best_t = mt
                    best_p = p
            except OSError:
                continue
    return best_t, best_p


def _enum_window_titles() -> dict[int, str]:
    """Read visible top-level window titles by PID using Win32 user32 (read-only)."""
    titles: dict[int, str] = {}
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            text = buf.value.strip()
            if not text:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value and pid.value not in titles:
                titles[pid.value] = text
            return True

        user32.EnumWindows(enum_proc(cb), 0)
    except Exception:
        pass
    return titles


class AICollector:
    """Thread-safe collector for DSH, Codex, Claude, and Antigravity quotas + live status."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg.get("ai", {})
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._quota_cache: dict[str, dict[str, Any]] = {}
        self._last_quota_poll = 0.0
        self._last_quota_ok_at = 0

        self._latest: dict[str, Any] = {
            "agents": [],
            "summary": {"active_count": 0, "running_count": 0, "total": 4},
            "quota_updated_at": 0,
        }

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="AICollector", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def force_refresh(self) -> None:
        self._last_quota_poll = 0.0

    def get_snapshot(self, demo: bool = False) -> dict[str, Any]:
        if demo:
            return self._build_demo_snapshot()
        with self._lock:
            snap = json.loads(json.dumps(self._latest))
        now = time.time()
        snap["server_time"] = now
        snap["local_time"] = dt.datetime.now().strftime("%H:%M:%S")
        snap["local_date"] = dt.datetime.now().strftime("%Y.%m.%d")
        # Refresh dynamic countdown labels cleanly on every read
        for ag in snap.get("agents", []):
            for w in ag.get("windows", []):
                w["reset_left"] = _format_reset_left(w.get("resets_at"), now)
        return snap

    def _run_loop(self) -> None:
        status_sec = max(1.0, float(self.cfg.get("status_poll_sec", 2)))
        while not self._stop.is_set():
            t0 = time.time()
            try:
                self._tick()
            except Exception:
                pass
            self._stop.wait(max(0.5, status_sec - (time.time() - t0)))

    def _tick(self) -> None:
        now = time.time()
        quota_sec = max(10.0, float(self.cfg.get("quota_poll_sec", 30)))
        if now - self._last_quota_poll >= quota_sec or not self._quota_cache:
            self._last_quota_poll = now
            self._poll_all_quotas()
            self._last_quota_ok_at = int(now)

        statuses = self._poll_live_statuses(now)
        agents = self._assemble_agents(statuses, now)
        active_count = sum(1 for a in agents if a["state"] == "working")
        running_count = sum(1 for a in agents if a["state"] in ("working", "recent", "idle"))

        snap = {
            "demo": False,
            "agents": agents,
            "summary": {
                "active_count": active_count,
                "running_count": running_count,
                "total": len(agents),
                "cpu_pct": round(psutil.cpu_percent(interval=None)),
                "ram_pct": round(psutil.virtual_memory().percent),
            },
            "quota_updated_at": self._last_quota_ok_at,
        }
        with self._lock:
            self._latest = snap

    # ------------------------------------------------------------------
    # Quota readers (same legal endpoints as QuotaCard collect.py)
    # ------------------------------------------------------------------
    def _load_quotacard_cfg(self) -> dict[str, Any]:
        raw_path = (self.cfg.get("quotacard_config_path") or "").strip()
        if not raw_path:
            return {}
        p = Path(os.path.expandvars(os.path.expanduser(raw_path)))
        if not p.is_file():
            return {}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _poll_all_quotas(self) -> None:
        qc_cfg = self._load_quotacard_cfg()
        cards_by_id = {c.get("id"): c for c in (qc_cfg.get("cards") or []) if isinstance(c, dict)}

        self._quota_cache["dsh"] = self._quota_dsh(cards_by_id.get("opendesign") or {})
        self._quota_cache["codex"] = self._quota_codex()
        self._quota_cache["claude"] = self._quota_claude()
        self._quota_cache["antigravity"] = self._quota_antigravity(cards_by_id.get("gemini") or {})

    # --- 1. DSH (OpenDesign Go / DeepSeek Harness) ---
    def _quota_dsh(self, card: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "plan": "OpenDesign Go", "windows": [], "today_calls": None}
        # Today's local ledger stats (read-only)
        ledger_path = HOME / ".dsh" / "dsh-usage" / "usage-ledger.json"
        if ledger_path.is_file():
            try:
                led = json.loads(ledger_path.read_text(encoding="utf-8", errors="replace"))
                today = dt.datetime.now().strftime("%Y-%m-%d")
                day_rec = (led.get("days") or {}).get(today)
                if isinstance(day_rec, dict):
                    calls = 0
                    tokens = 0
                    for v in day_rec.values():
                        if isinstance(v, dict):
                            calls += int(v.get("calls") or v.get("requests") or 0)
                            tokens += int(v.get("totalTokens") or v.get("inputTokens") or 0) + int(v.get("outputTokens") or 0)
                    if calls > 0:
                        out["today_calls"] = calls
                    if tokens > 0:
                        out["today_tokens"] = tokens
            except Exception:
                pass

        # Configured http-json endpoint (exact same request as quotacard collect.py)
        h = card.get("http") or {}
        url = h.get("url")
        headers = {"Accept": "application/json", "User-Agent": "QuotaCard/1.0"}
        if isinstance(h.get("headers"), dict):
            headers.update({str(k): str(v) for k, v in h["headers"].items()})

        # Fallback to ~/.dsh/opendesign-usage.json if quotacard config missing
        if not url:
            od_file = HOME / ".dsh" / "opendesign-usage.json"
            if od_file.is_file():
                try:
                    od = json.loads(od_file.read_text(encoding="utf-8"))
                    ws = od.get("workspaceID")
                    ck = od.get("cookie")
                    if ws and ck:
                        url = f"https://amr-api.open-design.ai/api/v1/workspaces/{ws}/billing/coding-plan-usage"
                        headers["Cookie"] = ck
                except Exception:
                    pass

        if not url:
            out["note"] = "未配置 OpenDesign 接口"
            return out

        try:
            req = urllib.request.Request(url, headers=headers, method=(h.get("method") or "GET").upper())
            with urllib.request.urlopen(req, timeout=12) as r:
                payload = json.loads(r.read().decode("utf-8", errors="replace"))
            jp = h.get("jsonPath") or {
                "windows": "windows",
                "used": "usedCredits",
                "limit": "limitCredits",
                "resetsAt": "resetsAt",
                "duration": "durationSeconds",
            }
            wins = _dig(payload, jp.get("windows"), None)
            if isinstance(wins, list):
                for w in wins:
                    if not isinstance(w, dict):
                        continue
                    used = _num(_dig(w, jp.get("used")))
                    limit = _num(_dig(w, jp.get("limit")))
                    pct = (used / limit * 100.0) if (used is not None and limit) else used
                    dur = _num(_dig(w, jp.get("duration")))
                    k, label = _pick_win(dur)
                    resets = _dig(w, jp.get("resetsAt"))
                    resets_ep = int(resets) if isinstance(resets, (int, float)) else _iso_to_epoch(resets)
                    out["windows"].append({
                        "key": k or "window",
                        "label": label or "WIN",
                        "used_percent": round(max(0.0, min(100.0, pct)), 1) if pct is not None else None,
                        "resets_at": resets_ep,
                    })
                out["ok"] = bool(out["windows"])
                out["captured_at"] = int(time.time())
        except Exception as e:
            out["note"] = f"接口暂不可达 ({type(e).__name__})"
        return out

    # --- 2. Codex (OpenAI local sessions JSONL) ---
    @staticmethod
    def _codex_tail(f: str, max_bytes: int = 262144) -> dict[str, Any] | None:
        with open(f, "rb") as fh:
            fh.seek(0, 2)
            pos = fh.tell()
            data = b""
            while pos > 0 and len(data) < max_bytes:
                step = min(65536, pos)
                pos -= step
                fh.seek(pos)
                data = fh.read(step) + data
                for ln in reversed(data.split(b"\n")):
                    if b"rate_limits" in ln and b"token_count" in ln:
                        try:
                            return json.loads(ln.decode("utf-8", "replace"))
                        except ValueError:
                            continue
        return None

    def _quota_codex(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "plan": "Codex", "windows": []}
        base = HOME / ".codex" / "sessions"
        files = sorted(glob.glob(str(base / "**" / "rollout-*.jsonl"), recursive=True),
                       key=os.path.getmtime, reverse=True)
        if not files:
            out["note"] = "无本地会话记录"
            return out
        f = files[0]
        obj = self._codex_tail(f)
        if not obj:
            out["note"] = "会话无额度字段"
            return out
        rl = (obj.get("payload") or {}).get("rate_limits") or {}
        if rl.get("plan_type"):
            out["plan"] = str(rl["plan_type"]).upper()

        for key in ("primary", "secondary"):
            w = rl.get(key)
            if isinstance(w, dict):
                wm = _num(w.get("window_minutes"), 0) or 0
                k, label = _pick_win(wm * 60 if wm else None)
                out["windows"].append({
                    "key": k or key,
                    "label": label or (f"{int(wm)}M" if wm else "WIN"),
                    "used_percent": round(_num(w.get("used_percent"), 0.0) or 0.0, 1),
                    "resets_at": int(_num(w.get("resets_at")) or 0) or None,
                })

        if out["windows"]:
            out["ok"] = True
            out["captured_at"] = int(os.path.getmtime(f))
            return out

        # Exhausted-window fallback across recent sessions (exact logic from collect.py)
        now = time.time()
        for hf in files[:10]:
            try:
                hobj = self._codex_tail(hf)
            except OSError:
                continue
            hrl = ((hobj or {}).get("payload") or {}).get("rate_limits") or {}
            if hrl.get("primary") or hrl.get("secondary"):
                for key in ("primary", "secondary"):
                    w = hrl.get(key)
                    if not isinstance(w, dict):
                        continue
                    wm = _num(w.get("window_minutes"), 0) or 0
                    resets = _num(w.get("resets_at"))
                    k, label = _pick_win(wm * 60 if wm else None)
                    if resets and now < resets:
                        out["windows"].append({
                            "key": k or key,
                            "label": label or "WIN",
                            "used_percent": 100.0,
                            "resets_at": int(resets),
                            "exhausted": True,
                        })
                    elif resets:
                        out["windows"].append({
                            "key": k or key,
                            "label": label or "WIN",
                            "used_percent": 0.0,
                            "resets_at": int(resets),
                        })
                if out["windows"]:
                    out["ok"] = True
                    out["captured_at"] = int(os.path.getmtime(hf))
                    out["note"] = "额度待重置"
                    return out
        return out

    # --- 3. Claude (Plugin Store -> Claude-Data plan-usage-history.json fallback) ---
    def _quota_claude(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "plan": "Claude Pro", "windows": []}
        # Primary: ~/.claude/plugins/store (exact collect.py logic)
        store_dir = HOME / ".claude" / "plugins" / "store"
        cands = []
        for pat in ("usage-band_*.json", "token-weather-usage_inline-*.json"):
            cands += glob.glob(str(store_dir / pat))
        cands.sort(key=os.path.getmtime, reverse=True)
        for f in cands[:6]:
            try:
                raw = json.loads(Path(f).read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            quota = raw.get("usage-band:quota")
            if not quota and isinstance(raw.get("limits"), dict):
                quota = {"at": raw["limits"].get("at"), "list_raw": raw["limits"].get("list") or []}
            if not quota:
                continue
            for k, label in (("five_hour", "5H"), ("seven_day", "7D")):
                v = quota.get(k)
                if isinstance(v, dict) and _num(v.get("used_percent")) is not None:
                    out["windows"].append({
                        "key": k,
                        "label": label,
                        "used_percent": round(_num(v["used_percent"], 0.0) or 0.0, 1),
                        "resets_at": int(_num(v.get("resets_at")) or 0) or None,
                    })
            for it in quota.get("list_raw") or []:
                kind = it.get("kind")
                if kind in ("five_hour", "seven_day") and not any(w["key"] == kind for w in out["windows"]):
                    out["windows"].append({
                        "key": kind,
                        "label": "5H" if kind == "five_hour" else "7D",
                        "used_percent": round(_num(it.get("percentUsed"), 0.0) or 0.0, 1),
                        "resets_at": _iso_to_epoch(it.get("resetsAt")),
                    })
            if out["windows"]:
                out["ok"] = True
                hint = _num(quota.get("at"))
                out["captured_at"] = int(hint / 1000) if (hint and hint > 1e12) else int(os.path.getmtime(f))
                return out

        # Fallback: Local Claude-Data plan-usage-history.json (discovered on this PC)
        hist_files = sorted(
            glob.glob(str(HOME / "AppData" / "Local" / "Claude-Data" / "*" / "plan-usage-history.json")),
            key=os.path.getmtime,
            reverse=True,
        )
        for hf in hist_files:
            try:
                j = json.loads(Path(hf).read_text(encoding="utf-8", errors="replace"))
                samples = j.get("samples") or []
                non_empty = [s for s in samples if isinstance(s, dict) and isinstance(s.get("u"), dict) and ("fh" in s["u"] or "sd" in s["u"])]
                if not non_empty:
                    continue
                last = non_empty[-1]
                ts_sec = int((_num(last.get("t"), 0) or 0) / 1000)
                age_h = (time.time() - ts_sec) / 3600.0 if ts_sec else 999
                u = last["u"]
                if "fh" in u:
                    fh_val = _num(u.get("fh"), 0.0) or 0.0
                    # If snapshot is older than 5 hours, note cached status
                    out["windows"].append({
                        "key": "five_hour",
                        "label": "5H",
                        "used_percent": round(fh_val, 1),
                        "resets_at": (ts_sec + 18000) if (ts_sec and age_h < 5.0) else None,
                    })
                if "sd" in u:
                    sd_val = _num(u.get("sd"), 0.0) or 0.0
                    out["windows"].append({
                        "key": "seven_day",
                        "label": "7D",
                        "used_percent": round(sd_val, 1),
                        "resets_at": None,
                    })
                out["ok"] = bool(out["windows"])
                out["captured_at"] = ts_sec
                if age_h > 6:
                    d_str = dt.datetime.fromtimestamp(ts_sec).strftime("%m-%d %H:%M") if ts_sec else ""
                    out["stale"] = True
                    out["note"] = f"历史采样 {d_str}"
                return out
            except Exception:
                continue

        out["note"] = "未检测到 Claude 额度快照"
        return out

    # --- 4. Antigravity (ContextMeter accounts_v1.json) ---
    def _quota_antigravity(self, card: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "plan": "Google AI Pro", "windows": []}
        p = HOME / "AppData" / "Local" / "AntigravityContextMeter" / "accounts_v1.json"
        if not p.is_file():
            out["note"] = "未安装 ContextMeter"
            return out
        try:
            j = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            email = j.get("activeAccountEmail") or ""
            qs = ((j.get("accounts") or {}).get(email) or {}).get("quotaSnapshot") or {}
            if qs.get("planTierName"):
                out["plan"] = str(qs["planTierName"])
            want = (card.get("pool") or "gemini models").lower()
            pools = qs.get("pools") or []
            pool = next((x for x in pools if want in (x.get("title") or "").lower()), None)
            if pool is None and pools:
                pool = pools[0]
            if not pool:
                out["note"] = "无可用额度池"
                return out
            for b in pool.get("buckets") or []:
                rf = _num(b.get("remainingFraction"))
                if rf is None:
                    continue
                used = round(max(0.0, min(100.0, (1.0 - rf) * 100.0)), 1)
                wk = (b.get("windowKey") or "").lower()
                ws = b.get("windowShort") or ""
                if wk in ("five_hour", "5h") or ws.startswith("5"):
                    k, label = "five_hour", "5H"
                elif wk in ("seven_day", "7d") or ws.startswith("7"):
                    k, label = "seven_day", "7D"
                else:
                    k, label = wk or "win", (ws or wk or "WIN").upper()
                ra = _num(b.get("resetAtMs"))
                out["windows"].append({
                    "key": k,
                    "label": label,
                    "used_percent": used,
                    "resets_at": int(ra / 1000) if ra else None,
                })
            # Keep 5H before 7D for visual consistency across all 4 cards
            order = {"five_hour": 0, "seven_day": 1}
            out["windows"].sort(key=lambda x: order.get(x["key"], 9))
            fa = _num(qs.get("fetchedAtMs"))
            out["captured_at"] = int(fa / 1000) if fa else int(time.time())
            out["ok"] = bool(out["windows"])
        except Exception as e:
            out["note"] = f"读取失败 ({type(e).__name__})"
        return out

    # ------------------------------------------------------------------
    # Real-time working status engine (processes + active session files)
    # ------------------------------------------------------------------
    def _poll_live_statuses(self, now: float) -> dict[str, dict[str, Any]]:
        active_win = float(self.cfg.get("active_window_sec", 25))
        recent_win = float(self.cfg.get("recent_window_sec", 240))
        titles = _enum_window_titles()

        procs: dict[str, list[tuple[int, str]]] = {"dsh": [], "codex": [], "claude": [], "antigravity": []}
        try:
            for p in psutil.process_iter(["pid", "name"]):
                name = (p.info.get("name") or "").lower()
                pid = int(p.info.get("pid") or 0)
                title = titles.get(pid, "")
                if name in ("deepseek harness.exe", "dsh.exe") or name.startswith("dsh-"):
                    procs["dsh"].append((pid, title))
                elif name == "codex.exe" or name.startswith("codex-"):
                    procs["codex"].append((pid, title))
                elif name == "claude.exe":
                    procs["claude"].append((pid, title))
                elif name == "antigravity.exe":
                    procs["antigravity"].append((pid, title))
        except Exception:
            pass

        session_globs = {
            "dsh": [
                str(HOME / ".dsh" / "sessions" / "**" / "session*.jsonl*"),
                str(HOME / ".dsh" / "dsh-usage" / "usage-ledger.json"),
            ],
            "codex": [
                str(HOME / ".codex" / "sessions" / "**" / "rollout-*.jsonl"),
            ],
            "claude": [
                str(HOME / ".claude" / "projects" / "**" / "*.jsonl"),
                str(HOME / "AppData" / "Local" / "Claude-Data" / "*" / "claude-code-sessions" / "**" / "*.json"),
                str(HOME / "AppData" / "Local" / "Claude-Data" / "*" / "local-agent-mode-sessions" / "**" / "*.jsonl"),
            ],
            "antigravity": [
                str(HOME / ".gemini" / "antigravity" / "brain" / "*" / ".system_generated" / "logs" / "transcript.jsonl"),
                str(HOME / "AppData" / "Local" / "AntigravityContextMeter" / "task_quota_history_v1.json"),
            ],
        }

        result: dict[str, dict[str, Any]] = {}
        for key in ("dsh", "codex", "claude", "antigravity"):
            plist = procs[key]
            running = len(plist) > 0
            last_mt, _ = _newest_mtime(session_globs[key])
            age = (now - last_mt) if last_mt > 0 else 1e9

            # Pick cleanest non-empty window title
            win_title = next((t for _, t in plist if t), "")
            for suffix in (" — DeepSeek Harness", " - Antigravity", " — Antigravity", " - Claude"):
                if win_title.endswith(suffix):
                    win_title = win_title[: -len(suffix)].strip()

            if age <= active_win and running:
                state, state_label = "working", "工作中"
                state_cn = "正在执行"
            elif age <= recent_win and running:
                state, state_label = "recent", "刚活跃"
                state_cn = "近期活跃"
            elif running:
                state, state_label = "idle", "待机中"
                state_cn = "后台待机"
            elif age <= active_win:
                state, state_label = "working", "工作中"
                state_cn = "命令行运行"
            else:
                state, state_label = "offline", "未启动"
                state_cn = "未启动"

            result[key] = {
                "running": running,
                "proc_count": len(plist),
                "state": state,
                "state_label": state_label,
                "state_cn": state_cn,
                "last_active_sec": int(age) if last_mt > 0 else None,
                "window_title": win_title[:36],
            }
        return result

    def _assemble_agents(self, statuses: dict[str, dict[str, Any]], now: float) -> list[dict[str, Any]]:
        meta = [
            ("dsh", "DSH", "DeepSeek Harness", "#5B8CFF", "deepseek"),
            ("codex", "CODEX", "OpenAI Codex", "#2AD1A3", "openai"),
            ("claude", "CLAUDE", "Anthropic Claude", "#E88D5A", "anthropic"),
            ("antigravity", "ANTIGRAVITY", "Google Gemini", "#A58BFF", "gemini"),
        ]
        agents = []
        for aid, name, subtitle, accent, icon in meta:
            q = self._quota_cache.get(aid) or {"ok": False, "windows": []}
            st = statuses.get(aid) or {"state": "offline", "state_label": "OFFLINE", "state_cn": "未启动"}
            windows = []
            for w in q.get("windows") or []:
                windows.append({
                    "key": w.get("key", "win"),
                    "label": w.get("label", "WIN"),
                    "used_percent": w.get("used_percent"),
                    "resets_at": w.get("resets_at"),
                    "reset_left": _format_reset_left(w.get("resets_at"), now),
                    "exhausted": bool(w.get("exhausted")),
                })
            # Determine primary headline percentage (prefer 7D if 5H missing, else 5H + 7D both shown)
            primary_pct = None
            for w in windows:
                if w["key"] == "five_hour" and w["used_percent"] is not None:
                    primary_pct = w["used_percent"]
                    break
            if primary_pct is None and windows:
                primary_pct = windows[0].get("used_percent")

            agents.append({
                "id": aid,
                "name": name,
                "subtitle": subtitle,
                "accent": accent,
                "icon": icon,
                "plan": q.get("plan") or "",
                "quota_ok": bool(q.get("ok")),
                "stale": bool(q.get("stale")),
                "note": q.get("note") or "",
                "primary_pct": primary_pct,
                "windows": windows,
                "today_calls": q.get("today_calls"),
                **st,
            })
        return agents

    def _build_demo_snapshot(self) -> dict[str, Any]:
        now = time.time()
        return {
            "demo": True,
            "server_time": now,
            "local_time": dt.datetime.now().strftime("%H:%M:%S"),
            "local_date": dt.datetime.now().strftime("%Y.%m.%d"),
            "quota_updated_at": int(now),
            "summary": {"active_count": 2, "running_count": 3, "total": 4, "cpu_pct": 24, "ram_pct": 46},
            "agents": [
                {
                    "id": "dsh", "name": "DSH", "subtitle": "DeepSeek Harness", "accent": "#5B8CFF", "icon": "deepseek",
                    "plan": "OpenDesign Go", "quota_ok": True, "stale": False, "note": "", "primary_pct": 8.0,
                    "state": "working", "state_label": "WORKING", "state_cn": "正在执行", "running": True,
                    "proc_count": 8, "last_active_sec": 4, "window_title": "Antigravity 插件优化",
                    "windows": [
                        {"key": "five_hour", "label": "5H", "used_percent": 8.0, "resets_at": int(now + 10500), "reset_left": "2时55分", "exhausted": False},
                        {"key": "seven_day", "label": "7D", "used_percent": 76.5, "resets_at": int(now + 417000), "reset_left": "4天19时", "exhausted": False},
                    ],
                },
                {
                    "id": "codex", "name": "CODEX", "subtitle": "OpenAI Codex", "accent": "#2AD1A3", "icon": "openai",
                    "plan": "PROLITE", "quota_ok": True, "stale": False, "note": "额度待重置", "primary_pct": 100.0,
                    "state": "idle", "state_label": "STANDBY", "state_cn": "后台待机", "running": True,
                    "proc_count": 3, "last_active_sec": 3400, "window_title": "",
                    "windows": [
                        {"key": "seven_day", "label": "7D", "used_percent": 100.0, "resets_at": int(now + 102000), "reset_left": "1天4时", "exhausted": True},
                    ],
                },
                {
                    "id": "claude", "name": "CLAUDE", "subtitle": "Anthropic Claude", "accent": "#E88D5A", "icon": "anthropic",
                    "plan": "Claude Pro", "quota_ok": True, "stale": False, "note": "", "primary_pct": 18.0,
                    "state": "recent", "state_label": "ACTIVE", "state_cn": "近期活跃", "running": True,
                    "proc_count": 2, "last_active_sec": 74, "window_title": "MSFS 2024 航电插件开发",
                    "windows": [
                        {"key": "five_hour", "label": "5H", "used_percent": 18.0, "resets_at": int(now + 13200), "reset_left": "3时40分", "exhausted": False},
                        {"key": "seven_day", "label": "7D", "used_percent": 47.0, "resets_at": int(now + 240000), "reset_left": "2天18时", "exhausted": False},
                    ],
                },
                {
                    "id": "antigravity", "name": "ANTIGRAVITY", "subtitle": "Google Gemini", "accent": "#A58BFF", "icon": "gemini",
                    "plan": "Google AI Pro", "quota_ok": True, "stale": False, "note": "", "primary_pct": 6.4,
                    "state": "working", "state_label": "WORKING", "state_cn": "正在执行", "running": True,
                    "proc_count": 10, "last_active_sec": 2, "window_title": "副屏主题排版优化",
                    "windows": [
                        {"key": "five_hour", "label": "5H", "used_percent": 6.4, "resets_at": int(now + 15700), "reset_left": "4时21分", "exhausted": False},
                        {"key": "seven_day", "label": "7D", "used_percent": 12.7, "resets_at": int(now + 109000), "reset_left": "1天6时", "exhausted": False},
                    ],
                },
            ],
        }
