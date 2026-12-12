/* 宝妈指数 GUI — 表现层渲染（数据源：window.INDEX_DATA，由 data.js 注入） */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const DATA = window.INDEX_DATA || {};
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v, d = 0) => { const n = Number(v); return Number.isFinite(n) ? n : d; };
  const fmt1 = (v) => num(v).toFixed(1);
  const hhmm = (iso) => { try { const d = new Date(iso); return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; } catch (e) { return "--:--"; } };

  /* ---------- 状态条 ---------- */
  const lamp = $("lamp"), statxt = $("statxt"), timepill = $("timepill"), daypill = $("daypill");
  function setState(s, txt) { lamp.className = "lamp " + s; statxt.className = "statxt " + s; statxt.textContent = txt; }

  /* ---------- 宝妈指数 ---------- */
  function gaugeColor(v) {
    if (v >= 80) return "#b83e3e"; if (v >= 65) return "#de684e"; if (v >= 50) return "#efa946";
    if (v >= 35) return "#2d9278"; return "#2563eb";
  }
  function gaugeState(v, histLen) {
    if (v >= 80) return "极热";
    if (v >= 65) return "亢奋";
    if (v >= 50) return "活跃";
    if (v >= 35) return "温和";
    return "偏冷";
  }
  function renderGauge() {
    const scores = DATA.scores || {};
    const v = num(scores.composite, NaN);
    const hist = DATA.history || [];
    if (!Number.isFinite(v)) { $("gauge-state").textContent = "暂无数据"; return; }
    const C = 439.8;
    $("gauge-svg").innerHTML = `
      <circle cx="85" cy="85" r="70" fill="none" stroke="#f0f0ee" stroke-width="14"/>
      <circle cx="85" cy="85" r="70" fill="none" stroke="${gaugeColor(v)}" stroke-width="14" stroke-linecap="round"
        stroke-dasharray="${C}" stroke-dashoffset="${(C * (1 - v / 100)).toFixed(1)}" transform="rotate(-90 85 85)"/>
      <text x="85" y="93" text-anchor="middle" font-size="42" font-weight="600" fill="#1a1a1a">${Math.round(v)}</text>
      <text x="85" y="115" text-anchor="middle" font-size="11" fill="#999">/ 100</text>`;
    $("gauge-state").textContent = "当前状态：" + gaugeState(v);
    const prev = hist.length >= 2 ? num(hist[hist.length - 2].composite) : null;
    const diff = prev === null ? "首个记录点，无历史对比" : `较前一交易日 ${prev > v ? "降温" : prev < v ? "升温" : "持平"} ${Math.abs(prev - v).toFixed(1)} 点`;
    $("gauge-desc").textContent = diff + "。由东方财富股吧、新浪股吧、同花顺板块社区、淘股吧四个平台普通用户公开讨论合成，四渠道固定各25%，缺失席位保留中性不转权。观察情绪，不预测涨跌。";
    if (DATA.marketDate) daypill.textContent = "最近交易日 " + DATA.marketDate;
    if (DATA.updatedAt) timepill.textContent = "更新于 " + hhmm(DATA.updatedAt);
  }

  /* ---------- 宝妈情绪（贪婪/恐惧）：羊驼直读优先，旧合成兜底（2026-11-25 接管） ---------- */
  function sigmoid(x, c, s) { return 100 / (1 + Math.exp(-(x - c) / s)); }
  function coverageNote(sig) {  // 覆盖质量（审计 A6）：窗口档位+有效平台数+样本量，覆盖不足必须可见
    const win = sig.llmWindowDays, pc = num(sig.llmPlatformCount), vc = num(sig.llmValidPostCount);
    if (!win && !pc && !vc) return "";
    let t = ` ｜ 数据覆盖：${win === "all" ? "全期" : win + "天"}窗口·${pc}/4平台·${vc}帖`;
    if (pc > 0 && pc < 4) t += "（部分平台缺失按中性占位，权重未转）";
    return t;
  }
  function emotionTier(v, kind) {  // 分档借 CNN 恐惧贪婪指数的刻度，两侧各自命名
    if (kind === "greed") {  // 贪婪条：低=市场冷淡，高=狂热（禁用恐惧字眼）
      if (v <= 24) return "极度冷静"; if (v <= 44) return "偏冷";
      if (v <= 55) return "中性"; if (v <= 75) return "贪婪"; return "极度贪婪";
    }
    if (v <= 24) return "平静"; if (v <= 44) return "轻度恐慌";
    if (v <= 55) return "中度恐慌"; if (v <= 75) return "恐慌"; return "极度恐慌";
  }
  function renderGreedFear() {
    const sig = (DATA.signals) || {};
    let greed, fear, src;
    const gRaw = sig.llmGreed, fRaw = sig.llmFear;  // null/undefined/空串都不得冒充 0
    const haveLlm = gRaw !== null && gRaw !== undefined && gRaw !== "" &&
                    fRaw !== null && fRaw !== undefined && fRaw !== "" &&
                    Number.isFinite(Number(gRaw)) && Number.isFinite(Number(fRaw));
    if (haveLlm) {
      greed = Math.max(0, Math.min(100, num(sig.llmGreed)));
      fear = Math.max(0, Math.min(100, num(sig.llmFear)));
      src = "llm";
    } else {  // 存量旧数据无情绪字段 → 回落词典合成
      const mean6 = [sig.heat, sig.optimism, sig.intensity, sig.fomo, sig.newcomer, sig.attention].map((x) => num(x, 50));
      greed = sigmoid(mean6.reduce((a, b) => a + b, 0) / mean6.length, 50, 4);
      fear = Math.max(0, Math.min(100, num(sig.panic, 0)));
      src = "dict";
    }
    $("gbar-i").style.width = greed.toFixed(1) + "%"; $("gval").textContent = greed.toFixed(1);
    $("fbar-i").style.width = fear.toFixed(1) + "%"; $("fval").textContent = fear.toFixed(1);
    const gt = $("gval-tier"), ft = $("fval-tier");
    // 双轴独立展示，不做单轴合成：贪婪与恐惧可同时高企（追高被套盘），一合成就被对冲掉
    // 档位徽章：五级热力配色（冷灰→淡黄→素灰→橙→红），JS 直写内联色，不借 .tag 类
    const chipColor = (v) => v <= 24 ? ["#eef2f6", "#64748b"] : v <= 44 ? ["#fdf3df", "#a16207"]
      : v <= 55 ? ["#e8edf2", "#475569"] : v <= 75 ? ["#fdeede", "#c2410c"] : ["#fde2e2", "#b91c1c"];
    if (gt) { gt.textContent = emotionTier(greed, "greed"); const c = chipColor(greed); gt.style.background = c[0]; gt.style.color = c[1]; }
    if (ft) { ft.textContent = emotionTier(fear, "fear"); const c = chipColor(fear); ft.style.background = c[0]; ft.style.color = c[1]; }
    // 慢指针徽章（双指针 2026-11-26）：P=今日读数在自身历史中的分位；同统计量对比
    const setPct = (id, pval) => {
      const el = $(id); if (!el) return;
      if (pval === null || pval === undefined || !Number.isFinite(Number(pval))) {
        el.style.display = "none"; el.textContent = ""; return;
      }
      el.style.display = "inline-block";
      const p = Math.round(Number(pval));
      el.textContent = p >= 95 ? "P" + p + " 历史前" + (100 - p) + "%" : "P" + p;
      if (p >= 95) { el.style.background = "rgba(220,38,38,.12)"; el.style.color = "#b91c1c"; }
      else if (p >= 90) { el.style.background = "rgba(217,119,6,.14)"; el.style.color = "#b45309"; }
      else { el.style.background = "rgba(100,116,139,.12)"; el.style.color = "#64748b"; }
    };
    setPct("gval-pct", sig.llmGreedPct);
    setPct("fval-pct", sig.llmFearPct);
    const note = $("gf-note");
    if (note) note.textContent = src === "llm"
      ? ("贪婪与恐惧是两个独立的情绪强度指标，读数0-100，越高该情绪越强，两者可同时高企、不互相抵消。贪婪侧分档：≤24极度冷静，25-44偏冷，45-55中性，56-75贪婪，≥76极度贪婪；恐惧侧分档：≤24平静，25-44轻度恐慌，45-55中度恐慌，56-75恐慌，≥76极度恐慌。由本地模型逐帖读取（0-3/帖，四平台固定25%，营销文不计）。" + coverageNote(sig))
      : "贪婪与恐惧由六项讨论信号合成（旧数据）。读数0-100，越高越强。";
  }

  /* ---------- 宝妈热度（最热/最冷） ---------- */
  function heatTier(v) { if (v >= 65) return ["高热", "hot"]; if (v >= 50) return ["活跃", "warm"]; return ["偏冷", "cold"]; }
  function renderRank(mode) {
    // heatRank 为 null（数据不足、暂不硬排名）的板块不参与榜单：Number(null)===0 会把它们顶到榜首
    const ranked = (DATA.sectorIndices || []).filter((s) => s && s.available && s.heatRank !== null && s.heatRank !== undefined)
      .sort((a, b) => num(a.heatRank) - num(b.heatRank));
    const list = mode === "hot" ? ranked.slice(0, 12) : ranked.slice(-12).reverse();
    if (!list.length) { $("ranklist").innerHTML = `<div class="muted small">暂无可排名板块。</div>`; return; }
    const heats = list.map((s) => num(s.heat));
    const max = Math.max(...heats), min = Math.min(...heats);
    $("ranklist").innerHTML = list.map((s) => {
      const v = num(s.heat);
      const w = max > min ? ((v - min) / (max - min) * 70 + 30).toFixed(1) : 50;
      const [txt, cls] = heatTier(v);
      const emoRaw = s.emotion;  // 板块羊驼情绪温度；null=无数据，Number(null)===0 会伪装成0.0，必须先判空
      const emoValid = emoRaw !== null && emoRaw !== undefined && emoRaw !== "";
      const emo = emoValid ? Number(emoRaw) : NaN;
      // 2026-11-26 去色裁定：情徽章一律纯数字，无 cold/warm 配色（歧义+视觉污染）；档位口径不变
      const emoChip = emoValid && Number.isFinite(emo)
        ? `<span class="tag" title="板块情绪温度（羊驼，样本${num(s.emotionN)}）：低=恐慌 高=贪婪">情${fmt1(emo)}</span>`
        : `<span class="muted" style="font-size:12px;white-space:nowrap" title="板块情绪无数据（样本不足）">—</span>`;
      return `<div class="row"><span class="rank">${String(num(s.heatRank)).padStart(2, "0")}</span>` +
        `<span class="name" title="${esc(s.name)}">${esc(s.name)}</span>` +
        `<div class="bar"><i style="width:${w}%;background:#2563eb"></i></div>` +
        `<span class="num2">${fmt1(v)}</span><span class="tag ${cls}">${txt}</span>${emoChip}</div>`;
    }).join("");
  }

  /* ---------- 宝妈地图（四象限散点，移植自原版画法） ---------- */
  function sectorAvailable(s) {
    const metrics = s.metrics || {};
    const fairness = metrics.fairness || {};
    if (fairness.available === false) return false;
    return s.available === true || (s.signals && Number.isFinite(Number(s.relativeHeat)));
  }
  function tradingDayPostStats(metrics) {
    const counts = (metrics && metrics.dailyPostCounts) || [];
    let total = null;
    for (const item of counts) {
      const n = Number(item.postCount);
      if (!Number.isFinite(n)) continue;
      total = (total === null ? 0 : total) + n;
    }
    return { total };
  }
  function sectorQuadrant(sector) {
    const heat = Number(sector.relativeHeat ?? 50);
    const direction = Number(sector.legacyHeat ?? sector.direction ?? 50);
    if (heat >= 50 && direction >= 50) return "hot-bull";
    if (heat >= 50) return "hot-bear";
    if (direction >= 50) return "cool-bull";
    return "cool-bear";
  }
  function colorFor(heat) {
    if (heat >= 80) return "#b83e3e"; if (heat >= 65) return "#de684e"; if (heat >= 50) return "#efa946";
    if (heat >= 35) return "#2d9278"; return "#647d77";
  }
  function computeRanges(sectors) {
    // 数据自适应：轴范围=实际分布±25%padding，保底跨度（方向≥8、热度≥8），50中性线保留
    const hs = sectors.map((s) => num(s.relativeHeat, 50));
    const ds = sectors.map((s) => num(s.legacyHeat ?? s.direction, 50));
    let hMin = Math.min(50, ...hs), hMax = Math.max(50, ...hs);
    let dMin = Math.min(50, ...ds), dMax = Math.max(50, ...ds);
    const padH = Math.max(2, (hMax - hMin) * 0.25), padD = Math.max(2, (dMax - dMin) * 0.25);
    hMin = Math.max(0, hMin - padH); hMax = Math.min(100, hMax + padH);
    dMin = Math.max(0, dMin - padD); dMax = Math.min(100, dMax + padD);
    if (hMax - hMin < 8) { const c = (hMin + hMax) / 2; hMin = Math.max(0, c - 4); hMax = Math.min(100, c + 4); }
    if (dMax - dMin < 8) { const c = (dMin + dMax) / 2; dMin = Math.max(0, c - 4); dMax = Math.min(100, c + 4); }
    return { hMin, hMax, dMin, dMax };
  }
  const clampRange = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const sizeFor = (raw, min, max) => {
    const r = max > min ? (Math.sqrt(raw) - Math.sqrt(min)) / (Math.sqrt(max) - Math.sqrt(min)) : 0.5;
    return 12 + Math.max(0, Math.min(1, r)) * 13;
  };

  function renderMap() {
    const sectors = (DATA.sectorIndices || []).filter(sectorAvailable);
    const R = computeRanges(sectors);
    const samples = sectors.map((s) => { const t = tradingDayPostStats(s.metrics || {}); return t.total === null ? 0 : t.total; });
    const present = samples.filter((x) => x > 0);
    const minS = present.length ? Math.min(...present) : 0, maxS = present.length ? Math.max(...present) : 1;
    const counts = { "hot-bull": 0, "hot-bear": 0, "cool-bull": 0, "cool-bear": 0 };
    const W = 1040, H = 520;
    const xFor = (v) => 6 + (Math.max(R.dMin, Math.min(R.dMax, v)) - R.dMin) / (R.dMax - R.dMin) * 88;
    const yFor = (v) => 94 - (Math.max(R.hMin, Math.min(R.hMax, v)) - R.hMin) / (R.hMax - R.hMin) * 88;
    const px = (x) => x / 100 * W, py = (y) => y / 100 * H;
    const order = sectors.map((s, i) => i).sort((a, b) => samples[b] - samples[a]);
    const placed = [];
    const pts = order.map((i) => {
      const s = sectors[i];
      const heat = num(s.relativeHeat, 50), direction = num(s.legacyHeat ?? s.direction, 50);
      const q = sectorQuadrant(s); counts[q] += 1;
      const w = String(s.name || "").length * 11.5 + 8, h = 13;
      const dotX = px(xFor(direction)), dotY = py(yFor(heat));
      const cands = [
        { x: dotX + 16, y: dotY - h / 2, css: "left:16px" },
        { x: dotX - w - 16, y: dotY - h / 2, css: "right:16px" },
        { x: dotX - w / 2, y: dotY - h - 14, css: "left:50%;transform:translate(-50%,-100%);top:-14px" },
        { x: dotX - w / 2, y: dotY + 14, css: "left:50%;transform:translate(-50%,0);top:100%" },
      ];
      let pick = null;
      for (const c of cands) {
        let hit = false;
        for (const b of placed) { if (c.x < b.x + b.w + 3 && c.x + w + 3 > b.x && c.y < b.y + b.h + 2 && c.y + h + 2 > b.y) { hit = true; break; } }
        if (!hit) { pick = c; break; }
      }
      if (pick) placed.push({ x: pick.x, y: pick.y, w, h });
      const lbl = pick ? `<strong style="${pick.css}">${esc(s.name)}</strong>` : "";
      const t = tradingDayPostStats(s.metrics || {});
      const title = `${s.name}：热度 ${heat.toFixed(1)}，方向 ${direction.toFixed(1)}` + (t.total !== null ? `，三交易日有效样本 ${Math.round(t.total)} 条` : "");
      const pt = sizeFor(Math.max(samples[i], minS || 1), minS || 0, maxS || 1);
      return `<button type="button" class="smap-point" title="${esc(title)}" style="left:${(dotX / W * 100).toFixed(2)}%;top:${(dotY / H * 100).toFixed(2)}%;--pt:${pt.toFixed(1)}px;--pc:${colorFor(heat)}"><i></i>${lbl}</button>`;
    }).join("");
    const meta = [["hot-bull", "高热偏多", "讨论活跃且偏多"], ["hot-bear", "高热偏空", "讨论活跃但偏空"], ["cool-bull", "低热偏多", "讨论不拥挤但偏多"], ["cool-bear", "低热偏空", "讨论较冷且偏空"]];
    $("smap-summary").innerHTML = meta.map(([k, l, c]) => `<div class="qcard is-${k}"><span>${l}</span><strong>${counts[k]} 个</strong><small>${c}</small></div>`).join("");
    const neutralY = yFor(50);
    const neutralX = xFor(50);
    $("smap").innerHTML = `
      <div class="smap-quad is-hot-bear" style="left:0;width:${neutralX}%;top:0;height:${neutralY}%"><span>高热偏空</span></div>
      <div class="smap-quad is-hot-bull" style="left:${neutralX}%;width:${100 - neutralX}%;top:0;height:${neutralY}%"><span>高热偏多</span></div>
      <div class="smap-quad is-cool-bear" style="left:0;width:${neutralX}%;top:${neutralY}%;height:${100 - neutralY}%"><span>低热偏空</span></div>
      <div class="smap-quad is-cool-bull" style="left:${neutralX}%;width:${100 - neutralX}%;top:${neutralY}%;height:${100 - neutralY}%"><span>低热偏多</span></div>
      <div class="smap-axis is-x" style="top:${neutralY}%"><span>${R.dMin.toFixed(0)} 偏空</span><strong>情绪方向 50</strong><span>${R.dMax.toFixed(0)} 偏多</span></div>
      <div class="smap-axis is-y" style="left:${neutralX}%"><span class="is-high">热 ${R.hMax.toFixed(0)}</span><strong style="top:${neutralY}%">热度 50</strong><span class="is-low">${R.hMin.toFixed(0)} 冷</span></div>
      ${pts}`;
  }

  /* ---------- 宝妈曲线 ---------- */
  function renderHistory() {
    const hist = (DATA.history || []).filter((p) => Number.isFinite(Number(p.composite)));
    const svg = $("history-svg");
    if (!hist.length) { svg.innerHTML = ""; $("history-range").textContent = "暂无历史数据。"; return; }
    const X = (i) => 60 + (hist.length === 1 ? 880 : i / (hist.length - 1) * 880);
    const Y = (v) => 180 - (clampRange(v, 0, 100) / 100) * 160;
    const pts = hist.map((p, i) => `${X(i).toFixed(1)},${Y(num(p.composite)).toFixed(1)}`).join(" ");
    const last = hist[hist.length - 1];
    svg.innerHTML = `
      <line x1="40" y1="180" x2="940" y2="180" stroke="#eee"/>
      <line x1="40" y1="20" x2="940" y2="20" stroke="#eee"/>
      <text x="8" y="184" font-size="11" fill="#aaa">0</text>
      <text x="8" y="24" font-size="11" fill="#aaa">100</text>
      ${hist.length > 1 ? `<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="${pts}"/>` : ""}
      <circle cx="${X(hist.length - 1)}" cy="${Y(num(last.composite))}" r="4" fill="#2563eb"/>
      <text x="${(X(hist.length - 1) - 8).toFixed(1)}" y="${(Y(num(last.composite)) - 12).toFixed(1)}" font-size="12" font-weight="600" fill="#2563eb">${Math.round(num(last.composite))}</text>`;
    $("history-range").textContent = `${hist[0].date} → ${last.date}（单日一点，共 ${hist.length} 个记录点）`;
  }

  /* ---------- 原帖抽样 ---------- */
  function sentClass(label) {
    const t = String(label || "");
    if (/恐慌|看空|割肉|绝望/.test(t)) return "neg";
    if (/中性/.test(t)) return "mid";
    return "pos";
  }

  /* ---------- 指数参考 ---------- */
  function renderTrio() {
    const scores = DATA.scores || {};
    const defs = [
      ["宝妈", scores.baoma, "家庭资金/稳健大众表达视角：观察乐观扩散、追涨语言和讨论出圈程度，不识别作者真实身份"],
      ["小白", scores.novice, "新手式表达视角：强调“能买吗、怎么操作、求教”等语言，不识别作者真实投资年限"],
      ["散户", scores.retail, "主动交易式大众表达视角：观察看多看空、情绪强度和讨论活跃，不识别真实账户类型"],
    ];
    $("trio").innerHTML = defs.map(([l, v, cap]) => `<div class="card tcard"><div class="tlabel">${l}</div><div class="tval">${Number.isFinite(Number(v)) ? Math.round(num(v)) : "--"}</div><div class="tcap muted">${cap}</div></div>`).join("");
  }

  /* ---------- 主选项卡 ---------- */
  function bindTabs() {
    const tabs = document.querySelectorAll(".tab");
    tabs.forEach((t) => t.addEventListener("click", () => {
      tabs.forEach((x) => x.classList.remove("on"));
      document.querySelectorAll(".panel").forEach((x) => x.classList.remove("on"));
      t.classList.add("on");
      $(t.dataset.p).classList.add("on");
    }));
    document.querySelectorAll(".subtab").forEach((t) => t.addEventListener("click", () => {
      document.querySelectorAll(".subtab").forEach((x) => x.classList.remove("on"));
      t.classList.add("on");
      renderRank(t.dataset.t);
    }));
  }

  /* ---------- 羊驼抽检：全文卡片，人工核对模型读数质量（2026-11-26 重排） ---------- */
  function renderLlmaudit() {
    const box = $("llmaudit"); if (!box) return;
    const rows = DATA.llmSample || [];
    if (!rows.length) { box.innerHTML = '<div class="muted">暂无抽检样本（羊驼打分后下一轮更新自动生成）</div>'; return; }
    const esc = (t) => String(t == null ? "" : t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" }[c]));
    const dirLabel = (x) => x >= 3 ? "强看多" : x >= 1 ? "看多" : x <= -3 ? "强看空" : x <= -1 ? "看空" : "中性";
    const dirCls = (x, mkt) => mkt ? "" : x >= 1 ? "warm" : x <= -1 ? "cold" : "";
    box.innerHTML = rows.map((r) => {
      const long = String(r.title).length > 90;
      const body = `<div style="font-size:14px;line-height:21px;${long ? "display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;" : ""}">${esc(r.title)}</div>`;
      const meta = `${esc(r.platform)} · ${esc(r.persona)} · ${esc(r.day || "")}${r.reason ? " · " + esc(r.reason) : ""}`;
      const chip = r.marketing
        ? `<span class="tag" style="background:rgba(100,116,139,.10);color:#94a3b8">营销文</span>`
        : `<span class="tag ${dirCls(r.direction)}">${dirLabel(r.direction)}</span>`;
      return `<div style="padding:9px 0;border-bottom:1px solid #f1f3f5;${r.marketing ? "opacity:.75;" : ""}">${body}
        <div style="display:flex;gap:8px;align-items:center;margin-top:6px">
          <div class="muted" style="flex:1;min-width:0;font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(meta)}">${meta}</div>
          <span style="white-space:nowrap;font-size:12px;color:#64748b" title="恐惧/贪婪强度0-3">恐${r.fear}/贪${r.greed}</span>
          ${chip}</div></div>`;
    }).join("");
  }

  /* ---------- 启动 ---------- */
  renderGauge(); renderGreedFear(); renderRank("hot"); renderMap(); renderHistory(); renderTrio(); renderLlmaudit();
  bindTabs();
  if (DATA.updatedAt) setState("ok", "数据已更新");
})();

