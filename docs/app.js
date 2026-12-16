/* SANHAR watch-only web terminal. Renders the bundled snapshot.json client-side.
   No network calls except loading ./snapshot.json. No wallet, no signing, no inputs other than the command bar. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const short = (a) => (a && a.length > 12 ? a.slice(0, 4) + "…" + a.slice(-4) : a || "–");
  const num = (v, d = 0) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d }));
  const TERMINAL = new Set(["VETOED", "REJECTED", "EXPIRED", "CONFIRMED"]);
  let D = null;
  const STALE_AFTER_S = 90 * 60;

  // Only DexScreener and GeckoTerminal pair pages are ever linked.
  function links(pool) {
    if (!pool || !/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(pool)) return '<span class="sub">–</span>';
    const p = encodeURIComponent(pool);
    return '<span class="links">' +
      '<a href="https://dexscreener.com/solana/' + p + '" target="_blank" rel="noopener noreferrer nofollow" title="DexScreener pair page">DEX</a>' +
      '<a href="https://www.geckoterminal.com/solana/pools/' + p + '" target="_blank" rel="noopener noreferrer nofollow" title="GeckoTerminal pool page">GT</a></span>';
  }
  const pill = (s) => '<span class="pill s-' + esc(s) + '">' + esc(s) + "</span>";

  function fmtAge(sec) {
    if (sec === null || sec === undefined) return "–";
    if (sec < 120) return sec + "s";
    if (sec < 7200) return Math.round(sec / 60) + "m";
    if (sec < 172800) return (sec / 3600).toFixed(1) + "h";
    return (sec / 86400).toFixed(1) + "d";
  }

  /* ---------- header ---------- */
  function renderHeader() {
    $("#m-snap").textContent = D.snapshot_et;
    $("#m-desk").textContent = (D.paused ? "paused" : D.desk_state || "–") + " · watch-only";
    $("#m-journal").textContent = (D.chain_ok ? "healthy · chain ok" : "check") + " · " + num(D.events) + " events";
    $("#foot-snap").textContent = "Snapshot " + D.snapshot_et;
    const tick = () => {
      const age = Math.max(0, Date.now() / 1000 - D.generated_at);
      const stale = age > STALE_AFTER_S;
      $("#m-age").textContent = fmtAge(Math.round(age)) + " old";
      $("#m-age").classList.toggle("age-stale", stale);
      const box = $("#freshness");
      box.hidden = false;
      box.classList.toggle("is-stale", stale);
      box.classList.toggle("is-current", !stale);
      $("#fresh-state").textContent = stale ? "STALE DATA" : "CURRENT";
      const h = D.history || [];
      $("#fresh-text").textContent = "Snapshot taken " + D.snapshot_et + " - " + fmtAge(Math.round(age)) + " ago. " +
        (stale ? "Older than 90 min: the scheduled refresh may be delayed, failing or paused. Treat everything below as out of date."
               : "Refreshed about every 30 min by GitHub Actions (runs can be delayed).") +
        (D.run_scope ? " This snapshot covers " + D.run_scope + "." : "") +
        (h.length > 1 ? " Previous refreshes: " + h.slice(1, 5).map((x) => x.snapshot_et.replace(/, \d{4}/, "")).join(" | ") + "." : "");
    };
    tick(); setInterval(tick, 30000);
  }

  /* ---------- status ---------- */
  function renderStatus() {
    const st = Object.entries(D.states).map(([k, v]) => k + " " + v).join(" · ") || "none";
    const kpis = [
      ["Execution", "LOCKED", "in code · no signing"],
      ["Plans", num(D.plans.length), st],
      ["Open plans", D.open_plans || "–", "exposure " + (D.exposure || "–")],
      ["Realized loss today", D.loss || "–", "UTC day"],
      ["Signals", num(D.signals.length), num(D.pending_count) + " not yet researched"],
      ["Settings confirmed", D.confirmed + "/" + D.total, D.confirmed < D.total ? "placeholders in use" : "all confirmed"],
    ];
    $("#kpis").innerHTML = kpis.map(([k, v, s]) =>
      '<div class="kpi"><div class="k">' + esc(k) + '</div><div class="v">' + esc(v) + '</div><div class="s">' + esc(s) + "</div></div>").join("");
    const lim = D.feed_max_age_seconds || 120;
    $("#feeds").innerHTML = D.feeds.map((f) => {
      const cls = f.age_s === null ? "old" : f.age_s <= lim ? "fresh" : f.age_s <= 3600 ? "stale" : "old";
      const lab = f.age_s === null ? "NO DATA" : f.age_s <= lim ? "FRESH" : "STALE";
      return '<div class="feed"><span class="dot ' + cls + '"></span><span class="n">' + esc(f.name) +
        '<span class="t">last ' + esc(f.last_et) + '</span></span><span class="a">' + esc(fmtAge(f.age_s)) +
        "<small>" + lab + " AT SNAPSHOT</small></span></div>";
    }).join("");
  }

  /* ---------- tape ---------- */
  function renderTape() {
    const items = D.signals.slice(0, 60).map((s) =>
      '<span class="tk"><span class="t">' + esc(s.t) + '</span><b>' + esc(s.sym || "?") + '</b><span class="v">' +
      esc(s.kind) + " · " + esc(s.venue) + " · " + esc(s.age ?? "–") + "m · $" + esc(num(s.reserve)) + "</span>" +
      (s.researched ? '<span class="r">RESEARCHED</span>' : "") + "</span>").join("");
    const track = $("#tape-track");
    track.innerHTML = items + items; // duplicate for seamless loop
    track.style.setProperty("--dur", Math.max(60, D.signals.slice(0, 60).length * 3.2) + "s");
    $("#tape-toggle").addEventListener("click", (e) => {
      const w = $(".tape-wrap"); const p = w.classList.toggle("paused");
      e.currentTarget.textContent = p ? "▶" : "❚❚"; e.currentTarget.setAttribute("aria-pressed", String(p));
    });
  }

  /* ---------- tokens ---------- */
  let tokFilter = "all";
  function renderTokens() {
    let rows = D.tokens;
    if (tokFilter === "active") rows = rows.filter((t) => !TERMINAL.has(t.state));
    else if (tokFilter !== "all") rows = rows.filter((t) => t.state === tokFilter);
    $("#tok-count").textContent = rows.length + " of " + D.tokens.length;
    $("#tok-table tbody").innerHTML = rows.length ? rows.map((t) => {
      const veto = t.state === "VETOED" || t.state === "REJECTED";
      return '<tr><td><button class="pid" data-review="' + esc(t.plan) + '">' + esc(t.plan) + '</button><span class="sub">v' + esc(t.ver) + " · " + esc(t.upd) + "</span></td>" +
        '<td><span class="sym">' + esc(t.sym) + '</span><span class="sub" title="' + esc(t.mint) + '">' + esc(short(t.mint)) + "</span></td>" +
        "<td>" + esc(t.venue) + "</td>" +
        '<td class="num">' + (t.age === null || t.age === undefined ? "–" : esc(num(t.age, 1)) + "m") + "</td>" +
        '<td class="num">' + (t.res === null || t.res === undefined ? "–" : "$" + esc(num(t.res))) + "</td>" +
        '<td class="num">' + (t.dq === null || t.dq === undefined ? "–" : esc(num(t.dq, 1))) + "</td>" +
        '<td class="num">' + (t.gap === null || t.gap === undefined ? "–" : esc(num(t.gap, 1)) + "%") + "</td>" +
        "<td>" + esc(t.holder) + "</td>" +
        "<td>" + pill(t.state) + '<span class="sub">' + esc(t.npass) + "/" + esc(t.nchk) + " checks pass</span></td>" +
        '<td><ul class="reasons' + (veto ? "" : " neutral") + '">' + (t.reasons || []).map((r) => "<li>" + esc(r) + "</li>").join("") + "</ul></td>" +
        "<td>" + links(t.pool) + "</td></tr>";
    }).join("") : '<tr><td colspan="11" class="empty">No tokens match this filter.</td></tr>';
  }

  /* ---------- candidates ---------- */
  function renderCandidates() {
    const byId = Object.fromEntries(D.plans.map((p) => [p.plan, p]));
    const card = (id) => {
      const p = byId[id]; if (!p) return "";
      return '<div class="row-card"><div class="l1"><button class="pid" data-review="' + esc(p.plan) + '">' + esc(p.plan) + '</button><span class="sym">' +
        esc(p.sym) + "</span>" + pill(p.state) + '<span class="sub">' + esc(p.venue) + " · " + esc(p.upd) + ' ET</span><span style="margin-left:auto">' + links(p.pool) +
        '</span></div><div class="l2">' + esc(p.note) + "</div></div>";
    };
    const pend = D.pending.map((id) => D.signals.find((s) => s.id === id)).filter(Boolean);
    $("#cand-count").textContent = D.candidates.active.length + " active · " + pend.length + " queued";
    $("#candidates").innerHTML =
      '<div class="group-h">Active</div>' + (D.candidates.active.length ? D.candidates.active.map(card).join("") : '<p class="empty">No active candidates.</p>') +
      '<div class="group-h">Recently closed</div>' + (D.candidates.recent_closed.map(card).join("") || '<p class="empty">None.</p>') +
      '<div class="group-h">Signals not yet researched (' + pend.length + ")</div>" +
      '<div class="sig-list">' + pend.slice(0, 40).map((s) => '<div class="tk"><span class="t">' + esc(s.t) + "</span><b>" + esc(s.sym) + '</b><span class="v">' +
        esc(short(s.mint)) + " · " + esc(s.age ?? "–") + "m · $" + esc(num(s.reserve)) + "</span></div>").join("") + "</div>";
  }

  /* ---------- plans ---------- */
  function renderPlans() {
    const sized = D.plans.filter((p) => p.preview);
    const rest = D.plans.filter((p) => !p.preview);
    const card = (p) => '<div class="plan"><div class="l1"><button class="pid" data-review="' + esc(p.plan) + '">' + esc(p.plan) + '</button><span class="sym">' +
      esc(p.sym) + "</span>" + pill(p.state) + (p.preview ? '<span class="tag tag-warn">PREVIEW · NOT EXECUTABLE</span>' : "") + "</div>" +
      '<div class="meta">v' + esc(p.ver) + " · updated " + esc(p.upd) + " ET · expires " + esc(p.expires) + " ET · size " + esc(p.size || "–") + "</div>" +
      (p.preview ? "<pre>" + esc(p.preview) + "</pre>" : '<div class="noprev">No order preview: plan did not reach SIZED. ' + esc(p.note) + "</div>") + "</div>";
    $("#plans").innerHTML =
      (sized.length ? '<div class="group-h">Sized previews (not executable)</div>' + sized.map(card).join("") :
        '<p class="empty">No sized plans in this snapshot, so there are no order previews. Any future preview will be labeled not executable and not financial advice.</p>') +
      '<div class="group-h">All plans (' + rest.length + " of " + D.plans.length + ')</div><div style="max-height:520px;overflow:auto">' + rest.map(card).join("") + "</div>";
  }

  /* ---------- review ---------- */
  function findPlan(q) {
    if (!q) return null;
    const ids = Object.keys(D.reviews);
    const Q = q.toUpperCase();
    const hit = ids.find((i) => i.toUpperCase() === Q) || ids.find((i) => i.toUpperCase().startsWith(Q)) ||
      ids.find((i) => i.toUpperCase().includes(Q)) || ids.find((i) => String(D.reviews[i].sym || "").toUpperCase() === Q);
    return hit || null;
  }
  function renderReview(id) {
    const r = D.reviews[id];
    if (!r) { $("#review").innerHTML = '<p class="empty">No plan matches.</p>'; return; }
    const m = r.metrics || {};
    const checks = r.checks.length ? '<table class="checks"><tbody>' + r.checks.map((c) =>
      '<tr><td class="c-' + (c.status === "pass" ? "pass" : c.status === "fail" ? "fail" : "other") + '">' + esc(String(c.status).toUpperCase()) + "</td><td>" + esc(c.check) +
      '</td><td>' + esc(c.detail) + (c.remedy ? '<span class="rem">remedy: ' + esc(c.remedy) + "</span>" : "") + "</td></tr>").join("") + "</tbody></table>"
      : '<p class="empty">Challenger checks not run for this plan.</p>';
    $("#review").innerHTML =
      '<div class="rv-head"><span class="sym">' + esc(r.sym) + '</span><span class="mono">' + esc(r.plan) + " v" + esc(r.ver) + "</span>" + pill(r.state) + links(r.pool) + "</div>" +
      '<div class="rv-grid"><div class="rv-box"><h4>Instrument</h4><dl class="kv"><dt>mint</dt><dd>' + esc(r.mint) + "</dd><dt>pool</dt><dd>" + esc(r.pool || "–") +
      "</dd><dt>venue</dt><dd>" + esc(r.venue) + "</dd><dt>signal</dt><dd>" + esc(r.signal) + "</dd><dt>created</dt><dd>" + esc(r.created) + " ET</dd><dt>expires</dt><dd>" + esc(r.expires) + " ET</dd></dl></div>" +
      '<div class="rv-box"><h4>Thesis (Researcher)</h4>' + (r.thesis ? "<p>" + esc(r.thesis) + '</p><p class="note">' + esc(r.invalidation) + '</p><p class="note">Exit verified: ' + esc(r.exit_verified) +
        (r.exit_plan ? " · " + esc(r.exit_plan.join(" · ")) : "") + "</p>" : '<p class="empty">No thesis recorded.</p>') +
      '<p class="note mono">impact ' + esc(m.impact_pct ?? "–") + "% · round trip " + esc(m.round_trip_loss_pct ?? "–") + "% · route vs pool " + esc(m.price_divergence_pct ?? "–") + "%</p></div>" +
      '<div class="rv-box"><h4>Challenger checks</h4>' + checks + (r.resolve_by.length ? '<p class="note">Resolve by: ' + esc(r.resolve_by.join("; ")) + "</p>" : "") + "</div>" +
      '<div class="rv-box"><h4>Risk &amp; order preview</h4>' + (r.risk ? '<p class="mono">decision ' + esc(r.risk.decision) + " · final size " + esc(r.risk.final_size ?? "–") + " · cap " + esc(r.risk.cap ?? "–") + "</p>" : '<p class="empty">Risk Manager not reached.</p>') +
      (r.preview ? '<pre class="mono" style="white-space:pre-wrap;font-size:11.5px">' + esc(r.preview) + "</pre>" : '<p class="empty">No order preview.</p>') +
      '<p><span class="tag tag-warn">NOT EXECUTABLE · NOT FINANCIAL ADVICE</span></p><h4 style="margin-top:10px">Plan history</h4>' +
      r.history.map((h) => '<p class="note"><span class="mono">' + esc(h.t) + "</span> · " + esc(h.role) + " · " + esc(h.text) + "</p>").join("") + "</div></div>";
  }

  /* ---------- timeline ---------- */
  let roleFilter = "all", tlShown = 60;
  const ROLES = ["Spotter", "Researcher", "Challenger", "Risk Manager", "Order Operator", "Recorder", "Coordinator"];
  function renderRoleFilter() {
    $("#role-filter").innerHTML = ['<button data-r="all" class="on">All</button>'].concat(ROLES.map((r) =>
      '<button data-r="' + r + '">' + r + " · " + (D.role_counts[r] || 0) + "</button>")).join("");
  }
  function renderTimeline() {
    const rows = D.timeline.filter((x) => roleFilter === "all" || x.role === roleFilter);
    $("#tl-count").textContent = Math.min(tlShown, rows.length) + " of " + rows.length + " events · ET";
    $("#timeline").innerHTML = rows.length ? rows.slice(0, tlShown).map((x) =>
      '<li><span class="t">' + esc(x.t) + '</span><span class="role r-' + esc(x.role.replace(/\s/g, "")) + '">' + esc(x.role) + '</span><span class="txt">' +
      (x.sym ? "<b>" + esc(x.sym) + "</b> · " : "") + esc(x.text) + "</span></li>").join("")
      : '<li class="empty">No journal events from ' + esc(roleFilter) + " in this snapshot." + (roleFilter === "Recorder" ? " The Recorder prints STATUS / CANDIDATES / HISTORY on demand and does not write journal events." : "") + "</li>";
    $("#tl-more").hidden = rows.length <= tlShown;
  }

  /* ---------- settings ---------- */
  function renderSettings() {
    $("#set-count").textContent = D.confirmed + "/" + D.total + " confirmed";
    $("#settings tbody").innerHTML = D.settings.map((s) =>
      '<tr><td class="mono">' + esc(s.key) + '</td><td class="mono">' + esc(s.value) + '</td><td class="' + (s.confirmed ? "ok" : "ph") + '">' + (s.confirmed ? "CONFIRMED" : "PLACEHOLDER") + "</td></tr>").join("");
  }

  /* ---------- commands ---------- */
  const HELP = [
    "STATUS          desk status, feed freshness, plan counts, exposure",
    "CANDIDATES      active plans, recently closed plans, signals not yet researched",
    "REVIEW <id>     full review for a plan id (e.g. REVIEW P-1a2b3c4d-1) or a ticker",
    "HISTORY         role timeline of journal events (newest first)",
    "PAUSE           not available on the web; run ./desk pause locally",
    "HELP            this list",
    "",
    "All commands read the bundled snapshot only. Nothing here can trade, sign or connect a wallet.",
  ].join("\n");

  function out(title, body, err) {
    const el = $("#cmdout"); el.hidden = false; el.classList.toggle("err", !!err);
    el.innerHTML = "<h3>" + esc(title) + "</h3>" + (body ? "<pre>" + esc(body) + "</pre>" : "");
  }
  function focusSec(id) {
    $$(".focus").forEach((e) => e.classList.remove("focus"));
    const el = document.getElementById(id); if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "start" });
    el.classList.add("focus"); setTimeout(() => el.classList.remove("focus"), 2200);
  }
  function setChip(cmd) { $$(".chips button").forEach((b) => b.classList.toggle("on", b.dataset.cmd === cmd)); }

  function run(raw) {
    const parts = String(raw || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return;
    const cmd = parts[0].toUpperCase(); const arg = parts.slice(1).join(" ");
    setChip(cmd);
    switch (cmd) {
      case "STATUS": {
        const feeds = D.feeds.map((f) => "  " + f.name.padEnd(28) + " last " + f.last_et + "  (" + fmtAge(f.age_s) + " before snapshot)").join("\n");
        out("STATUS · snapshot " + D.snapshot_et, [
          "execution: LOCKED (Release 1 watch-only; no signing, no key handling, no submission)",
          "desk: " + (D.paused ? "paused" : D.desk_state) + " (watch-only)",
          "journal: " + (D.chain_ok ? "healthy" : "check") + ", " + D.events + " events, last write " + D.journal_last_write_et,
          "feeds:", feeds,
          "plans: " + (Object.entries(D.states).map(([k, v]) => k + " " + v).join(", ") || "none"),
          "open plans " + D.open_plans + "   open exposure " + D.exposure + "   realized loss today " + D.loss,
          "operator settings: " + D.confirmed + "/" + D.total + " confirmed",
        ].join("\n"));
        focusSec("sec-status"); break;
      }
      case "CANDIDATES": {
        tokFilter = "all"; $$("#tok-filter button").forEach((b) => b.classList.toggle("on", b.dataset.f === "all")); renderTokens();
        out("CANDIDATES", D.candidates.active.length + " active · " + D.candidates.recent_closed.length + " recently closed shown · " + D.pending_count + " signals not yet researched");
        focusSec("sec-candidates"); break;
      }
      case "REVIEW": {
        if (!arg) { out("REVIEW", "Usage: REVIEW <plan id>. Plan ids: " + D.plans.slice(0, 8).map((p) => p.plan).join(", ") + (D.plans.length > 8 ? ", …" : ""), true); break; }
        const id = findPlan(arg.replace(/^<|>$/g, ""));
        if (!id) { out("REVIEW", 'No plan matches "' + arg + '".', true); break; }
        renderReview(id); out("REVIEW " + id, D.reviews[id].sym + " · " + D.reviews[id].state + (D.reviews[id].note ? " · " + D.reviews[id].note : ""));
        focusSec("sec-review"); break;
      }
      case "HISTORY": {
        roleFilter = "all"; tlShown = 60; $$("#role-filter button").forEach((b) => b.classList.toggle("on", b.dataset.r === "all")); renderTimeline();
        out("HISTORY", D.timeline.length + " journal events (observations omitted), newest first. Filter by role with the buttons.");
        focusSec("sec-history"); break;
      }
      case "PAUSE":
        out("PAUSE", "PAUSE is not available on the web terminal. To pause the desk, run `./desk pause` locally."); break;
      case "RESUME":
        out("RESUME", "Not available on the web terminal. Run `./desk resume` locally."); break;
      case "HELP": case "?":
        out("HELP", HELP); break;
      default:
        out("UNKNOWN COMMAND", cmd + " is not a desk command. Type HELP for the list.", true);
    }
  }

  /* ---------- boot ---------- */
  function bind() {
    $("#cmdform").addEventListener("submit", (e) => { e.preventDefault(); run($("#cmd").value); });
    $$(".chips button").forEach((b) => b.addEventListener("click", () => { $("#cmd").value = b.dataset.cmd; run(b.dataset.cmd); }));
    $("#tok-filter").addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      tokFilter = b.dataset.f; $$("#tok-filter button").forEach((x) => x.classList.toggle("on", x === b)); renderTokens();
    });
    $("#role-filter").addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      roleFilter = b.dataset.r; tlShown = 60; $$("#role-filter button").forEach((x) => x.classList.toggle("on", x === b)); renderTimeline();
    });
    $("#tl-more").addEventListener("click", () => { tlShown += 100; renderTimeline(); });
    document.addEventListener("click", (e) => {
      const b = e.target.closest("[data-review]"); if (!b) return;
      $("#cmd").value = "REVIEW " + b.dataset.review; run("REVIEW " + b.dataset.review);
    });
    document.addEventListener("keydown", (e) => { if (e.key === "/" && document.activeElement !== $("#cmd")) { e.preventDefault(); $("#cmd").focus(); } });
  }

  fetch("snapshot.json", { cache: "no-cache" }).then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); }).then((d) => {
    D = d; bind(); renderHeader(); renderStatus(); renderTape(); renderTokens(); renderCandidates(); renderPlans();
    renderRoleFilter(); renderTimeline(); renderSettings();
    const first = D.plans[0]; if (first) renderReview(first.plan);
    const h = decodeURIComponent(location.hash.replace(/^#/, "")); if (h) { $("#cmd").value = h; run(h); }
    document.body.dataset.ready = "1";
  }).catch((err) => {
    $("#m-snap").textContent = "snapshot failed to load: " + err.message;
  });
})();
