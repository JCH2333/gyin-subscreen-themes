# -*- coding: utf-8 -*-
"""
模拟飞行副屏遥测采集器（SimConnect + Volanta + SimBrief + MSFS .pln）
=====================================================================
- SimConnect：直连 MSFS 2024 / 2020，实时读取空速、地速、马赫、高度、无线电高度、
  垂直速度、磁航向、航迹、风向风速、油量、起落架/襟翼、AP、经纬度与机载 GPS 航路。
- Volanta：监听本地 %APPDATA%\\Orbx\\Volanta\\Configuration\\.auth（JWT 有效时自动拉取
  /api/v1/Flights/Active 与最近航班，JWT 过期时不发起无效请求）。
- SimBrief：如在 config.json 填写 simbrief_username，自动拉取公开最新 OFP 签派单。
- MSFS .pln：自动读取最近的 CUSTOMFLIGHT.PLN 航路文件作为离线补充。
- 演示模式：支持 demo=True 输出逼真的平滑巡航仿真数据，便于未开游戏时预览与录制。
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path
from typing import Any

import psutil


def _expand_path(raw: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(raw)))


def _safe_float(v: Any, default: float | None = None) -> float | None:
    try:
        if v is None or isinstance(v, bool):
            return default
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def _safe_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bytes):
        return v.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()
    return str(v).strip()


def _haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r_nm * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def _parse_lla(lla: str) -> tuple[float | None, float | None]:
    """Parse MSFS PLN LLA string like N31° 8' 36.24",E121° 48' 18.72",+000013.00."""
    if not lla:
        return None, None
    parts = [p.strip() for p in lla.split(",")]
    if len(parts) < 2:
        return None, None

    def _one(s: str) -> float | None:
        m = re.match(r"([NSEW])\s*(\d+)\D+(\d+)\D+([\d.]+)", s)
        if not m:
            return None
        hemi, deg, mins, secs = m.groups()
        val = float(deg) + float(mins) / 60.0 + float(secs) / 3600.0
        if hemi in ("S", "W"):
            val = -val
        return val

    return _one(parts[0]), _one(parts[1])


def _scan_flight_procs() -> tuple[bool, str, bool]:
    """Single-pass process check for both MSFS and Volanta to minimize CPU overhead."""
    sim_names = {
        "flightsimulator2024.exe": "MSFS 2024",
        "flightsimulator.exe": "MSFS 2020",
    }
    sim_running = False
    sim_name = ""
    vol_running = False
    try:
        for p in psutil.process_iter(["name"]):
            n = (p.info.get("name") or "").lower()
            if n in sim_names:
                sim_running = True
                sim_name = sim_names[n]
            elif n == "volanta.exe":
                vol_running = True
            if sim_running and vol_running:
                break
    except Exception:
        pass
    return sim_running, sim_name, vol_running


def _is_msfs_running() -> tuple[bool, str]:
    r, n, _ = _scan_flight_procs()
    return r, n


def _is_volanta_running() -> bool:
    return _scan_flight_procs()[2]