/* ===== 市场验证（数据源：window.MV_DATA，由 market_validation.js 注入，网络优先） ===== */
(function () {
  const MV = window.MV_DATA || null;
  const A = (id) => document.getElementById(id);
  if (!A("p-mv")) return;
  if (!MV) { A("mv-progress").innerHTML = "<p>研究数据未生成或加载失败，显示最后可用版本。</p>"; return; }

  const esc2 = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const W = 340, H = 180, PAD = { l: 34, r: 34, t: 10, b: 22 };
  const iw = W - PAD.l - PAD.r, ih = H - PAD.t - PAD.b;

  function lineSvg(series, opts) {
    // series: [{date, v, missing}] 单轴折线；缺失断档不连线
    const vs = series.filter((p) => p.v != null && !p.missing);
    if (vs.length < 2) return "<p class='sub'>数据积累中</p>";
    const vmin = Math.min(...vs.map((p) => p.v)), vmax = Math.max(...vs.map((p) => p.v));
    const span = (vmax - vmin) || 1;
    const x = (i) => PAD.l + (i / (series.length - 1)) * iw;
    const y = (v) => PAD.t + (1 - (v - vmin) / span) * ih;
    let d = "", pen = false, gapMark = "";
    series.forEach((p, i) => {
      if (p.v == null || p.missing) { pen = false; gapMark += "<circle cx='" + x(i) + "' cy='" + (H - PAD.b) + "' r='1.6' fill='#c0392b'/>"; return; }
      d += (pen ? "L" : "M") + x(i).toFixed(1) + " " + y(p.v).toFixed(1);
      pen = true;
    });
    return "<svg viewBox='0 0 " + W + " " + H + "' class='mv-svg'>" +
      "<line x1='" + PAD.l + "' y1='" + (H - PAD.b) + "' x2='" + (W - PAD.r) + "' y2='" + (H - PAD.b) + "' stroke='#888' stroke-width='0.5'/>" +
      "<path d='" + d + "' fill='none' stroke='" + (opts.color || "#2980b9") + "' stroke-width='1.6'/>" +
      gapMark + "</svg>";
  }

  function dualChart(el, days, emo, price) {
    // 左轴情绪 0-100，右轴价格标准化；双折线 + 缺失断档标记
    const n = days.length;
    if (n < 2) { el.innerHTML = "<p class='sub'>数据积累中</p>"; return; }
    const x = (i) => PAD.l + (i / (n - 1)) * iw;
    const yE = (v) => PAD.t + (1 - v / 100) * ih;
    const pv = price.map((p) => p.norm).filter((v) => v != null);
    const pmin = Math.min(...pv, 100), pmax = Math.max(...pv, 100);
    const pspan = (pmax - pmin) || 1;
    const yP = (v) => PAD.t + (1 - (v - pmin) / pspan) * ih;
    let dE = "", penE = false, dP = "", penP = false, dots = "";
    days.forEach((d, i) => {
      const e = emo[i];
      if (e && e.fear != null && !e.missing) { dE += (penE ? "L" : "M") + x(i).toFixed(1) + " " + yE(e.fear).toFixed(1); penE = true; }
      else penE = false;
      const pr = price[i];
      if (pr && pr.norm != null) { dP += (penP ? "L" : "M") + x(i).toFixed(1) + " " + yP(pr.norm).toFixed(1); penP = true; }
      else { penP = false; dots += "<circle cx='" + x(i) + "' cy='" + (H - PAD.b) + "' r='1.5' fill='#c0392b'/>"; }
    });
    const tickD = [0, Math.floor(n / 2), n - 1].map((i2) =>
      "<text x='" + x(i2).toFixed(0) + "' y='" + (H - 6) + "' font-size='8' fill='#666' text-anchor='middle'>" + days[i2].slice(5) + "</text>").join("");
    const tickV = [0, 50, 100].map((v) =>
      "<text x='2' y='" + (yE(v) + 3).toFixed(0) + "' font-size='8' fill='#999'>" + v + "</text>").join("");
    el.innerHTML = "<svg viewBox='0 0 " + W + " " + H + "' class='mv-svg'>" + tickV +
      "<line x1='" + PAD.l + "' y1='" + (H - PAD.b) + "' x2='" + (W - PAD.r) + "' y2='" + (H - PAD.b) + "' stroke='#888' stroke-width='0.5'/>" +
      "<path d='" + dE + "' fill='none' stroke='#c0392b' stroke-width='1.6'/>" +
      "<path d='" + dP + "' fill='none' stroke='#27ae60' stroke-width='1.6' stroke-dasharray='4 2'/>" +
      dots + tickD + "</svg>" +
      "<div class='mv-legend'><span style='color:#c0392b'>— Fear（左轴0-100）</span> " +
      "<span style='color:#27ae60'>- - 价格标准化（右轴，基准=100）</span> <span style='color:#c0392b'>· 缺失</span></div>";
  }

  const emoByDate = {}; MV.emotionSeries.forEach((e) => (emoByDate[e.date] = e));

  const _etfKeys = Object.keys(MV.marketSeries || {});
let range = "30", etf = _etfKeys[0] || "";   // P2：默认第一个实际存在的标的
  function sliceDates() {
    const ds = MV.emotionSeries.map((e) => e.date);
    if (range === "all") return ds;
    return ds.slice(-parseInt(range, 10));
  }
  function priceFor(key) {
    const ms = MV.marketSeries[key];
    if (!ms) return [];
    return ms.data;
  }
  function compositeChart(el, days, emo, price) {
    // C3：Composite(-100~+100 左轴) vs 沪深300标准化价(右轴) 肉眼叠加
    const n = days.length;
    if (n < 2) { el.innerHTML = "<p class='sub'>数据积累中</p>"; return; }
    const x = (i) => PAD.l + (i / (n - 1)) * iw;
    const yC = (v) => PAD.t + (1 - (v + 100) / 200) * ih;
    const pv = price.map((p) => p.norm).filter((v) => v != null);
    const pmin = Math.min(...pv, 100), pmax = Math.max(...pv, 100);
    const pspan = (pmax - pmin) || 1;
    const yP = (v) => PAD.t + (1 - (v - pmin) / pspan) * ih;
    let dC = "", penC = false, dP = "", penP = false;
    days.forEach((d, i) => {
      const e = emo[i];
      if (e && e.composite != null && !e.missing) { dC += (penC ? "L" : "M") + x(i).toFixed(1) + " " + yC(e.composite).toFixed(1); penC = true; }
      else penC = false;
      const pr = price[i];
      if (pr && pr.norm != null) { dP += (penP ? "L" : "M") + x(i).toFixed(1) + " " + yP(pr.norm).toFixed(1); penP = true; }
      else penP = false;
    });
    el.innerHTML = "<svg viewBox='0 0 " + W + " " + H + "' class='mv-svg'>" +
      "<line x1='" + PAD.l + "' y1='" + (H - PAD.b) + "' x2='" + (W - PAD.r) + "' y2='" + (H - PAD.b) + "' stroke='#888' stroke-width='0.5'/>" +
      "<line x1='" + PAD.l + "' y1='" + yC(0) + "' x2='" + (W - PAD.r) + "' y2='" + yC(0) + "' stroke='#bbb' stroke-width='0.5' stroke-dasharray='2 2'/>" +
      "<path d='" + dC + "' fill='none' stroke='#8e44ad' stroke-width='1.6'/>" +
      "<path d='" + dP + "' fill='none' stroke='#27ae60' stroke-width='1.4' stroke-dasharray='4 2'/></svg>" +
      "<div class='mv-legend'><span style='color:#8e44ad'>— Composite（左轴 -100~+100）</span> " +
      "<span style='color:#27ae60'>- - 沪深300标准化（右轴）</span></div>";
  }
  function renderA() {
    const days = sliceDates();
    if (!MV.marketSeries.hs300) {
      A("mv-chart-a").innerHTML = "<p class='sub'>沪深300 研究行情缺失，数据积累中</p>";
      A("mv-tip-a").innerHTML = "<i>行情缺失</i>";
      A("mv-chart-c").innerHTML = "";
      return;
    }
    const price = priceFor("hs300").filter((p) => days.includes(p.date));
    const pmap = {}; price.forEach((p) => (pmap[p.date] = p));
    dualChart(A("mv-chart-a"), days, days.map((d) => emoByDate[d]), days.map((d) => pmap[d] || { norm: null }));
    compositeChart(A("mv-chart-c"), days, days.map((d) => emoByDate[d]), days.map((d) => pmap[d] || { norm: null }));
    const last = days[days.length - 1], e = emoByDate[last] || {};
    A("mv-tip-a").innerHTML = "<b>" + esc2(last) + "</b> Fear " + (e.fear ?? "—") + " · Greed " +
      (e.greed ?? "—") + " · Composite " + (e.composite ?? "—") + (e.missing ? " · <i>数据缺失</i>" : "");
  }
  function renderB() {
    const days = sliceDates();
    const pmap = {}; priceFor(etf).forEach((p) => (pmap[p.date] = p));
    dualChart(A("mv-chart-b"), days, days.map((d) => emoByDate[d]), days.map((d) => pmap[d] || { norm: null }));
    const last = days[days.length - 1], e = emoByDate[last] || {};
    const ms = MV.marketSeries[etf];
    if (!ms) { A("mv-tip-b").innerHTML = "<i>行情缺失：" + esc2(etf) + "</i>"; A("mv-chart-b").innerHTML = "<p class='sub'>该标的研究行情缺失，数据积累中</p>"; return; }
    A("mv-tip-b").innerHTML = "<b>" + esc2(last) + "</b> " + esc2(ms.name) + " · " +
      "Fear " + (e.fear ?? "—") + " · Greed " + (e.greed ?? "—") + (e.missing ? " · <i>情绪缺失</i>" : "");
  }
  function renderEvents() {
    const ev = MV.events || {};
    const row = (e, kind) => "<tr><td>" + esc2(e.date) + "</td><td>" + kind + "</td><td>" +
      (e.pct != null ? Math.round(e.pct * 100) + "%" : "—") + "</td></tr>";
    let h = "<table class='mv-table'><tr><th>日期</th><th>类型</th><th>历史分位</th></tr>";
    (ev.fear && ev.fear.raw || []).forEach((e) => (h += row(e, "恐惧极端")));
    (ev.greed && ev.greed.raw || []).forEach((e) => (h += row(e, "贪婪极端")));
    h += "</table>";
    h += "<p class='sub'>恐惧有效独立事件 " + (ev.fear ? ev.fear.validCount : 0) + " 次 · 贪婪 " +
         (ev.greed ? ev.greed.validCount : 0) + " 次（门槛 10 次，前 60 交易日不判定）</p>";
    A("mv-events").innerHTML = h;
  }
  function renderProgress() {
    const c = MV.coverage || {}, s = MV.statistics || {}, ov = s.overallVerdict || {};
    const days = (MV.emotionSeries || []).length;
    const fd = s.formalDays || 180;
    A("mv-progress").innerHTML =
      "<p>研究进度：<b>" + days + "</b> 个交易日（60 日基线" + (days >= 60 ? "✓" : "未达") +
      " · " + fd + " 日正式检验" + (days >= fd ? "✓" : "未达") + "）</p>" +
      "<p>三项检验：" + (ov.passes || 0) + "/3 通过（Bonferroni α=" + (s.bonferroniAlpha || 0.0167).toFixed(4) +
      "）→ <b>" + esc2(ov.conclusion || "observing") + "</b>" + (ov.gateComplete ? "" : "（事件数不足，数据积累中）") + "</p>";
  }
  function renderCoverage() {
    const c = MV.coverage || {};
    A("mv-coverage").innerHTML = "<table class='mv-table'>" +
      "<tr><td>情绪区间</td><td>" + esc2(c.emotionStart) + " ~ " + esc2(c.emotionEnd) + "</td></tr>" +
      "<tr><td>行情区间</td><td>" + esc2(c.priceStart) + " ~ " + esc2(c.priceEnd) + "</td></tr>" +
      "<tr><td>匹配交易日</td><td>" + (c.matchedTradingDays ?? 0) + "</td></tr>" +
      "<tr><td>情绪缺失日</td><td>" + (c.missingEmotionDays ?? 0) + "</td></tr>" +
      "<tr><td>行情缺失日</td><td>" + (c.missingPriceDays ?? 0) + "</td></tr>" +
      "<tr><td>生成时间</td><td>" + esc2(MV.generatedAt) + "</td></tr></table>";
  }
  // ETF 选择器
  const sel = A("mv-etf");
  Object.keys(MV.marketSeries || {}).forEach((k) => {
    const b = document.createElement("button");
    b.className = "subtab" + (k === etf ? " on" : "");
    b.textContent = MV.marketSeries[k].name;
    b.onclick = () => { etf = k; renderB();
      sel.querySelectorAll("button").forEach((x) => x.classList.remove("on")); b.classList.add("on"); };
    sel.appendChild(b);
  });
  A("mv-range").addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    range = b.dataset.r;
    A("mv-range").querySelectorAll("button").forEach((x) => x.classList.remove("on"));
    b.classList.add("on"); renderA(); renderB();
  });
  renderA(); renderB(); renderEvents(); renderProgress(); renderCoverage();
})();
