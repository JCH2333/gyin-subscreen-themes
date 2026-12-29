# -*- coding: utf-8 -*-
"""
AI 监控副屏数据采集器（DSH / Codex / Claude / Antigravity）
=====================================================================
100% 合法只读，复用用户现有 QuotaCard（collect.py）与本地用量/会话日志：
  1. DSH (DeepSeek Harness):
     - 用量：OpenDesign 接口（5h / 7d 额度与重置时间）+ 本地 usage-ledger.json
     - 状态/提问/汇报：进程 + ~/.dsh/sessions/**/session*.jsonl(.zstd) 最新轮次
  2. Codex (OpenAI):
     - 用量：本地 ~/.codex/sessions/**/rollout-*.jsonl 尾部 rate_limits
     - 状态/提问/汇报：进程 + task_started/task_complete + AgentMessage / 审批提问
  3. Claude (Anthropic):
     - 用量：~/.claude/plugins/store 或 %LOCALAPPDATA%\\Claude-Data\\*\\plan-usage-history.json
     - 状态/提问/汇报：进程 + ~/.claude/projects/**/*.jsonl + Claude-Data 会话元数据
  4. Antigravity (Google Gemini):
     - 用量：%LOCALAPPDATA%\\AntigravityContextMeter\\accounts_v1.json
     - 状态/提问/汇报：只读 conversation_summaries.db + transcript.jsonl（含 ask_question / 审批 / 焦点 / 步骤 / 回复）

五态分明：
  - waiting  (待回复)：AI 正在提问或等待用户确认，醒目标识并滚动显示具体问题
  - working  (工作中)：AI 正在执行任务，滚动显示会话名与实时状态汇报
  - recent   (刚活跃)：短时间内刚结束运行，仅显示最后运行时间
  - idle     (待机中)：应用后台在线未在工作，仅显示最后运行时间
  - offline  (未启动)：应用未启动，仅显示最后运行时间

性能优化：
  - 目录扫描 15s 缓存 + os.scandir 替代递归 glob，常规 3s 周期仅做极轻量 os.stat()
  - SQLite DB 与 -wal mtime 守卫，无变化时零查询
  - 进程与 Win32 窗口标题 6s 缓存，且无目标进程时跳过 EnumWindows
  - 零 deepcopy JSON 序列化快照
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psutil

try:
    import zstandard as _zstd
except ImportError:
    _zstd = None


HOME = Path.home()

_RE_CODE_BLOCK = re.compile(r"```[\s\S]*?```")
_RE_INLINE_CODE = re.compile(r"`[^`\n]+`")
_RE_URL = re.compile(r"(?:https?|file)://\S+")
_RE_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RE_XML_TAG = re.compile(r"<[^>]{1,60}>")
_RE_WS = re.compile(r"\s+")

_TOOL_NAME_CN = {
    "read_file": "读取",
    "edit_file": "编辑",
    "write_file": "写入",
    "run_command": "执行命令",
    "search_web": "检索网页",
    "invoke_subagent": "调用子代理",
    "mcp_agy-fast_fast_apply_edits": "批量编辑",
    "mcp_agy-fast_fast_batch_search": "搜索代码",
    "mcp_agy-fast_fast_run_checks": "运行检查",
    "mcp_agy-fast_fast_quick_outline": "分析代码结构",
    "mcp_agy-fast_fast_read_slices": "读取代码片段",
    "read": "读取",
    "edit": "编辑",
    "write": "写入",
    "bash": "执行命令",
    "win_bash": "执行命令",
    "run_code": "执行脚本",
    "grep": "搜索代码",
    "glob": "检索文件",
    "exec": "执行命令",
}

_ASK_TOOL_NAMES = {
    "ask_question",
    "askuserquestion",
    "ask_user",
    "ask_user_question",
    "request_user_input",
    "request_user_input_async",
    "user_question",
}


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
    f = _iso_to_epoch_float(s)
    return int(f) if f is not None else None


def _iso_to_epoch_float(s: Any) -> float | None:
    if not s:
        return None
    txt = str(s).strip()
    if not txt or txt.startswith("0001-01-01"):
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    m = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(\.\d+)?([+-]\d{2}:?\d{2})?$", txt)
    if m:
        base, frac, tz = m.group(1).replace(" ", "T"), m.group(2) or "", m.group(3) or ""
        if len(frac) > 7:
            frac = frac[:7]
        if tz and len(tz) == 5 and ":" not in tz:
            tz = tz[:3] + ":" + tz[3:]
        txt = base + frac + (tz or "+00:00")
    try:
        d = dt.datetime.fromisoformat(txt)
    except ValueError:
        try:
            d = dt.datetime.strptime(txt[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.timestamp()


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


def _format_last_run(ts: float | None, now: float) -> str:
    if not ts or ts <= 0:
        return "暂无运行记录"
    age = max(0, int(now - ts))
    if age < 20:
        return "最后运行 刚刚"
    if age < 60:
        return f"最后运行 {age}秒前"
    if age < 3600:
        return f"最后运行 {age // 60}分钟前"
    try:
        d = dt.datetime.fromtimestamp(ts)
        now_dt = dt.datetime.fromtimestamp(now)
        if d.date() == now_dt.date():
            return f"最后运行 今日 {d.strftime('%H:%M')}"
        if d.date() == (now_dt.date() - dt.timedelta(days=1)):
            return f"最后运行 昨日 {d.strftime('%H:%M')}"
        if d.year == now_dt.year:
            return f"最后运行 {d.strftime('%m/%d %H:%M')}"
        return f"最后运行 {d.strftime('%Y/%m/%d')}"
    except (OSError, OverflowError, ValueError):
        return f"最后运行 {age // 3600}小时前"


def _clean_text(raw: Any, max_len: int = 120) -> str:
    if not raw:
        return ""
    s = str(raw)
    s = _RE_CODE_BLOCK.sub(" ", s)
    s = _RE_MD_LINK.sub(r"\1", s)
    s = _RE_URL.sub(" ", s)
    s = _RE_XML_TAG.sub(" ", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    lines = [ln.strip().lstrip("#>-•* ").strip() for ln in s.splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith("---")]
    if not lines:
        return ""
    joined = " ".join(lines[:2])
    joined = _RE_WS.sub(" ", joined).strip()
    if len(joined) > max_len:
        joined = joined[: max_len - 1].rstrip(" ,.;:，。；：") + "…"
    return joined


def _extract_user_question(raw: Any, max_len: int = 150) -> str:
    """
    High-precision detector for genuine AI questions awaiting user reply.
    Strips code blocks and URLs first so '?' in code/URLs never false-triggers.
    Returns concise extracted question sentence(s), or '' if not asking a question.
    """
    if not raw:
        return ""
    s = str(raw)
    s = _RE_CODE_BLOCK.sub(" ", s)
    s = _RE_INLINE_CODE.sub(" ", s)
    s = _RE_MD_LINK.sub(r"\1", s)
    s = _RE_URL.sub(" ", s)
    s = _RE_XML_TAG.sub(" ", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")

    if "?" not in s and "？" not in s:
        return ""

    # Split into clean sentences keeping question marks attached
    questions: list[str] = []
    for line in s.splitlines():
        line = line.strip().lstrip("#>-•*0123456789.、 ").strip()
        if not line or ("?" not in line and "？" not in line):
            continue
        # Break by Chinese/English sentence terminators while keeping ? / ？
        parts = re.split(r"(?<=[。！？!?])", line)
        for seg in parts:
            seg = _RE_WS.sub(" ", seg).strip()
            if len(seg) < 4:
                continue
            if seg.endswith("？") or seg.endswith("?"):
                # Skip tiny standalone punctuation or pure English filler like "Why?"
                if len(seg.rstrip("？? ")) >= 3:
                    questions.append(seg)

    if not questions:
        return ""

    # Take up to the last 2 questions (typically the core decision prompt at end of reply)
    picked = " ".join(questions[-2:])
    if len(picked) > max_len:
        picked = picked[: max_len - 1].rstrip(" ,.;:，。；：") + "…"
    return picked


def _extract_ask_tool_question(args: dict[str, Any]) -> str:
    """Extract readable question text from ask_question / AskUserQuestion / request_user_input args."""
    if not isinstance(args, dict):
        return ""
    qs = _parse_arg_value(args.get("questions"))
    if isinstance(qs, list) and qs:
        items: list[str] = []
        for q in qs[:2]:
            if isinstance(q, dict):
                qt = _clean_text(q.get("question") or q.get("prompt") or q.get("header") or "", 90)
                if qt:
                    items.append(qt)
            elif isinstance(q, str) and q.strip():
                items.append(_clean_text(q, 90))
        if items:
            return " / ".join(items)
    for k in ("question", "prompt", "message", "title"):
        v = _parse_arg_value(args.get(k))
        if isinstance(v, str) and v.strip():
            return _clean_text(v, 110)
    return "等待你的选择与回复"


def _parse_arg_value(val: Any) -> Any:
    if not isinstance(val, str):
        return val
    s = val.strip()
    if not s:
        return ""
    if (s[0] == '"' and s[-1] == '"') or (s[0] in "[{" and s[-1] in "]}"):
        try:
            return json.loads(s)
        except Exception:
            return s.strip('"')
    return s


def _read_jsonl_tail(path: str, max_bytes: int = 131072, max_lines: int = 80) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            start = max(0, size - max_bytes)
            fh.seek(start)
            chunk = fh.read()
        lines = chunk.splitlines()
        if start > 0 and lines:
            lines = lines[1:]
        for ln in lines[-max_lines:]:
            ln = ln.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln.decode("utf-8", errors="replace"))
                if isinstance(obj, dict):
                    rows.append(obj)
            except Exception:
                continue
    except OSError:
        pass
    return rows


def _read_first_jsonl_line(path: str) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            line = fh.readline(32768)
        if line:
            obj = json.loads(line.decode("utf-8", errors="replace"))
            if isinstance(obj, dict):
                return obj
    except Exception:
        pass
    return {}


def _stat_mtime(path: str) -> float:
    if not path:
        return 0.0
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _strip_win_long_prefix(p: str) -> str:
    s = str(p or "").strip()
    if s.startswith("\\\\?\\"):
        return s[4:]
    return s


def _discover_newest_dsh_session() -> tuple[float, str]:
    """Fast scandir lookup of newest DSH session file across all workspaces (handles resumed multi-day sessions)."""
    root = HOME / ".dsh" / "sessions"
    if not root.is_dir():
        return 0.0, ""
    best_t = 0.0
    best_p = ""
    try:
        with os.scandir(root) as it:
            for ws in it:
                if not ws.is_dir():
                    continue
                try:
                    with os.scandir(ws.path) as sit:
                        for se in sit:
                            if se.is_dir():
                                try:
                                    with os.scandir(se.path) as fit:
                                        for fe in fit:
                                            if fe.is_file() and fe.name.startswith("session") and ".jsonl" in fe.name:
                                                try:
                                                    mt = fe.stat().st_mtime
                                                    if mt > best_t:
                                                        best_t, best_p = mt, fe.path
                                                except OSError:
                                                    continue
                                except OSError:
                                    continue
                            elif se.is_file() and se.name.startswith("session") and ".jsonl" in se.name:
                                try:
                                    mt = se.stat().st_mtime
                                    if mt > best_t:
                                        best_t, best_p = mt, se.path
                                except OSError:
                                    continue
                except OSError:
                    continue
    except OSError:
        pass
    return best_t, best_p


def _discover_newest_codex_session() -> tuple[float, str]:
    """Scan all YYYY/MM/DD Codex session folders by file mtime so resumed multi-day threads are never missed."""
    root = HOME / ".codex" / "sessions"
    if not root.is_dir():
        return 0.0, ""
    best_t = 0.0
    best_p = ""
    try:
        for y in os.scandir(root):
            if not y.is_dir():
                continue
            for m in os.scandir(y.path):
                if not m.is_dir():
                    continue
                for d in os.scandir(m.path):
                    if not d.is_dir():
                        continue
                    try:
                        with os.scandir(d.path) as fit:
                            for fe in fit:
                                if fe.is_file() and fe.name.startswith("rollout-") and fe.name.endswith(".jsonl"):
                                    try:
                                        mt = fe.stat().st_mtime
                                        if mt > best_t:
                                            best_t, best_p = mt, fe.path
                                    except OSError:
                                        continue
                    except OSError:
                        continue
    except OSError:
        pass
    return best_t, best_p


def _discover_newest_claude_files() -> tuple[float, str, float, str]:
    """Fast discovery of newest Claude CLI .jsonl and Claude-Data local_*.json."""
    jl_t, jl_p = 0.0, ""
    meta_t, meta_p = 0.0, ""

    proj_root = HOME / ".claude" / "projects"
    if proj_root.is_dir():
        for p in glob.glob(str(proj_root / "**" / "*.jsonl"), recursive=True):
            mt = _stat_mtime(p)
            if mt > jl_t:
                jl_t, jl_p = mt, p

    cd_root = HOME / "AppData" / "Local" / "Claude-Data"
    if cd_root.is_dir():
        for p in glob.glob(str(cd_root / "*" / "local-agent-mode-sessions" / "**" / "*.jsonl"), recursive=True):
            mt = _stat_mtime(p)
            if mt > jl_t:
                jl_t, jl_p = mt, p
        for p in glob.glob(str(cd_root / "*" / "claude-code-sessions" / "**" / "local_*.json"), recursive=True):
            mt = _stat_mtime(p)
            if mt > meta_t:
                meta_t, meta_p = mt, p

    return jl_t, jl_p, meta_t, meta_p


def _discover_newest_antigravity_transcript() -> tuple[float, str, str]:
    """Fast scandir lookup of newest Antigravity transcript.jsonl -> (mtime, path, conv_id)."""
    brain_dir = HOME / ".gemini" / "antigravity" / "brain"
    best_t = 0.0
    best_p = ""
    best_cid = ""
    if not brain_dir.is_dir():
        return best_t, best_p, best_cid
    try:
        with os.scandir(brain_dir) as it:
            for entry in it:
                if not entry.is_dir():
                    continue
                cand = os.path.join(entry.path, ".system_generated", "logs", "transcript.jsonl")
                try:
                    mt = os.path.getmtime(cand)
                    if mt > best_t:
                        best_t = mt
                        best_p = cand
                        best_cid = entry.name
                except OSError:
                    continue
    except OSError:
        pass
    return best_t, best_p, best_cid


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


def _join_status_parts(parts: list[str], max_total: int = 240) -> str:
    cleaned: list[str] = []
    seen_lower: list[str] = []
    for raw in parts:
        p = _clean_text(raw, max_len=180)
        if not p:
            continue
        pl = p.lower()
        if any(pl == s or (len(pl) >= 8 and (pl in s or s in pl)) for s in seen_lower):
            continue
        cleaned.append(p)
        seen_lower.append(pl)
    if not cleaned:
        return ""
    if len(cleaned) >= 2 and cleaned[0].startswith("【") and cleaned[0].endswith("】"):
        out = cleaned[0] + " · ".join(cleaned[1:])
    else:
        out = " · ".join(cleaned)
    if len(out) > max_total:
        out = out[: max_total - 1].rstrip(" ·,.;:，。；：") + "…"
    return out


class AICollector:
    """Low-CPU thread-safe collector for DSH, Codex, Claude, and Antigravity quotas + 5-state status."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg.get("ai", {})
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._quota_cache: dict[str, dict[str, Any]] = {}
        self._session_cache: dict[str, tuple[tuple[str, float, int], dict[str, Any]]] = {}
        self._ag_db_sig: tuple[float, int, float, int] = (0.0, 0, 0.0, 0)
        self._ag_db_cache: dict[str, Any] = {}
        self._cx_db_sig: tuple[str, float, int, float, int] = ("", 0.0, 0, 0.0, 0)
        self._cx_db_cache: dict[str, Any] = {}
        self._cx_turn_sig: tuple[str, float, int, float, int] = ("", 0.0, 0, 0.0, 0)
        self._cx_turn_cache: dict[str, Any] = {}

        # Throttled discovery & process caches (cuts CPU by 5-10x)
        self._last_discovery = 0.0
        self._discovered_paths: dict[str, str] = {}
        self._last_proc_scan = 0.0
        self._cached_procs: dict[str, list[tuple[int, str]]] = {
            "dsh": [], "codex": [], "claude": [], "antigravity": []
        }

        self._last_quota_poll = 0.0
        self._last_quota_ok_at = 0
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        self._latest: dict[str, Any] = {
            "agents": [],
            "summary": {"active_count": 0, "waiting_count": 0, "running_count": 0, "total": 4},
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
        self._last_discovery = 0.0
        self._last_proc_scan = 0.0

    def get_snapshot(self, demo: bool = False) -> dict[str, Any]:
        if demo:
            return self._build_demo_snapshot()
        with self._lock:
            base = self._latest
            agents_copy = []
            for ag in base.get("agents", []):
                ag_c = dict(ag)
                ag_c["windows"] = [dict(w) for w in ag.get("windows", [])]
                agents_copy.append(ag_c)
            snap = {
                "demo": False,
                "agents": agents_copy,
                "summary": dict(base.get("summary") or {}),
                "quota_updated_at": base.get("quota_updated_at", 0),
            }
        now = time.time()
        snap["server_time"] = now
        snap["local_time"] = dt.datetime.now().strftime("%H:%M:%S")
        snap["local_date"] = dt.datetime.now().strftime("%Y.%m.%d")
        for ag in snap["agents"]:
            for w in ag["windows"]:
                w["reset_left"] = _format_reset_left(w.get("resets_at"), now)
            ts = ag.get("last_active_ts")
            if ts:
                ag["last_active_sec"] = max(0, int(now - ts))
                ag["last_run_text"] = _format_last_run(ts, now)
        return snap

    def _run_loop(self) -> None:
        status_sec = max(1.5, float(self.cfg.get("status_poll_sec", 3)))
        while not self._stop.is_set():
            t0 = time.time()
            try:
                self._tick()
            except Exception:
                pass
            self._stop.wait(max(0.5, status_sec - (time.time() - t0)))

    def _tick(self) -> None:
        now = time.time()
        quota_sec = max(15.0, float(self.cfg.get("quota_poll_sec", 45)))
        if now - self._last_quota_poll >= quota_sec or not self._quota_cache:
            self._last_quota_poll = now
            self._poll_all_quotas()
            self._last_quota_ok_at = int(now)

        statuses = self._poll_live_statuses(now)
        agents = self._assemble_agents(statuses, now)
        active_count = sum(1 for a in agents if a["state"] == "working")
        waiting_count = sum(1 for a in agents if a["state"] == "waiting")
        running_count = sum(1 for a in agents if a["state"] in ("waiting", "working", "recent", "idle"))

        snap = {
            "demo": False,
            "agents": agents,
            "summary": {
                "active_count": active_count,
                "waiting_count": waiting_count,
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

    def _quota_dsh(self, card: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "plan": "OpenDesign Go", "windows": [], "today_calls": None}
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

        h = card.get("http") or {}
        url = h.get("url")
        headers = {"Accept": "application/json", "User-Agent": "QuotaCard/1.0"}
        if isinstance(h.get("headers"), dict):
            headers.update({str(k): str(v) for k, v in h["headers"].items()})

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

    @staticmethod
    def _codex_tail(f: str, max_bytes: int = 1048576) -> dict[str, Any] | None:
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
                            obj = json.loads(ln.decode("utf-8", "replace"))
                            rl = (obj.get("payload") or {}).get("rate_limits")
                            if isinstance(rl, dict) and (rl.get("primary") or rl.get("secondary")):
                                return obj
                        except ValueError:
                            continue
        return None

    def _codex_recent_rollout_candidates(self, limit: int = 10) -> list[str]:
        """
        Return newest Codex rollout paths combining state_*.sqlite (immune to Windows NTFS
        delayed LastWriteTime on open file handles) and filesystem mtime discovery.
        """
        cands: list[str] = []
        seen: set[str] = set()

        def _add(p: str) -> None:
            cp = _strip_win_long_prefix(p)
            if not cp or not os.path.isfile(cp):
                return
            key = os.path.normcase(os.path.abspath(cp))
            if key not in seen:
                seen.add(key)
                cands.append(cp)

        # 1. SQLite state_*.sqlite threads ordered by updated_at DESC (accurate even while handle stays open)
        db_cands = sorted(glob.glob(str(HOME / ".codex" / "state_*.sqlite")), reverse=True)
        if db_cands:
            try:
                con = sqlite3.connect(f"file:{db_cands[0]}?mode=ro", uri=True, timeout=0.35)
                try:
                    rows = con.execute(
                        "SELECT rollout_path FROM threads "
                        "WHERE IFNULL(archived, 0) = 0 AND rollout_path IS NOT NULL "
                        "ORDER BY updated_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                finally:
                    con.close()
                for (rp,) in rows:
                    _add(str(rp or ""))
            except Exception:
                pass

        # 2. Filesystem mtime fallback (for CLI-only or older Codex installs without state_*.sqlite)
        base = HOME / ".codex" / "sessions"
        fs_files = sorted(
            glob.glob(str(base / "**" / "rollout-*.jsonl"), recursive=True),
            key=os.path.getmtime,
            reverse=True,
        )
        for f in fs_files[:limit]:
            _add(f)

        return cands[: max(limit, 12)]

    def _quota_codex(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "plan": "Codex", "windows": []}
        files = self._codex_recent_rollout_candidates(limit=10)
        if not files:
            out["note"] = "无本地会话记录"
            return out

        # Pick the candidate whose rate_limits event has the genuinely newest JSON timestamp
        # (never fooled by Windows NTFS frozen mtime on open long-lived rollout files).
        best_obj: dict[str, Any] | None = None
        best_file = ""
        best_ts = -1.0
        for f in files[:8]:
            try:
                obj = self._codex_tail(f)
            except OSError:
                continue
            if not obj:
                continue
            ev_ts = _iso_to_epoch_float(obj.get("timestamp")) or _stat_mtime(f)
            if ev_ts > best_ts:
                best_ts = ev_ts
                best_obj = obj
                best_file = f

        if not best_obj:
            out["note"] = "会话无额度字段"
            return out

        rl = (best_obj.get("payload") or {}).get("rate_limits") or {}
        if rl.get("plan_type"):
            out["plan"] = str(rl["plan_type"]).upper()

        now = time.time()
        for key in ("primary", "secondary"):
            w = rl.get(key)
            if isinstance(w, dict):
                wm = _num(w.get("window_minutes"), 0) or 0
                resets = _num(w.get("resets_at"))
                used = _num(w.get("used_percent"), 0.0) or 0.0
                k, label = _pick_win(wm * 60 if wm else None)
                # If an old snapshot's reset window already passed, show 0% cleanly
                if resets and now >= resets and (now - best_ts) > 60:
                    used = 0.0
                out["windows"].append({
                    "key": k or key,
                    "label": label or (f"{int(wm)}M" if wm else "WIN"),
                    "used_percent": round(used, 1),
                    "resets_at": int(resets) if resets else None,
                    "exhausted": bool(used >= 99.9 and resets and now < resets),
                })

        if out["windows"]:
            out["ok"] = True
            out["captured_at"] = int(best_ts if best_ts > 0 else _stat_mtime(best_file))
            if any(w.get("exhausted") for w in out["windows"]):
                out["note"] = "额度待重置"
            return out

        return out

    @staticmethod
    def _claude_plan_label() -> str:
        cj = HOME / ".claude.json"
        if not cj.is_file():
            return "Claude Pro"
        try:
            oa = json.loads(cj.read_text(encoding="utf-8", errors="replace")).get("oauthAccount") or {}
            ot = str(oa.get("organizationType") or oa.get("seatTier") or oa.get("organizationRateLimitTier") or "").lower()
            if "max" in ot:
                return "Claude Max"
            if "team" in ot:
                return "Claude Team"
            if "enterprise" in ot:
                return "Claude Enterprise"
        except Exception:
            pass
        return "Claude Pro"

    @staticmethod
    def _claude_active_org() -> str:
        for cfg_p in glob.glob(str(HOME / "AppData" / "Local" / "Claude-Data" / "*" / "config.json")):
            try:
                j = json.loads(Path(cfg_p).read_text(encoding="utf-8", errors="replace"))
                org = str(j.get("lastActiveOrgUuid") or "").strip()
                if org:
                    return org
            except Exception:
                continue
        cj = HOME / ".claude.json"
        if cj.is_file():
            try:
                oa = json.loads(cj.read_text(encoding="utf-8", errors="replace")).get("oauthAccount") or {}
                return str(oa.get("organizationUuid") or "").strip()
            except Exception:
                pass
        return ""

    def _quota_claude(self) -> dict[str, Any]:
        plan_name = self._claude_plan_label()
        out: dict[str, Any] = {"ok": False, "plan": plan_name, "windows": []}
        store_dir = HOME / ".claude" / "plugins" / "store"
        cands = []
        for pat in ("usage-band*.json", "token-weather-usage*.json"):
            cands += glob.glob(str(store_dir / pat))
        cands.sort(key=os.path.getmtime, reverse=True)
        now = time.time()

        for f in cands[:8]:
            try:
                raw = json.loads(Path(f).read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            quota = raw.get("usage-band:quota")
            if not quota and isinstance(raw.get("limits"), dict):
                quota = {"at": raw["limits"].get("at"), "list": raw["limits"].get("list") or []}
            if not isinstance(quota, dict):
                continue

            for k, label in (("five_hour", "5H"), ("seven_day", "7D")):
                v = quota.get(k)
                if isinstance(v, dict) and _num(v.get("used_percent")) is not None:
                    ra = _num(v.get("resets_at"))
                    if ra and ra > 1e12:
                        ra = ra / 1000.0
                    used = round(_num(v["used_percent"], 0.0) or 0.0, 1)
                    out["windows"].append({
                        "key": k,
                        "label": label,
                        "used_percent": used,
                        "resets_at": int(ra) if ra else None,
                        "exhausted": bool(used >= 99.9 and ra and now < ra),
                    })

            for it in (quota.get("list") or quota.get("list_raw") or []):
                if not isinstance(it, dict):
                    continue
                kind = it.get("kind")
                if kind in ("five_hour", "seven_day") and not any(w["key"] == kind for w in out["windows"]):
                    pct = _num(it.get("percentUsed"))
                    if pct is None:
                        continue
                    ra = _iso_to_epoch(it.get("resetsAt"))
                    used = round(pct, 1)
                    out["windows"].append({
                        "key": kind,
                        "label": "5H" if kind == "five_hour" else "7D",
                        "used_percent": used,
                        "resets_at": ra,
                        "exhausted": bool(used >= 99.9 and ra and now < ra),
                    })

            if out["windows"]:
                order = {"five_hour": 0, "seven_day": 1}
                out["windows"].sort(key=lambda x: order.get(x["key"], 9))
                out["ok"] = True
                hint = _num(quota.get("at")) or _num(quota.get("ts"))
                out["captured_at"] = int(hint / 1000) if (hint and hint > 1e12) else (int(hint) if hint else int(os.path.getmtime(f)))
                return out

        # Fallback: Claude Desktop's 15-min plan-usage-history.json (contains fh/sd %, no resets_at)
        active_org = self._claude_active_org()
        hist_files = sorted(
            glob.glob(str(HOME / "AppData" / "Local" / "Claude-Data" / "*" / "plan-usage-history.json")),
            key=os.path.getmtime,
            reverse=True,
        )
        for hf in hist_files:
            try:
                j = json.loads(Path(hf).read_text(encoding="utf-8", errors="replace"))
                samples = j.get("samples") or []
                non_empty = [
                    s for s in samples
                    if isinstance(s, dict) and isinstance(s.get("u"), dict) and ("fh" in s["u"] or "sd" in s["u"])
                ]
                if not non_empty:
                    continue
                if active_org:
                    org_samples = [s for s in non_empty if str(s.get("org") or "") == active_org]
                    if org_samples:
                        non_empty = org_samples
                last = non_empty[-1]
                ts_sec = int((_num(last.get("t"), 0) or 0) / 1000)
                age_h = (now - ts_sec) / 3600.0 if ts_sec else 999
                u = last["u"]
                if "fh" in u:
                    fh_val = _num(u.get("fh"), 0.0) or 0.0
                    out["windows"].append({
                        "key": "five_hour",
                        "label": "5H",
                        "used_percent": round(fh_val, 1),
                        "resets_at": None,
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
                else:
                    t_str = dt.datetime.fromtimestamp(ts_sec).strftime("%H:%M") if ts_sec else ""
                    out["note"] = f"15分采样 {t_str} · 重载插件显重置"
                return out
            except Exception:
                continue

        out["note"] = "未检测到 Claude 额度快照"
        return out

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
            order = {"five_hour": 0, "seven_day": 1}
            out["windows"].sort(key=lambda x: order.get(x["key"], 9))
            fa = _num(qs.get("fetchedAtMs"))
            out["captured_at"] = int(fa / 1000) if fa else int(time.time())
            out["ok"] = bool(out["windows"])
        except Exception as e:
            out["note"] = f"读取失败 ({type(e).__name__})"
        return out

    # ------------------------------------------------------------------
    # Cached path discovery & process scan (minimizes disk & CPU usage)
    # ------------------------------------------------------------------
    def _refresh_discovery_if_due(self, now: float) -> None:
        if now - self._last_discovery < 15.0 and self._discovered_paths:
            return
        self._last_discovery = now
        _, dsh_p = _discover_newest_dsh_session()
        _, cx_p = _discover_newest_codex_session()
        _, cl_jl, _, cl_meta = _discover_newest_claude_files()
        _, ag_tr, ag_cid = _discover_newest_antigravity_transcript()
        self._discovered_paths = {
            "dsh": dsh_p,
            "codex": cx_p,
            "claude_jl": cl_jl,
            "claude_meta": cl_meta,
            "ag_tr": ag_tr,
            "ag_cid": ag_cid,
        }

    def _refresh_procs_if_due(self, now: float) -> dict[str, list[tuple[int, str]]]:
        if now - self._last_proc_scan < 6.0:
            return self._cached_procs
        self._last_proc_scan = now

        raw_pids: dict[str, list[int]] = {"dsh": [], "codex": [], "claude": [], "antigravity": []}
        try:
            for p in psutil.process_iter(["pid", "name"]):
                name = (p.info.get("name") or "").lower()
                pid = int(p.info.get("pid") or 0)
                if not pid:
                    continue
                if name in ("deepseek harness.exe", "dsh.exe") or name.startswith("dsh-"):
                    raw_pids["dsh"].append(pid)
                elif name == "codex.exe" or name.startswith("codex-"):
                    raw_pids["codex"].append(pid)
                elif name == "claude.exe":
                    raw_pids["claude"].append(pid)
                elif name == "antigravity.exe":
                    raw_pids["antigravity"].append(pid)
        except Exception:
            pass

        any_running = any(raw_pids.values())
        titles = _enum_window_titles() if any_running else {}
        self._cached_procs = {
            k: [(pid, titles.get(pid, "")) for pid in pids]
            for k, pids in raw_pids.items()
        }
        return self._cached_procs

    def _cached_parse(self, cache_key: str, path: str, parser) -> dict[str, Any]:
        if not path:
            return {}
        try:
            st = os.stat(path)
            sig = (path, st.st_mtime, st.st_size)
        except OSError:
            return {}
        hit = self._session_cache.get(cache_key)
        if hit and hit[0] == sig:
            return hit[1]
        res = parser(path)
        self._session_cache[cache_key] = (sig, res)
        return res

    @staticmethod
    def _format_tool_action(name: str, args: dict[str, Any]) -> str:
        if not name or name in ("update_focus", "update_steps"):
            return ""
        summary = _parse_arg_value(args.get("toolSummary") or args.get("description"))
        if isinstance(summary, str) and summary.strip():
            return _clean_text(summary, 60)
        verb = _TOOL_NAME_CN.get(name, name)
        path_val = _parse_arg_value(args.get("Path") or args.get("file_path") or args.get("path"))
        if isinstance(path_val, str) and path_val.strip():
            base = os.path.basename(path_val.strip().rstrip("\\/"))
            if base:
                return f"{verb} {base}"
        cmd = _parse_arg_value(args.get("CommandLine") or args.get("command"))
        if isinstance(cmd, str) and cmd.strip():
            return f"{verb}: {_clean_text(cmd, 42)}"
        role = _parse_arg_value(args.get("Role"))
        if isinstance(role, str) and role.strip():
            return f"{verb} ({role.strip()})"
        return verb

    # ------------------------------------------------------------------
    # Per-platform activity, question-waiting & working status extractors
    # ------------------------------------------------------------------
    def _read_antigravity_db_cached(self) -> dict[str, Any]:
        db_path = HOME / ".gemini" / "antigravity" / "conversation_summaries.db"
        if not db_path.is_file():
            return {}
        wal_path = HOME / ".gemini" / "antigravity" / "conversation_summaries.db-wal"
        try:
            st1 = os.stat(db_path)
            st2 = os.stat(wal_path) if wal_path.is_file() else None
            sig = (st1.st_mtime, st1.st_size, st2.st_mtime if st2 else 0.0, st2.st_size if st2 else 0)
        except OSError:
            return self._ag_db_cache
        if sig == self._ag_db_sig and self._ag_db_cache:
            return self._ag_db_cache

        running_rows: list[tuple[str, str, float]] = []
        waiting_rows: list[tuple[str, str, float]] = []
        latest_cid, latest_title, latest_ts = "", "", 0.0
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.35)
            try:
                rows = con.execute(
                    "SELECT conversation_id, title, status, not_fully_idle, last_modified_time "
                    "FROM conversation_summaries "
                    "WHERE IFNULL(nesting_depth, 0) = 0 AND IFNULL(killed, 0) = 0 "
                    "ORDER BY last_modified_time DESC LIMIT 8"
                ).fetchall()
            finally:
                con.close()
            for cid, title, status, nfi, lmt in rows:
                ts = _iso_to_epoch_float(lmt) or 0.0
                t_clean = str(title or "").strip()
                st_up = str(status or "").upper()
                if ts > latest_ts:
                    latest_ts = ts
                    latest_cid = str(cid or "")
                    latest_title = t_clean
                if any(k in st_up for k in ("WAIT", "CONFIRM", "APPROVAL")):
                    waiting_rows.append((str(cid or ""), t_clean, ts))
                elif st_up == "CASCADE_RUN_STATUS_RUNNING" or int(nfi or 0) == 1:
                    running_rows.append((str(cid or ""), t_clean, ts))
        except Exception:
            return self._ag_db_cache

        res = {
            "running_rows": running_rows,
            "waiting_rows": waiting_rows,
            "latest_cid": latest_cid,
            "latest_title": latest_title,
            "latest_ts": latest_ts,
        }
        self._ag_db_sig = sig
        self._ag_db_cache = res
        return res

    def _inspect_antigravity(
        self, now: float, running: bool, win_title: str, active_win: float, wait_win: float
    ) -> dict[str, Any]:
        db = self._read_antigravity_db_cached()
        running_rows = db.get("running_rows") or []
        waiting_rows = db.get("waiting_rows") or []
        db_latest_cid = db.get("latest_cid") or ""
        db_latest_title = db.get("latest_title") or ""
        db_latest_ts = float(db.get("latest_ts") or 0.0)

        tr_path = self._discovered_paths.get("ag_tr", "")
        tr_cid = self._discovered_paths.get("ag_cid", "")
        tr_mt = _stat_mtime(tr_path)
        last_ts = max(db_latest_ts, tr_mt)

        target_cid, target_title = "", ""
        db_is_running = False
        db_is_waiting = False
        if waiting_rows:
            target_cid, target_title, wts = waiting_rows[0]
            last_ts = max(last_ts, wts)
            db_is_waiting = True
        elif running_rows:
            target_cid, target_title, rts = running_rows[0]
            last_ts = max(last_ts, rts)
            db_is_running = True
        elif db_latest_cid and db_latest_ts >= tr_mt:
            target_cid, target_title = db_latest_cid, db_latest_title
        elif tr_cid:
            target_cid = tr_cid
            target_title = db_latest_title if tr_cid == db_latest_cid else ""

        target_tr = (
            str(HOME / ".gemini" / "antigravity" / "brain" / target_cid / ".system_generated" / "logs" / "transcript.jsonl")
            if target_cid else tr_path
        )
        if target_tr and not os.path.isfile(target_tr):
            target_tr = tr_path

        parsed = self._cached_parse("antigravity", target_tr, self._parse_antigravity_transcript)
        last_ts = max(last_ts, _stat_mtime(target_tr))
        age = (now - last_ts) if last_ts > 0 else 1e9

        title = target_title or win_title
        explicit_wait = bool(parsed.get("explicit_waiting")) or db_is_waiting
        turn_in_progress = bool(parsed.get("turn_in_progress"))
        final_question = str(parsed.get("final_question") or "")

        # Priority 1: Waiting for user input (explicit ask/approval OR recent finished turn asking a question)
        waiting = False
        question_text = ""
        if explicit_wait and (running or age <= wait_win):
            waiting = True
            q_body = parsed.get("explicit_question") or final_question or "等待你确认或回复"
            question_text = _join_status_parts([f"【{title}】" if title else "", q_body])
        elif (not db_is_running) and (not turn_in_progress) and final_question and running and age <= wait_win:
            waiting = True
            question_text = _join_status_parts([f"【{title}】" if title else "", final_question])

        # Priority 2: Actively working
        working = False
        status_text = ""
        if not waiting:
            if db_is_running and running and age <= 300:
                working = True
            elif turn_in_progress and running and age <= 150:
                working = True
            elif turn_in_progress and age <= active_win:
                working = True

            if working:
                parts: list[str] = []
                if len(running_rows) > 1:
                    parts.append(f"[{len(running_rows)}个会话并行]")
                if title:
                    parts.append(f"【{title}】")
                if parsed.get("step"):
                    parts.append(parsed["step"])
                if parsed.get("report"):
                    parts.append(parsed["report"])
                if parsed.get("focus"):
                    parts.append(parsed["focus"])
                if parsed.get("action"):
                    parts.append(parsed["action"])
                if not any((parsed.get("step"), parsed.get("report"), parsed.get("focus"), parsed.get("action"))) and parsed.get("thinking"):
                    parts.append(parsed["thinking"])
                status_text = _join_status_parts(parts) or (f"【{title}】正在执行任务" if title else "正在处理任务")

        return {
            "last_ts": last_ts if last_ts > 0 else None,
            "waiting": waiting,
            "question_text": question_text,
            "working": working,
            "session_title": title,
            "status_text": status_text,
        }

    @classmethod
    def _parse_antigravity_transcript(cls, path: str) -> dict[str, Any]:
        rows = _read_jsonl_tail(path, max_bytes=163840, max_lines=90)
        if not rows:
            return {}
        last = rows[-1]
        last_type = last.get("type")
        last_status = str(last.get("status") or "").upper()
        last_has_tc = bool(last.get("tool_calls"))
        turn_in_progress = not (last_type == "PLANNER_RESPONSE" and last_status == "DONE" and not last_has_tc)

        turn_start = 0
        for idx in range(len(rows) - 1, -1, -1):
            if rows[idx].get("type") == "USER_INPUT":
                turn_start = idx + 1
                break
        turn_rows = rows[turn_start:] if turn_start < len(rows) else rows[-15:]

        explicit_waiting = any(k in last_status for k in ("WAIT", "PENDING", "APPROVAL"))
        explicit_question = ""
        final_question = ""

        # Check if completed turn's final response asks user a question
        if not turn_in_progress and last_type == "PLANNER_RESPONSE" and last.get("content"):
            final_question = _extract_user_question(last.get("content"))

        # Check if latest planner tool call is asking user or requesting feedback (and still open)
        if turn_in_progress:
            for r in reversed(turn_rows):
                if r.get("type") == "PLANNER_RESPONSE" and isinstance(r.get("tool_calls"), list):
                    for tc in reversed(r["tool_calls"]):
                        if not isinstance(tc, dict):
                            continue
                        tname = str(tc.get("name") or "").lower()
                        targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                        if tname in _ASK_TOOL_NAMES:
                            explicit_waiting = True
                            explicit_question = _extract_ask_tool_question(targs)
                            break
                        if tname in ("write_file", "edit_file"):
                            am = _parse_arg_value(targs.get("ArtifactMetadata"))
                            if isinstance(am, dict) and am.get("RequestFeedback"):
                                explicit_waiting = True
                                explicit_question = _clean_text(am.get("Summary") or "方案文档已生成，等待你确认继续", 100)
                                break
                    break

        focus = ""
        step_str = ""
        report = ""
        action = ""
        thinking = ""
        for r in reversed(turn_rows):
            if r.get("type") != "PLANNER_RESPONSE":
                continue
            if not report and r.get("content"):
                report = _clean_text(r.get("content"), 90)
            if not thinking and r.get("thinking"):
                thinking = _clean_text(r.get("thinking"), 80)
            tcs = r.get("tool_calls") or []
            if isinstance(tcs, list):
                for tc in reversed(tcs):
                    if not isinstance(tc, dict):
                        continue
                    tname = str(tc.get("name") or "")
                    targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    if tname == "update_focus" and not focus:
                        fv = _parse_arg_value(targs.get("focus"))
                        if isinstance(fv, str) and fv.strip():
                            focus = _clean_text(fv, 70)
                    elif tname == "update_steps" and not step_str:
                        sv = _parse_arg_value(targs.get("steps"))
                        if isinstance(sv, list) and sv:
                            total = len(sv)
                            done_cnt = sum(1 for x in sv if isinstance(x, dict) and x.get("status") == "done")
                            active_titles = [
                                str(x.get("title") or "").strip()
                                for x in sv
                                if isinstance(x, dict) and x.get("status") == "in_progress" and x.get("title")
                            ]
                            if active_titles:
                                step_str = f"步骤 {min(done_cnt + 1, total)}/{total}: {active_titles[0]}"
                    elif not action and tname not in ("update_focus", "update_steps"):
                        action = cls._format_tool_action(tname, targs)
            if focus and step_str and report and action:
                break

        return {
            "turn_in_progress": turn_in_progress,
            "explicit_waiting": explicit_waiting,
            "explicit_question": explicit_question,
            "final_question": final_question,
            "focus": focus,
            "step": step_str,
            "report": report,
            "action": action,
            "thinking": thinking,
        }

    # --- DSH ---
    def _inspect_dsh(
        self, now: float, running: bool, win_title: str, active_win: float, wait_win: float
    ) -> dict[str, Any]:
        sess_path = self._discovered_paths.get("dsh", "")
        sess_mt = _stat_mtime(sess_path)
        ledger_mt = _stat_mtime(str(HOME / ".dsh" / "dsh-usage" / "usage-ledger.json"))
        last_ts = max(sess_mt, ledger_mt)
        age = (now - last_ts) if last_ts > 0 else 1e9

        parsed: dict[str, Any] = {}
        if sess_path and (age <= max(wait_win, 600) or "dsh" not in self._session_cache):
            parsed = self._cached_parse("dsh", sess_path, self._parse_dsh_session)

        title = win_title or parsed.get("project") or ""
        turn_in_progress = bool(parsed.get("turn_in_progress"))
        explicit_wait = bool(parsed.get("explicit_waiting"))
        final_question = str(parsed.get("final_question") or "")

        waiting = False
        question_text = ""
        if explicit_wait and (running or age <= wait_win):
            waiting = True
            question_text = _join_status_parts([f"【{title}】" if title else "", parsed.get("explicit_question") or "等待你的确认或回复"])
        elif (not turn_in_progress) and final_question and running and age <= wait_win:
            waiting = True
            question_text = _join_status_parts([f"【{title}】" if title else "", final_question])

        working = False
        status_text = ""
        if not waiting:
            if turn_in_progress and running and age <= 120:
                working = True
            elif turn_in_progress and age <= active_win:
                working = True
            elif not parsed and running and age <= active_win:
                working = True
            if working:
                parts: list[str] = []
                if title:
                    parts.append(f"【{title}】")
                if parsed.get("report"):
                    parts.append(parsed["report"])
                if parsed.get("action"):
                    parts.append(parsed["action"])
                if not parsed.get("report") and parsed.get("reasoning"):
                    parts.append(parsed["reasoning"])
                status_text = _join_status_parts(parts) or (f"【{title}】正在执行任务" if title else "正在执行任务")

        return {
            "last_ts": last_ts if last_ts > 0 else None,
            "waiting": waiting,
            "question_text": question_text,
            "working": working,
            "session_title": title,
            "status_text": status_text,
        }

    @classmethod
    def _parse_dsh_session(cls, path: str) -> dict[str, Any]:
        raw_lines: list[str] = []
        if path.endswith(".zstd"):
            if _zstd is None:
                return {}
            buf = bytearray()
            try:
                dctx = _zstd.ZstdDecompressor()
                with open(path, "rb") as fh:
                    with dctx.stream_reader(fh) as reader:
                        while len(buf) < 16 * 1024 * 1024:
                            chunk = reader.read(131072)
                            if not chunk:
                                break
                            buf.extend(chunk)
                raw_lines = buf.decode("utf-8", errors="replace").splitlines()
            except Exception:
                if buf:
                    raw_lines = buf.decode("utf-8", errors="replace").splitlines()
                else:
                    return {}
        else:
            try:
                with open(path, "rb") as fh:
                    first = fh.readline(16384).decode("utf-8", errors="replace")
                    fh.seek(0, 2)
                    size = fh.tell()
                    fh.seek(max(0, size - 131072))
                    tail = fh.read().decode("utf-8", errors="replace").splitlines()
                raw_lines = ([first] if first else []) + tail
            except OSError:
                return {}

        if not raw_lines:
            return {}

        project = ""
        try:
            head = json.loads(raw_lines[0])
            cwd = head.get("cwd") or ""
            if cwd:
                project = os.path.basename(str(cwd).rstrip("\\/"))
        except Exception:
            pass

        tail_objs: list[dict[str, Any]] = []
        for ln in raw_lines[-60:]:
            try:
                obj = json.loads(ln)
                if isinstance(obj, dict):
                    tail_objs.append(obj)
            except Exception:
                continue
        if not tail_objs:
            return {"project": project}

        last_obj = tail_objs[-1]
        last_type = str(last_obj.get("type") or "")
        turn_in_progress = last_type not in ("turn/end", "session/end", "session")

        explicit_waiting = any(k in last_type.lower() for k in ("approval", "question", "ask"))
        explicit_question = ""
        if explicit_waiting:
            d = last_obj.get("data") if isinstance(last_obj.get("data"), dict) else {}
            explicit_question = _clean_text(d.get("question") or d.get("prompt") or d.get("command") or "等待你的权限确认或回复", 100)

        turn_start = 0
        for i in range(len(tail_objs) - 1, -1, -1):
            if tail_objs[i].get("type") in ("turn/end", "user/message"):
                turn_start = i + 1 if tail_objs[i].get("type") == "turn/end" else i
                break
        turn_objs = tail_objs[turn_start:] if turn_in_progress else tail_objs[-20:]

        report = ""
        raw_final_text = ""
        reasoning = ""
        action = ""
        for o in reversed(turn_objs):
            ot = o.get("type")
            data = o.get("data") if isinstance(o.get("data"), dict) else {}
            if ot == "assistant/message":
                blocks = ((data.get("message") or {}).get("content")) or []
                if isinstance(blocks, list):
                    for b in reversed(blocks):
                        if not isinstance(b, dict):
                            continue
                        bt = b.get("type")
                        if bt == "text" and not raw_final_text and b.get("text"):
                            raw_final_text = str(b.get("text"))
                            report = _clean_text(raw_final_text, 90)
                        elif bt == "reasoning" and not reasoning and b.get("text"):
                            reasoning = _clean_text(b.get("text"), 80)
            elif ot in ("tool/ptc-dispatch-start", "tool/call"):
                tname = str(data.get("name") or "")
                targs = data.get("arguments") or {}
                if isinstance(targs, str):
                    try:
                        targs = json.loads(targs)
                    except Exception:
                        targs = {}
                if turn_in_progress and tname.lower() in _ASK_TOOL_NAMES and not explicit_waiting:
                    explicit_waiting = True
                    explicit_question = _extract_ask_tool_question(targs if isinstance(targs, dict) else {})
                if not action and isinstance(targs, dict):
                    action = cls._format_tool_action(tname, targs)
            if raw_final_text and action:
                break

        final_question = _extract_user_question(raw_final_text) if (not turn_in_progress and raw_final_text) else ""
        return {
            "project": project,
            "turn_in_progress": turn_in_progress,
            "explicit_waiting": explicit_waiting,
            "explicit_question": explicit_question,
            "final_question": final_question,
            "report": report,
            "reasoning": reasoning,
            "action": action,
        }

    # --- Codex ---
    def _read_codex_state_db_cached(self) -> dict[str, Any]:
        """Read-only cached lookup of newest active thread from ~/.codex/state_*.sqlite."""
        cands = sorted(glob.glob(str(HOME / ".codex" / "state_*.sqlite")), reverse=True)
        if not cands:
            return {}
        db_path = Path(cands[0])
        wal_path = Path(str(db_path) + "-wal")
        try:
            st1 = os.stat(db_path)
            st2 = os.stat(wal_path) if wal_path.is_file() else None
            sig = (str(db_path), st1.st_mtime, st1.st_size, st2.st_mtime if st2 else 0.0, st2.st_size if st2 else 0)
        except OSError:
            return self._cx_db_cache
        if sig == self._cx_db_sig and self._cx_db_cache:
            return self._cx_db_cache

        res: dict[str, Any] = {}
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.35)
            try:
                rows = con.execute(
                    "SELECT id, name, cwd, rollout_path, updated_at, source "
                    "FROM threads "
                    "WHERE IFNULL(archived, 0) = 0 "
                    "ORDER BY updated_at DESC LIMIT 6"
                ).fetchall()
            finally:
                con.close()
            # Prefer non-subagent thread if updated within 30s of top row, else newest row
            picked = None
            for r in rows:
                src = str(r[5] or "")
                if not src.startswith('{"subagent"'):
                    picked = r
                    break
            if picked is None and rows:
                picked = rows[0]
            if picked:
                tid, tname, tcwd, rpath, upd, _ = picked
                clean_cwd = _strip_win_long_prefix(tcwd or "")
                res = {
                    "thread_id": str(tid or ""),
                    "name": str(tname or "").strip(),
                    "project": os.path.basename(clean_cwd.rstrip("\\/")) if clean_cwd else "",
                    "rollout_path": _strip_win_long_prefix(rpath or ""),
                    "updated_at": float(upd or 0),
                }
        except Exception:
            return self._cx_db_cache

        self._cx_db_sig = sig
        self._cx_db_cache = res
        return res

    def _read_codex_turn_active_cached(self, thread_id: str) -> bool:
        """Check ~/.codex/turn_metadata_*.sqlite for an open turn (position == -1 and final_agent_ordinal IS NULL)."""
        if not thread_id:
            return False
        cands = sorted(glob.glob(str(HOME / ".codex" / "turn_metadata_*.sqlite")), reverse=True)
        if not cands:
            return False
        db_path = Path(cands[0])
        wal_path = Path(str(db_path) + "-wal")
        try:
            st1 = os.stat(db_path)
            st2 = os.stat(wal_path) if wal_path.is_file() else None
            sig = (str(db_path), st1.st_mtime, st1.st_size, st2.st_mtime if st2 else 0.0, st2.st_size if st2 else 0)
        except OSError:
            return bool(self._cx_turn_cache.get(thread_id))
        if sig == self._cx_turn_sig and thread_id in self._cx_turn_cache:
            return bool(self._cx_turn_cache.get(thread_id))

        active_map: dict[str, bool] = {}
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.35)
            try:
                row = con.execute(
                    "SELECT position, final_agent_ordinal FROM turns WHERE rollout = ? ORDER BY id DESC LIMIT 1",
                    (thread_id,),
                ).fetchone()
            finally:
                con.close()
            if row is not None:
                pos, final_ord = row
                active_map[thread_id] = (int(pos) == -1 and final_ord is None)
            else:
                active_map[thread_id] = False
        except Exception:
            return bool(self._cx_turn_cache.get(thread_id))

        self._cx_turn_sig = sig
        self._cx_turn_cache = active_map
        return bool(active_map.get(thread_id))

    def _inspect_codex(
        self, now: float, running: bool, win_title: str, active_win: float, wait_win: float
    ) -> dict[str, Any]:
        db_info = self._read_codex_state_db_cached()
        db_roll = db_info.get("rollout_path") or ""
        disc_roll = self._discovered_paths.get("codex", "")

        db_roll_mt = _stat_mtime(db_roll) if (db_roll and os.path.isfile(db_roll)) else 0.0
        disc_roll_mt = _stat_mtime(disc_roll)
        db_upd = float(db_info.get("updated_at") or 0.0)
        db_effective_ts = max(db_roll_mt, db_upd) if (db_roll and os.path.isfile(db_roll)) else 0.0

        # Compare max(db_roll_mt, db_upd) against disc_roll_mt because Windows NTFS freezes
        # st_mtime on long-lived open rollout file handles while SQLite updated_at stays live.
        if db_effective_ts >= disc_roll_mt and db_effective_ts > 0:
            sess_path = db_roll
            roll_mt = db_effective_ts
        else:
            sess_path = disc_roll
            roll_mt = disc_roll_mt

        last_ts = max(roll_mt, db_upd)
        age = (now - last_ts) if last_ts > 0 else 1e9

        parsed = self._cached_parse("codex", sess_path, self._parse_codex_session) if sess_path else {}
        db_turn_open = self._read_codex_turn_active_cached(db_info.get("thread_id", ""))
        raw_title = db_info.get("name") or win_title or db_info.get("project") or parsed.get("project") or ""
        title = _clean_text(raw_title, 28)
        turn_in_progress = bool(parsed.get("turn_in_progress")) or db_turn_open
        explicit_wait = bool(parsed.get("explicit_waiting"))
        final_question = str(parsed.get("final_question") or "")

        waiting = False
        question_text = ""
        if explicit_wait and (running or age <= wait_win):
            waiting = True
            question_text = _join_status_parts([f"【{title}】" if title else "", parsed.get("explicit_question") or "等待你的确认或回复"])
        elif (not turn_in_progress) and final_question and running and age <= wait_win:
            waiting = True
            question_text = _join_status_parts([f"【{title}】" if title else "", final_question])

        working = False
        status_text = ""
        if not waiting:
            if turn_in_progress and running and age <= 180:
                working = True
            elif turn_in_progress and age <= active_win:
                working = True
            elif running and age <= active_win:
                working = True
            if working:
                parts: list[str] = []
                if title:
                    parts.append(f"【{title}】")
                # Codex dynamic ticker strictly shows progress messages only (never shell/tool commands)
                if parsed.get("report"):
                    parts.append(parsed["report"])
                status_text = _join_status_parts(parts) or (f"【{title}】正在推进任务…" if title else "正在推进任务…")

        return {
            "last_ts": last_ts if last_ts > 0 else None,
            "waiting": waiting,
            "question_text": question_text,
            "working": working,
            "session_title": title,
            "status_text": status_text,
        }

    @staticmethod
    def _clean_codex_prompt_text(raw: str, max_len: int = 170) -> str:
        """Keep the main prompt paragraph(s) of a Codex user-input question, dropping trailing '- option' bullets."""
        if not raw:
            return ""
        kept: list[str] = []
        for ln in str(raw).splitlines():
            s = ln.strip()
            if not s:
                if kept:
                    break
                continue
            if s.startswith(("- ", "* ", "• ")):
                if kept:
                    break
                continue
            kept.append(s)
        return _clean_text(" ".join(kept) if kept else raw, max_len=max_len)

    @staticmethod
    def _is_internal_codex_msg(txt: str) -> bool:
        s = txt.strip()
        if not s:
            return True
        if s.startswith("::") or s.startswith("<command_sessions>") or s.startswith("<send_user_message"):
            return True
        return False

    @classmethod
    def _parse_codex_rows(cls, rows: list[dict[str, Any]], project: str = "") -> dict[str, Any]:
        if not rows:
            return {"project": project}

        turn_in_progress = False
        saw_turn_marker = False
        turn_start = 0

        # Track unresolved questions accurately, including Codex's async questions
        # (`request_user_input_async`), where Codex continues running background `exec`
        # commands until the user sends `<send_user_message_question_reply>` (UserMessage).
        pending_asks: list[dict[str, str]] = []
        awaiting_ask_meta = False  # True right after request_user_input_async until paired AgentMessage / call_id seen

        for idx, r in enumerate(rows):
            t = r.get("type")
            p = r.get("payload") or {}
            if not isinstance(p, dict):
                continue
            pt = str(p.get("type") or "")

            if t == "turn_context" and p.get("cwd") and not project:
                clean_c = _strip_win_long_prefix(p["cwd"])
                project = os.path.basename(clean_c.rstrip("\\/"))
                continue

            if pt == "task_started":
                turn_in_progress = True
                saw_turn_marker = True
                turn_start = idx
                pending_asks.clear()
                awaiting_ask_meta = False
            elif pt in ("task_complete", "turn_aborted"):
                turn_in_progress = False
                saw_turn_marker = True
                turn_start = idx
                pending_asks.clear()
                awaiting_ask_meta = False
            elif pt in ("exec_approval_request", "apply_patch_approval_request", "request_user_input"):
                qtxt = _clean_text(
                    p.get("reason") or p.get("question") or p.get("prompt") or "等待你的确认或授权", 170
                )
                pending_asks.append({"call_id": str(p.get("call_id") or ""), "text": qtxt, "kind": "sync"})
                awaiting_ask_meta = False
            elif t == "response_item" and pt in ("function_call", "custom_tool_call"):
                fname = str(p.get("name") or "").lower()
                if fname in _ASK_TOOL_NAMES:
                    fargs = _parse_arg_value(p.get("arguments"))
                    qtxt = _extract_ask_tool_question(fargs) if (isinstance(fargs, dict) and fargs) else ""
                    pending_asks.append({
                        "call_id": str(p.get("call_id") or ""),
                        "text": qtxt,
                        "kind": "async" if "async" in fname else "sync",
                    })
                    awaiting_ask_meta = True
                elif fname:
                    # Only clear synchronous approval/ask on non-ask tool execution; async asks remain open until user replies!
                    pending_asks = [a for a in pending_asks if a["kind"] == "async"]
                    awaiting_ask_meta = False
            elif t == "response_item" and pt == "function_call_output" and awaiting_ask_meta and pending_asks:
                cid = str(p.get("call_id") or "")
                out_str = str(p.get("output") or "")
                if cid and not pending_asks[-1]["call_id"] and ("accepted" in out_str or pending_asks[-1]["kind"] == "async"):
                    pending_asks[-1]["call_id"] = cid
                awaiting_ask_meta = False
            elif pt == "item_completed":
                it = p.get("item") or {}
                if not isinstance(it, dict):
                    continue
                itype = it.get("type")
                if itype == "UserMessage":
                    utxt = "".join(c.get("text", "") for c in (it.get("content") or []) if isinstance(c, dict))
                    if "<send_user_message_question_reply>" in utxt and pending_asks:
                        # Remove any pending ask whose call_id appears in the reply (or clear all if call_id unknown)
                        rem = [a for a in pending_asks if a["call_id"] and a["call_id"] not in utxt]
                        pending_asks = rem
                    else:
                        pending_asks.clear()
                    awaiting_ask_meta = False
                elif itype == "AgentMessage" and awaiting_ask_meta and pending_asks:
                    txt = "".join(c.get("text", "") for c in (it.get("content") or []) if isinstance(c, dict)).strip()
                    if txt and not cls._is_internal_codex_msg(txt):
                        pending_asks[-1]["text"] = cls._clean_codex_prompt_text(txt, 175)
                        it_id = str(it.get("id") or "")
                        if it_id.startswith("call_") and not pending_asks[-1]["call_id"]:
                            pending_asks[-1]["call_id"] = it_id
                elif itype in ("CommandExecution", "Extension", "McpToolCall"):
                    pending_asks = [a for a in pending_asks if a["kind"] == "async"]
                    awaiting_ask_meta = False
            elif pt == "user_message":
                pending_asks.clear()
                awaiting_ask_meta = False
            elif t == "response_item" and pt == "message":
                role = str(p.get("role") or "").lower()
                if role == "user":
                    c = p.get("content")
                    utxt = "".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c or "")
                    if "<send_user_message_question_reply>" in utxt and pending_asks:
                        pending_asks = [a for a in pending_asks if a["call_id"] and a["call_id"] not in utxt]
                    else:
                        pending_asks.clear()
                    awaiting_ask_meta = False
                elif role == "assistant" and awaiting_ask_meta and pending_asks and not pending_asks[-1]["text"]:
                    c = p.get("content")
                    txt = "".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c or "")
                    if txt.strip() and not cls._is_internal_codex_msg(txt):
                        pending_asks[-1]["text"] = cls._clean_codex_prompt_text(txt, 175)

        has_pending_ask = bool(pending_asks)
        pending_ask_text = pending_asks[-1]["text"] if pending_asks else ""

        if not saw_turn_marker and rows:
            last_p = rows[-1].get("payload") or {}
            last_pt = last_p.get("type") if isinstance(last_p, dict) else ""
            if last_pt == "item_completed" and (last_p.get("item") or {}).get("type") == "AgentMessage":
                turn_in_progress = has_pending_ask
            elif last_pt not in ("task_complete", "turn_aborted"):
                turn_in_progress = True

        # Extract latest human-readable progress message ONLY (no commands/tools)
        scan_rows = rows[turn_start:] if turn_in_progress else rows[-40:]
        report = ""
        raw_agent_msg = ""
        for r in reversed(scan_rows):
            t = r.get("type")
            p = r.get("payload") or {}
            if not isinstance(p, dict):
                continue
            pt = p.get("type")
            if pt == "item_completed":
                it = p.get("item") or {}
                if not isinstance(it, dict):
                    continue
                itype = it.get("type")
                if itype == "AgentMessage":
                    txt = "".join(c.get("text", "") for c in (it.get("content") or []) if isinstance(c, dict)).strip()
                    if txt and not cls._is_internal_codex_msg(txt):
                        raw_agent_msg = txt
                        report = _clean_text(txt, 165)
                        break
                elif itype == "Reasoning" and not report:
                    st = it.get("summary_text") or []
                    if isinstance(st, list) and st:
                        cand = _clean_text(" ".join(str(x) for x in st), 140)
                        if cand:
                            report = cand
            elif pt == "agent_message" and p.get("message"):
                txt = str(p.get("message")).strip()
                if txt and not cls._is_internal_codex_msg(txt):
                    raw_agent_msg = txt
                    report = _clean_text(txt, 165)
                    break
            elif t == "response_item" and pt == "message" and str(p.get("role") or "").lower() == "assistant":
                c = p.get("content")
                txt = ("".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else str(c or "")).strip()
                if txt and not cls._is_internal_codex_msg(txt):
                    raw_agent_msg = txt
                    report = _clean_text(txt, 165)
                    break
            elif pt == "agent_reasoning" and not report and p.get("text"):
                cand = _clean_text(p.get("text"), 140)
                if cand:
                    report = cand

        final_question = _extract_user_question(raw_agent_msg) if (not turn_in_progress and raw_agent_msg) else ""
        return {
            "project": project,
            "turn_in_progress": turn_in_progress,
            "explicit_waiting": has_pending_ask,
            "explicit_question": pending_ask_text or ("等待你的选择或确认" if has_pending_ask else ""),
            "final_question": final_question,
            "report": report,
            "action": "",
        }

    @classmethod
    def _parse_codex_session(cls, path: str) -> dict[str, Any]:
        head = _read_first_jsonl_line(path)
        project = ""
        hp = head.get("payload") if isinstance(head.get("payload"), dict) else {}
        cwd = _strip_win_long_prefix(hp.get("cwd") or "")
        if cwd:
            project = os.path.basename(cwd.rstrip("\\/"))

        # Read 2 MB tail (cached by mtime+size) so long bursts of background exec calls
        # never push an unanswered async question or the latest progress message out of window.
        rows = _read_jsonl_tail(path, max_bytes=2097152, max_lines=900)
        return cls._parse_codex_rows(rows, project=project)

    # --- Claude ---
    @staticmethod
    def _read_claude_live_session() -> dict[str, Any]:
        """
        Read active ~/.claude/sessions/<pid>.json (authoritative live status: busy/idle,
        sessionId, title, cwd — immune to Windows NTFS frozen mtime).
        """
        sdir = HOME / ".claude" / "sessions"
        if not sdir.is_dir():
            return {}
        live: list[dict[str, Any]] = []
        try:
            with os.scandir(sdir) as it:
                for e in it:
                    if not (e.is_file() and e.name.endswith(".json")):
                        continue
                    try:
                        j = json.loads(Path(e.path).read_text(encoding="utf-8", errors="replace"))
                    except Exception:
                        continue
                    pid = int(_num(j.get("pid"), 0) or 0)
                    if not pid or not psutil.pid_exists(pid):
                        continue
                    upd = _num(j.get("updatedAt"), 0.0) or _num(j.get("statusUpdatedAt"), 0.0) or 0.0
                    if upd > 1e12:
                        upd = upd / 1000.0
                    live.append({
                        "pid": pid,
                        "session_id": str(j.get("sessionId") or "").strip(),
                        "name": str(j.get("name") or "").strip(),
                        "cwd": str(j.get("cwd") or "").strip(),
                        "status": str(j.get("status") or "").strip().lower(),
                        "updated_at": upd,
                        "file_mtime": e.stat().st_mtime,
                    })
        except OSError:
            return {}
        if not live:
            return {}
        # Prefer busy sessions, then most recently updated
        live.sort(key=lambda x: (1 if x["status"] == "busy" else 0, max(x["updated_at"], x["file_mtime"])), reverse=True)
        return live[0]

    @staticmethod
    def _find_claude_jsonl_by_session_id(session_id: str) -> str:
        if not session_id:
            return ""
        proj_root = HOME / ".claude" / "projects"
        if not proj_root.is_dir():
            return ""
        target_name = f"{session_id}.jsonl"
        try:
            with os.scandir(proj_root) as it:
                for e in it:
                    if not e.is_dir():
                        continue
                    cand = os.path.join(e.path, target_name)
                    if os.path.isfile(cand):
                        return cand
        except OSError:
            pass
        return ""

    def _inspect_claude(
        self, now: float, running: bool, win_title: str, active_win: float, wait_win: float
    ) -> dict[str, Any]:
        live_sess = self._read_claude_live_session()
        sess_jl = self._find_claude_jsonl_by_session_id(live_sess.get("session_id", "")) if live_sess else ""

        jl_path = sess_jl or self._discovered_paths.get("claude_jl", "")
        meta_path = self._discovered_paths.get("claude_meta", "")
        jl_mt = _stat_mtime(jl_path)
        meta_mt = _stat_mtime(meta_path)
        live_ts = max(float(live_sess.get("updated_at") or 0.0), float(live_sess.get("file_mtime") or 0.0)) if live_sess else 0.0

        meta_info = self._cached_parse("claude_meta", meta_path, self._parse_claude_meta) if meta_path else {}
        jl_info = self._cached_parse("claude_jl", jl_path, self._parse_claude_jsonl) if jl_path else {}

        last_ts = max(jl_mt, meta_mt, live_ts, float(meta_info.get("last_activity_ts") or 0.0))
        age = (now - last_ts) if last_ts > 0 else 1e9

        raw_title = (
            (live_sess.get("name") if live_sess else "")
            or jl_info.get("custom_title")
            or meta_info.get("title")
            or win_title
            or jl_info.get("project")
            or meta_info.get("project")
            or ""
        )
        title = _clean_text(raw_title, 28)

        live_status = (live_sess.get("status") or "") if live_sess else ""
        sess_is_busy = live_status == "busy"
        sess_is_idle = live_status == "idle"
        explicit_wait = bool(jl_info.get("explicit_waiting")) or bool(meta_info.get("awaiting_person"))
        final_question = str(jl_info.get("final_question") or "")

        waiting = False
        question_text = ""
        if explicit_wait and (running or age <= wait_win):
            waiting = True
            q_body = jl_info.get("explicit_question") or final_question or "等待你的确认或回复"
            question_text = _join_status_parts([f"【{title}】" if title else "", q_body])
        elif (not sess_is_busy) and (sess_is_idle or not jl_info.get("turn_in_progress")) and final_question and running and age <= wait_win:
            waiting = True
            question_text = _join_status_parts([f"【{title}】" if title else "", final_question])

        working = False
        status_text = ""
        if not waiting:
            if sess_is_busy and running:
                working = True
            elif jl_path and jl_mt >= meta_mt and jl_info.get("turn_in_progress") and not sess_is_idle and age <= (180 if running else active_win):
                working = True
            elif meta_info.get("turn_in_progress") and running and not sess_is_idle and age <= 90:
                working = True
            elif running and not sess_is_idle and age <= active_win:
                working = True
            if working:
                parts: list[str] = []
                if title:
                    parts.append(f"【{title}】")
                # Prefer Claude's human-readable progress text over raw English tool descriptions
                if jl_info.get("report"):
                    parts.append(jl_info["report"])
                status_text = _join_status_parts(parts) or (f"【{title}】正在推进任务…" if title else "正在推进任务…")

        return {
            "last_ts": last_ts if last_ts > 0 else None,
            "waiting": waiting,
            "question_text": question_text,
            "working": working,
            "session_title": title,
            "status_text": status_text,
        }

    @staticmethod
    def _parse_claude_meta(path: str) -> dict[str, Any]:
        try:
            j = json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return {}
        la = _num(j.get("lastActivityAt"), 0.0) or 0.0
        luf = _num(j.get("latestUserFrameAt"), 0.0) or 0.0
        lte = _num(j.get("lastTurnEdgeAt"), 0.0) or 0.0
        ts = la / 1000.0 if la > 1e12 else la
        cwd = str(j.get("cwd") or "")
        return {
            "title": str(j.get("title") or "").strip(),
            "project": os.path.basename(cwd.rstrip("\\/")) if cwd else "",
            "last_activity_ts": ts,
            "awaiting_person": bool(j.get("interruptedAwaitingPerson")),
            "turn_in_progress": bool(luf > lte and not j.get("lastTurnCutShort")),
        }

    @classmethod
    def _parse_claude_jsonl(cls, path: str) -> dict[str, Any]:
        """
        Fast backwards scanner up to 24 MB that skips huge (>160 KB) base64 image
        tool_result / api-request-blob lines without parsing them, so real Chinese
        assistant progress messages and AskUserQuestion calls are always found quickly.
        """
        project = ""
        custom_title = ""
        report = ""
        raw_text = ""
        explicit_waiting = False
        explicit_question = ""
        turn_in_progress: bool | None = None
        saw_user_after_ask = False

        max_scan = 24 * 1024 * 1024
        chunk_size = 524288
        scanned = 0
        carry = b""

        try:
            with open(path, "rb") as fh:
                fh.seek(0, 2)
                pos = fh.tell()
                while pos > 0 and scanned < max_scan:
                    step = min(chunk_size, pos)
                    pos -= step
                    scanned += step
                    fh.seek(pos)
                    buf = fh.read(step) + carry
                    lines = buf.split(b"\n")
                    carry = lines[0] if pos > 0 else b""
                    cand_lines = lines[1:] if pos > 0 else lines

                    for raw_ln in reversed(cand_lines):
                        ln_len = len(raw_ln)
                        if ln_len < 12 or ln_len > 163840:
                            # Skip empty lines and huge base64 image / api-request-blob lines
                            if b'"type":"user"' in raw_ln[:80] and turn_in_progress is None:
                                turn_in_progress = True
                                saw_user_after_ask = True
                            continue
                        if (
                            b'"assistant"' not in raw_ln
                            and b'"custom-title"' not in raw_ln
                            and b'"user"' not in raw_ln
                        ):
                            continue
                        try:
                            r = json.loads(raw_ln.decode("utf-8", errors="replace"))
                        except Exception:
                            continue
                        if not isinstance(r, dict):
                            continue

                        rt = r.get("type")
                        if rt == "custom-title" and not custom_title and r.get("customTitle"):
                            custom_title = str(r["customTitle"]).strip()
                            continue
                        if not project and r.get("cwd"):
                            project = os.path.basename(str(r["cwd"]).rstrip("\\/"))

                        if rt == "user":
                            if turn_in_progress is None:
                                turn_in_progress = True
                            saw_user_after_ask = True
                            continue

                        if rt == "assistant":
                            msg = r.get("message") if isinstance(r.get("message"), dict) else {}
                            stop_reason = msg.get("stop_reason")
                            if turn_in_progress is None:
                                turn_in_progress = (stop_reason != "end_turn")
                            content = msg.get("content")
                            if isinstance(content, list):
                                for b in reversed(content):
                                    if not isinstance(b, dict):
                                        continue
                                    bt = b.get("type")
                                    if bt == "text" and not raw_text and b.get("text"):
                                        txt = str(b["text"]).strip()
                                        if txt:
                                            raw_text = txt
                                            report = _clean_text(txt, 165)
                                    elif bt == "tool_use":
                                        tname = str(b.get("name") or "").lower()
                                        if (not saw_user_after_ask) and tname in _ASK_TOOL_NAMES and not explicit_waiting:
                                            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                                            explicit_waiting = True
                                            explicit_question = _extract_ask_tool_question(inp)

                    if raw_text and turn_in_progress is not None and (custom_title or scanned >= 2 * 1024 * 1024):
                        break
        except OSError:
            return {}

        if turn_in_progress is None:
            turn_in_progress = False
        final_question = _extract_user_question(raw_text) if (not turn_in_progress and raw_text) else ""
        return {
            "project": project,
            "custom_title": custom_title,
            "turn_in_progress": turn_in_progress,
            "explicit_waiting": explicit_waiting,
            "explicit_question": explicit_question,
            "final_question": final_question,
            "report": report,
            "action": "",
        }

    # ------------------------------------------------------------------
    # Unified 5-state live polling
    # ------------------------------------------------------------------
    def _poll_live_statuses(self, now: float) -> dict[str, dict[str, Any]]:
        active_win = float(self.cfg.get("active_window_sec", 25))
        recent_win = float(self.cfg.get("recent_window_sec", 240))
        wait_win = float(self.cfg.get("waiting_window_sec", 1800))

        self._refresh_discovery_if_due(now)
        procs = self._refresh_procs_if_due(now)

        inspectors = {
            "dsh": self._inspect_dsh,
            "codex": self._inspect_codex,
            "claude": self._inspect_claude,
            "antigravity": self._inspect_antigravity,
        }

        result: dict[str, dict[str, Any]] = {}
        for key in ("dsh", "codex", "claude", "antigravity"):
            plist = procs[key]
            running = len(plist) > 0
            win_title = next((t for _, t in plist if t), "")
            for suffix in (" — DeepSeek Harness", " - DeepSeek Harness", " - Antigravity", " — Antigravity", " - Claude", " — Claude", " - Codex"):
                if win_title.endswith(suffix):
                    win_title = win_title[: -len(suffix)].strip()

            info = inspectors[key](now, running, win_title, active_win, wait_win)
            last_ts = info.get("last_ts")
            age = (now - last_ts) if last_ts else 1e9
            is_waiting = bool(info.get("waiting"))
            is_working = bool(info.get("working"))

            if is_waiting:
                state, state_label, state_cn = "waiting", "待回复", "等待用户确认"
            elif is_working:
                state, state_label, state_cn = "working", "工作中", "正在执行"
            elif age <= recent_win and running:
                state, state_label, state_cn = "recent", "刚活跃", "近期活跃"
            elif running:
                state, state_label, state_cn = "idle", "待机中", "后台待机"
            else:
                state, state_label, state_cn = "offline", "未启动", "未启动"

            result[key] = {
                "running": running,
                "proc_count": len(plist),
                "state": state,
                "state_label": state_label,
                "state_cn": state_cn,
                "last_active_ts": last_ts,
                "last_active_sec": max(0, int(age)) if last_ts else None,
                "last_run_text": _format_last_run(last_ts, now),
                "session_title": info.get("session_title") or "",
                "status_text": info.get("status_text") if is_working else "",
                "question_text": info.get("question_text") if is_waiting else "",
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
            st = statuses.get(aid) or {
                "state": "offline",
                "state_label": "未启动",
                "state_cn": "未启动",
                "last_run_text": "暂无运行记录",
                "status_text": "",
                "question_text": "",
            }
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
            "summary": {"active_count": 2, "waiting_count": 1, "running_count": 4, "total": 4, "cpu_pct": 18, "ram_pct": 44},
            "agents": [
                {
                    "id": "dsh", "name": "DSH", "subtitle": "DeepSeek Harness", "accent": "#5B8CFF", "icon": "deepseek",
                    "plan": "OpenDesign Go", "quota_ok": True, "stale": False, "note": "", "primary_pct": 8.0,
                    "state": "working", "state_label": "工作中", "state_cn": "正在执行", "running": True,
                    "proc_count": 8, "last_active_ts": now - 4, "last_active_sec": 4,
                    "last_run_text": "最后运行 刚刚",
                    "session_title": "插件性能优化",
                    "status_text": "【插件性能优化】正在整理今日任务清单并验证接口返回格式 · 编辑 collector.py",
                    "question_text": "",
                    "window_title": "插件性能优化",
                    "windows": [
                        {"key": "five_hour", "label": "5H", "used_percent": 8.0, "resets_at": int(now + 10500), "reset_left": "2时55分", "exhausted": False},
                        {"key": "seven_day", "label": "7D", "used_percent": 76.5, "resets_at": int(now + 417000), "reset_left": "4天19时", "exhausted": False},
                    ],
                },
                {
                    "id": "codex", "name": "CODEX", "subtitle": "OpenAI Codex", "accent": "#2AD1A3", "icon": "openai",
                    "plan": "PROLITE", "quota_ok": True, "stale": False, "note": "", "primary_pct": 62.0,
                    "state": "waiting", "state_label": "待回复", "state_cn": "等待用户确认", "running": True,
                    "proc_count": 3, "last_active_ts": now - 45, "last_active_sec": 45,
                    "last_run_text": "最后运行 45秒前",
                    "session_title": "版本迁移方案",
                    "status_text": "",
                    "question_text": "【版本迁移方案】存量用户按哪条路线迁移？先做过渡版验证，还是直接切换新接口？",
                    "window_title": "版本迁移方案",
                    "windows": [
                        {"key": "five_hour", "label": "5H", "used_percent": 62.0, "resets_at": int(now + 8400), "reset_left": "2时20分", "exhausted": False},
                        {"key": "seven_day", "label": "7D", "used_percent": 81.0, "resets_at": int(now + 102000), "reset_left": "1天4时", "exhausted": False},
                    ],
                },
                {
                    "id": "claude", "name": "CLAUDE", "subtitle": "Anthropic Claude", "accent": "#E88D5A", "icon": "anthropic",
                    "plan": "Claude Pro", "quota_ok": True, "stale": False, "note": "", "primary_pct": 18.0,
                    "state": "idle", "state_label": "待机中", "state_cn": "后台待机", "running": True,
                    "proc_count": 2, "last_active_ts": now - 2280, "last_active_sec": 2280,
                    "last_run_text": "最后运行 38分钟前",
                    "session_title": "",
                    "status_text": "",
                    "question_text": "",
                    "window_title": "",
                    "windows": [
                        {"key": "five_hour", "label": "5H", "used_percent": 18.0, "resets_at": int(now + 13200), "reset_left": "3时40分", "exhausted": False},
                        {"key": "seven_day", "label": "7D", "used_percent": 47.0, "resets_at": int(now + 240000), "reset_left": "2天18时", "exhausted": False},
                    ],
                },
                {
                    "id": "antigravity", "name": "ANTIGRAVITY", "subtitle": "Google Gemini", "accent": "#A58BFF", "icon": "gemini",
                    "plan": "Google AI Pro", "quota_ok": True, "stale": False, "note": "", "primary_pct": 6.4,
                    "state": "working", "state_label": "工作中", "state_cn": "正在执行", "running": True,
                    "proc_count": 10, "last_active_ts": now - 2, "last_active_sec": 2,
                    "last_run_text": "最后运行 刚刚",
                    "session_title": "副屏主题排版优化",
                    "status_text": "【副屏主题排版优化】步骤 4/6: 优化AI状态区分与低功耗渲染性能 · 编辑 ai.js",
                    "question_text": "",
                    "window_title": "副屏主题排版优化",
                    "windows": [
                        {"key": "five_hour", "label": "5H", "used_percent": 6.4, "resets_at": int(now + 15700), "reset_left": "4时21分", "exhausted": False},
                        {"key": "seven_day", "label": "7D", "used_percent": 12.7, "resets_at": int(now + 109000), "reset_left": "1天6时", "exhausted": False},
                    ],
                },
            ],
        }