class FlightCollector:
    """Thread-safe live collector fusing SimConnect, Volanta, SimBrief, and MSFS .pln."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg.get("flight", {})
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._sm: Any = None
        self._aq: Any = None
        self._sim_connected = False
        self._sim_name = ""
        self._last_sc_attempt = 0.0

        self._volanta_state: dict[str, Any] = {
            "status": "idle",
            "running": False,
            "active": None,
            "recent": None,
            "updated_at": 0,
        }
        self._simbrief_state: dict[str, Any] = {
            "status": "unconfigured",
            "data": None,
            "updated_at": 0,
        }
        self._pln_state: dict[str, Any] = {"data": None, "mtime": 0.0}
        self._last_volanta_poll = 0.0
        self._last_simbrief_poll = 0.0
        self._last_pln_poll = 0.0
        self._last_proc_scan = 0.0
        self._cached_sim_running = False
        self._cached_sim_name = ""
        self._cached_vol_running = False

        self._alt_history: deque[float] = deque(maxlen=72)
        self._last_alt_sample = 0.0
        self._demo_start = time.time()

        self._latest: dict[str, Any] = self._build_empty_snapshot()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="FlightCollector", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._disconnect_simconnect()

    def force_refresh(self) -> None:
        self._last_volanta_poll = 0.0
        self._last_simbrief_poll = 0.0
        self._last_pln_poll = 0.0

    def get_snapshot(self, demo: bool = False) -> dict[str, Any]:
        if demo:
            return self._build_demo_snapshot()
        with self._lock:
            snap = dict(self._latest)
        snap["server_time"] = time.time()
        snap["utc_time"] = dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S")
        snap["local_time"] = dt.datetime.now().strftime("%H:%M:%S")
        snap["local_date"] = dt.datetime.now().strftime("%Y.%m.%d")
        return snap

    # ------------------------------------------------------------------
    # Main polling loop (adaptive cadence: 2Hz in-flight, 0.5Hz standby)
    # ------------------------------------------------------------------
    def _run_loop(self) -> None:
        poll_hz = max(0.5, float(self.cfg.get("poll_hz", 2)))
        active_interval = 1.0 / poll_hz
        standby_interval = 2.0
        while not self._stop.is_set():
            t0 = time.time()
            try:
                self._tick()
            except Exception:
                pass
            interval = active_interval if self._sim_connected else standby_interval
            elapsed = time.time() - t0
            self._stop.wait(max(0.15, interval - elapsed))

    def _tick(self) -> None:
        now = time.time()
        proc_interval = 6.0 if self._sim_connected else 4.0
        if now - self._last_proc_scan >= proc_interval:
            self._last_proc_scan = now
            sr, sn, vr = _scan_flight_procs()
            self._cached_sim_running = sr
            self._cached_sim_name = sn
            self._cached_vol_running = vr
        sim_running, sim_name = self._cached_sim_running, self._cached_sim_name
        self._sim_name = sim_name

        # 1. External dispatch / plan sources (low frequency)
        if now - self._last_volanta_poll >= float(self.cfg.get("volanta_poll_sec", 15)):
            self._last_volanta_poll = now
            self._poll_volanta()

        if now - self._last_simbrief_poll >= float(self.cfg.get("simbrief_poll_sec", 90)):
            self._last_simbrief_poll = now
            self._poll_simbrief()

        if now - self._last_pln_poll >= 10.0:
            self._last_pln_poll = now
            self._poll_pln()

        # 2. SimConnect live telemetry
        sim_data: dict[str, Any] | None = None
        if sim_running:
            if not self._sim_connected:
                retry_sec = float(self.cfg.get("simconnect_retry_sec", 4))
                if now - self._last_sc_attempt >= retry_sec:
                    self._last_sc_attempt = now
                    self._connect_simconnect()
            if self._sim_connected:
                sim_data = self._read_simconnect()
        else:
            if self._sim_connected:
                self._disconnect_simconnect()

        # 3. Fuse all sources into unified clean snapshot
        fused = self._fuse_snapshot(sim_running, sim_name, sim_data)
        with self._lock:
            self._latest = fused

    # ------------------------------------------------------------------
    # SimConnect helpers
    # ------------------------------------------------------------------
    def _connect_simconnect(self) -> None:
        try:
            from SimConnect import AircraftRequests, SimConnect

            sm = SimConnect()
            aq = AircraftRequests(sm, _time=350)
            self._sm = sm
            self._aq = aq
            self._sim_connected = True
        except Exception:
            self._disconnect_simconnect()

    def _disconnect_simconnect(self) -> None:
        self._sim_connected = False
        self._aq = None
        if self._sm is not None:
            try:
                self._sm.exit()
            except Exception:
                pass
            self._sm = None

    def _read_simconnect(self) -> dict[str, Any] | None:
        aq = self._aq
        if aq is None:
            return None

        def get(name: str) -> Any:
            try:
                return aq.get(name)
            except Exception:
                return None

        alt = _safe_float(get("INDICATED_ALTITUDE"))
        lat = _safe_float(get("PLANE_LATITUDE"))
        lon = _safe_float(get("PLANE_LONGITUDE"))
        if alt is None and lat is None:
            # Connection may have dropped or sim still in main menu
            return None

        ias = _safe_float(get("AIRSPEED_INDICATED"), 0.0) or 0.0
        gs = _safe_float(get("GROUND_VELOCITY"), 0.0) or 0.0
        tas = _safe_float(get("AIRSPEED_TRUE"), 0.0) or 0.0
        mach = _safe_float(get("AIRSPEED_MACH"), 0.0) or 0.0
        agl = _safe_float(get("PLANE_ALT_ABOVE_GROUND"), 0.0) or 0.0
        vs = _safe_float(get("VERTICAL_SPEED"), 0.0) or 0.0
        hdg_rad = _safe_float(get("PLANE_HEADING_DEGREES_MAGNETIC"), 0.0) or 0.0
        trk_rad = _safe_float(get("GPS_GROUND_MAGNETIC_TRACK"), hdg_rad) or hdg_rad
        hdg = (math.degrees(hdg_rad) % 360.0) if abs(hdg_rad) <= 7.0 else (hdg_rad % 360.0)
        trk = (math.degrees(trk_rad) % 360.0) if abs(trk_rad) <= 7.0 else (trk_rad % 360.0)

        wind_spd = _safe_float(get("AMBIENT_WIND_VELOCITY"), 0.0) or 0.0
        wind_dir = (_safe_float(get("AMBIENT_WIND_DIRECTION"), 0.0) or 0.0) % 360.0
        oat = _safe_float(get("AMBIENT_TEMPERATURE"), 15.0) or 15.0
        qnh = _safe_float(get("KOHLSMAN_SETTING_MB"), 1013.25) or 1013.25

        on_ground = bool(_safe_float(get("SIM_ON_GROUND"), 1.0))
        gear_down = bool(_safe_float(get("GEAR_HANDLE_POSITION"), 1.0))
        flaps_raw = _safe_float(get("FLAPS_HANDLE_PERCENT"), 0.0) or 0.0
        flaps_pct = flaps_raw * 100.0 if flaps_raw <= 1.05 else flaps_raw
        ap_master = bool(_safe_float(get("AUTOPILOT_MASTER"), 0.0))
        ap_alt = _safe_float(get("AUTOPILOT_ALTITUDE_LOCK_VAR"))

        fuel_lbs = _safe_float(get("FUEL_TOTAL_QUANTITY_WEIGHT"), 0.0) or 0.0
        fuel_kg = fuel_lbs * 0.45359237
        fuel_qty = _safe_float(get("FUEL_TOTAL_QUANTITY"), 0.0) or 0.0
        fuel_cap = _safe_float(get("FUEL_TOTAL_CAPACITY"), 0.0) or 0.0
        fuel_pct = (fuel_qty / fuel_cap * 100.0) if fuel_cap > 0 else 0.0

        gps_wp_dist_m = _safe_float(get("GPS_WP_DISTANCE"))
        gps_wp_dist_nm = (gps_wp_dist_m / 1852.0) if (gps_wp_dist_m is not None and gps_wp_dist_m >= 0) else None
        gps_ete_sec = _safe_float(get("GPS_ETE"))
        gps_wp_idx = _safe_float(get("GPS_FLIGHT_PLAN_WP_INDEX"))
        gps_wp_cnt = _safe_float(get("GPS_FLIGHT_PLAN_WP_COUNT"))

        title = _safe_str(get("TITLE"))
        in_flight = bool(title) or (lat is not None and (abs(lat) > 0.001 or abs(lon or 0.0) > 0.001))

        now = time.time()
        if in_flight and alt is not None and (now - self._last_alt_sample >= 2.0):
            self._last_alt_sample = now
            self._alt_history.append(round(alt, 0))

        return {
            "in_flight": in_flight,
            "title": title,
            "lat": lat,
            "lon": lon,
            "alt_ft": round(alt or 0.0),
            "agl_ft": round(agl),
            "vs_fpm": round(vs),
            "ias_kt": round(ias),
            "gs_kt": round(gs),
            "tas_kt": round(tas),
            "mach": round(mach, 3),
            "hdg_deg": round(hdg) % 360,
            "trk_deg": round(trk) % 360,
            "wind_spd_kt": round(wind_spd),
            "wind_dir_deg": round(wind_dir) % 360,
            "oat_c": round(oat, 1),
            "qnh_hpa": round(qnh),
            "on_ground": on_ground,
            "gear_down": gear_down,
            "flaps_pct": round(max(0.0, min(100.0, flaps_pct))),
            "ap_master": ap_master,
            "ap_alt_ft": round(ap_alt) if ap_alt is not None else None,
            "fuel_kg": round(fuel_kg),
            "fuel_pct": round(max(0.0, min(100.0, fuel_pct)), 1),
            "gps_wp_dist_nm": round(gps_wp_dist_nm, 1) if gps_wp_dist_nm is not None else None,
            "gps_ete_sec": int(gps_ete_sec) if (gps_ete_sec is not None and gps_ete_sec > 0) else None,
            "gps_wp_idx": int(gps_wp_idx) if gps_wp_idx is not None else None,
            "gps_wp_cnt": int(gps_wp_cnt) if gps_wp_cnt is not None else None,
        }

    # ------------------------------------------------------------------
    # Volanta reader (local .auth JWT check -> api.volanta.app)
    # ------------------------------------------------------------------
    def _poll_volanta(self) -> None:
        running = self._cached_vol_running
        self._volanta_state["running"] = running
        auth_raw = self.cfg.get("volanta_auth_path") or r"%APPDATA%\Orbx\Volanta\Configuration\.auth"
        auth_path = _expand_path(auth_raw)
        if not auth_path.is_file():
            self._volanta_state["status"] = "no_auth"
            return

        try:
            token = auth_path.read_text(encoding="utf-8", errors="ignore").strip()
            parts = token.split(".")
            if len(parts) < 2:
                self._volanta_state["status"] = "invalid_auth"
                return
            pad = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(pad))
            exp = int(payload.get("exp") or 0)
            if exp <= time.time() + 30:
                self._volanta_state["status"] = "token_expired"
                return
        except Exception:
            self._volanta_state["status"] = "invalid_auth"
            return

        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "Volanta",
        }
        active = self._fetch_json("https://api.volanta.app/api/v1/Flights/Active", headers, timeout=6)
        recent = None
        if not active:
            rec_resp = self._fetch_json("https://api.volanta.app/api/v1/Flights?limit=1", headers, timeout=6)
            if isinstance(rec_resp, list) and rec_resp:
                recent = rec_resp[0]
            elif isinstance(rec_resp, dict):
                items = rec_resp.get("flights") or rec_resp.get("items") or rec_resp.get("data")
                if isinstance(items, list) and items:
                    recent = items[0]

        self._volanta_state["active"] = self._normalize_volanta_flight(active) if isinstance(active, dict) and active else None
        self._volanta_state["recent"] = self._normalize_volanta_flight(recent) if isinstance(recent, dict) and recent else None
        self._volanta_state["status"] = "active" if self._volanta_state["active"] else "connected"
        self._volanta_state["updated_at"] = int(time.time())

    @staticmethod
    def _normalize_volanta_flight(raw: dict[str, Any]) -> dict[str, Any] | None:
        if not raw:
            return None
        orig = raw.get("origin") if isinstance(raw.get("origin"), dict) else {}
        dest = raw.get("destination") if isinstance(raw.get("destination"), dict) else {}
        ac = raw.get("aircraft") if isinstance(raw.get("aircraft"), dict) else {}

        dep_icao = (
            raw.get("originIcao")
            or raw.get("departureIcao")
            or orig.get("icao")
            or orig.get("ident")
            or ""
        )
        arr_icao = (
            raw.get("destinationIcao")
            or raw.get("arrivalIcao")
            or dest.get("icao")
            or dest.get("ident")
            or ""
        )
        callsign = raw.get("callsign") or raw.get("flightNumber") or ""
        if not (dep_icao or arr_icao or callsign):
            return None

        return {
            "source": "Volanta",
            "callsign": str(callsign).upper(),
            "aircraft_icao": str(raw.get("aircraftIcao") or ac.get("icao") or "").upper(),
            "aircraft_name": str(raw.get("aircraftName") or ac.get("name") or ""),
            "registration": str(raw.get("registration") or ac.get("registration") or "").upper(),
            "dep_icao": str(dep_icao).upper(),
            "dep_name": str(raw.get("originName") or orig.get("name") or orig.get("city") or ""),
            "dep_lat": _safe_float(raw.get("originLat") or orig.get("latitude") or orig.get("lat")),
            "dep_lon": _safe_float(raw.get("originLon") or orig.get("longitude") or orig.get("lon")),
            "arr_icao": str(arr_icao).upper(),
            "arr_name": str(raw.get("destinationName") or dest.get("name") or dest.get("city") or ""),
            "arr_lat": _safe_float(raw.get("destinationLat") or dest.get("latitude") or dest.get("lat")),
            "arr_lon": _safe_float(raw.get("destinationLon") or dest.get("longitude") or dest.get("lon")),
            "distance_total_nm": _safe_float(raw.get("totalDistance") or raw.get("plannedDistance") or raw.get("distance")),
            "distance_flown_nm": _safe_float(raw.get("distanceFlown")),
            "distance_remaining_nm": _safe_float(raw.get("distanceRemaining")),
            "cruise_alt_ft": _safe_float(raw.get("cruiseAltitude") or raw.get("plannedAltitude")),
            "route": str(raw.get("route") or ""),
            "network": str(raw.get("network") or "OFFLINE").upper(),
            "status_text": str(raw.get("status") or raw.get("phase") or ""),
        }

    # ------------------------------------------------------------------
    # SimBrief OFP reader (official public JSON endpoint)
    # ------------------------------------------------------------------
    def _poll_simbrief(self) -> None:
        user = (self.cfg.get("simbrief_username") or "").strip()
        if not user:
            self._simbrief_state["status"] = "unconfigured"
            return
        url = f"https://www.simbrief.com/api/xml.fetcher.php?username={urllib.request.quote(user)}&json=1"
        data = self._fetch_json(url, {"Accept": "application/json", "User-Agent": "FlightDeckStrip/1.0"}, timeout=8)
        if not isinstance(data, dict) or not data.get("origin"):
            self._simbrief_state["status"] = "error"
            return
        gen = data.get("general") or {}
        orig = data.get("origin") or {}
        dest = data.get("destination") or {}
        ac = data.get("aircraft") or {}
        times = data.get("times") or {}
        atc = data.get("atc") or {}
        callsign = atc.get("callsign") or f"{gen.get('icao_airline', '')}{gen.get('flight_number', '')}"
        self._simbrief_state["data"] = {
            "source": "SimBrief",
            "callsign": str(callsign).upper(),
            "aircraft_icao": str(ac.get("icaocode") or "").upper(),
            "aircraft_name": str(ac.get("name") or ""),
            "registration": str(ac.get("reg") or "").upper(),
            "dep_icao": str(orig.get("icao_code") or "").upper(),
            "dep_name": str(orig.get("name") or ""),
            "dep_lat": _safe_float(orig.get("pos_lat")),
            "dep_lon": _safe_float(orig.get("pos_long")),
            "arr_icao": str(dest.get("icao_code") or "").upper(),
            "arr_name": str(dest.get("name") or ""),
            "arr_lat": _safe_float(dest.get("pos_lat")),
            "arr_lon": _safe_float(dest.get("pos_long")),
            "distance_total_nm": _safe_float(gen.get("route_distance") or gen.get("gc_distance")),
            "cruise_alt_ft": _safe_float(gen.get("initial_altitude")),
            "planned_ete_sec": _safe_float(times.get("est_time_enroute")),
            "route": str(gen.get("route") or ""),
        }
        self._simbrief_state["status"] = "ok"
        self._simbrief_state["updated_at"] = int(time.time())

    # ------------------------------------------------------------------
    # MSFS .pln offline flight plan parser
    # ------------------------------------------------------------------
    def _poll_pln(self) -> None:
        best_path: Path | None = None
        best_mtime = 0.0
        for raw in self.cfg.get("pln_paths") or []:
            p = _expand_path(raw)
            if p.is_file():
                mt = p.stat().st_mtime
                if mt > best_mtime:
                    best_mtime = mt
                    best_path = p
        if best_path is None or best_mtime == self._pln_state.get("mtime"):
            return
        try:
            tree = ET.parse(best_path)
            root = tree.getroot()
            fp = root.find(".//FlightPlan.FlightPlan")
            if fp is None:
                return
            dep_id = (fp.findtext("DepartureID") or "").strip().upper()
            arr_id = (fp.findtext("DestinationID") or "").strip().upper()
            if not (dep_id and arr_id):
                return
            dep_lat, dep_lon = _parse_lla(fp.findtext("DepartureLLA") or "")
            arr_lat, arr_lon = _parse_lla(fp.findtext("DestinationLLA") or "")
            dist_nm = None
            if dep_lat is not None and dep_lon is not None and arr_lat is not None and arr_lon is not None:
                dist_nm = round(_haversine_nm(dep_lat, dep_lon, arr_lat, arr_lon), 1)
            self._pln_state = {
                "mtime": best_mtime,
                "data": {
                    "source": "MSFS PLN",
                    "callsign": "",
                    "aircraft_icao": "",
                    "aircraft_name": "",
                    "registration": "",
                    "dep_icao": dep_id,
                    "dep_name": (fp.findtext("DepartureName") or "").strip(),
                    "dep_lat": dep_lat,
                    "dep_lon": dep_lon,
                    "arr_icao": arr_id,
                    "arr_name": (fp.findtext("DestinationName") or "").strip(),
                    "arr_lat": arr_lat,
                    "arr_lon": arr_lon,
                    "distance_total_nm": dist_nm,
                    "cruise_alt_ft": _safe_float(fp.findtext("CruisingAlt")),
                    "route": "",
                },
            }
        except Exception:
            pass

    @staticmethod
    def _fetch_json(url: str, headers: dict[str, str], timeout: int = 6) -> Any:
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", errors="replace"))
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Fusion & flight phase classification
    # ------------------------------------------------------------------
    def _pick_plan(self) -> dict[str, Any] | None:
        if self._volanta_state.get("active"):
            return self._volanta_state["active"]
        if self._simbrief_state.get("data"):
            return self._simbrief_state["data"]
        if self._volanta_state.get("recent"):
            return self._volanta_state["recent"]
        if self._pln_state.get("data"):
            return self._pln_state["data"]
        return None

    @staticmethod
    def _classify_phase(sim: dict[str, Any], dist_rem: float | None, progress: float | None) -> str:
        on_ground = sim.get("on_ground", True)
        gs = sim.get("gs_kt", 0)
        agl = sim.get("agl_ft", 0)
        vs = sim.get("vs_fpm", 0)
        alt = sim.get("alt_ft", 0)
        if on_ground:
            if gs >= 45:
                return "TAKEOFF" if (progress is None or progress < 50) else "LANDING"
            if gs >= 3:
                return "TAXI"
            return "ARRIVED" if (progress is not None and progress > 85) else "PREFLIGHT"
        if agl < 1500 and vs > 300:
            return "TAKEOFF"
        if agl < 3000 and vs < -250:
            return "APPROACH"
        if dist_rem is not None and dist_rem < 35 and vs < -250:
            return "APPROACH"
        if vs >= 350:
            return "CLIMB"
        if vs <= -350:
            return "DESCENT"
        if alt >= 10000:
            return "CRUISE"
        return "ENROUTE"

    def _fuse_snapshot(self, sim_running: bool, sim_name: str, sim: dict[str, Any] | None) -> dict[str, Any]:
        plan = self._pick_plan()
        live = bool(sim and sim.get("in_flight"))

        dep_icao = (plan or {}).get("dep_icao") or "----"
        arr_icao = (plan or {}).get("arr_icao") or "----"
        dep_name = (plan or {}).get("dep_name") or ""
        arr_name = (plan or {}).get("arr_name") or ""
        callsign = (plan or {}).get("callsign") or ("MSFS" if live else "STANDBY")
        aircraft_title = (sim or {}).get("title") or (plan or {}).get("aircraft_name") or ""
        aircraft_icao = (plan or {}).get("aircraft_icao") or self._guess_aircraft_icao(aircraft_title)
        registration = (plan or {}).get("registration") or ""
        cruise_alt = (plan or {}).get("cruise_alt_ft")

        dist_total = (plan or {}).get("distance_total_nm")
        dist_flown = (plan or {}).get("distance_flown_nm")
        dist_rem = (plan or {}).get("distance_remaining_nm")
        progress_pct: float | None = None

        if live and sim and plan:
            lat, lon = sim.get("lat"), sim.get("lon")
            dlat, dlon = plan.get("dep_lat"), plan.get("dep_lon")
            alat, alon = plan.get("arr_lat"), plan.get("arr_lon")
            if lat is not None and lon is not None and alat is not None and alon is not None:
                rem_gc = _haversine_nm(lat, lon, alat, alon)
                dist_rem = round(rem_gc, 1)
                if dlat is not None and dlon is not None:
                    gc_tot = _haversine_nm(dlat, dlon, alat, alon)
                    if not dist_total or dist_total < gc_tot * 0.8:
                        dist_total = round(gc_tot, 1)
                    flown_gc = max(0.0, dist_total - rem_gc)
                    dist_flown = round(flown_gc, 1)
                    if dist_total > 1.0:
                        progress_pct = round(max(0.0, min(100.0, flown_gc / dist_total * 100.0)), 1)

        if progress_pct is None and dist_total and dist_flown is not None and dist_total > 0:
            progress_pct = round(max(0.0, min(100.0, dist_flown / dist_total * 100.0)), 1)
            if dist_rem is None:
                dist_rem = round(max(0.0, dist_total - dist_flown), 1)
        elif progress_pct is None and live and sim and sim.get("gps_wp_cnt") and sim.get("gps_wp_cnt", 0) > 1:
            idx = sim.get("gps_wp_idx") or 0
            cnt = sim.get("gps_wp_cnt") or 1
            progress_pct = round(max(0.0, min(100.0, idx / max(1, cnt - 1) * 100.0)), 1)

        # Compute ETE / ETA
        ete_sec: int | None = None
        if live and sim:
            if sim.get("gps_ete_sec"):
                ete_sec = int(sim["gps_ete_sec"])
            elif dist_rem is not None and (sim.get("gs_kt") or 0) >= 60:
                ete_sec = int(dist_rem / sim["gs_kt"] * 3600)
        elif plan and plan.get("planned_ete_sec"):
            ete_sec = int(plan["planned_ete_sec"])

        eta_utc = "--:--Z"
        if ete_sec is not None and ete_sec >= 0:
            eta_dt = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=ete_sec)
            eta_utc = eta_dt.strftime("%H:%MZ")

        phase = self._classify_phase(sim, dist_rem, progress_pct) if (live and sim) else "STANDBY"

        return {
            "mode": "live" if live else "standby",
            "demo": False,
            "sources": {
                "simconnect": "connected" if live else ("menu" if self._sim_connected else ("launching" if sim_running else "offline")),
                "sim_name": sim_name or "MSFS",
                "volanta": self._volanta_state.get("status", "idle"),
                "volanta_running": self._volanta_state.get("running", False),
                "simbrief": self._simbrief_state.get("status", "unconfigured"),
                "plan_source": (plan or {}).get("source") or ("GPS" if live else "NONE"),
            },
            "flight": {
                "callsign": callsign,
                "phase": phase,
                "aircraft_icao": aircraft_icao,
                "aircraft_name": aircraft_title,
                "registration": registration,
                "dep_icao": dep_icao,
                "dep_name": dep_name,
                "arr_icao": arr_icao,
                "arr_name": arr_name,
                "cruise_alt_ft": int(cruise_alt) if cruise_alt else None,
                "distance_total_nm": round(dist_total, 1) if dist_total is not None else None,
                "distance_flown_nm": round(dist_flown, 1) if dist_flown is not None else None,
                "distance_remaining_nm": round(dist_rem, 1) if dist_rem is not None else None,
                "progress_pct": progress_pct,
                "ete_sec": ete_sec,
                "eta_utc": eta_utc,
                "network": (plan or {}).get("network") or "OFFLINE",
                "route": (plan or {}).get("route") or "",
            },
            "telemetry": sim or {
                "alt_ft": 0,
                "agl_ft": 0,
                "vs_fpm": 0,
                "ias_kt": 0,
                "gs_kt": 0,
                "tas_kt": 0,
                "mach": 0.0,
                "hdg_deg": 0,
                "trk_deg": 0,
                "wind_spd_kt": 0,
                "wind_dir_deg": 0,
                "oat_c": 0.0,
                "qnh_hpa": 1013,
                "on_ground": True,
                "gear_down": True,
                "flaps_pct": 0,
                "ap_master": False,
                "ap_alt_ft": None,
                "fuel_kg": 0,
                "fuel_pct": 0.0,
                "gps_wp_dist_nm": None,
                "gps_ete_sec": None,
            },
            "alt_history": list(self._alt_history),
        }

    @staticmethod
    def _guess_aircraft_icao(title: str) -> str:
        t = title.upper()
        for pat, code in [
            ("A320", "A320"), ("A321", "A321"), ("A319", "A319"), ("A350", "A359"),
            ("A330", "A339"), ("A340", "A346"), ("A380", "A388"),
            ("737", "B738"), ("747", "B748"), ("777", "B77W"), ("787", "B789"),
            ("MD-11", "MD11"), ("CRJ", "CRJ9"), ("C172", "C172"), ("TBM", "TBM9"),
        ]:
            if pat in t:
                return code
        return ""

    def _build_empty_snapshot(self) -> dict[str, Any]:
        return self._fuse_snapshot(False, "", None)

    def _build_demo_snapshot(self) -> dict[str, Any]:
        """Smooth realistic cruise telemetry for visual preview when MSFS is closed."""
        elapsed = time.time() - self._demo_start
        base_progress = 64.2 + (elapsed * 0.018) % 24.0
        total_nm = 612.0
        flown_nm = round(total_nm * base_progress / 100.0, 1)
        rem_nm = round(total_nm - flown_nm, 1)
        gs = round(458 + 4 * math.sin(elapsed * 0.25))
        ias = round(278 + 2 * math.sin(elapsed * 0.4))
        alt = round(34000 + 18 * math.sin(elapsed * 0.35))
        vs = round(45 * math.cos(elapsed * 0.35))
        hdg = round((342 + 1.5 * math.sin(elapsed * 0.15)) % 360)
        ete_sec = int(rem_nm / max(gs, 100) * 3600)
        eta_dt = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=ete_sec)

        # Synthetic altitude climb + cruise profile
        hist = [
            1200, 3400, 6200, 9500, 12800, 16100, 19400, 22600, 25400, 27900,
            30100, 31900, 33100, 33800, 34000, 34000, 34010, 33990, 34000, 34005,
            34000, 33995, 34000, 34000, 34010, 34000, 34000, alt,
        ]
        return {
            "mode": "live",
            "demo": True,
            "server_time": time.time(),
            "utc_time": dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S"),
            "local_time": dt.datetime.now().strftime("%H:%M:%S"),
            "local_date": dt.datetime.now().strftime("%Y.%m.%d"),
            "sources": {
                "simconnect": "connected",
                "sim_name": "MSFS 2024",
                "volanta": "active",
                "volanta_running": True,
                "simbrief": "ok",
                "plan_source": "Volanta · Demo",
            },
            "flight": {
                "callsign": "CES5101",
                "phase": "CRUISE",
                "aircraft_icao": "A320",
                "aircraft_name": "Fenix A320 CFM · B-320N",
                "registration": "B-320N",
                "dep_icao": "ZSPD",
                "dep_name": "上海浦东",
                "arr_icao": "ZBAA",
                "arr_name": "北京首都",
                "cruise_alt_ft": 34000,
                "distance_total_nm": total_nm,
                "distance_flown_nm": flown_nm,
                "distance_remaining_nm": rem_nm,
                "progress_pct": round(base_progress, 1),
                "ete_sec": ete_sec,
                "eta_utc": eta_dt.strftime("%H:%MZ"),
                "network": "VATSIM",
                "route": "ZSPD PIX W174 SASAN W166 ZBAA",
            },
            "telemetry": {
                "alt_ft": alt,
                "agl_ft": alt - 280,
                "vs_fpm": vs,
                "ias_kt": ias,
                "gs_kt": gs,
                "tas_kt": 446,
                "mach": round(0.782 + 0.002 * math.sin(elapsed * 0.3), 3),
                "hdg_deg": hdg,
                "trk_deg": (hdg + 2) % 360,
                "wind_spd_kt": 34,
                "wind_dir_deg": 286,
                "oat_c": -49.2,
                "qnh_hpa": 1013,
                "on_ground": False,
                "gear_down": False,
                "flaps_pct": 0,
                "ap_master": True,
                "ap_alt_ft": 34000,
                "fuel_kg": 4380,
                "fuel_pct": 38.6,
                "gps_wp_dist_nm": round(28.4 - (elapsed * 0.12) % 24.0, 1),
                "gps_ete_sec": ete_sec,
            },
            "alt_history": hist,
        }
