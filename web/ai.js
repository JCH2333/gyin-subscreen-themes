(() => {
  const qs = new URLSearchParams(window.location.search);
  let demoMode = qs.get("demo") === "1";

  const THEME_KEY = "subscreen_color_theme";
  const SUN_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`;
  const MOON_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;
  const CLOCK_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;

  function fitStage() {
    const stage = document.getElementById("stage");
    const scale = Math.min(window.innerWidth / 1920, window.innerHeight / 480);
    stage.style.transform = `scale(${scale})`;
  }
  window.addEventListener("resize", fitStage);
  fitStage();

  function applyColorTheme(mode, persistServer = false) {
    const m = mode === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", m);
    try { localStorage.setItem(THEME_KEY, m); } catch (_) {}
    const btn = document.getElementById("btn-theme");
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
    poll();
  };

  let autostartOn = false;
  window.syncAutostartUI = (enabled) => {
    autostartOn = Boolean(enabled);
    const btn = document.getElementById("btn-autostart");
    if (!btn) return;
    btn.classList.toggle("on", autostartOn);
    btn.innerHTML = autostartOn
      ? `<span class="dot ok" style="width:8px;height:8px;"></span><span>自启开</span>`
      : `<span>自启</span>`;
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
    const btn = document.getElementById("btn-switch");
    if (btn) {
      btn.disabled = true;
      btn.querySelector("span").textContent = "切换中…";
    }
    try {
      const r = await fetch("/api/switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: "flight" }),
      });
      if (r.ok) {
        const d = await r.json();
        if (!d.host_switched) {
          const curTheme = document.documentElement.getAttribute("data-theme") || "light";
          window.location.href = `/flight.html?demo=${demoMode ? 1 : 0}&theme=${curTheme}`;
        }
      }
    } catch (_) {
      if (btn) {
        btn.disabled = false;
        btn.querySelector("span").textContent = "切模拟飞行";
      }
    }
  }

  document.getElementById("btn-switch").addEventListener("click", (e) => {
    e.stopPropagation();
    triggerSwitch();
  });

  document.getElementById("btn-autostart").addEventListener("click", async (e) => {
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

  document.getElementById("btn-theme").addEventListener("click", (e) => {
    e.stopPropagation();
    window.toggleColorTheme();
  });

  document.getElementById("btn-refresh").addEventListener("click", (e) => {
    e.stopPropagation();
    const btn = e.currentTarget;
    btn.textContent = "刷新中";
    fetch("/api/refresh").finally(() => {
      setTimeout(() => {
        btn.textContent = "刷新";
        poll();
      }, 600);
    });
  });

  window.addEventListener("keydown", (e) => {
    if (e.key === "d" || e.key === "D") {
      demoMode = !demoMode;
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

  const ICONS = {
    deepseek: `<svg viewBox="0 0 24 24" fill="var(--blue)"><path d="M23.748 4.651c-.254-.124-.364.113-.512.233-.051.04-.094.09-.137.137-.372.397-.806.657-1.373.626-.829-.046-1.537.214-2.163.848-.133-.782-.575-1.248-1.247-1.548-.352-.155-.708-.311-.955-.65-.172-.24-.219-.509-.305-.774-.055-.16-.11-.323-.293-.35-.2-.031-.278.136-.356.276-.313.572-.434 1.202-.422 1.84.027 1.436.633 2.58 1.838 3.393.137.094.172.187.129.323-.082.28-.18.553-.266.833-.055.179-.137.218-.328.14a5.5 5.5 0 0 1-1.737-1.179c-.857-.828-1.631-1.743-2.597-2.46a12 12 0 0 0-.689-.47c-.985-.957.13-1.743.387-1.836.27-.098.094-.433-.778-.428-.872.003-1.67.295-2.687.685a3 3 0 0 1-.465.136 9.6 9.6 0 0 0-2.883-.101c-1.885.21-3.39 1.1-4.497 2.622C.082 8.776-.231 10.854.152 13.02c.403 2.284 1.568 4.175 3.36 5.653 1.857 1.533 3.997 2.284 6.438 2.14 1.482-.085 3.132-.284 4.994-1.86.47.234.962.328 1.78.398.629.058 1.235-.031 1.705-.129.735-.155.684-.836.418-.961-2.155-1.004-1.682-.595-2.112-.926 1.095-1.295 2.768-3.598 3.284-6.733.05-.346.115-.834.108-1.114-.004-.171.035-.238.23-.257a4.2 4.2 0 0 0 1.545-.475c1.397-.763 1.96-2.016 2.093-3.517.02-.23-.004-.467-.247-.588M11.58 18.168c-2.088-1.642-3.101-2.183-3.52-2.16-.39.024-.32.472-.234.763.09.288.207.487.371.74.114.167.192.416-.113.603-.673.416-1.842-.14-1.897-.168-1.361-.801-2.5-1.86-3.301-3.306-.775-1.393-1.225-2.888-1.299-4.482-.02-.385.094-.522.477-.592a4.7 4.7 0 0 1 1.53-.038c2.131.311 3.946 1.264 5.467 2.774.868.86 1.525 1.887 2.202 2.89.72 1.066 1.494 2.082 2.48 2.915.348.291.626.513.892.677-.802.09-2.14.109-3.055-.615z"/></svg>`,
    openai: `<svg viewBox="0 0 2406 2406"><path id="oai-p" d="M1107.3 299.1c-197.999 0-373.9 127.3-435.2 315.3L650 743.5v427.9c0 21.4 11 40.4 29.4 51.4l344.5 198.515V833.3h.1v-27.9L1372.7 604c33.715-19.52 70.44-32.857 108.47-39.828L1447.6 450.3C1361 353.5 1237.1 298.5 1107.3 299.1zm0 117.5-.6.6c79.699 0 156.3 27.5 217.6 78.4-2.5 1.2-7.4 4.3-11 6.1L952.8 709.3c-18.4 10.4-29.4 30-29.4 51.4V1248l-155.1-89.4V755.8c-.1-187.099 151.601-338.9 339-339.2z" fill="var(--emerald)"/><use href="#oai-p" transform="rotate(60 1203 1203)"/><use href="#oai-p" transform="rotate(120 1203 1203)"/><use href="#oai-p" transform="rotate(180 1203 1203)"/><use href="#oai-p" transform="rotate(240 1203 1203)"/><use href="#oai-p" transform="rotate(300 1203 1203)"/></svg>`,
    anthropic: `<svg viewBox="0 0 24 24" fill="var(--claude)"><path d="M17.3041 3.541h-3.6718l6.696 16.918H24Zm-10.6082 0L0 20.459h3.7442l1.3693-3.5527h7.0052l1.3693 3.5528h3.7442L10.5363 3.5409Zm-.3712 10.2232 2.2914-5.9456 2.2914 5.9456Z"/></svg>`,
    gemini: `<svg viewBox="0 0 24 24" fill="var(--violet)"><path d="M11.04 19.32Q12 21.51 12 24q0-2.49.93-4.68.96-2.19 2.58-3.81t3.81-2.55Q21.51 12 24 12q-2.49 0-4.68-.93a12.3 12.3 0 0 1-3.81-2.58 12.3 12.3 0 0 1-2.58-3.81Q12 2.49 12 0q0 2.49-.96 4.68-.93 2.19-2.55 3.81a12.3 12.3 0 0 1-3.81 2.58Q2.49 12 0 12q2.49 0 4.68.96 2.19.93 3.81 2.55t2.55 3.81"/></svg>`,
  };

  const ACCENT_VAR = {
    dsh: "var(--blue)",
    codex: "var(--emerald)",
    claude: "var(--claude)",
    antigravity: "var(--violet)",
  };

  const WIN_CN = {
    five_hour: "5小时",
    seven_day: "7天",
    "5H": "5小时",
    "7D": "7天",
  };

  const STATE_CN_BADGE = {
    waiting: "待回复",
    working: "工作中",
    recent: "刚活跃",
    idle: "待机中",
    offline: "未启动",
  };

  function colorForPct(pct, aid) {
    if (pct === null || pct === undefined) return "var(--text-muted)";
    if (pct >= 92) return "var(--coral)";
    if (pct >= 72) return "var(--amber)";
    return ACCENT_VAR[aid] || "var(--cyan)";
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setTextIfChanged(el, text) {
    if (el && el.textContent !== text) el.textContent = text;
  }

  const grid = document.getElementById("fleet-grid");
  const cardMap = new Map();

  function createCardShell(a) {
    const accent = ACCENT_VAR[a.id] || "var(--cyan)";
    const displayName =
      a.id === "antigravity" ? "Antigravity" : a.id === "codex" ? "Codex" : a.id === "claude" ? "Claude" : "DSH";

    const card = document.createElement("article");
    card.className = "card agent-card state-offline";
    card.dataset.agentId = a.id;
    card.innerHTML = `
      <div class="top-edge" style="background:linear-gradient(90deg, transparent, ${accent}, transparent);"></div>

      <div class="card-head">
        <div class="agent-id-wrap">
          <div class="logo-well">${ICONS[a.icon] || ""}</div>
          <div class="name-col">
            <div class="agent-name">${escapeHtml(displayName)}</div>
            <div class="agent-plan" data-role="plan"></div>
          </div>
        </div>
        <div class="status-badge" data-role="badge">
          <span class="dot" data-role="badge-dot"></span>
          <span data-role="badge-text">待机中</span>
        </div>
      </div>

      <div class="hero-row">
        <div class="hero-left">
          <div class="hero-pct num" data-role="hero-pct">--<small>%</small></div>
          <div class="hero-caption" data-role="hero-caption">用量</div>
        </div>
        <div class="ask-beacon" data-role="ask-beacon">?</div>
        <div class="eq-bars" data-role="eq">
          <span></span><span></span><span></span><span></span>
        </div>
      </div>

      <div class="windows-col" data-role="windows"></div>

      <div class="card-foot" data-role="foot"></div>
    `;
    return card;
  }

  function mountTicker(foot, badgeHtml, text, askMode) {
    const safeText = escapeHtml(text);
    foot.innerHTML = `
      ${badgeHtml}
      <div class="ticker-viewport${askMode ? " ask-mode" : ""}">
        <div class="ticker-track">
          <span class="ticker-item">${safeText}</span>
        </div>
      </div>
    `;

    requestAnimationFrame(() => {
      const vp = foot.querySelector(".ticker-viewport");
      const track = foot.querySelector(".ticker-track");
      const firstItem = foot.querySelector(".ticker-item");
      if (!vp || !track || !firstItem) return;
      const textWidth = firstItem.scrollWidth;
      const viewWidth = vp.clientWidth;
      if (textWidth > viewWidth + 4) {
        const clone = document.createElement("span");
        clone.className = "ticker-item";
        clone.setAttribute("aria-hidden", "true");
        clone.textContent = text;
        track.appendChild(clone);
        const loopPx = textWidth + 52;
        const durSec = Math.max(8.0, Math.min(30, loopPx / 48));
        // 12 FPS stepped marquee matches PSL8800 USB panel while slashing compositor CPU/GPU work ~5x
        const steps = Math.max(20, Math.round(durSec * 12));
        track.style.setProperty("--ticker-dur", `${durSec.toFixed(2)}s`);
        track.style.setProperty("--ticker-steps", String(steps));
        vp.classList.add("scrolling");
      }
    });
  }

  function updateCardFooter(card, a) {
    const foot = card.querySelector('[data-role="foot"]');
    const isWaiting = a.state === "waiting";
    const isWorking = a.state === "working";
    const askText = isWaiting ? (a.question_text || "等待你的确认与回复") : "";
    const statusText = isWorking ? (a.status_text || "正在执行任务") : "";
    const idleText = a.last_run_text || "暂无运行记录";

    const footKey = isWaiting ? `Q|${askText}` : isWorking ? `W|${statusText}` : `I|${idleText}`;
    if (card.dataset.footKey === footKey) return;
    card.dataset.footKey = footKey;

    if (isWaiting) {
      mountTicker(foot, `<span class="foot-ask-tag">? 提问</span>`, askText, true);
      return;
    }
    if (isWorking) {
      mountTicker(
        foot,
        `<span class="foot-live-tag"><span class="dot ok pulse" style="width:7px;height:7px;"></span>动态</span>`,
        statusText,
        false
      );
      return;
    }
    foot.innerHTML = `<div class="foot-idle">${CLOCK_SVG}<span>${escapeHtml(idleText)}</span></div>`;
  }

  function patchAgentCard(card, a) {
    const st = a.state || "offline";
    const cardCls = `card agent-card state-${st}`;
    if (card.className !== cardCls) card.className = cardCls;

    setTextIfChanged(card.querySelector('[data-role="plan"]'), a.plan || a.subtitle || "");

    const badge = card.querySelector('[data-role="badge"]');
    const badgeCls = `status-badge ${st}`;
    if (badge.className !== badgeCls) badge.className = badgeCls;

    const dotClass =
      st === "waiting" ? "dot pulse" : st === "working" ? "dot ok pulse" : st === "recent" ? "dot cyan" : "dot";
    const dotEl = card.querySelector('[data-role="badge-dot"]');
    if (dotEl.className !== dotClass) dotEl.className = dotClass;
    setTextIfChanged(card.querySelector('[data-role="badge-text"]'), STATE_CN_BADGE[st] || a.state_label || "待机中");

    const wins = Array.isArray(a.windows) ? a.windows : [];
    const wPrimary = wins[0] || null;
    const pPct = wPrimary && wPrimary.used_percent !== null && wPrimary.used_percent !== undefined ? wPrimary.used_percent : null;
    const primaryLabel = wPrimary ? (WIN_CN[wPrimary.key] || WIN_CN[wPrimary.label] || wPrimary.label) + "已用" : "用量";

    const heroKey = `${pPct !== null ? Math.round(pPct) : "--"}|${pPct >= 92 ? "c" : pPct >= 72 ? "a" : "n"}`;
    const heroEl = card.querySelector('[data-role="hero-pct"]');
    if (heroEl.dataset.heroKey !== heroKey) {
      heroEl.dataset.heroKey = heroKey;
      heroEl.style.color = pPct >= 92 ? "var(--coral)" : pPct >= 72 ? "var(--amber)" : "var(--text-primary)";
      heroEl.innerHTML = `${pPct !== null ? Math.round(pPct) : "--"}<small>%</small>`;
    }
    setTextIfChanged(card.querySelector('[data-role="hero-caption"]'), primaryLabel);

    const askBeacon = card.querySelector('[data-role="ask-beacon"]');
    const askCls = `ask-beacon${st === "waiting" ? " visible" : ""}`;
    if (askBeacon.className !== askCls) askBeacon.className = askCls;

    const eqEl = card.querySelector('[data-role="eq"]');
    const eqCls = `eq-bars ${st}`;
    if (eqEl.className !== eqCls) eqEl.className = eqCls;

    const winRowsHtml = wins.length
      ? wins.map((w) => {
          const pct = w.used_percent;
          const fillColor = colorForPct(pct, a.id);
          const lbl = WIN_CN[w.key] || WIN_CN[w.label] || w.label;
          const pctStr = pct !== null && pct !== undefined ? `${pct.toFixed(1)}%` : "--%";
          const resetStr = w.reset_left && w.reset_left !== "—" && w.reset_left !== "--" ? `${w.reset_left}后重置` : "";
          return `
            <div class="win-row">
              <div class="win-head">
                <div class="win-left">
                  <span class="win-tag">${escapeHtml(lbl)}</span>
                  <span class="win-pct num" style="color:${pct >= 92 ? 'var(--coral)' : 'var(--text-primary)'}">${pctStr}</span>
                </div>
                <span class="win-reset">${escapeHtml(resetStr)}</span>
              </div>
              <div class="win-bar">
                <div class="win-fill" style="width:${pct !== null ? Math.max(3, Math.min(100, pct)) : 0}%;background:${fillColor};"></div>
              </div>
            </div>
          `;
        }).join("")
      : `<div style="color:var(--text-muted);font-size:21px;">暂无额度窗口</div>`;

    const noteHtml = a.note
      ? `<div class="win-note ${a.primary_pct >= 99 ? 'alert' : ''}">${escapeHtml(a.note)}</div>`
      : "";

    const winCol = card.querySelector('[data-role="windows"]');
    const winSig = `${winRowsHtml}|${noteHtml}`;
    if (winCol.dataset.winSig !== winSig) {
      winCol.dataset.winSig = winSig;
      winCol.innerHTML = winRowsHtml + noteHtml;
    }

    updateCardFooter(card, a);
  }

  function updateLocalClock() {
    const d = new Date();
    const s =
      String(d.getHours()).padStart(2, "0") +
      ":" +
      String(d.getMinutes()).padStart(2, "0") +
      ":" +
      String(d.getSeconds()).padStart(2, "0");
    setTextIfChanged(document.getElementById("clock-now"), s);
  }

  function render(data) {
    if (!data) return;
    if (data.local_time) setTextIfChanged(document.getElementById("clock-now"), data.local_time);

    const sum = data.summary || {};
    const active = sum.active_count || 0;
    const waiting = sum.waiting_count || 0;
    const total = sum.total || 4;

    const pillWait = document.getElementById("pill-waiting");
    const waitCls = waiting > 0 ? "pill pill-waiting" : "pill pill-waiting hidden";
    if (pillWait.className !== waitCls) pillWait.className = waitCls;
    if (waiting > 0) setTextIfChanged(document.getElementById("txt-waiting"), `${waiting} 待回复`);

    const dotActive = document.getElementById("dot-active");
    const dotCls = "dot" + (active > 0 ? " ok pulse" : "");
    if (dotActive.className !== dotCls) dotActive.className = dotCls;
    setTextIfChanged(document.getElementById("txt-active"), `${active}/${total} 工作中`);
    setTextIfChanged(document.getElementById("txt-online"), `${sum.running_count || 0} 在线`);
    setTextIfChanged(document.getElementById("pill-host"), `CPU ${sum.cpu_pct ?? "--"}% · 内存 ${sum.ram_pct ?? "--"}%`);

    const agents = data.agents || [];
    for (const a of agents) {
      let card = cardMap.get(a.id);
      if (!card) {
        card = createCardShell(a);
        cardMap.set(a.id, card);
        grid.appendChild(card);
      }
      patchAgentCard(card, a);
    }
  }

  initTheme();
  loadSharedState();
  updateLocalClock();
  setInterval(updateLocalClock, 1000);

  async function poll() {
    if (document.hidden) return;
    try {
      const res = await fetch(`/api/ai?demo=${demoMode ? 1 : 0}`, { cache: "no-store" });
      if (res.ok) render(await res.json());
    } catch (_) {}
  }

  poll();
  setInterval(poll, 3000);
})();
