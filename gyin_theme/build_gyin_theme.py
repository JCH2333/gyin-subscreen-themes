# -*- coding: utf-8 -*-
"""
生成极隐官方软件可直接导入的 1920×480 中文大字版原生硬件监控主题 (.gyin)
同时生成【暗黑版】与【米白版】两套完整主题包：
  - Obsidian-Dark-CN-1920x480.gyin
  - WarmCream-Light-CN-1920x480.gyin
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from playwright.sync_api import sync_playwright


HERE = Path(__file__).resolve().parent

VARIANTS = {
    "dark": {
        "name": "Obsidian-Dark-CN-1920x480",
        "canvas_bg": "#07090E",
        "text_primary": "#F4F7FC",
        "text_secondary": "#B4BFD2",
        "text_muted": "#8C9AB0",
        "ring_track": "#1C2434",
        "bar_track": "#192130",
        "cyan": "#38BDF8",
        "emerald": "#2DD4A0",
        "violet": "#A58BFF",
        "amber": "#F5A623",
    },
    "light": {
        "name": "WarmCream-Light-CN-1920x480",
        "canvas_bg": "#F2EDE2",
        "text_primary": "#1A1815",
        "text_secondary": "#4C463D",
        "text_muted": "#6E675C",
        "ring_track": "#E1DACB",
        "bar_track": "#E1DACB",
        "cyan": "#0369A1",
        "emerald": "#0B875B",
        "violet": "#6844E8",
        "amber": "#C46809",
    },
}


def _style(
    font_size: float = 28,
    font_family: str | None = "DIN Next LT Pro",
    color: str = "#F4F7FC",
    background: str = "#00000000",
    border_color: str = "#00000000",
    border_thickness: float = 0,
    h_align: str = "Left",
    v_align: str = "Center",
) -> dict:
    return {
        "FontSize": font_size,
        "FontFamily": font_family,
        "Color": color,
        "Background": background,
        "BorderColor": border_color,
        "BorderThickness": border_thickness,
        "HorizontalAlignment": h_align,
        "VerticalAlignment": v_align,
    }


def _sensor_text(
    lid: str,
    sensor: str,
    x: float,
    y: float,
    w: float,
    h: float,
    font_size: float,
    color: str,
    font_family: str = "DIN Next LT Pro",
    h_align: str = "Left",
    show_unit: bool = True,
) -> dict:
    return {
        "Id": lid,
        "Type": "sensorText",
        "Category": "Sensor",
        "X": x,
        "Y": y,
        "Width": w,
        "Height": h,
        "Text": sensor,
        "Sensor": sensor,
        "Source": None,
        "IsVisible": True,
        "IsLocked": False,
        "Opacity": 1,
        "Rotation": 0,
        "ShowSensorLabel": False,
        "ShowSensorValue": True,
        "ShowSensorUnit": show_unit,
        "Style": _style(
            font_size=font_size,
            font_family=font_family,
            color=color,
            h_align=h_align,
            v_align="Center",
        ),
    }


def _ring_gauge(lid: str, sensor: str, x: float, y: float, size: float, accent: str, track: str, font_size: float = 58) -> dict:
    return {
        "Id": lid,
        "Type": "circleGauge",
        "Category": "Sensor",
        "X": x,
        "Y": y,
        "Width": size,
        "Height": size,
        "Text": sensor,
        "Sensor": sensor,
        "Source": None,
        "IsVisible": True,
        "IsLocked": False,
        "Opacity": 1,
        "Rotation": 0,
        "ShowSensorLabel": False,
        "ShowSensorValue": True,
        "ShowSensorUnit": False,
        "MinValue": 0,
        "MaxValue": 100,
        "Style": _style(
            font_size=font_size,
            font_family="DIN Next LT Pro",
            color=accent,
            background="#00000000",
            border_color=track,
            border_thickness=0,
            h_align="Center",
            v_align="Center",
        ),
    }


def _bar(lid: str, sensor: str, x: float, y: float, w: float, h: float, fill_color: str, track_color: str) -> dict:
    # Height <= 14px avoids SensorPanelApp AddMonitorGridBackground override!
    return {
        "Id": lid,
        "Type": "bar",
        "Category": "Bar",
        "X": x,
        "Y": y,
        "Width": w,
        "Height": min(h, 14),
        "Text": "",
        "Sensor": sensor,
        "Source": None,
        "IsVisible": True,
        "IsLocked": False,
        "Opacity": 1,
        "Rotation": 0,
        "ShowSensorLabel": False,
        "ShowSensorValue": False,
        "ShowSensorUnit": False,
        "MinValue": 0,
        "MaxValue": 100,
        "Style": _style(
            font_size=10,
            font_family="DIN Next LT Pro",
            color="#00000000",
            background=track_color,
            border_color=fill_color,
            border_thickness=0,
        ),
    }


def build_layout(mode: str) -> dict:
    v = VARIANTS[mode]
    bg_name = f"backdrop_{mode}.png"
    prev_name = f"{v['name']}.preview.png"

    tp = v["text_primary"]
    ts = v["text_secondary"]
    tm = v["text_muted"]
    rt = v["ring_track"]
    bt = v["bar_track"]
    cyan = v["cyan"]
    em = v["emerald"]
    vio = v["violet"]
    amb = v["amber"]

    layers: list[dict] = [
        {
            "Id": "bg_image",
            "Type": "image",
            "Category": "Image",
            "X": 0,
            "Y": 0,
            "Width": 1920,
            "Height": 480,
            "Text": bg_name,
            "Sensor": None,
            "Source": f"assets/{bg_name}",
            "IsVisible": True,
            "IsLocked": True,
            "Opacity": 1,
            "Rotation": 0,
            "ShowSensorLabel": False,
            "ShowSensorValue": False,
            "ShowSensorUnit": False,
            "Style": _style(font_size=14, font_family=None, color=tp),
        },
        # -------------------- TOP HEADER (y=0..60) --------------------
        _sensor_text("top_uptime", "system.uptime", 294, 12, 200, 36, 25, ts, "DIN Next LT Pro"),
        _sensor_text("top_volume", "system.volume", 566, 12, 120, 36, 25, ts, "DIN Next LT Pro"),
        _sensor_text("top_ip", "network.local.ip", 768, 12, 300, 36, 24, ts, "DIN Next LT Pro"),
        # Wide bounds so Right-alignment never triggers SensorPanelApp EstimateRenderedTextWidth overflow!
        _sensor_text("top_date", "system.date", 1320, 12, 260, 36, 26, tm, "DIN Next LT Pro", "Right"),
        _sensor_text("top_time", "system.time", 1598, 6, 300, 48, 38, tp, "DIN Next LT Pro", "Right"),

        # -------------------- CARD 1: 处理器 CPU (x=22..452, y=74..462) --------------------
        _ring_gauge("cpu_ring", "cpu.total.load", 42, 142, 172, cyan, rt, 60),
        _sensor_text("cpu_clock", "cpu.clock", 244, 178, 184, 48, 36, tp),
        _sensor_text("cpu_procs", "system.processes", 244, 282, 184, 48, 38, ts),
        {
            "Id": "cpu_minibars",
            "Type": "miniBars",
            "Category": "Graph",
            "X": 54,
            "Y": 388,
            "Width": 366,
            "Height": 46,
            "Text": "CPU Load",
            "Sensor": "cpu.total.load",
            "Source": None,
            "IsVisible": True,
            "IsLocked": False,
            "Opacity": 0.94,
            "Rotation": 0,
            "ShowSensorLabel": False,
            "ShowSensorValue": False,
            "ShowSensorUnit": False,
            "MinValue": 0,
            "MaxValue": 100,
            "BarCount": 30,
            "Style": _style(font_size=10, color=cyan, background="#00000000"),
        },

        # -------------------- CARD 2: 显卡 GPU (x=468..1004, y=74..462) --------------------
        _ring_gauge("gpu_ring", "gpu.0.load", 488, 142, 172, em, rt, 60),
        _sensor_text("gpu_temp", "gpu.0.temperature", 690, 176, 136, 50, 42, em),
        _sensor_text("gpu_vram_temp", "gpu.0.memory.temperature", 850, 176, 136, 50, 42, amb),
        _sensor_text("gpu_fan", "gpu.0.fan", 690, 282, 138, 44, 27, tp),
        _sensor_text("gpu_vram_used", "gpu.0.dedicated.memory.used", 850, 282, 138, 44, 27, tp),
        _sensor_text("gpu_clock", "gpu.0.clock", 504, 392, 220, 44, 34, tp),
        _sensor_text("gpu_power", "gpu.0.power", 758, 392, 220, 44, 34, amb),

        # -------------------- CARD 3: 内存 RAM (x=1020..1444, y=74..462) --------------------
        _ring_gauge("ram_ring", "memory.usage", 1040, 142, 172, vio, rt, 60),
        _sensor_text("ram_used", "memory.used", 1242, 178, 178, 48, 38, tp),
        _sensor_text("ram_free", "memory.free", 1242, 282, 178, 48, 38, ts),
        {
            "Id": "ram_sparkline",
            "Type": "sparkline",
            "Category": "Graph",
            "X": 1052,
            "Y": 388,
            "Width": 360,
            "Height": 46,
            "Text": "RAM Trend",
            "Sensor": "memory.usage",
            "Source": None,
            "IsVisible": True,
            "IsLocked": False,
            "Opacity": 0.95,
            "Rotation": 0,
            "ShowSensorLabel": False,
            "ShowSensorValue": False,
            "ShowSensorUnit": False,
            "MinValue": 0,
            "MaxValue": 100,
            "Style": _style(font_size=10, color=vio, background="#00000000"),
        },

        # -------------------- CARD 4: 硬盘与网络 (x=1460..1898, y=74..462) --------------------
        _sensor_text("drv_c_pct", "drive.c.usage", 1538, 134, 110, 32, 27, tp),
        _sensor_text("drv_c_free", "drive.c.free", 1712, 134, 164, 32, 24, tm, "DIN Next LT Pro", "Right"),
        _bar("drv_c_bar", "drive.c.usage", 1482, 170, 394, 12, amb, bt),

        _sensor_text("drv_f_pct", "drive.f.usage", 1538, 190, 110, 32, 27, tp),
        _sensor_text("drv_f_free", "drive.f.free", 1712, 190, 164, 32, 24, tm, "DIN Next LT Pro", "Right"),
        _bar("drv_f_bar", "drive.f.usage", 1482, 226, 394, 12, amb, bt),

        _sensor_text("drv_g_pct", "drive.g.usage", 1538, 246, 110, 32, 27, tp),
        _sensor_text("drv_g_free", "drive.g.free", 1712, 246, 164, 32, 24, tm, "DIN Next LT Pro", "Right"),
        _bar("drv_g_bar", "drive.g.usage", 1482, 282, 394, 12, cyan, bt),

        # NVMe temperatures (Left-aligned inside boxes -> zero right-alignment drift)
        _sensor_text("nvme0_temp", "storage.0.temperature", 1554, 310, 110, 38, 30, amb),
        _sensor_text("nvme1_temp", "storage.1.temperature", 1758, 310, 110, 38, 30, amb),

        # Network Down / Up
        _sensor_text("net_dl", "network.download", 1494, 398, 176, 38, 28, cyan),
        _sensor_text("net_ul", "network.upload", 1698, 398, 176, 38, 28, em),
    ]

    return {
        "Version": 1,
        "PreviewImage": f"assets/{prev_name}",
        "Canvas": {
            "Width": 1920,
            "Height": 480,
            "Background": v["canvas_bg"],
            "BackgroundImage": None,
        },
        "Layers": layers,
    }


def _build_sim_html(bg_path: Path, layout: dict, mode: str) -> str:
    sim_values = {
        "system.uptime": ("08:42:15", 0),
        "system.volume": ("64%", 64),
        "network.local.ip": ("192.168.1.108", 0),
        "system.date": ("2026/12/26", 0),
        "system.time": ("02:32:18", 0),
        "cpu.total.load": ("34%", 34),
        "cpu.clock": ("4450MHz", 85),
        "system.processes": ("286", 40),
        "gpu.0.load": ("42%", 42),
        "gpu.0.temperature": ("55°C", 55),
        "gpu.0.memory.temperature": ("72°C", 72),
        "gpu.0.fan": ("1020RPM", 40),
        "gpu.0.dedicated.memory.used": ("6015MB", 50),
        "gpu.0.clock": ("1680MHz", 60),
        "gpu.0.power": ("118.4W", 45),
        "memory.usage": ("46%", 46),
        "memory.used": ("29.4GB", 46),
        "memory.free": ("34.5GB", 54),
        "drive.c.usage": ("96%", 96),
        "drive.c.free": ("15G", 4),
        "drive.f.usage": ("99%", 99),
        "drive.f.free": ("27G", 1),
        "drive.g.usage": ("57%", 57),
        "drive.g.free": ("4833G", 43),
        "storage.0.temperature": ("45°C", 45),
        "storage.1.temperature": ("52°C", 52),
        "network.download": ("14.2MB/s", 30),
        "network.upload": ("1.8MB/s", 10),
    }

    parts = [
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        "<style>*{margin:0;padding:0;box-sizing:border-box;}"
        "body{width:1920px;height:480px;overflow:hidden;position:relative;}</style></head><body>",
        f'<img src="{bg_path.as_uri()}" style="position:absolute;left:0;top:0;width:1920px;height:480px;">',
    ]

    for l in layout["Layers"]:
        t = l["Type"]
        if t == "image":
            continue
        x, y, w, h = l["X"], l["Y"], l["Width"], l["Height"]
        st = l["Style"]
        skey = l.get("Sensor") or ""
        val_str, pct = sim_values.get(skey, ("--", 0))
        if t == "sensorText":
            align = st.get("HorizontalAlignment", "Left").lower()
            jc = {"left": "flex-start", "center": "center", "right": "flex-end"}.get(align, "flex-start")
            ff = st.get("FontFamily") or "DIN Next LT Pro"
            fs = st.get("FontSize", 28)
            col = st.get("Color", "#FFFFFF")
            parts.append(
                f'<div style="position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
                f"display:flex;align-items:center;justify-content:{jc};"
                f"font-family:'{ff}',Bahnschrift,sans-serif;font-size:{fs}px;font-weight:700;"
                f'color:{col};white-space:nowrap;">{val_str}</div>'
            )
        elif t == "circleGauge":
            sz = min(w, h)
            sw = max(4.0, sz * 0.055)
            r = (sz - sw * 2) / 2
            c = 2 * 3.1415926 * r
            off = c * (1 - pct / 100.0)
            col = st.get("Color", "#38BDF8")
            trk = st.get("BorderColor", "#1C2434")
            fs = st.get("FontSize", 58)
            num_only = "".join(ch for ch in val_str if ch.isdigit() or ch in ".-")
            parts.append(
                f'<div style="position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
                f'display:flex;align-items:center;justify-content:center;">'
                f'<svg width="{sz}" height="{sz}" style="transform:rotate(-90deg)">'
                f'<circle cx="{sz/2}" cy="{sz/2}" r="{r:.1f}" fill="none" stroke="{trk}" stroke-width="{sw:.1f}"/>'
                f'<circle cx="{sz/2}" cy="{sz/2}" r="{r:.1f}" fill="none" stroke="{col}" stroke-width="{sw:.1f}" '
                f'stroke-dasharray="{c:.1f}" stroke-dashoffset="{off:.1f}"/>'
                f"</svg>"
                f'<div style="position:absolute;font-family:\'DIN Next LT Pro\',sans-serif;font-size:{fs}px;'
                f'font-weight:700;color:{col};">{num_only}</div></div>'
            )
        elif t == "bar":
            bg = st.get("Background", "#192130")
            fg = st.get("BorderColor", "#38BDF8")
            fw = w * pct / 100.0
            parts.append(
                f'<div style="position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
                f'background:{bg};border-radius:3px;overflow:hidden;">'
                f'<div style="width:{fw:.1f}px;height:{h}px;background:{fg};"></div></div>'
            )
        elif t == "miniBars":
            col = st.get("Color", "#38BDF8")
            cnt = l.get("BarCount", 30)
            bw = max(3.0, w / cnt * 0.68)
            step = w / cnt
            bars = [24,30,33,28,38,48,40,34,31,44,50,56,48,41,36,32,39,46,40,35,30,33,40,46,42,38,36,33,37,40]
            svg_b = "".join(
                f'<rect x="{i*step:.1f}" y="{h - h*bars[i%len(bars)]/100:.1f}" '
                f'width="{bw:.1f}" height="{h*bars[i%len(bars)]/100:.1f}" fill="{col}"/>'
                for i in range(cnt)
            )
            parts.append(f'<svg style="position:absolute;left:{x}px;top:{y}px;" width="{w}" height="{h}">{svg_b}</svg>')
        elif t == "sparkline":
            col = st.get("Color", "#A58BFF")
            pts_v = [42,43,43,44,45,45,46,45,46,47,47,46,46,47,48,47,46,47,47,48,47,46]
            pts = " ".join(f"{w*i/(len(pts_v)-1):.1f},{h - h*v/100:.1f}" for i, v in enumerate(pts_v))
            poly = f"0,{h} {pts} {w},{h}"
            parts.append(
                f'<svg style="position:absolute;left:{x}px;top:{y}px;" width="{w}" height="{h}">'
                f'<polygon points="{poly}" fill="{col}" opacity="0.34"/>'
                f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2.0"/></svg>'
            )

    parts.append("</body></html>")
    return "\n".join(parts)


def build_all() -> dict[str, Path]:
    outputs: dict[str, Path] = {}
    backdrop_uri = (HERE / "backdrop.html").as_uri()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 480}, device_scale_factor=1)

        for mode, v in VARIANTS.items():
            bg_path = HERE / f"backdrop_{mode}.png"
            prev_path = HERE / f"{v['name']}.preview.png"
            out_gyin = HERE / f"{v['name']}.gyin"
            layout = build_layout(mode)

            # 1. Render crisp 1920x480 backdrop
            page.goto(backdrop_uri, wait_until="load")
            page.evaluate(f"document.documentElement.setAttribute('data-theme', '{mode}')")
            page.wait_for_timeout(120)
            page.screenshot(path=str(bg_path), type="png")

            # 2. Render realistic preview thumbnail with live sample values
            sim_html_path = HERE / f"_sim_{mode}.html"
            sim_html_path.write_text(_build_sim_html(bg_path, layout, mode), encoding="utf-8")
            page.goto(sim_html_path.as_uri(), wait_until="load")
            page.wait_for_timeout(120)
            page.screenshot(path=str(prev_path), type="png")
            sim_html_path.unlink(missing_ok=True)

            # 3. Pack .gyin archive
            layout_bytes = json.dumps(layout, ensure_ascii=False, indent=2).encode("utf-8")
            with zipfile.ZipFile(out_gyin, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("layout.json", layout_bytes)
                zf.write(bg_path, f"assets/backdrop_{mode}.png")
                zf.write(prev_path, f"assets/{v['name']}.preview.png")

            outputs[mode] = out_gyin
            print(f"Built {out_gyin.name} ({out_gyin.stat().st_size:,} bytes), layers={len(layout['Layers'])}")

        browser.close()
    return outputs


if __name__ == "__main__":
    build_all()
