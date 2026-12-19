/* SANHAR · Watch-only Trading Terminal v2
 * Plain vanilla JS, zero build step, $0 public feeds only.
 * WATCH-ONLY · EXECUTION LOCKED · NO WALLET CONNECT · NO SIGNING.
 */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const short = (a, n = 4) => (!a ? "?" : a.length <= 2 * n + 2 ? a : a.slice(0, n) + "…" + a.slice(-n));

  const STALE_AFTER_S = 90 * 60;
  const POLL_MS = 25000;
  const SCORECARD_TTL_MS = 150000; // 2.5 min cache
  const DS_TOKENS = "https://api.dexscreener.com/tokens/v1/solana/";
  const GT_BASE = "https://api.geckoterminal.com/api/v2/networks/solana";
  const CHECK_ORDER = [
    "mint_verified", "token_program", "copied_ticker", "pool_cross_check",
    "pool_age", "quote_depth", "quote_fresh", "exit_route",
    "executable_depth", "price_consistency", "mint_authority", "freeze_authority",
    "token_extensions", "holder_concentration",
  ];
  const SIX_ROLES = ["Spotter", "Researcher", "Challenger", "Risk Manager", "Order Operator", "Recorder"];
  const ROLE_COLORS = {
    Spotter: "var(--info)", Researcher: "var(--violet)", Challenger: "var(--down)",
    "Risk Manager": "var(--warn)", "Order Operator": "var(--up)", Recorder: "var(--neutral)",
  };
  const WATCH_KEY = "sanhar.watchlist.v2";
  const SCORECARD_CACHE_KEY = "sanhar.scorecard.prices.v2";
  const HOLDERS_CACHE_KEY = "sanhar.holders.v2";

  const State = {
    snap: null,
    ledger: null,
    view: "desk",
    tokFilter: "all",
    watchOnly: false,
    roleFilter: "all",
    tlLimit: 30,
    vetoFilter: "all",
    activeIdx: -1,
    visibleTokens: [],
    pollingEnabled: true,
    pollTimer: null,
    marketByMint: new Map(),   // mint -> { priceUsd, priceSol, m5, h1, h24, buys, sells, vol24h, liqUsd, pairAddr, src, at, history: [] }
    lastPollOk: 0,
    pollFails: 0,
    watchlist: new Set(),      // mints
    drawerPlan: null,
    drawerTf: 5,
    chart: null,
    candleSeries: null,
    chartRO: null,
    palOpen: false,
    palIdx: 0,
    palItems: [],
    scorecardRows: [],
    scorecardLoading: false,
    scorecardLoaded: false,
  };

  /* ============ FORMATTING ============ */
  function fmtAge(sec) {
    if (sec === null || sec === undefined || isNaN(sec)) return "–";
    sec = Math.max(0, Math.round(sec));
    if (sec < 60) return sec + "s";
    if (sec < 3600) return Math.floor(sec / 60) + "m " + (sec % 60) + "s";
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
    if (h < 48) return h + "h " + m + "m";
    return Math.floor(h / 24) + "d " + (h % 24) + "h";
  }

  function fmtUsd(v) {
    if (v === null || v === undefined || isNaN(v)) return "–";
    v = +v;
    if (v >= 1e6) return "$" + (v / 1e6).toFixed(2) + "M";
    if (v >= 1e3) return "$" + (v / 1e3).toFixed(1) + "K";
    return "$" + v.toFixed(0);
  }

  function fmtPx(v) {
    if (v === null || v === undefined || isNaN(v)) return "–";
    v = +v;
    if (v === 0) return "$0";
    if (v >= 0.01) return "$" + v.toLocaleString("en-US", { maximumFractionDigits: v >= 1 ? 4 : 6 });
    const [m, e] = v.toExponential(3).split("e");
    const zeros = Math.max(0, Math.abs(+e) - 1);
    const sub = String(zeros).replace(/\d/g, (d) => "₀₁₂₃₄₅₆₇₈₉"[d]);
    return "$0.0" + sub + m.replace(".", "").replace(/0+$/, "");
  }

  function fmtSol(v) {
    if (v === null || v === undefined || isNaN(v)) return "–";
    v = +v;
    if (v === 0) return "0 SOL";
    if (v >= 0.001) return v.toFixed(v >= 1 ? 3 : 6).replace(/0+$/, "").replace(/\.$/, "") + " SOL";
    return v.toExponential(2) + " SOL";
  }

  function fmtPct(v) {
    if (v === null || v === undefined || v === "" || isNaN(v)) return "–";
    v = +v;
    if (Math.abs(v) >= 1000) return (v > 0 ? "+" : "−") + Math.abs(1 + v / 100).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "×";
    return (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(2) + "%";
  }

  function perfClass(v) {
    if (v === null || v === undefined || v === "" || isNaN(v)) return "na";
    return +v > 0.005 ? "up" : +v < -0.005 ? "down" : "flat";
  }

  function pill(state, label) {
    const s = String(state || "UNKNOWN");
    return `<span class="pill s-${esc(s)}">${esc(label || s)}</span>`;
  }

  function linksHtml(mint, pool) {
    const out = [];
    if (pool) {
      out.push(`<a href="https://dexscreener.com/solana/${encodeURIComponent(pool)}" target="_blank" rel="noopener noreferrer">DEX</a>`);
      out.push(`<a href="https://www.geckoterminal.com/solana/pools/${encodeURIComponent(pool)}" target="_blank" rel="noopener noreferrer">GT</a>`);
    } else if (mint) {
      out.push(`<a href="https://dexscreener.com/solana/${encodeURIComponent(mint)}" target="_blank" rel="noopener noreferrer">DEX</a>`);
    }
    return `<span class="links">${out.join("")}</span>`;
  }

  function flashEl(el, dir) {
    if (!el) return;
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add(dir === "up" ? "flash-up" : "flash-down");
  }

  function median(arr) {
    const a = arr.filter((x) => typeof x === "number" && !isNaN(x)).sort((x, y) => x - y);
    if (!a.length) return null;
    const m = Math.floor(a.length / 2);
    return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2;
  }

  /* ============ WATCHLIST (localStorage) ============ */
  function loadWatchlist() {
    try {
      const raw = JSON.parse(localStorage.getItem(WATCH_KEY) || "[]");
      State.watchlist = new Set((Array.isArray(raw) ? raw : []).map((x) => (typeof x === "string" ? x : x?.mint)).filter(Boolean));
    } catch { State.watchlist = new Set(); }
    updateWatchCount();
  }

  function saveWatchlist() {
    try {
      const arr = [...State.watchlist].map((mint) => ({ mint }));
      localStorage.setItem(WATCH_KEY, JSON.stringify(arr));
    } catch {}
    updateWatchCount();
  }

  function toggleWatch(mint) {
    if (!mint) return;
    if (State.watchlist.has(mint)) State.watchlist.delete(mint);
    else State.watchlist.add(mint);
    saveWatchlist();
    renderTokens();
    if (State.drawerPlan) {
      const tok = getTokenByPlan(State.drawerPlan);
      if (tok && tok.mint === mint) {
        $("#wr-star").setAttribute("aria-pressed", String(State.watchlist.has(mint)));
      }
    }
  }

  function updateWatchCount() {
    const el = $("#watch-cnt");
    if (el) el.textContent = String(State.watchlist.size);
  }

  /* ============ NETWORK HELPERS ============ */
  async function fetchJson(url, timeoutMs = 12000) {
    const c = new AbortController();
    const t = setTimeout(() => c.abort(), timeoutMs);
    try {
      const r = await fetch(url, { signal: c.signal, headers: { Accept: "application/json" } });
      if (!r.ok) {
        const e = new Error("HTTP " + r.status);
        e.status = r.status;
        throw e;
      }
      return await r.json();
    } finally {
      clearTimeout(t);
    }
  }

  function chunk(arr, size) {
    const out = [];
    for (let i = 0; i < arr.length; i += size) out.push(arr.slice(i, i + size));
    return out;
  }

  /**
   * Fetch live DexScreener pair data for a list of Solana mints (batches of 30).
   * Matches strictly by baseToken.address === mint, preferring matching pool address
   * when provided, otherwise picking the highest-liquidity Solana pair.
   */
  async function fetchDexScreenerByMints(mints, preferredPoolsByMint = new Map()) {
    const results = new Map();
    const unique = [...new Set(mints.filter(Boolean))];
    for (const batch of chunk(unique, 30)) {
      const pairs = await fetchJson(DS_TOKENS + batch.join(","), 12000);
      if (!Array.isArray(pairs)) continue;
      const byMint = new Map();
      for (const p of pairs) {
        if (p?.chainId !== "solana") continue;
        const baseAddr = p?.baseToken?.address;
        if (!baseAddr) continue;
        if (!byMint.has(baseAddr)) byMint.set(baseAddr, []);
        byMint.get(baseAddr).push(p);
      }
      for (const [mint, list] of byMint.entries()) {
        const prefPool = preferredPoolsByMint.get(mint);
        let best = prefPool ? list.find((p) => p.pairAddress === prefPool) : null;
        if (!best) {
          best = list.slice().sort((a, b) => (b?.liquidity?.usd || 0) - (a?.liquidity?.usd || 0))[0];
        }
        if (!best) continue;
        const buys = best?.txns?.m5?.buys ?? best?.txns?.h1?.buys ?? 0;
        const sells = best?.txns?.m5?.sells ?? best?.txns?.h1?.sells ?? 0;
        results.set(mint, {
          priceUsd: best.priceUsd != null ? +best.priceUsd : null,
          priceSol: best.priceNative != null ? +best.priceNative : null,
          m5: best?.priceChange?.m5 ?? null,
          h1: best?.priceChange?.h1 ?? null,
          h24: best?.priceChange?.h24 ?? null,
          buys: +buys || 0,
          sells: +sells || 0,
          vol24h: best?.volume?.h24 ?? null,
          liqUsd: best?.liquidity?.usd ?? null,
          pairAddr: best.pairAddress || null,
          src: "DexScreener",
          at: Date.now(),
        });
      }
    }
    return results;
  }

  /**
   * Fallback for Scorecard misses: GeckoTerminal /tokens/multi/{mints} (batches of 30).
   */
  async function fetchGeckoTokensByMints(mints) {
    const results = new Map();
    const unique = [...new Set(mints.filter(Boolean))];
    for (const batch of chunk(unique, 30)) {
      try {
        const j = await fetchJson(GT_BASE + "/tokens/multi/" + batch.join(","), 12000);
        for (const d of j?.data || []) {
          const a = d?.attributes || {};
          const addr = a.address;
          if (!addr) continue;
          const usd = a.price_usd != null ? +a.price_usd : null;
          const liq = a.total_reserve_in_usd != null ? +a.total_reserve_in_usd : null;
          if (usd && usd > 0) {
            results.set(addr, {
              priceUsd: usd,
              priceSol: null,
              liqUsd: liq,
              src: "GeckoTerminal",
              at: Date.now(),
            });
          }
        }
      } catch {
        // polite fallback: ignore GT errors on misses
      }
    }
    return results;
  }

  /* ============ SPARKLINE & PRESSURE SVG ============ */
  function seedSparkPoints(m) {
    if (!m || m.priceUsd == null) return [];
    const p = m.priceUsd;
    const pts = [];
    if (m.h24 != null && !isNaN(m.h24)) pts.push(p / (1 + m.h24 / 100));
    if (m.h1 != null && !isNaN(m.h1)) pts.push(p / (1 + m.h1 / 100));
    if (m.m5 != null && !isNaN(m.m5)) pts.push(p / (1 + m.m5 / 100));
    pts.push(p);
    return pts.filter((x) => isFinite(x) && x > 0);
  }

  function sparkHtml(m) {
    const pts = (m?.history && m.history.length >= 2) ? m.history : seedSparkPoints(m);
    if (!pts || pts.length < 2) return '<span class="spark-empty">–</span>';
    const min = Math.min(...pts), max = Math.max(...pts);
    const span = max - min || max * 0.01 || 1;
    const w = 88, h = 24, pad = 2;
    const coords = pts.map((v, i) => {
      const x = pad + (i / (pts.length - 1)) * (w - 2 * pad);
      const y = h - pad - ((v - min) / span) * (h - 2 * pad);
      return x.toFixed(1) + "," + y.toFixed(1);
    }).join(" ");
    const dir = pts[pts.length - 1] > pts[0] * 1.0005 ? "up" : pts[pts.length - 1] < pts[0] * 0.9995 ? "down" : "flat";
    return `<svg class="spark ${dir}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline class="ln" points="${coords}"/></svg>`;
  }

  function pressureHtml(m) {
    if (!m) return '<div class="press is-empty"><div class="press-bar"></div><span class="press-lbl">–</span></div>';
    const b = m.buys || 0, s = m.sells || 0, tot = b + s;
    if (tot === 0) return '<div class="press is-empty"><div class="press-bar"></div><span class="press-lbl">0/0</span></div>';
    const bp = Math.round((b / tot) * 100), sp = 100 - bp;
    return `<div class="press"><div class="press-bar" role="img" aria-label="Buys ${bp}%, sells ${sp}%"><i class="b" style="width:${bp}%"></i><i class="s" style="width:${sp}%"></i></div><span class="press-lbl">${b}/${s}</span></div>`;
  }

  /* ============ LIVE MARKET PULSE ============ */
  function setPulse(state, meta) {
    const p = $("#pulse");
    if (!p) return;
    p.dataset.state = state;
    $("#pulse-label").textContent = state.toUpperCase();
    if (meta !== undefined) $("#pulse-meta").textContent = meta;
  }

  function refreshPulseUi() {
    if (!State.pollingEnabled) {
      setPulse("snapshot", "live paused");
      return;
    }
    const age = State.lastPollOk ? (Date.now() - State.lastPollOk) / 1000 : Infinity;
    const st = !navigator.onLine || age > 180 ? "offline" : State.pollFails ? "degraded" : age <= 45 ? "live" : "syncing";
    const ts = State.lastPollOk ? "tick " + new Date(State.lastPollOk).toLocaleTimeString("en-US", { hour12: false }) : "market –";
    setPulse(st, ts);
  }

  async function pollLiveMarket(force = false) {
    if (!State.snap) return;
    if (!force && (!State.pollingEnabled || document.hidden)) return;
    const tokens = State.snap.tokens || [];
    if (!tokens.length) return;
    const refreshBtn = $("#pulse-refresh");
    if (refreshBtn) refreshBtn.classList.add("is-spinning");
    if (!State.lastPollOk) setPulse("syncing", "fetching…");

    const mints = tokens.map((t) => t.mint).filter(Boolean);
    const prefPools = new Map(tokens.filter((t) => t.mint && t.pool).map((t) => [t.mint, t.pool]));
    try {
      const fresh = await fetchDexScreenerByMints(mints, prefPools);
      for (const [mint, data] of fresh.entries()) {
        const prev = State.marketByMint.get(mint);
        const hist = prev?.history ? prev.history.slice(-24) : seedSparkPoints(data);
        if (data.priceUsd != null && (!hist.length || hist[hist.length - 1] !== data.priceUsd)) {
          hist.push(data.priceUsd);
        }
        State.marketByMint.set(mint, { ...data, prevUsd: prev?.priceUsd ?? null, history: hist });
      }
      State.lastPollOk = Date.now();
      State.pollFails = 0;
      applyLiveMarketToTable();
      if (State.drawerPlan) updateDrawerLiveMove();
    } catch {
      State.pollFails++;
    } finally {
      if (refreshBtn) refreshBtn.classList.remove("is-spinning");
      refreshPulseUi();
    }
  }

  function applyLiveMarketToTable() {
    $$("#tok-table tbody tr[data-mint]").forEach((tr) => {
      const mint = tr.dataset.mint;
      const m = State.marketByMint.get(mint);
      if (!m) return;
      const pxEl = tr.querySelector("[data-px]");
      if (pxEl && m.priceUsd != null) {
        const prev = pxEl.dataset.v !== undefined ? +pxEl.dataset.v : null;
        pxEl.textContent = fmtPx(m.priceUsd);
        pxEl.dataset.v = String(m.priceUsd);
        if (prev !== null && m.priceUsd !== prev) flashEl(pxEl, m.priceUsd > prev ? "up" : "down");
      }
      for (const k of ["m5", "h1", "h24"]) {
        const el = tr.querySelector(`[data-perf="${k}"]`);
        if (el) {
          el.className = "pill-perf " + perfClass(m[k]);
          el.textContent = fmtPct(m[k]);
        }
      }
      const sp = tr.querySelector("[data-spark]");
      if (sp) sp.innerHTML = sparkHtml(m);
      const pr = tr.querySelector("[data-press]");
      if (pr) pr.innerHTML = pressureHtml(m);
      const lq = tr.querySelector("[data-liq]");
      if (lq && m.liqUsd != null) lq.textContent = fmtUsd(m.liqUsd);
    });
  }

  /* ============ DESK RENDERING ============ */
  function renderHeader() {
    const D = State.snap;
    $("#m-snap").textContent = D.snapshot_et || "–";
    $("#m-desk").textContent = D.paused ? "PAUSED" : (D.desk_state || "running").toUpperCase();
    $("#m-journal").textContent = `${D.events || 0} ev · ${D.chain_ok ? "chain ok" : "CHECK"}`;
    $("#foot-snap").textContent = `Snapshot ${D.snapshot_et || "–"} · RPC: ${D.rpc_provider || "public"}`;
    updateFreshness();
  }

  function updateFreshness() {
    const D = State.snap;
    if (!D || !D.generated_at) return;
    const ageS = Math.max(0, Date.now() / 1000 - D.generated_at);
    $("#m-age").textContent = fmtAge(ageS) + " ago";
    const box = $("#freshness"), st = $("#fresh-state"), txt = $("#fresh-text");
    box.hidden = false;
    if (ageS > STALE_AFTER_S) {
      box.className = "freshness is-stale";
      st.textContent = "STALE DATA";
      txt.textContent = `Desk snapshot is ${fmtAge(ageS)} old (threshold 90m). Live prices still poll DexScreener, but desk research has not refreshed.`;
    } else {
      box.className = "freshness is-fresh";
      st.textContent = "CURRENT";
      txt.textContent = `Snapshot ${D.snapshot_et} (${fmtAge(ageS)} ago)${D.run_scope ? " · " + D.run_scope : ""}.`;
    }
  }

  function renderStatus() {
    const D = State.snap;
    const states = D.states || {};
    const vetoed = states.VETOED || 0;
    const active = (D.candidates?.active || []).length;
    const kpis = [
      { k: "Signals", v: String((D.signals || []).length), s: `${D.pending_count || 0} pending` },
      { k: "Researched", v: String((D.tokens || []).length), s: `${vetoed} vetoed · ${active} active` },
      { k: "Open plans", v: D.open_plans || "0/1", s: "watch-only previews" },
      { k: "Exposure", v: D.exposure || "0 SOL", s: "execution locked" },
      { k: "Loss today", v: D.loss || "0.0 SOL", s: "paper / locked" },
      { k: "Settings", v: `${D.confirmed || 0}/${D.total || 14}`, s: "confirmed by operator" },
    ];
    $("#kpis").innerHTML = kpis.map((x) => `<div class="kpi"><div class="k">${esc(x.k)}</div><div class="v mono">${esc(x.v)}</div><div class="s">${esc(x.s)}</div></div>`).join("");

    const feeds = (D.feeds || []).map((f) => {
      const ok = f.age_s !== null && f.age_s <= (D.feed_max_age_seconds || 120);
      const cls = f.age_s === null ? "bad" : ok ? "ok" : "warn";
      return `<span class="feed"><i class="dot ${cls}"></i><span>${esc(f.name)}</span><span class="sub">${esc(f.last_et)}</span></span>`;
    });
    feeds.push(`<span class="feed"><i class="dot ${D.rpc_provider === "custom" ? "ok" : "warn"}"></i><span>RPC</span><span class="sub">${D.rpc_provider === "custom" ? "custom (Helius/RPC)" : "public (429 rate-limited)"}</span></span>`);
    $("#feeds").innerHTML = feeds.join("");
  }

  function renderTape() {
    const sigs = (State.snap?.signals || []).slice(0, 30);
    if (!sigs.length) { $("#tape-track").innerHTML = '<span class="tape-item">No signals in snapshot</span>'; return; }
    const html = sigs.map((s) => `<span class="tape-item"><b>${esc(s.sym || "?")}</b><span>${esc(s.venue || "")}</span><span class="t-res">${fmtUsd(s.reserve)}</span><span>${s.age != null ? s.age + "m" : ""}</span>${s.researched ? '<span class="pill s-REVIEWED">RES</span>' : ""}</span>`).join("");
    $("#tape-track").innerHTML = html + html;
  }

  function getFilteredTokens() {
    const tokens = State.snap?.tokens || [];
    return tokens.filter((t) => {
      if (State.watchOnly && !State.watchlist.has(t.mint)) return false;
      if (State.tokFilter === "all") return true;
      if (State.tokFilter === "active") return !["VETOED", "REJECTED", "EXPIRED", "CONFIRMED"].includes(t.state);
      return t.state === State.tokFilter;
    });
  }

  function renderTokens() {
    const rows = getFilteredTokens();
    State.visibleTokens = rows;
    if (State.activeIdx >= rows.length) State.activeIdx = rows.length - 1;
    $("#tok-count").textContent = `${rows.length} of ${(State.snap?.tokens || []).length}`;
    const tb = $("#tok-table tbody");
    if (!rows.length) {
      const msg = State.watchOnly
        ? "No watched tokens in this snapshot. Press W or S on any row to star it."
        : "No tokens match this filter.";
      tb.innerHTML = `<tr><td colspan="14" class="empty">${esc(msg)}</td></tr>`;
      return;
    }
    tb.innerHTML = rows.map((t, idx) => {
      const m = State.marketByMint.get(t.mint);
      const starred = State.watchlist.has(t.mint);
      const activeCls = idx === State.activeIdx ? " is-active" : "";
      const px = m?.priceUsd != null ? fmtPx(m.priceUsd) : "–";
      const liq = m?.liqUsd != null ? fmtUsd(m.liqUsd) : fmtUsd(t.res);
      return `<tr class="tok-row${activeCls}" data-idx="${idx}" data-plan="${esc(t.plan)}" data-mint="${esc(t.mint)}" data-pool="${esc(t.pool || "")}">
        <td class="c-star"><button type="button" class="star" data-star="${esc(t.mint)}" aria-pressed="${starred}" aria-label="Toggle watchlist for ${esc(t.sym)}">★</button></td>
        <td class="c-tok"><div class="tok-cell"><span class="tok-sym">${esc(t.sym || "?")} <span class="sub mono">${esc(t.plan)}</span></span><span class="tok-meta">${esc(short(t.mint))} · ${esc(t.venue || "?")}</span></div></td>
        <td class="c-verdict">${pill(t.state)} <span class="sub mono">${t.nchk ? t.npass + "/" + t.nchk : "–"}</span></td>
        <td class="num c-px"><span class="tick mono" data-px${m?.priceUsd != null ? ' data-v="' + m.priceUsd + '"' : ""}>${px}</span></td>
        <td class="num c-perf-wrap"><span class="pill-perf ${perfClass(m?.m5)}" data-perf="m5">${fmtPct(m?.m5)}</span></td>
        <td class="num c-hide-m"><span class="pill-perf ${perfClass(m?.h1)}" data-perf="h1">${fmtPct(m?.h1)}</span></td>
        <td class="num c-hide-m"><span class="pill-perf ${perfClass(m?.h24)}" data-perf="h24">${fmtPct(m?.h24)}</span></td>
        <td class="c-spark" data-spark>${sparkHtml(m)}</td>
        <td class="c-press" data-press>${pressureHtml(m)}</td>
        <td class="num mono c-hide-m" data-liq>${liq}</td>
        <td class="num mono c-hide-m">${t.dq != null ? t.dq.toFixed(1) + " SOL" : "–"}</td>
        <td class="num mono c-hide-m">${t.gap != null ? t.gap.toFixed(1) + "%" : "–"}</td>
        <td class="c-hide-m mono sub">${esc(t.holder || "–")}</td>
        <td class="c-hide-m">${linksHtml(t.mint, t.pool)}</td>
      </tr>`;
    }).join("");
  }

  function renderCandidatesAndPlans() {
    const D = State.snap;
    const activeIds = D.candidates?.active || [];
    const recentIds = D.candidates?.recent_closed || [];
    $("#cand-count").textContent = `${activeIds.length} active`;
    const byPlan = Object.fromEntries((D.plans || []).map((p) => [p.plan, p]));

    const candList = activeIds.length ? activeIds : recentIds;
    if (!candList.length) {
      $("#candidates").innerHTML = '<p class="empty">No active candidates in this snapshot.</p>';
    } else {
      $("#candidates").innerHTML = (!activeIds.length ? '<p class="sub" style="margin:0 0 8px">No active candidates; showing recent closed plans:</p>' : "") +
        '<div class="card-list">' + candList.map((id) => {
          const p = byPlan[id];
          if (!p) return "";
          return `<div class="card-item" data-open-plan="${esc(p.plan)}">
            <div class="card-top"><b>${esc(p.sym || "?")}</b><span class="mono sub">${esc(p.plan)}</span>${pill(p.state)}<span class="sub mono" style="margin-left:auto">${esc(p.upd || "")}</span></div>
            <p class="card-note">${esc(p.note || "Click to inspect in War Room")}</p>
          </div>`;
        }).join("") + "</div>";
    }

    const plans = D.plans || [];
    if (!plans.length) {
      $("#plans").innerHTML = '<p class="empty">No plans recorded.</p>';
    } else {
      $("#plans").innerHTML = '<div class="card-list">' + plans.slice(0, 6).map((p) => `<div class="card-item" data-open-plan="${esc(p.plan)}">
        <div class="card-top"><b>${esc(p.sym || "?")}</b><span class="mono sub">${esc(p.plan)}</span>${pill(p.state)}${p.size ? `<span class="mono sub">size ${esc(p.size)}</span>` : ""}</div>
        ${p.preview ? `<pre class="preview-box">${esc(p.preview)}</pre>` : `<p class="card-note">${esc(p.note || "No sized preview (vetoed or under review)")}</p>`}
      </div>`).join("") + "</div>";
    }
  }

  function renderTimeline() {
    const D = State.snap;
    const rc = D.role_counts || {};
    const roles = ["all", ...SIX_ROLES];
    $("#role-filter").innerHTML = roles.map((r) => {
      const cnt = r === "all" ? (D.timeline || []).length : (rc[r] || 0);
      return `<button type="button" data-role="${esc(r)}" class="${State.roleFilter === r ? "on" : ""}">${esc(r === "all" ? "All" : r)} (${cnt})</button>`;
    }).join("");

    const items = (D.timeline || []).filter((x) => State.roleFilter === "all" || x.role === State.roleFilter);
    $("#tl-count").textContent = `${Math.min(State.tlLimit, items.length)} of ${items.length}`;
    $("#timeline").innerHTML = items.slice(0, State.tlLimit).map((x) => {
      const rCls = "r-" + String(x.role || "").replace(/\s+/g, "");
      const planBtn = x.plan ? `<button type="button" class="btn-quiet btn-sm" data-open-plan="${esc(x.plan)}" style="margin-left:6px">${esc(x.plan)}</button>` : "";
      return `<li><span class="mono sub">${esc(x.t || "")}</span><span class="role ${esc(rCls)}">${esc(x.role || "")}</span><span>${esc(x.text || "")}${planBtn}</span></li>`;
    }).join("");
    $("#tl-more").hidden = items.length <= State.tlLimit;
  }

  function renderSettings() {
    const sets = State.snap?.settings || [];
    $("#set-count").textContent = `${State.snap?.confirmed || 0}/${sets.length} confirmed`;
    $("#settings tbody").innerHTML = sets.map((s) => `<tr>
      <td class="mono">${esc(s.key)}</td>
      <td class="mono">${esc(s.value)}</td>
      <td>${s.confirmed ? pill("CONFIRMED", "CONFIRMED") : pill("EXPIRED", "PLACEHOLDER")}</td>
    </tr>`).join("");
  }

  /* ============ TOKEN WAR ROOM DRAWER ============ */
  function getTokenByPlan(planId) {
    return (State.snap?.tokens || []).find((t) => t.plan === planId) ||
           (State.ledger?.entries || []).find((e) => e.plan_id === planId) || null;
  }

  function destroyChart() {
    if (State.chartRO) { State.chartRO.disconnect(); State.chartRO = null; }
    if (State.chart) { try { State.chart.remove(); } catch {} State.chart = null; State.candleSeries = null; }
  }

  function openWarRoom(planId) {
    const tok = getTokenByPlan(planId);
    if (!tok) return;
    const rev = State.snap?.reviews?.[planId] || null;
    const mint = tok.mint;
    const pool = tok.pool;
    const sym = tok.sym || "?";
    const state = tok.state || tok.verdict || "UNKNOWN";

    State.drawerPlan = planId;
    $("#wr-title").textContent = sym;
    $("#wr-sub").textContent = `${planId} · ${tok.venue || "?"} · ${short(mint, 6)}`;
    $("#wr-state").className = "pill s-" + state;
    $("#wr-state").textContent = state;
    $("#wr-star").setAttribute("aria-pressed", String(State.watchlist.has(mint)));
    $("#wr-star").dataset.mint = mint;
    $("#wr-links").innerHTML = linksHtml(mint, pool);

    updateDrawerLiveMove();
    renderDrawerChecks(tok, rev);
    renderDrawerHolders(tok, rev);
    renderDrawerTimeline(tok, rev);
    renderDrawerThesis(tok, rev);

    const bd = $("#wr-backdrop"), dr = $("#warroom");
    bd.hidden = false; dr.hidden = false;
    document.body.classList.add("drawer-open");
    requestAnimationFrame(() => {
      bd.classList.add("is-open");
      dr.classList.add("is-open");
      $("#wr-close").focus();
    });
    if (location.hash !== "#war/" + planId) {
      history.replaceState(null, "", "#war/" + encodeURIComponent(planId));
    }

    loadWarRoomChart(pool, mint, State.drawerTf);
  }

  function closeWarRoom() {
    if (!State.drawerPlan) return;
    State.drawerPlan = null;
    destroyChart();
    const bd = $("#wr-backdrop"), dr = $("#warroom");
    bd.classList.remove("is-open");
    dr.classList.remove("is-open");
    document.body.classList.remove("drawer-open");
    setTimeout(() => {
      if (!State.drawerPlan) { bd.hidden = true; dr.hidden = true; }
    }, 240);
    if (location.hash.startsWith("#war/")) {
      history.replaceState(null, "", State.view === "veto" ? "#veto" : "#desk");
    }
  }

  function updateDrawerLiveMove() {
    const planId = State.drawerPlan;
    if (!planId) return;
    const tok = getTokenByPlan(planId);
    const rev = State.snap?.reviews?.[planId] || null;
    if (!tok) return;

    const decSol = rev?.decision_price_sol ?? rev?.metrics?.route_price_quote_per_token ?? tok.decision_price_sol ?? null;
    const decTimeStr = rev?.decision_time || tok.decision_time || null;
    const decTs = decTimeStr ? Date.parse(decTimeStr) / 1000 : (rev?.upd_ts || null);
    const live = State.marketByMint.get(tok.mint);
    const liveSol = live?.priceSol ?? null;
    const outlier = decSol != null && (decSol > 5 || decSol <= 0);

    $("#wr-move-meta").textContent = `decision ${tok.upd || decTimeStr || "–"} · ${tok.state || tok.verdict}`;
    $("#wr-move-elapsed").textContent = decTs ? "+" + fmtAge(Date.now() / 1000 - decTs) : "";
    $("#wr-move-from").textContent = decSol != null ? fmtSol(decSol) : "–";
    $("#wr-move-from-sub").textContent = outlier ? "flagged outlier quote (>5 SOL)" : "Jupiter route price at review";
    $("#wr-move-to").textContent = liveSol != null ? fmtSol(liveSol) : (live?.priceUsd != null ? fmtPx(live.priceUsd) : "–");
    $("#wr-move-src").textContent = live ? `${live.src} · ${fmtAge((Date.now() - live.at) / 1000)} ago` : "waiting for live feed…";

    const box = $("#wr-move"), deltaEl = $("#wr-move-delta"), readEl = $("#wr-move-read");
    if (outlier) {
      box.dataset.dir = "flat";
      deltaEl.textContent = "OUTLIER";
      readEl.textContent = "Decision-time quote exceeded 5 SOL/token (corrupt quote); excluded from return math.";
    } else if (decSol && liveSol && liveSol > 0) {
      const pct = ((liveSol / decSol) - 1) * 100;
      box.dataset.dir = pct > 0.5 ? "up" : pct < -0.5 ? "down" : "flat";
      deltaEl.textContent = fmtPct(pct);
      if ((tok.state || tok.verdict) === "VETOED") {
        readEl.textContent = pct <= -50
          ? `Vetoed token fell ${Math.abs(pct).toFixed(1)}% since veto — veto saved.`
          : pct >= 100
            ? `Vetoed token rose ${fmtPct(pct)} since veto — missed runner.`
            : `Vetoed token moved ${fmtPct(pct)} since veto (within neutral band).`;
      } else {
        readEl.textContent = `Live move ${fmtPct(pct)} since last update.`;
      }
    } else {
      box.dataset.dir = "flat";
      deltaEl.textContent = "–";
      readEl.textContent = !decSol ? "Decision price not recorded." : "Live SOL price unavailable (token may be dead/unlisted).";
    }
  }

  /**
   * Filter outlier wicks from GeckoTerminal OHLCV candles and cross-check vs DexScreener spot.
   */
  function cleanOhlcvCandles(rawList, spotUsd) {
    if (!Array.isArray(rawList) || !rawList.length) return { candles: [], filtered: 0, divergencePct: null };
    // GT returns [ts, o, h, l, c, v] newest first
    const sorted = rawList
      .map((r) => ({ time: Math.floor(+r[0]), open: +r[1], high: +r[2], low: +r[3], close: +r[4] }))
      .filter((c) => c.time > 0 && c.open > 0 && c.close > 0 && isFinite(c.high) && isFinite(c.low))
      .sort((a, b) => a.time - b.time);

    // Deduplicate timestamps
    const dedup = [];
    for (const c of sorted) {
      if (!dedup.length || dedup[dedup.length - 1].time !== c.time) dedup.push(c);
    }
    const medClose = median(dedup.map((c) => c.close)) || spotUsd || 0;
    let filtered = 0;
    const cleaned = [];
    for (const c of dedup) {
      if (medClose > 0 && (c.close > medClose * 20 || c.close < medClose / 20)) {
        filtered++;
        continue;
      }
      const bodyMax = Math.max(c.open, c.close);
      const bodyMin = Math.min(c.open, c.close);
      let high = c.high, low = c.low;
      if (high > bodyMax * 2.5) { high = bodyMax * 1.15; filtered++; }
      if (low < bodyMin / 2.5) { low = bodyMin * 0.85; filtered++; }
      cleaned.push({ time: c.time, open: c.open, high, low, close: c.close });
    }
    let divergencePct = null;
    if (cleaned.length && spotUsd && spotUsd > 0) {
      const lastClose = cleaned[cleaned.length - 1].close;
      divergencePct = Math.abs(lastClose - spotUsd) / spotUsd * 100;
    }
    return { candles: cleaned, filtered, divergencePct };
  }

  async function loadWarRoomChart(pool, mint, tfMin) {
    destroyChart();
    const stateEl = $("#wr-chart-state"), badgeEl = $("#wr-xcheck-badge");
    badgeEl.hidden = true;
    stateEl.hidden = false;
    if (!pool) {
      stateEl.textContent = "No pool address recorded for OHLCV chart.";
      return;
    }
    stateEl.textContent = `Loading ${tfMin}m pool candles from GeckoTerminal…`;
    try {
      const url = `${GT_BASE}/pools/${encodeURIComponent(pool)}/ohlcv/minute?aggregate=${tfMin}&limit=100`;
      const j = await fetchJson(url, 12000);
      if (State.drawerPlan === null) return;
      const list = j?.data?.attributes?.ohlcv_list || [];
      const spotUsd = State.marketByMint.get(mint)?.priceUsd ?? null;
      const { candles, filtered, divergencePct } = cleanOhlcvCandles(list, spotUsd);
      if (!candles.length) {
        stateEl.textContent = "No candle data available for this pool (may be newly created or inactive).";
        return;
      }
      if (divergencePct !== null && divergencePct > 15) {
        badgeEl.hidden = false;
        badgeEl.textContent = `GT vs DEX Δ ${divergencePct.toFixed(0)}%`;
      } else if (filtered > 0) {
        badgeEl.hidden = false;
        badgeEl.textContent = `${filtered} outlier wick${filtered === 1 ? "" : "s"} filtered`;
      }

      if (typeof window.LightweightCharts === "undefined") {
        stateEl.textContent = "Chart library loading…";
        return;
      }
      stateEl.hidden = true;
      const container = $("#wr-chart");
      container.innerHTML = "";
      const chart = window.LightweightCharts.createChart(container, {
        width: container.clientWidth || 640,
        height: 280,
        layout: {
          background: { color: "#07080b" },
          textColor: "#8b909b",
          attributionLogo: true,
        },
        grid: {
          vertLines: { color: "rgba(255,255,255,0.05)" },
          horzLines: { color: "rgba(255,255,255,0.05)" },
        },
        rightPriceScale: { borderColor: "rgba(255,255,255,0.1)" },
        timeScale: { borderColor: "rgba(255,255,255,0.1)", timeVisible: true, secondsVisible: false },
      });
      const series = chart.addSeries(window.LightweightCharts.CandlestickSeries, {
        upColor: "#3ddc97",
        downColor: "#ff5d6c",
        borderUpColor: "#3ddc97",
        borderDownColor: "#ff5d6c",
        wickUpColor: "#3ddc97",
        wickDownColor: "#ff5d6c",
        priceFormat: { type: "price", precision: 8, minMove: 0.00000001 },
      });
      series.setData(candles);
      chart.timeScale().fitContent();

      State.chart = chart;
      State.candleSeries = series;
      if (typeof ResizeObserver !== "undefined") {
        State.chartRO = new ResizeObserver(() => {
          if (State.chart && container.clientWidth > 0) {
            State.chart.applyOptions({ width: container.clientWidth });
          }
        });
        State.chartRO.observe(container);
      }
    } catch (e) {
      stateEl.hidden = false;
      stateEl.textContent = e?.status === 429
        ? "GeckoTerminal OHLCV rate-limited (HTTP 429). Try again in a moment."
        : "Pool OHLCV unavailable (" + (e?.message || "network error") + ").";
    }
  }

  function renderDrawerChecks(tok, rev) {
    const checks = rev?.checks || [];
    const byName = Object.fromEntries(checks.map((c) => [c.check, c]));
    const passCount = checks.filter((c) => c.status === "pass").length;
    const failCount = checks.filter((c) => c.status === "fail").length;
    $("#wr-chk-sum").textContent = checks.length ? `${passCount}/${checks.length} pass · ${failCount} fail` : "not run yet";

    const detailEl = $("#wr-chk-detail");
    detailEl.hidden = true;
    detailEl.innerHTML = "";

    const strip = $("#wr-checks");
    strip.innerHTML = CHECK_ORDER.map((name) => {
      const c = byName[name];
      const cls = !c ? "is-pending" : c.status === "pass" ? "is-pass" : c.status === "fail" ? "is-fail" : "is-warn";
      const label = name.replace(/_/g, " ");
      return `<button type="button" class="chk ${cls}" data-chk="${esc(name)}" aria-expanded="false"><span class="chk-name">${esc(label)}</span><span class="chk-i"></span></button>`;
    }).join("");

    strip.onclick = (ev) => {
      const btn = ev.target.closest("[data-chk]");
      if (!btn) return;
      const name = btn.dataset.chk;
      const c = byName[name];
      $$(".chk", strip).forEach((b) => b.setAttribute("aria-expanded", String(b === btn)));
      detailEl.hidden = false;
      if (!c) {
        detailEl.innerHTML = `<strong class="mono">${esc(name)}</strong>: not run on this plan.`;
      } else {
        detailEl.innerHTML = `<strong class="mono">${esc(name)}</strong> (${esc(c.status)}): ${esc(c.detail || "")}${c.remedy ? `<span class="rem">Remedy: ${esc(c.remedy)}</span>` : ""}`;
      }
    };
  }

  function holderRingSvg(segs, centerText) {
    const r = 48, C = 2 * Math.PI * r;
    let offset = 0;
    const circles = segs.filter((s) => s.pct > 0).map((s) => {
      const len = (Math.min(100, s.pct) / 100) * C;
      const el = `<circle cx="60" cy="60" r="${r}" class="${s.cls}" stroke-dasharray="${len.toFixed(1)} ${C.toFixed(1)}" stroke-dashoffset="${(-offset).toFixed(1)}"/>`;
      offset += len;
      return el;
    }).join("");
    return `<div class="ring"><svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="${r}" class="ring-track"/>${circles}</svg><span class="ring-c mono">${esc(centerText)}</span></div>`;
  }

  function renderDrawerHolders(tok, rev) {
    const h = rev?.holders || tok.holders || null;
    const box = $("#wr-holders"), meta = $("#wr-hold-meta");
    meta.textContent = State.snap?.snapshot_et ? "as of " + State.snap.snapshot_et : "";

    let state = "unavailable";
    if (h?.status === "ok") state = (h.top_holders?.length ? "ok" : "summary");
    else if (h?.status === "rate_limited" || String(tok.holder || "").includes("429")) state = "rate-limited";
    else if (!tok.nchk) state = "not-run";

    if (state === "ok" || state === "summary") {
      const top1 = h.top1_pct ?? 0;
      const top10 = h.top10_pct ?? top1;
      const next9 = Math.max(0, top10 - top1);
      const rest = Math.max(0, 100 - top10);
      const segs = [
        { cls: "seg-top", pct: top1, color: "#e8c27a", label: "Top #1 holder" },
        { cls: "seg-lp", pct: next9, color: "#6fb3e8", label: "Holders #2–#10" },
        { cls: "seg-rest", pct: rest, color: "#3a4150", label: "Remaining supply" },
      ];
      const topList = (h.top_holders || []).slice(0, 5).map((x) => `<li><i style="background:#e8c27a"></i><span class="mono">${esc(x.account_short)}</span><b>${x.pct}%</b></li>`).join("");
      box.innerHTML = `<div class="holders">${holderRingSvg(segs, top10.toFixed(0) + "%")}<ul class="legend">${segs.map((s) => `<li><i style="background:${s.color}"></i><span>${esc(s.label)}</span><b>${s.pct.toFixed(1)}%</b></li>`).join("")}${topList}</ul></div>`;
      return;
    }

    const is429 = state === "rate-limited";
    const badge = is429 ? "HOLDER DATA UNAVAILABLE · RPC RATE-LIMITED" : (state === "not-run" ? "HOLDER CHECK NOT RUN YET" : "HOLDER DATA UNAVAILABLE");
    const desc = is429
      ? "The public Solana RPC rate-limited the holder lookup (HTTP 429) when this snapshot was built. Add a free Helius SOLANA_RPC_URL secret to GitHub Actions to unlock live holder rings."
      : "Holder concentration was not established for this plan.";
    box.innerHTML = `<div class="holders is-degraded" role="status">
      <div class="ring ring-empty" aria-hidden="true"><svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="48" class="ring-track"/></svg><span class="ring-c mono">–</span></div>
      <div class="hd-msg">
        <span class="hd-badge">${esc(badge)}</span>
        <p>${esc(desc)}</p>
        <button type="button" class="btn-quiet" id="hd-retry">Check for a newer snapshot</button>
      </div>
    </div>`;
    const retry = $("#hd-retry");
    if (retry) retry.onclick = () => loadSnapshot(true);
  }

  function renderDrawerTimeline(tok, rev) {
    $("#wr-plan-meta").textContent = rev?.created ? "created " + rev.created + " ET" : "";
    const hist = rev?.history || [];
    const byRole = new Map();
    for (const h of hist) byRole.set(h.role, h);

    $("#wr-conv").innerHTML = SIX_ROLES.map((role) => {
      const h = byRole.get(role);
      const rCls = "r-" + role.replace(/\s+/g, "");
      if (!h) {
        return `<li class="cv is-skip"><span class="cv-node"></span><div class="cv-b"><div class="cv-l"><span class="role ${rCls}">${esc(role)}</span><span class="cv-skip">not reached</span></div></div></li>`;
      }
      const m = String(h.text || "").match(/->\s*([A-Z_]+)/);
      const st = m ? m[1] : "";
      const isVeto = st === "VETOED" || st === "REJECTED";
      const dotColor = isVeto ? "var(--down)" : (ROLE_COLORS[role] || "var(--neutral)");
      const extra = role === "Challenger" && tok.nchk ? `<span class="sub mono">${tok.npass}/${tok.nchk}</span>` : "";
      return `<li class="cv ${isVeto ? "is-veto" : "is-done"}"><span class="cv-node" style="background:${dotColor}"></span><div class="cv-b">
        <div class="cv-l"><span class="role ${rCls}">${esc(role)}</span>${st ? pill(st) : ""}${extra}<time class="mono">${esc(h.t || "")}</time></div>
        <p>${esc(h.text || "")}</p>
      </div></li>`;
    }).join("");
  }

  function renderDrawerThesis(tok, rev) {
    const box = $("#wr-thesis");
    if (!rev) {
      box.innerHTML = '<p class="empty">Historical ledger record (detailed thesis is only in the snapshot where it was reviewed).</p>';
      return;
    }
    const parts = [];
    if (rev.thesis) parts.push(`<p style="margin:0 0 6px"><strong>Thesis:</strong> ${esc(rev.thesis)}</p>`);
    if (rev.invalidation) parts.push(`<p style="margin:0 0 6px" class="sub"><strong>Invalidation:</strong> ${esc(rev.invalidation)}</p>`);
    if (rev.exit_plan?.length) parts.push(`<p style="margin:0 0 6px" class="mono sub">Exit plan: ${esc(rev.exit_plan.join(" · "))}</p>`);
    if (rev.preview) parts.push(`<pre class="preview-box">${esc(rev.preview)}</pre>`);
    if (!parts.length) parts.push(`<p class="empty">${esc(rev.note || "No thesis or order preview.")}</p>`);
    box.innerHTML = parts.join("");
  }

  /* ============ VETO SCORECARD ============ */
  function loadScorecardPriceCache() {
    try {
      const c = JSON.parse(localStorage.getItem(SCORECARD_CACHE_KEY) || "null");
      if (c && c.at && (Date.now() - c.at) < SCORECARD_TTL_MS && c.prices) return c.prices;
    } catch {}
    return null;
  }

  function saveScorecardPriceCache(map) {
    try {
      const obj = {};
      for (const [k, v] of map.entries()) obj[k] = v;
      localStorage.setItem(SCORECARD_CACHE_KEY, JSON.stringify({ at: Date.now(), prices: obj }));
    } catch {}
  }

  async function loadScorecard(forceRefresh = false) {
    if (State.scorecardLoading) return;
    State.scorecardLoading = true;
    const scopeEl = $("#veto-scope"), warnEl = $("#veto-price-warn");
    warnEl.hidden = true;

    let entries = State.ledger?.entries;
    let sourceLabel = "rolling ledger";
    if (!entries || !entries.length) {
      // Fallback to snapshot tokens
      entries = (State.snap?.tokens || []).map((t) => ({
        mint: t.mint, pool: t.pool, sym: t.sym, venue: t.venue, plan_id: t.plan,
        verdict: t.state, state: t.state,
        veto_reasons: t.reasons || [],
        veto_codes: (t.reasons || []).map((r) => String(r).split(":")[0].trim()).filter(Boolean),
        decision_price_sol: t.decision_price_sol ?? State.snap?.reviews?.[t.plan]?.metrics?.route_price_quote_per_token ?? null,
        decision_liquidity_usd: t.res,
        decision_time: t.decision_time || t.upd,
        price_outlier: false,
      }));
      sourceLabel = "this snapshot";
    }

    const vetoes = entries.filter((e) => e.verdict === "VETOED" || e.state === "VETOED" || e.state === "REJECTED");
    $("#tab-veto-cnt").textContent = String(vetoes.length);

    if (!vetoes.length) {
      scopeEl.textContent = "No vetoes recorded yet.";
      $("#vkpis").innerHTML = '<p class="empty">No vetoes in this ledger.</p>';
      State.scorecardLoading = false;
      return;
    }

    const earliest = vetoes.map((e) => e.decision_time).filter(Boolean).sort()[0] || "";
    scopeEl.textContent = `${sourceLabel} · ${vetoes.length} vetoes${earliest ? " since " + earliest.slice(0, 10) : ""}`;

    const cached = !forceRefresh ? loadScorecardPriceCache() : null;
    const priceMap = new Map();
    let liveFailed = false;

    if (cached) {
      for (const [k, v] of Object.entries(cached)) priceMap.set(k, v);
    } else {
      scopeEl.textContent += " · pricing live…";
      const mints = vetoes.map((e) => e.mint).filter(Boolean);
      const prefPools = new Map(vetoes.filter((e) => e.mint && e.pool).map((e) => [e.mint, e.pool]));
      try {
        const ds = await fetchDexScreenerByMints(mints, prefPools);
        for (const [k, v] of ds.entries()) priceMap.set(k, v);
        const misses = mints.filter((m) => !priceMap.has(m));
        if (misses.length) {
          const gt = await fetchGeckoTokensByMints(misses);
          for (const [k, v] of gt.entries()) priceMap.set(k, v);
        }
        saveScorecardPriceCache(priceMap);
      } catch {
        liveFailed = true;
        warnEl.hidden = false;
      }
    }

    // Grade every vetoed token
    // Thresholds (Product Designer spec): Saved = <= -50% OR dead/unlisted; Missed runner = >= +100%
    const rows = vetoes.map((e) => {
      const live = priceMap.get(e.mint) || null;
      const decSol = e.decision_price_sol;
      const outlier = Boolean(e.price_outlier) || (decSol != null && (decSol > 5 || decSol <= 0));
      const isDead = !liveFailed && (!live || (live.priceUsd != null && live.priceUsd <= 0) || (live.liqUsd != null && live.liqUsd < 50));
      let movePct = null;
      if (!outlier && !isDead && live?.priceSol && decSol && decSol > 0) {
        movePct = ((live.priceSol / decSol) - 1) * 100;
      }
      let grade = "unpriced";
      if (outlier) grade = "outlier";
      else if (liveFailed) grade = "unpriced";
      else if (isDead) grade = "dead";
      else if (movePct !== null) {
        if (movePct <= -50) grade = "saved";
        else if (movePct >= 100) grade = "missed";
        else grade = "neutral";
      }
      const isSaved = grade === "saved" || grade === "dead";
      const isMissed = grade === "missed";
      return { ...e, live, outlier, isDead, movePct, grade, isSaved, isMissed };
    });

    State.scorecardRows = rows;
    State.scorecardLoaded = true;
    State.scorecardLoading = false;

    const outliers = rows.filter((r) => r.outlier);
    const outBadge = $("#veto-outliers");
    if (outliers.length) {
      outBadge.hidden = false;
      outBadge.textContent = `${outliers.length} excluded as price outlier${outliers.length === 1 ? "" : "s"}`;
    } else {
      outBadge.hidden = true;
    }

    scopeEl.textContent = `${sourceLabel} · ${vetoes.length} vetoes${earliest ? " since " + earliest.slice(0, 10) : ""}`;
    renderScorecardKpis(rows, liveFailed);
    renderScorecardReasons(rows, liveFailed);
    renderScorecardTable();
  }

  function renderScorecardKpis(rows, liveFailed) {
    const valid = rows.filter((r) => !r.outlier);
    const saved = valid.filter((r) => r.isSaved).length;
    const missed = valid.filter((r) => r.isMissed).length;
    const dead = valid.filter((r) => r.isDead).length;
    const saveRate = (saved + missed) > 0 ? ((saved / (saved + missed)) * 100).toFixed(0) + "%" : "–";
    const moves = valid.map((r) => r.isDead ? -100 : r.movePct).filter((x) => x !== null && !isNaN(x));
    const med = median(moves);

    const tiles = [
      { k: "Vetoes", v: String(rows.length), s: `${valid.length} scored`, cls: "" },
      { k: "Saved", v: liveFailed ? "–" : String(saved), s: "fell ≥ 50% or dead", cls: "k-saved" },
      { k: "Missed runners", v: liveFailed ? "–" : String(missed), s: "rose ≥ 100% (2×)", cls: "k-missed" },
      { k: "Save rate", v: liveFailed ? "–" : saveRate, s: "saved / (saved + missed)", cls: "k-saved" },
      { k: "Median move", v: liveFailed || med === null ? "–" : fmtPct(med), s: "post-decision return", cls: "" },
      { k: "Dead / unlisted", v: liveFailed ? "–" : String(dead), s: "unlisted or liq < $50", cls: "k-dead" },
    ];
    $("#vkpis").innerHTML = tiles.map((t) => `<div class="vkpi ${t.cls}"><div class="k">${esc(t.k)}</div><div class="v">${esc(t.v)}</div><div class="s">${esc(t.s)}</div></div>`).join("");
  }

  function renderScorecardReasons(rows, liveFailed) {
    const byCode = new Map();
    for (const r of rows) {
      if (r.outlier) continue;
      const codes = (r.veto_codes && r.veto_codes.length) ? r.veto_codes : ["unspecified"];
      for (const code of codes) {
        if (!byCode.has(code)) byCode.set(code, { code, total: 0, saved: 0, missed: 0, neutral: 0, moves: [] });
        const g = byCode.get(code);
        g.total++;
        if (r.isSaved) g.saved++;
        else if (r.isMissed) g.missed++;
        else g.neutral++;
        if (r.isDead) g.moves.push(-100);
        else if (r.movePct !== null) g.moves.push(r.movePct);
      }
    }
    const list = [...byCode.values()].sort((a, b) => b.total - a.total);
    $("#vreasons tbody").innerHTML = list.map((g, i) => {
      const sp = g.total ? (g.saved / g.total) * 100 : 0;
      const mp = g.total ? (g.missed / g.total) * 100 : 0;
      const np = Math.max(0, 100 - sp - mp);
      const med = median(g.moves);
      return `<tr>
        <td class="rank">${i + 1}</td>
        <td class="mono">${esc(g.code)}</td>
        <td class="num mono">${g.total}</td>
        <td><div class="split" role="img" aria-label="${g.saved} saved, ${g.missed} missed, ${g.neutral} neutral"><i class="sv" style="width:${sp.toFixed(1)}%"></i><i class="ms" style="width:${mp.toFixed(1)}%"></i><i class="nt" style="width:${np.toFixed(1)}%"></i></div></td>
        <td class="num mono up">${liveFailed ? "–" : g.saved}</td>
        <td class="num mono down">${liveFailed ? "–" : g.missed}</td>
        <td class="num mono">${liveFailed || med === null ? "–" : fmtPct(med)}</td>
      </tr>`;
    }).join("");
  }

  function renderScorecardTable() {
    const f = State.vetoFilter;
    const rows = State.scorecardRows.filter((r) => {
      if (f === "all") return true;
      if (f === "saved") return r.isSaved;
      if (f === "missed") return r.isMissed;
      if (f === "dead") return r.isDead;
      if (f === "neutral") return r.grade === "neutral";
      if (f === "outlier") return r.outlier;
      return true;
    });
    $("#veto-tbl-count").textContent = `${rows.length} of ${State.scorecardRows.length}`;
    const tb = $("#vledger tbody");
    if (!rows.length) {
      tb.innerHTML = '<tr><td colspan="10" class="empty">No ledger entries match this filter.</td></tr>';
      return;
    }
    const gradePill = (r) => {
      if (r.outlier) return pill("OUTLIER", "OUTLIER PRICE");
      if (r.isDead) return pill("DEAD", "DEAD / UNLISTED");
      if (r.grade === "saved") return pill("SAVED", "SAVED");
      if (r.grade === "missed") return pill("MISSED", "MISSED RUNNER");
      if (r.grade === "neutral") return pill("NEUTRAL", "NEUTRAL");
      return pill("EXPIRED", "UNPRICED");
    };
    tb.innerHTML = rows.map((r) => `<tr class="tok-row" data-open-plan="${esc(r.plan_id)}">
      <td><div class="tok-cell"><span class="tok-sym">${esc(r.sym)}</span><span class="tok-meta">${esc(short(r.mint))} · ${esc(r.venue || "?")}</span></div></td>
      <td>${pill(r.verdict)}</td>
      <td class="mono sub">${esc((r.decision_time || "").replace("T", " ").replace("Z", " UTC"))}</td>
      <td class="num mono">${fmtSol(r.decision_price_sol)}</td>
      <td class="num mono">${r.live ? (r.live.priceSol != null ? fmtSol(r.live.priceSol) : fmtPx(r.live.priceUsd)) : "–"}</td>
      <td class="num"><span class="pill-perf ${r.isDead ? "down" : perfClass(r.movePct)}">${r.outlier ? "excl." : r.isDead ? "DEAD" : fmtPct(r.movePct)}</span></td>
      <td class="num mono">${r.live?.liqUsd != null ? fmtUsd(r.live.liqUsd) : "–"}</td>
      <td>${gradePill(r)}</td>
      <td class="mono sub">${esc((r.veto_codes || []).join(", ") || "–")}</td>
      <td>${linksHtml(r.mint, r.pool)}</td>
    </tr>`).join("");
  }

  /* ============ VIEW SWITCHING & COMMAND BAR ============ */
  function setView(v, updateHash = true) {
    State.view = v === "veto" ? "veto" : "desk";
    $$(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === State.view)));
    $("#main").hidden = State.view !== "desk";
    $("#sec-veto").hidden = State.view !== "veto";
    if (updateHash) history.replaceState(null, "", State.view === "veto" ? "#veto" : "#desk");
    if (State.view === "veto" && !State.scorecardLoaded) loadScorecard(false);
  }

  function showCmdOut(txt) {
    const el = $("#cmdout");
    el.hidden = false;
    el.textContent = txt;
  }

  function runCommand(raw) {
    const cmd = String(raw || "").trim();
    if (!cmd) return;
    const [head, ...rest] = cmd.split(/\s+/);
    const up = head.toUpperCase();
    const arg = rest.join(" ").trim();
    const D = State.snap || {};

    if (up === "STATUS") {
      setView("desk");
      showCmdOut(`STATUS · ${D.snapshot_et || "–"} · WATCH-ONLY · EXECUTION LOCKED\nSignals: ${(D.signals || []).length} | Researched: ${(D.tokens || []).length} | Open plans: ${D.open_plans || "0/1"} | Exposure: ${D.exposure || "0 SOL"} | RPC: ${D.rpc_provider || "public"}`);
      $("#sec-status").scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (up === "CANDIDATES") {
      setView("desk");
      const act = D.candidates?.active || [];
      showCmdOut(`CANDIDATES · ${act.length} active: ${act.length ? act.join(", ") : "none (all plans vetoed/closed)"}`);
      $("#sec-candidates").scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (up === "SCORECARD" || up === "VETO" || up === "LEDGER") {
      setView("veto");
      showCmdOut("Opened Veto Scorecard (rolling ledger).");
    } else if (up === "REVIEW") {
      const target = arg || (D.tokens?.[0]?.plan);
      if (target && getTokenByPlan(target)) {
        openWarRoom(target);
        showCmdOut(`Opened Token War Room for ${target}.`);
      } else {
        showCmdOut(`Plan not found: ${arg || "(none)"}. Available: ${(D.tokens || []).map((t) => t.plan).join(", ")}`);
      }
    } else if (up === "HISTORY") {
      setView("desk");
      showCmdOut(`HISTORY · ${(D.timeline || []).length} events in snapshot; ${(D.history || []).length} refresh snapshots recorded.`);
      $("#sec-history").scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (up === "PAUSE") {
      showCmdOut("PAUSE is a CLI operator command on the desk host (./desk pause). This web terminal is strictly read-only.");
    } else if (up === "HELP") {
      showCmdOut("Commands: STATUS | CANDIDATES | SCORECARD | REVIEW <plan_id> | HISTORY | PAUSE | HELP\nShortcuts: Cmd/Ctrl+K or / (palette) · J/K (navigate) · Enter (War Room) · W/S (star) · 1/2 (Desk/Scorecard) · Esc (close)");
    } else {
      showCmdOut(`Unknown command "${cmd}". Try STATUS, CANDIDATES, SCORECARD, REVIEW <plan_id>, HISTORY, or HELP.`);
    }
  }

  /* ============ CMD+K COMMAND PALETTE ============ */
  function buildPaletteItems(query) {
    const q = String(query || "").trim().toLowerCase();
    const match = (s) => !q || String(s || "").toLowerCase().includes(q);
    const items = [];

    const tokens = (State.snap?.tokens || []).slice().sort((a, b) => {
      const wa = State.watchlist.has(a.mint) ? 0 : 1;
      const wb = State.watchlist.has(b.mint) ? 0 : 1;
      return wa - wb;
    });
    const matchedToks = tokens.filter((t) => match(t.sym) || match(t.plan) || match(t.mint) || match(t.venue));
    if (matchedToks.length) {
      items.push({ group: "Tokens" });
      for (const t of matchedToks.slice(0, 12)) {
        items.push({
          kind: "token", mint: t.mint, plan: t.plan,
          ico: State.watchlist.has(t.mint) ? "★" : "◎",
          title: t.sym || "?",
          sub: `${t.plan} · ${t.venue || "?"} · ${short(t.mint)}`,
          badge: pill(t.state),
          run: () => openWarRoom(t.plan),
        });
      }
    }

    const views = [
      { title: "Desk view", sub: "Status, live token pulse, timeline", run: () => setView("desk") },
      { title: "Veto Scorecard", sub: "Rolling ledger graded by veto reason", run: () => setView("veto") },
      { title: "Status & feeds", sub: "Jump to status strip", run: () => { setView("desk"); $("#sec-status").scrollIntoView({ behavior: "smooth" }); } },
      { title: "Candidates", sub: "Jump to candidates", run: () => { setView("desk"); $("#sec-candidates").scrollIntoView({ behavior: "smooth" }); } },
      { title: "Role timeline", sub: "Jump to 6-role journal timeline", run: () => { setView("desk"); $("#sec-history").scrollIntoView({ behavior: "smooth" }); } },
      { title: "Operator settings", sub: "Jump to placeholder settings", run: () => { setView("desk"); $("#sec-settings").scrollIntoView({ behavior: "smooth" }); } },
    ].filter((v) => match(v.title) || match(v.sub));
    if (views.length) {
      items.push({ group: "Views" });
      for (const v of views) items.push({ kind: "view", ico: "⌘", ...v, badge: "" });
    }

    const actions = [
      { title: "Toggle Watchlist filter", sub: State.watchOnly ? "Show all tokens" : "Filter to starred tokens", run: () => toggleWatchFilter() },
      { title: "Refresh live prices", sub: "Poll DexScreener now", run: () => pollLiveMarket(true) },
      { title: "Run STATUS", sub: "Desk status summary", run: () => runCommand("STATUS") },
      { title: "Run CANDIDATES", sub: "Active candidate plans", run: () => runCommand("CANDIDATES") },
      { title: "Run HISTORY", sub: "Recent journal history", run: () => runCommand("HISTORY") },
      { title: "Run HELP", sub: "List commands & shortcuts", run: () => runCommand("HELP") },
    ].filter((a) => match(a.title) || match(a.sub));
    if (actions.length) {
      items.push({ group: "Quick actions" });
      for (const a of actions) items.push({ kind: "action", ico: "›", ...a, badge: "" });
    }

    return items;
  }

  function renderPalette() {
    const q = $("#pal-q").value;
    const raw = buildPaletteItems(q);
    const selectable = raw.filter((x) => !x.group);
    State.palItems = selectable;
    if (State.palIdx >= selectable.length) State.palIdx = Math.max(0, selectable.length - 1);

    const list = $("#pal-list");
    if (!selectable.length) {
      list.innerHTML = '<div class="pal-empty">No matching tokens, views, or commands.</div>';
      $("#pal-q").removeAttribute("aria-activedescendant");
      return;
    }
    let idx = 0;
    list.innerHTML = raw.map((item) => {
      if (item.group) return `<div class="pal-g">${esc(item.group)}</div>`;
      const myIdx = idx++;
      const sel = myIdx === State.palIdx;
      return `<div class="pal-item" role="option" id="pal-opt-${myIdx}" data-pidx="${myIdx}" aria-selected="${sel}">
        <span class="pal-ico">${item.ico}</span>
        <span class="pal-t">${esc(item.title)}</span>
        <span class="pal-s mono">${esc(item.sub || "")}</span>
        ${item.badge || ""}
      </div>`;
    }).join("");
    $("#pal-q").setAttribute("aria-activedescendant", "pal-opt-" + State.palIdx);
    const activeEl = $("#pal-opt-" + State.palIdx);
    if (activeEl) activeEl.scrollIntoView({ block: "nearest" });
  }

  function openPalette() {
    State.palOpen = true;
    State.palIdx = 0;
    $("#pal-backdrop").hidden = false;
    $("#pal-q").value = "";
    renderPalette();
    $("#pal-q").focus();
  }

  function closePalette() {
    State.palOpen = false;
    $("#pal-backdrop").hidden = true;
  }

  function toggleWatchFilter() {
    State.watchOnly = !State.watchOnly;
    $("#watch-filter").setAttribute("aria-pressed", String(State.watchOnly));
    renderTokens();
  }

  /* ============ DATA LOADING & BOOT ============ */
  async function loadSnapshot(bust = false) {
    const url = "snapshot.json" + (bust ? "?t=" + Date.now() : "");
    const res = await fetch(url, { cache: bust ? "no-cache" : "default" });
    if (!res.ok) throw new Error("Failed to load snapshot.json (HTTP " + res.status + ")");
    State.snap = await res.json();
    renderHeader();
    renderStatus();
    renderTape();
    renderTokens();
    renderCandidatesAndPlans();
    renderTimeline();
    renderSettings();
    if (State.drawerPlan) openWarRoom(State.drawerPlan);
  }

  async function loadLedger() {
    try {
      const res = await fetch("ledger.json");
      if (res.ok) {
        State.ledger = await res.json();
        const vetoes = (State.ledger.entries || []).filter((e) => e.verdict === "VETOED" || e.state === "VETOED" || e.state === "REJECTED");
        $("#tab-veto-cnt").textContent = String(vetoes.length);
      }
    } catch {
      State.ledger = null;
    }
  }

  function bindEvents() {
    // Platform shortcut label
    const isApple = /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent || "");
    $("#pal-kbd").textContent = isApple ? "⌘K" : "Ctrl K";

    // Command bar
    $("#cmdform").addEventListener("submit", (e) => {
      e.preventDefault();
      runCommand($("#cmd").value);
      $("#cmd").value = "";
    });
    $$(".chips button[data-cmd]").forEach((b) => b.addEventListener("click", () => runCommand(b.dataset.cmd)));

    // Tabs
    $$(".tabs button[data-view]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));

    // Pulse toggle & refresh
    $("#pulse").addEventListener("click", () => {
      State.pollingEnabled = !State.pollingEnabled;
      refreshPulseUi();
      if (State.pollingEnabled) pollLiveMarket(true);
    });
    $("#pulse-refresh").addEventListener("click", () => pollLiveMarket(true));

    // Tape pause
    $("#tape-toggle").addEventListener("click", (e) => {
      const wrap = $("#sec-tape");
      const paused = wrap.classList.toggle("is-paused");
      e.currentTarget.setAttribute("aria-pressed", String(paused));
      e.currentTarget.textContent = paused ? "▶" : "❚❚";
    });

    // Token filters & watchlist
    $("#tok-filter").addEventListener("click", (e) => {
      const b = e.target.closest("button[data-f]");
      if (!b) return;
      State.tokFilter = b.dataset.f;
      $$("#tok-filter button").forEach((x) => x.classList.toggle("on", x === b));
      renderTokens();
    });
    $("#watch-filter").addEventListener("click", toggleWatchFilter);

    // Token table row click & star click
    $("#tok-table tbody").addEventListener("click", (e) => {
      const star = e.target.closest("[data-star]");
      if (star) { e.stopPropagation(); toggleWatch(star.dataset.star); return; }
      if (e.target.closest("a")) return;
      const tr = e.target.closest("tr[data-plan]");
      if (!tr) return;
      State.activeIdx = Number(tr.dataset.idx);
      renderTokens();
      openWarRoom(tr.dataset.plan);
    });

    // Delegated open-plan clicks (candidates, plans, timeline, scorecard)
    document.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;
      const el = e.target.closest("[data-open-plan]");
      if (el) openWarRoom(el.dataset.openPlan);
    });

    // Role timeline filter & show more
    $("#role-filter").addEventListener("click", (e) => {
      const b = e.target.closest("button[data-role]");
      if (!b) return;
      State.roleFilter = b.dataset.role;
      State.tlLimit = 30;
      renderTimeline();
    });
    $("#tl-more").addEventListener("click", () => { State.tlLimit += 40; renderTimeline(); });

    // Veto Scorecard filters & refresh
    $("#veto-filter").addEventListener("click", (e) => {
      const b = e.target.closest("button[data-vf]");
      if (!b) return;
      State.vetoFilter = b.dataset.vf;
      $$("#veto-filter button").forEach((x) => x.classList.toggle("on", x === b));
      renderScorecardTable();
    });
    $("#veto-refresh").addEventListener("click", () => loadScorecard(true));

    // War Room drawer controls
    $("#wr-close").addEventListener("click", closeWarRoom);
    $("#wr-backdrop").addEventListener("click", closeWarRoom);
    $("#wr-star").addEventListener("click", () => toggleWatch($("#wr-star").dataset.mint));
    $("#wr-tf").addEventListener("click", (e) => {
      const b = e.target.closest("button[data-tf]");
      if (!b) return;
      State.drawerTf = Number(b.dataset.tf);
      $$("#wr-tf button").forEach((x) => x.classList.toggle("on", x === b));
      const tok = getTokenByPlan(State.drawerPlan);
      if (tok) loadWarRoomChart(tok.pool, tok.mint, State.drawerTf);
    });

    // Palette
    $("#open-palette").addEventListener("click", openPalette);
    $("#pal-backdrop").addEventListener("click", (e) => { if (e.target.id === "pal-backdrop") closePalette(); });
    $("#pal-q").addEventListener("input", () => { State.palIdx = 0; renderPalette(); });
    $("#pal-list").addEventListener("click", (e) => {
      const el = e.target.closest("[data-pidx]");
      if (!el) return;
      const item = State.palItems[Number(el.dataset.pidx)];
      closePalette();
      if (item?.run) item.run();
    });

    // Visibility & online/offline
    document.addEventListener("visibilitychange", () => { if (!document.hidden && State.pollingEnabled) pollLiveMarket(false); });
    window.addEventListener("online", () => { refreshPulseUi(); pollLiveMarket(false); });
    window.addEventListener("offline", refreshPulseUi);

    // Keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      const tag = (document.activeElement?.tagName || "").toUpperCase();
      const inInput = tag === "INPUT" || tag === "TEXTAREA";

      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        State.palOpen ? closePalette() : openPalette();
        return;
      }

      if (State.palOpen) {
        if (e.key === "Escape") { e.preventDefault(); closePalette(); }
        else if (e.key === "ArrowDown") { e.preventDefault(); State.palIdx = Math.min(State.palItems.length - 1, State.palIdx + 1); renderPalette(); }
        else if (e.key === "ArrowUp") { e.preventDefault(); State.palIdx = Math.max(0, State.palIdx - 1); renderPalette(); }
        else if (e.key === "Enter") {
          e.preventDefault();
          const item = State.palItems[State.palIdx];
          closePalette();
          if (item?.run) item.run();
        } else if (!inInput && e.key.toLowerCase() === "s") {
          const item = State.palItems[State.palIdx];
          if (item?.mint) { e.preventDefault(); toggleWatch(item.mint); renderPalette(); }
        }
        return;
      }

      if (e.key === "Escape") {
        if (State.drawerPlan) { closeWarRoom(); return; }
        if (State.activeIdx >= 0) { State.activeIdx = -1; renderTokens(); }
        return;
      }

      if (inInput) return;

      if (e.key === "/") { e.preventDefault(); openPalette(); return; }
      if (e.key === "1") { setView("desk"); return; }
      if (e.key === "2") { setView("veto"); return; }

      if (State.view === "desk" && State.visibleTokens.length) {
        const k = e.key.toLowerCase();
        if (k === "j" || e.key === "ArrowDown") {
          e.preventDefault();
          State.activeIdx = Math.min(State.visibleTokens.length - 1, State.activeIdx + 1);
          renderTokens();
          const tok = State.visibleTokens[State.activeIdx];
          if (State.drawerPlan && tok) openWarRoom(tok.plan);
          else $( `#tok-table tbody tr[data-idx="${State.activeIdx}"]` )?.scrollIntoView({ block: "nearest" });
        } else if (k === "k" || e.key === "ArrowUp") {
          e.preventDefault();
          State.activeIdx = Math.max(0, State.activeIdx <= 0 ? 0 : State.activeIdx - 1);
          renderTokens();
          const tok = State.visibleTokens[State.activeIdx];
          if (State.drawerPlan && tok) openWarRoom(tok.plan);
          else $( `#tok-table tbody tr[data-idx="${State.activeIdx}"]` )?.scrollIntoView({ block: "nearest" });
        } else if (e.key === "Enter" && State.activeIdx >= 0) {
          e.preventDefault();
          const tok = State.visibleTokens[State.activeIdx];
          if (tok) openWarRoom(tok.plan);
        } else if ((k === "w" || k === "s") && State.activeIdx >= 0) {
          e.preventDefault();
          const tok = State.visibleTokens[State.activeIdx];
          if (tok) toggleWatch(tok.mint);
        }
      }
    });
  }

  async function init() {
    loadWatchlist();
    bindEvents();
    try {
      await Promise.all([loadSnapshot(false), loadLedger()]);
    } catch (e) {
      showCmdOut("Error loading terminal data: " + (e?.message || e));
      return;
    }

    // Route hash on boot
    if (location.hash === "#veto") {
      setView("veto", false);
    } else if (location.hash.startsWith("#war/")) {
      const pid = decodeURIComponent(location.hash.slice(5));
      if (getTokenByPlan(pid)) openWarRoom(pid);
    }

    // Start live market polling
    pollLiveMarket(true);
    State.pollTimer = setInterval(() => pollLiveMarket(false), POLL_MS);
    setInterval(updateFreshness, 30000);
  }

  init();
})();
