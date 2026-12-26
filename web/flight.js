(() => {
  const qs = new URLSearchParams(window.location.search);
  let demoMode = qs.get("demo") === "1";

  const THEME_KEY = "subscreen_color_theme";
  const SUN_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`;
  const MOON_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;

  const PHASE_CN = {
    STANDBY: "待命",
    PREFLIGHT: "航前准备",
    TAXI: "地面滑行",
    TAKEOFF: "起飞",
    CLIMB: "爬升",
    CRUISE: "巡航",
    ENROUTE: "航路飞行",
    DESCENT: "下降",
    APPROACH: "进近",
    LANDING: "着陆",
    ARRIVED: "已到达",
  };

  function fitStage() {
    const stage = document.getElementById("stage");
    const scale = Math.min(window.innerWidth / 1920, window.innerHeight / 480);
    stage.style.transform = `scale(${scale})`;
  }
  window.addEventListener("resize", fitStage);
  fitStage();

  const $ = (id) => document.getElementById(id);

  function applyColorTheme(mode, persistServer = false) {
    const m = mode === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", m);
    try { localStorage.setItem(THEME_KEY, m); } catch (_) {}
    const btn = $("btn-theme");
    if (btn) {
      btn.innerHTML = m === "light" ? `${MOON_SVG}<span>暗黑</span>` : `${SUN_SVG}<span>米白</span>`;
    }
    if (persistServer) {
      fetch("/api/state", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ color_mode: m }),
      }).catch(() => {});
    }
  }

  function initTheme() {
    const qTheme = qs.get("theme");
    if (qTheme === "light" || qTheme === "dark") {
      applyColorTheme(qTheme, false);
      return;
    }
    let saved = "light";
    try { saved = localStorage.getItem(THEME_KEY) || "light"; } catch (_) {}
    applyColorTheme(saved, false);
  }

  window.setColorTheme = (mode) => applyColorTheme(mode, true);
  window.toggleColorTheme = () => {
    const cur = document.documentElement.getAttribute("data-theme");
    applyColorTheme(cur === "light" ? "dark" : "light", true);
  };

  window.setDemoMode = (enabled) => {
    demoMode = Boolean(enabled);
    syncDemoBtn();
    poll();
  };

  function syncDemoBtn() {
    const btn = $("btn-demo");
    if (!btn) return;
    btn.classList.toggle("active", demoMode);
    btn.textContent = demoMode ? "演示中" : "演示";
  }

  let autostartOn = false;
  window.syncAutostartUI = (enabled) => {
    autostartOn = Boolean(enabled);
    const btn = $("btn-autostart");
    if (!btn) return;
    btn.classList.toggle("on", autostartOn);
    btn.innerHTML = autostartOn ? `<span class="dot ok" style="width:8px;height:8px;"></span><span>自启开</span>` : `<span>自启</span>`;
  };

  async function loadSharedState() {
    try {
      const r = await fetch("/api/state", { cache: "no-store" });
      if (r.ok) {
        const d = await r.json();
        window.syncAutostartUI(d.autostart);
        if (!qs.get("theme") && (d.color_mode === "light" || d.color_mode === "dark")) {
          applyColorTheme(d.color_mode, false);
        }
      }
    } catch (_) {}
  }

  async function triggerSwitch() {
    const btn = $("btn-switch");
    if (btn) {
      btn.disabled = true;
      btn.querySelector("span").textContent = "切换中…";
    }
    try {
      const r = await fetch("/api/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: "ai" }),
      });
      if (r.ok) {
        const d = await r.json();
        if (!d.host_switched) {
          const curTheme = document.documentElement.getAttribute("data-theme") || "light";
          window.location.href = `/ai.html?demo=${demoMode ? 1 : 0}&theme=${curTheme}`;
        }
      }
    } catch (_) {
      if (btn) {
        btn.disabled = false;
        btn.querySelector("span").textContent = "切AI工作台";
      }
    }
  }

  $("btn-switch").addEventListener("click", (e) => {
    e.stopPropagation();
    triggerSwitch();
  });

  $("btn-autostart").addEventListener("click", async (e) => {
    e.stopPropagation();
    try {
      const r = await fetch("/api/autostart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !autostartOn }),
      });
      if (r.ok) {
        const d = await r.json();
        window.syncAutostartUI(d.enabled);
      }
    } catch (_) {}
  });

  $("btn-theme").addEventListener("click", (e) => {
    e.stopPropagation();
    window.toggleColorTheme();
  });

  $("btn-demo").addEventListener("click", (e) => {
    e.stopPropagation();
    demoMode = !demoMode;
    syncDemoBtn();
    poll();
  });

  window.addEventListener("keydown", (e) => {
    if (e.key === "d" || e.key === "D") {
      demoMode = !demoMode;
      syncDemoBtn();
      poll();
    } else if (e.key === "c" || e.key === "C") {
      window.toggleColorTheme();
    } else if (e.key === "s" || e.key === "S") {
      triggerSwitch();
    } else if (e.key === "F5") {
      e.preventDefault();
      fetch("/api/refresh").finally(poll);
    }
  });

  function fmtNum(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return Math.round(v).toLocaleString("en-US");
  }

  function fmtEte(sec) {
    if (sec === null || sec === undefined || sec < 0) return "--:--";
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  }

  function updateArc(progressPct) {
    const bgPath = $("arc-bg");
    const progPath = $("arc-prog");
    const marker = $("plane-marker");
    if (!bgPath || !progPath || !marker) return;

    const totalLen = bgPath.getTotalLength();
    const pct = Math.max(0, Math.min(100, Number(progressPct) || 0));
    const drawLen = totalLen * (pct / 100);
    progPath.style.strokeDasharray = `${totalLen}`;
    progPath.style.strokeDashoffset = `${totalLen - drawLen}`;

    const pt = bgPath.getPointAtLength(drawLen);
    const pt2 = bgPath.getPointAtLength(Math.min(totalLen, drawLen + 2));
    const angle = Math.atan2(pt2.y - pt.y, pt2.x - pt.x) * (180 / Math.PI);
    marker.setAttribute("transform", `translate(${pt.x.toFixed(1)}, ${pt.y.toFixed(1)}) rotate(${angle.toFixed(1)})`);
  }

  function updateAltSpark(hist) {
    const line = $("alt-line");
    const area = $("alt-area");
    if (!line || !area) return;
    if (!Array.isArray(hist) || hist.length < 2) {
      line.setAttribute("points", "0,32 340,32");
      area.setAttribute("d", "");
      return;
    }
    const min = Math.min(...hist);
    const max = Math.max(...hist);
    const span = Math.max(500, max - min);
    const pts = hist.map((v, i) => {
      const x = (i / (hist.length - 1)) * 340;
      const y = 33 - ((v - min) / span) * 28;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    line.setAttribute("points", pts.join(" "));
    area.setAttribute("d", `M 0,36 L ${pts.join(" L ")} L 340,36 Z`);
  }

  function setDot(id, cls) {
    const el = $(id);
    if (el) el.className = "dot" + (cls ? " " + cls : "");
  }

  function render(data) {
    if (!data) return;
    const isLive = data.mode === "live";
    const src = data.sources || {};
    const fl = data.flight || {};
    const t = data.telemetry || {};

    $("utc-clock").textContent = data.utc_time || "--:--:--";
    $("sb-utc").textContent = data.utc_time || "--:--:--";

    const scState = src.simconnect;
    setDot("dot-sim", scState === "connected" ? "ok pulse" : scState === "menu" || scState === "launching" ? "warn" : "");
    $("txt-sim").textContent = scState === "connected" ? (src.sim_name || "MSFS 已连") : "SimConnect";

    const volState = src.volanta;
    setDot("dot-vol", volState === "active" ? "ok" : volState === "connected" ? "cyan" : volState === "token_expired" ? "warn" : "");
    $("txt-vol").textContent = volState === "active" ? "Volanta 在线" : "Volanta";

    $("aircraft-title").textContent = fl.aircraft_name || (isLive ? "模拟飞行执飞机型" : "等待模拟器连接");
    const phaseKey = (fl.phase || "STANDBY").toUpperCase();
    const phaseEl = $("phase-pill");
    phaseEl.textContent = PHASE_CN[phaseKey] || phaseKey;
    phaseEl.className = "phase-pill " + phaseKey.toLowerCase();

    $("standby-overlay").classList.toggle("visible", !isLive);
    if (!isLive) {
      $("sb-sim").textContent = scState === "launching" ? "启动中" : scState === "menu" ? "主菜单" : "未运行";
      $("sb-vol").textContent = volState === "active" ? "活动航班" : volState === "connected" ? "已连接" : volState === "token_expired" ? "需打开刷新" : "未登录";
      const planSrc = src.plan_source || "NONE";
      $("sb-plan").textContent = planSrc !== "NONE" ? `${fl.dep_icao}→${fl.arr_icao}` : "等待签派";
    }

    $("callsign").textContent = fl.callsign || "待命";
    $("reg-tag").textContent = [fl.aircraft_icao, fl.registration].filter(Boolean).join(" · ");
    $("cruise-chip").textContent = fl.cruise_alt_ft ? `巡航 FL${Math.round(fl.cruise_alt_ft / 100)}` : "巡航 ---";

    $("dep-icao").textContent = fl.dep_icao || "----";
    $("dep-name").textContent = fl.dep_name || "起飞机场";
    $("arr-icao").textContent = fl.arr_icao || "----";
    $("arr-name").textContent = fl.arr_name || "目的机场";

    const pct = fl.progress_pct;
    $("progress-pct").textContent = pct !== null && pct !== undefined ? `${pct.toFixed(0)}%` : "--%";
    updateArc(pct !== null && pct !== undefined ? pct : 0);

    $("dist-flown").innerHTML = `${fl.distance_flown_nm !== null && fl.distance_flown_nm !== undefined ? fl.distance_flown_nm.toFixed(0) : "--"}<small>海里</small>`;
    $("dist-rem").innerHTML = `${fl.distance_remaining_nm !== null && fl.distance_remaining_nm !== undefined ? fl.distance_remaining_nm.toFixed(0) : "--"}<small>海里</small>`;
    $("ete-eta").innerHTML = `${fmtEte(fl.ete_sec)}<small>${fl.eta_utc || "--:--Z"}</small>`;

    const alt = t.alt_ft || 0;
    $("alt-val").textContent = isLive ? fmtNum(alt) : "-----";
    $("fl-badge").textContent = isLive ? (alt >= 10000 ? `FL${String(Math.round(alt / 100)).padStart(3, "0")}` : `海压 ${t.qnh_hpa || 1013}`) : "FL---";
    updateAltSpark(data.alt_history);

    const vs = t.vs_fpm || 0;
    const vsSign = vs > 0 ? "+" : "";
    const vsEl = $("vs-val");
    vsEl.textContent = isLive ? `${vsSign}${Math.round(vs)}` : "+0";
    vsEl.style.color = !isLive ? "var(--text-muted)" : vs >= 300 ? "var(--emerald)" : vs <= -300 ? "var(--amber)" : "var(--text-primary)";
    $("ap-alt-badge").textContent = t.ap_alt_ft ? `目标 ${fmtNum(t.ap_alt_ft)}` : "目标 -----";

    const vsNorm = Math.max(-1, Math.min(1, vs / 4000));
    const vsFill = $("vs-fill");
    if (vsNorm >= 0) {
      vsFill.style.left = "50%";
      vsFill.style.width = `${(vsNorm * 50).toFixed(1)}%`;
      vsFill.style.background = vs >= 300 ? "var(--emerald)" : "var(--cyan)";
    } else {
      const w = Math.abs(vsNorm) * 50;
      vsFill.style.left = `${(50 - w).toFixed(1)}%`;
      vsFill.style.width = `${w.toFixed(1)}%`;
      vsFill.style.background = vs <= -300 ? "var(--amber)" : "var(--cyan)";
    }

    $("ias-val").textContent = isLive ? String(t.ias_kt ?? 0).padStart(3, "0") : "---";
    $("gs-val").textContent = isLive ? String(t.gs_kt ?? 0) : "---";
    $("oat-val").textContent = isLive ? `${Math.round(t.oat_c ?? 0)}°` : "--°";
    $("mach-badge").textContent = isLive && (t.mach || 0) >= 0.35 ? `马赫 ${t.mach.toFixed(2)}` : "马赫 ---";

    const hdg = t.hdg_deg || 0;
    const trk = t.trk_deg || 0;
    $("hdg-val").textContent = isLive ? String(hdg).padStart(3, "0") : "---";
    $("trk-badge").textContent = isLive ? `航迹 ${String(trk).padStart(3, "0")}°` : "航迹 ---°";
    $("compass-rose").setAttribute("transform", `rotate(${isLive ? -hdg : 0} 50 50)`);
    $("wind-val").textContent = isLive ? `${String(t.wind_dir_deg || 0).padStart(3, "0")}° / ${t.wind_spd_kt || 0}节` : "---° / --节";
    $("wind-arrow").style.transform = `rotate(${isLive ? ((t.wind_dir_deg || 0) - hdg + 180) : 0}deg)`;

    const fpct = Math.max(0, Math.min(100, t.fuel_pct || 0));
    $("fuel-kg").innerHTML = `${isLive ? fmtNum(t.fuel_kg || 0) : "----"}<small>公斤</small>`;
    $("fuel-pct").textContent = isLive ? `${fpct.toFixed(0)}%` : "--%";
    $("fuel-pct").style.color = !isLive ? "var(--text-muted)" : fpct < 15 ? "var(--coral)" : fpct < 28 ? "var(--amber)" : "var(--emerald)";
    $("fuel-bar").style.width = `${isLive ? fpct : 0}%`;

    const apOn = Boolean(t.ap_master) && isLive;
    $("cfg-ap").className = "cfg-cell" + (apOn ? " active" : "");
    $("val-ap").textContent = apOn ? "开启" : "关闭";

    const gearDn = Boolean(t.gear_down);
    $("cfg-gear").className = "cfg-cell" + (isLive && gearDn && !t.on_ground ? " warn" : "");
    $("val-gear").textContent = isLive ? (gearDn ? "放下" : "收起") : "--";

    const flaps = t.flaps_pct || 0;
    $("cfg-flaps").className = "cfg-cell" + (isLive && flaps > 0 ? " warn" : "");
    $("val-flaps").textContent = isLive ? `${flaps}%` : "--";

    $("val-qnh").textContent = isLive ? String(t.qnh_hpa || 1013) : "1013";
  }

  initTheme();
  syncDemoBtn();
  loadSharedState();

  function updateUtcClock() {
    const d = new Date();
    const s =
      String(d.getUTCHours()).padStart(2, "0") +
      ":" +
      String(d.getUTCMinutes()).padStart(2, "0") +
      ":" +
      String(d.getUTCSeconds()).padStart(2, "0");
    const el1 = $("utc-clock");
    const el2 = $("sb-utc");
    if (el1 && el1.textContent !== s) el1.textContent = s;
    if (el2 && el2.textContent !== s) el2.textContent = s;
  }
  updateUtcClock();
  setInterval(updateUtcClock, 1000);

  let pollTimer = null;
  let lastLive = false;

  async function poll() {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    try {
      if (!document.hidden) {
        const res = await fetch(`/api/flight?demo=${demoMode ? 1 : 0}`, { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          lastLive = data.mode === "live";
          render(data);
        }
      }
    } catch (_) {}
    // Adaptive cadence: 500ms while actively flying, 2000ms in standby (4x less idle CPU)
    pollTimer = setTimeout(poll, lastLive ? 500 : 2000);
  }

  poll();
})();
