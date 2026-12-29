/* fprime-sizer HTML report. Data: <script id="report-data">. No network access needed. */
(function () {
  "use strict";
  const D = JSON.parse(document.getElementById("report-data").textContent);
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const css = (v) => getComputedStyle(document.body).getPropertyValue(v).trim();
  const fmtB = (n) => n == null ? "–" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KiB` : `${(n / 1048576).toFixed(2)} MiB`;
  const fmt = (v) => v == null ? "–" : typeof v === "number" ? (Number.isInteger(v) ? v.toLocaleString() : v.toFixed(1)) : esc(v);
  const short = (n) => String(n).split(".").pop();

  const SEV = {
    error: { label: "Error", icon: "✖", color: "--status-critical" },
    warning: { label: "Warning", icon: "▲", color: "--status-warning" },
    info: { label: "Info", icon: "ⓘ", color: "--series-1" },
  };
  const STATUS = {
    low: { label: "Too small", icon: "▼", color: "--status-critical" },
    risk: { label: "At risk", icon: "▲", color: "--status-warning" },
    high: { label: "Oversized", icon: "▲", color: "--series-1" },
    ok: { label: "OK", icon: "✓", color: "--status-good" },
    unknown: { label: "Unknown", icon: "?", color: "--text-secondary" },
  };
  const MEM_CATS = ["queues", "stacks", "buffer pools", "com queues", "framework tables", "component buffers", "static memory"];
  const MEM_COLOR = (c) => `var(--series-${MEM_CATS.indexOf(c) + 1})`;
  const sevBadge = (s) => `<span class="status"><span class="sev-dot" style="background:var(${SEV[s].color})"></span>${SEV[s].icon} ${SEV[s].label}</span>`;
  const statusBadge = (s) => { const x = STATUS[s] || STATUS.unknown; return `<span class="status"><span class="sev-dot" style="background:var(${x.color})"></span>${x.icon} ${x.label}</span>`; };

  const findingsFor = (target) => D.findings.filter((f) => f.target === target);
  const instByName = Object.fromEntries(D.instances.map((i) => [i.name, i]));
  // Paths (one route of a buffer or link message at a time): lookups shared by the tabs that link to them.
  const P = D.paths || [];
  const pathById = Object.fromEntries(P.map((p) => [p.id, p]));
  const pathsOfFinding = {};
  for (const p of P) for (const x of p.findings) (pathsOfFinding[x.i] = pathsOfFinding[x.i] || []).push(p);
  const pathsThrough = (name) => P.filter((p) => p.stages.some((s) => s.instance === name));
  const byWorst = (list) => list.slice().sort((a, b) => b.worst - a.worst || b.findings.length - a.findings.length);
  const rankDot = (r) => `<span class="sev-dot" style="background:var(${["--status-good", "--series-1", "--status-warning", "--status-critical"][r] || "--status-good"})"></span>`;
  // One button per path, or (compact) one button opening the worst path with the list filtered to `filter`.
  function pathLinks(list, compact, filter) {
    if (!list.length) return compact ? "–" : "";
    if (compact) {
      const best = byWorst(list)[0];
      return `<button class="btn btn-xs p-open" data-path="${esc(best.id)}"${filter ? ` data-filter="${esc(filter)}"` : ""} title="${esc(list.map((p) => p.title).join("\n"))}">${rankDot(best.worst)} ${list.length} path${list.length === 1 ? "" : "s"}</button>`;
    }
    return list.map((p) => `<button class="btn btn-xs p-open" data-path="${esc(p.id)}" title="Open this path in the Paths tab">${rankDot(p.worst)} ${esc(p.title)}</button>`).join("");
  }
  // Queues that pass the burst model but can still overflow (buffer pools, link fan-out) show as at risk.
  const QUEUE_RISK_RULES = new Set(["Q005", "Q006"]);
  for (const i of D.items) {
    if (i.category !== "queue" || i.status === "low") continue;
    const risk = findingsFor(i.target).filter((f) => QUEUE_RISK_RULES.has(f.rule));
    if (risk.length) {
      i.status = "risk";
      i.risk_suggested = Math.max(...risk.map((f) => f.suggested || 0)) || null;
    }
  }

  // ---------------------------------------------------------------- tooltip
  const tip = $("#tooltip");
  function showTip(html, ev) { tip.innerHTML = html; tip.style.display = "block"; moveTip(ev); }
  function moveTip(ev) {
    const pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
    let x = ev.clientX + pad, y = ev.clientY + pad;
    if (x + w > innerWidth - 8) x = ev.clientX - w - pad;
    if (y + h > innerHeight - 8) y = ev.clientY - h - pad;
    tip.style.left = x + "px"; tip.style.top = y + "px";
  }
  function hideTip() { tip.style.display = "none"; }
  document.addEventListener("mousemove", (e) => { if (tip.style.display === "block") moveTip(e); });

  // ---------------------------------------------------------------- header
  const dep = D.deployment;
  $("#h-title").textContent = `F´ sizing report: ${dep.topology}`;
  document.title = `F´ sizing: ${dep.topology}`;
  $("#h-sub").textContent = `${D.instances.length} instances · ${D.connections.length} connections · ${dep.fpp_files} FPP files · margin ×${D.options.margin}` +
    (D.telemetry ? ` · telemetry: ${D.telemetry.lines.toLocaleString()} samples from ${D.telemetry.sources.map((s) => s.split("/").pop()).join(", ")}` : " · static analysis only (no telemetry)") +
    (D.events ? ` · events: ${D.events.lines.toLocaleString()} from ${D.events.sources.map((s) => s.split("/").pop()).join(", ")}` : "") +
    (dep.build_dir ? ` · as built in ${dep.build_dir.split("/").pop()}` : " · source tree (no build directory)");
  // Where the sources came from (git), and a warning when inputs had uncommitted edits.
  const B = D.build || { repos: [] };
  const rev = B.tag || B.describe || B.commit;
  if (rev) $("#h-sub").textContent += ` · source ${rev}${B.tag && B.commit ? ` (${B.commit})` : ""}`;
  if (B.modified_inputs) {
    const dirty = B.repos.filter((r) => r.modified.length);
    $("#dirty-banner").innerHTML = `<b>▲ ${B.modified_inputs} input file${B.modified_inputs === 1 ? "" : "s"} had uncommitted changes</b>, so this report may not match ${esc(rev || "the commit")}: ` +
      dirty.map((r) => `${r.modified.map((m) => `<span class="mono">${esc(m)}</span>`).join(", ")} <span class="small">(${esc(r.path.split("/").pop())})</span>`).join("; ") +
      ` · <a href="#about">sources</a>`;
    $("#dirty-banner").hidden = false;
  }
  $("#h-chips").innerHTML = ["error", "warning", "info"].map((s) => `<span class="chip"><span class="sev-dot" style="background:var(${SEV[s].color})"></span>${SEV[s].icon} ${D.summary[s] || 0} ${SEV[s].label.toLowerCase()}${(D.summary[s] || 0) === 1 ? "" : "s"}</span>`).join("");

  // theme toggle
  $("#theme-btn").addEventListener("click", () => {
    const root = document.documentElement;
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    if (cy) styleGraph();
  });

  // tabs
  let graphReady = false;
  $$("#tabs button").forEach((b) => b.addEventListener("click", () => selectTab(b.dataset.tab, true)));
  const TABS = $$("#tabs button").map((b) => b.dataset.tab);
  function selectTab(name, updateHash) {
    if (!TABS.includes(name)) return;
    if (updateHash && history.replaceState) history.replaceState(null, "", "#" + name);
    $$("#tabs button").forEach((x) => x.setAttribute("aria-selected", x.dataset.tab === name ? "true" : "false"));
    $$(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
    if (name === "graph") { if (!graphReady) { initGraph(); graphReady = true; } else cy.resize(); }
    if (name === "paths" && updateHash && currentPath && history.replaceState) history.replaceState(null, "", "#paths/" + encodeURIComponent(currentPath));
  }

  // ---------------------------------------------------------------- profile
  // Passive-only designs have no queues, pools or ComQueues; show those tabs only when they have content.
  const baremetal = (D.deployment.profile === "baremetal");

  // ---------------------------------------------------------------- overview tiles
  (function tiles() {
    const mem = D.memory;
    const saving = D.items.filter((i) => i.memory_current != null && i.memory_suggested != null && i.status === "high")
      .reduce((a, i) => a + Math.max(0, i.memory_current - i.memory_suggested), 0);
    const low = D.items.filter((i) => i.status === "low").length;
    const risk = D.items.filter((i) => i.status === "risk").length;
    const queues = D.items.filter((i) => i.category === "queue").length;
    const pools = D.pools.length;
    const t = [
      mem.budget
        ? ["RAM vs budget", `${(100 * mem.budget_used).toFixed(0)}%`, `${fmtB(mem.total)} of ${fmtB(mem.budget)}` + (mem.at_suggested !== mem.total ? ` · ${fmtB(mem.at_suggested)} at suggested sizes` : "")]
        : ["Sized resources RAM", fmtB(mem.total), "queues, stacks, pools, ComQueue, framework tables"],
      ["Possible savings", fmtB(saving), "from items flagged oversized"],
      ["Undersized items", String(low), "estimated need above current size" + (risk ? ` · ${risk} more at risk` : "")],
      baremetal
        ? ["Static buffers", fmtB(D.items.filter((i) => i.category === "static-memory" || i.category === "buffer-pool").reduce((a, i) => a + (i.memory_current || 0), 0)),
           [[D.items.filter((i) => i.category === "static-memory").length, "static memory block set"], [pools, "buffer pool"], [D.items.filter((i) => i.category === "tlm-packet").length, "telemetry packet"], [queues, "queue"]]
             .filter(([n]) => n).map(([n, l]) => `${n} ${l}${n > 1 ? "s" : ""}`).join(", ") || "none"]
        : ["Queues / pools", `${queues} / ${pools}`, `${D.comqueues.reduce((a, c) => a + c.entries.length, 0)} ComQueue entries`],
    ];
    $("#tiles").innerHTML = t.map(([k, v, d]) => `<div class="tile"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="d">${esc(d)}</div></div>`).join("");
  })();

  // ---------------------------------------------------------------- memory chart
  // The whole estimate by category against the RAM budget (--ram-budget), with a marker at the budget.
  function budgetMeter() {
    const mem = D.memory;
    if (!mem.budget) return "";
    const scale = Math.max(mem.total, mem.at_suggested || 0, mem.budget);
    const pct = (v) => (100 * v / scale).toFixed(2);
    const used = mem.budget_used;
    const sev = used > 1 ? "error" : used >= 0.9 ? "warning" : null;
    let segs = "";
    for (const c of MEM_CATS) {
      const v = mem.by_category[c];
      if (v) segs += `<div class="seg" style="width:${pct(v)}%;background:${MEM_COLOR(c)}" data-tip="${esc(`<b>${c}</b><br>${fmtB(v)} (${(100 * v / mem.budget).toFixed(0)}% of budget)`)}"></div>`;
    }
    const sugg = mem.at_suggested != null && mem.at_suggested !== mem.total
      ? `<div class="budget-sugg" style="left:${pct(mem.at_suggested)}%" title="At suggested sizes: ${esc(fmtB(mem.at_suggested))}"></div>` : "";
    return `<div class="budget" data-inst="RAM"><div class="budget-head"><b>${fmtB(mem.total)}</b> of the ${fmtB(mem.budget)} RAM budget
        (${(100 * used).toFixed(0)}%)${sev ? " " + sevBadge(sev) : ""}${sugg ? ` <span class="small">· ${fmtB(mem.at_suggested)} at suggested sizes (dashed line)</span>` : ""}</div>
      <div class="budget-bar">${segs}<div class="budget-line" style="left:${pct(mem.budget)}%" title="Budget ${esc(fmtB(mem.budget))}"></div>${sugg}</div></div>`;
  }
  (function memChart() {
    const groups = Object.entries(D.memory.by_group).map(([g, cats]) => ({ g, cats, total: Object.values(cats).reduce((a, b) => a + b, 0) }))
      .sort((a, b) => b.total - a.total);
    const max = Math.max(1, ...groups.map((g) => g.total));
    const present = MEM_CATS.filter((c) => groups.some((g) => g.cats[c]));
    let h = `<div class="mlegend">${present.map((c) => `<span><span class="swatch" style="background:${MEM_COLOR(c)}"></span>${esc(c)}</span>`).join("")}</div>`;
    for (const g of groups) {
      h += `<div class="mrow"><div class="lbl" title="${esc(g.g)}">${esc(g.g)}</div><div class="mbar" style="width:${(100 * g.total / max).toFixed(2)}%">`;
      for (const c of MEM_CATS) {
        const v = g.cats[c];
        if (!v) continue;
        h += `<div class="seg" style="flex:${v};background:${MEM_COLOR(c)}" data-tip="${esc(`<b>${g.g}</b> · ${c}<br>${fmtB(v)} (${(100 * v / g.total).toFixed(0)}% of group)`)}"></div>`;
      }
      h += `</div><div class="val">${fmtB(g.total)}</div></div>`;
    }
    $("#mem-chart").innerHTML = budgetMeter() + h;
    $$("#mem-chart .seg").forEach((s) => { s.addEventListener("mouseenter", (e) => showTip(s.dataset.tip, e)); s.addEventListener("mouseleave", hideTip); });
    const rows = D.memory.entries.slice().sort((a, b) => b.bytes - a.bytes);
    $("#mem-table").innerHTML = `<table class="t"><thead><tr><th>Group</th><th>Category</th><th>Resource</th><th class="num">Bytes</th><th class="num">Suggested</th></tr></thead><tbody>` +
      rows.map((r) => `<tr><td>${esc(r.group)}</td><td>${esc(r.category)}</td><td class="mono">${esc(r.target)}</td><td class="num">${fmtB(r.bytes)}</td><td class="num">${r.suggested != null ? fmtB(r.suggested) : "–"}</td></tr>`).join("") + "</tbody></table>";
  })();

  // ---------------------------------------------------------------- findings
  const TAB_LABEL = Object.fromEntries($$("#tabs button").map((b) => [b.dataset.tab, b.textContent.trim()]));
  const itemByTarget = {};
  for (const i of D.items) (itemByTarget[i.target] = itemByTarget[i.target] || []).push(i);
  const ITEM_TAB = { queue: "queues", "buffer-pool": "buffers", "buffer-bin": "buffers", comqueue: "comqueue", table: "tables", "static-memory": "static", "tlm-packet": "static" };
  const CATEGORY_TAB = { queue: "queues", buffer: "buffers", comqueue: "comqueue", rategroup: "rategroups", table: "tables", config: "tables", memory: "static", stack: "rategroups", health: "rategroups" };
  // The tab that shows a finding's target: rate groups by name, then the target's sizing item, then the category.
  function findingTab(f) {
    if (f.rule === "M014" || f.rule === "M015") return "overview";
    if (D.rate_groups.some((r) => r.instance === f.target)) return "rategroups";
    if (D.pools.some((p) => p.instance === f.target)) return "buffers";
    const items = itemByTarget[f.target] || [];
    const own = items.find((i) => ITEM_TAB[i.category] === CATEGORY_TAB[f.category]) || items[0];
    if (own && ITEM_TAB[own.category]) return ITEM_TAB[own.category];
    return CATEGORY_TAB[f.category] || (instByName[f.target] ? "graph" : "overview");
  }
  function jumpTo(f) {
    const tab = findingTab(f);
    selectTab(tab, true);
    if (tab === "graph") { focusNode(f.target); return; }
    $$(".flash").forEach((e) => e.classList.remove("flash"));
    const el = $$(`#tab-${tab} [data-inst]`).find((e) => e.dataset.inst === f.target);
    if (!el) { window.scrollTo({ top: 0 }); return; }
    el.scrollIntoView({ block: "center" });
    void el.offsetWidth;  // restart the animation when the same target is opened twice
    el.classList.add("flash");
  }
  // Comparison with a baseline run (--baseline): status per finding, parallel to D.findings.
  const CMP = D.comparison;
  const CHANGE = {
    new: { label: "New", cls: "chg-new" }, worse: { label: "Worse", cls: "chg-new" },
    changed: { label: "Changed", cls: "chg-changed" }, unchanged: null,
  };
  const changeOf = (i) => (CMP && i != null ? CMP.status[i] : "unchanged");
  function changeBadge(i) {
    const c = CHANGE[changeOf(i)];
    if (!c) return "";
    const was = CMP.changed[String(i)];
    const tip = was ? "Baseline: " + was.fields.map((k) => `${k} ${was.before[k] ?? "–"}`).join(", ") : "Not in the baseline";
    return `<span class="chg ${c.cls}" title="${esc(tip)}">${c.label}</span>`;
  }
  function findingHTML(f, i, opts) {
    const was = CMP && i != null ? CMP.changed[String(i)] : null;
    const before = was && (was.fields.includes("current") || was.fields.includes("suggested"))
      ? `<div class="small was">was ${fmt(was.before.current)} → ${fmt(was.before.suggested)}</div>` : "";
    const cs = f.current != null || f.suggested != null
      ? `<div class="cs">${fmt(f.current)} <span class="arrow">→</span> <b>${fmt(f.suggested)}</b> ${esc(f.unit || "")}${before}</div>` : "<div></div>";
    const go = i != null ? ` clickable" data-fi="${i}" title="Open ${esc(f.target)} in the ${esc(TAB_LABEL[findingTab(f)] || "report")} tab` : "";
    return `<div class="finding${go}"><div>${sevBadge(f.severity)}${changeBadge(i)}<div class="meta">${esc(f.rule)} · ${esc(f.category)}${f.evidence !== "static" ? " · " + esc(f.evidence) : ""}</div></div>
      <div><div class="ttl">${esc(f.title)} <span class="meta mono">${esc(f.target)}</span></div><div class="msg">${esc(f.message)}</div>${f.rationale ? `<div class="why">${esc(f.rationale)}</div>` : ""}${(f.config_refs || []).map((r) => `<div class="why where">${esc(r.key)} ${whereHTML(r)}</div>`).join("")}${eventsHTML(f)}${hintHTML(f, (opts || {}).noPath ? null : i)}</div>${cs}</div>`;
  }
  // GDS events from the run that back a finding up (E rules already describe their own events in the message).
  function eventsHTML(f) {
    if (!(f.events || []).length || /^E\d/.test(f.rule)) return "";
    return `<div class="why seen">Seen in the run: ${f.events.map((e) => `<span class="mono" title="${esc(e.message)}">${esc(e.name)}</span> ×${e.count}`).join(", ")}</div>`;
  }
  // True when an override actually changes the value (a whole replaced file also repeats unchanged values).
  const changes = (src, value) => (src.overrides || []).some((o) => o.value == null || value == null || o.value !== value);
  // Where an instance's queue size / stack size / priority comes from: the constant it names, and its file and line.
  function sizeSrcHTML(i, attr) {
    const s = ((instByName[i] || {}).size_sources || {})[attr];
    if (!s) return "–";
    const tip = `${s.display}:${s.line}` + (s.overrides || []).map((o) => `\noverrides ${o.display}:${o.line} = ${o.value != null ? o.value : o.expr}`).join("");
    const v = (instByName[i] || {})[attr];
    return `<span class="mono small" title="${esc(tip)}">${esc(s.key || `${s.display.split("/").pop()}:${s.line}`)}${changes(s, v) ? ' <span title="overrides a different value">↺</span>' : ""}</span>`;
  }
  // Where a config value is defined (as the F´ build resolves overrides), and what it replaced.
  function whereHTML(src, long) {
    if (!src) return "–";
    const at = `<span class="mono" title="${esc(src.file)}">${esc(src.display || src.file)}:${src.line}</span>`;
    const expr = (src.expr || "").trim();
    const val = src.value != null ? String(src.value) : null;
    const ov = (src.overrides || []).map((o) => `<span class="mono" title="${esc(o.file)}">${esc(o.display)}:${o.line}</span> = ${esc(o.value != null ? fmt(o.value) : o.expr)}`);
    return (long ? "" : "set in ") + at + (expr && expr !== val && !/^-?\d+$/.test(expr) ? ` <span class="small mono">= ${esc(expr)}</span>` : "") +
      (ov.length ? `${long ? "<br>" : ","} <span class="small">overrides ${ov.join("; ")}</span>` : "") +
      ((src.also || []).length ? `<br><span class="small cfg-also" title="Two configuration headers the build uses define this name">also in ${esc(src.also.join(", "))}</span>` : "");
  }
  // Hints-file snippet: copy it to answer (e.g. [alloc]) or accept ([ignore]) the finding.
  function hintHTML(f, i) {
    const ps = i != null ? pathsOfFinding[i] : null;
    const path = ps ? `<button class="btn btn-xs p-open" data-path="${esc(byWorst(ps)[0].id)}" title="Lay out the path this finding is on${ps.length > 1 ? ` (one of ${ps.length})` : ""}">↦ Show path</button>` : "";
    if (!f.hint) return path ? `<div class="hint-row">${path}</div>` : "";
    const kind = f.hint.startsWith("[ignore]") ? "Copy ignore hint" : "Copy hint";
    return `<div class="hint-row">${path}<button class="btn btn-xs copy-hint" data-hint="${esc(f.hint)}" title="Copy a hints-file entry for this finding">⧉ ${kind}</button>
      <details class="hint-show"><summary>show</summary><pre class="mono">${esc(f.hint)}</pre></details></div>`;
  }
  async function copyHint(btn) {
    const text = btn.dataset.hint;
    let ok = false;
    try { await navigator.clipboard.writeText(text); ok = true; } catch (e) {
      // file:// pages may not get clipboard access: fall back to a selected textarea
      const ta = document.createElement("textarea");
      ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { ok = document.execCommand("copy"); } catch (e2) { ok = false; }
      ta.remove();
    }
    const label = btn.textContent;
    btn.textContent = ok ? "✓ Copied" : "Copy failed: use show";
    setTimeout(() => { btn.textContent = label; }, 1500);
  }
  // Repeated findings (same rule and severity) collapse into one expandable group.
  const GROUP_MIN = 3;
  function groupedHTML(list) {
    const groups = new Map();
    for (const f of list) {
      const k = f.rule + "|" + f.severity;
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(f);
    }
    const done = new Set();
    let h = "";
    for (const f of list) {
      const k = f.rule + "|" + f.severity;
      if (done.has(k)) continue;
      const g = groups.get(k);
      if (g.length < GROUP_MIN) { h += findingHTML(f, D.findings.indexOf(f)); continue; }
      done.add(k);
      const changed = CMP ? g.filter((x) => changeOf(D.findings.indexOf(x)) !== "unchanged").length : 0;
      const ids = g.map((x) => `${x.rule} ${x.target}`);
      const all = `[ignore]   # accepted: ${g[0].title} (${g.length} findings)\nfindings = [\n` + ids.map((s) => `  ${JSON.stringify(s)},`).join("\n") + `\n]`;
      h += `<details class="fgroup"><summary><div class="finding group-head"><div>${sevBadge(f.severity)}${changed ? `<span class="chg chg-changed">${changed} changed</span>` : ""}<div class="meta">${esc(f.rule)} · ${esc(f.category)}</div></div>
        <div><div class="ttl">${esc(f.title)} <span class="count">× ${g.length}</span></div>
        <div class="msg mono small">${g.slice(0, 6).map((x) => esc(short(x.target))).join(", ")}${g.length > 6 ? `, and ${g.length - 6} more` : ""}</div>
        <div class="hint-row"><button class="btn btn-xs copy-hint" data-hint="${esc(all)}" title="Copy an [ignore] entry accepting all ${g.length}">⧉ Copy ignore hint for all ${g.length}</button></div></div><div></div></div></summary>
        <div class="group-body">${g.map((x) => findingHTML(x, D.findings.indexOf(x))).join("")}</div></details>`;
    }
    return h;
  }
  function resolvedHTML(sev, cat) {
    if (!CMP) return "";
    const list = CMP.resolved.filter((f) => sev.has(f.severity) && (!cat || f.category === cat));
    if (!list.length) return "";
    return `<details class="resolved"><summary>${list.length} resolved since the baseline</summary>` +
      list.map((f) => `<div class="finding resolved-row"><div>${sevBadge(f.severity)}<span class="chg chg-resolved">Resolved</span><div class="meta">${esc(f.rule)} · ${esc(f.category)}</div></div>
        <div><div class="ttl">${esc(f.title)} <span class="meta mono">${esc(f.target)}</span></div><div class="msg">${esc(f.message)}</div></div>
        <div class="cs">${f.current != null || f.suggested != null ? `${fmt(f.current)} <span class="arrow">→</span> ${fmt(f.suggested)} ${esc(f.unit || "")}` : ""}</div></div>`).join("") + "</details>";
  }
  if (CMP) {
    const b = CMP.baseline || {}, bd = b.deployment || {}, n = CMP.counts;
    const when = [bd.topology, (b.build || {}).describe || (b.build || {}).commit].filter(Boolean).join(" · ");
    $("#cmp-banner").innerHTML = `<b>Compared with</b> <span class="mono">${esc(CMP.source.split("/").pop())}</span>${when ? ` <span class="small">(${esc(when)})</span>` : ""}:
      <span class="chg chg-new">${n.new} new</span> <span class="chg chg-resolved">${n.resolved} resolved</span>
      <span class="chg chg-changed">${n.changed} changed</span> <span class="small">${n.unchanged} unchanged</span>`;
    $("#cmp-banner").hidden = false;
  }
  // Warning and fatal events from the GDS event logs, and which checks used them.
  (function eventsCard() {
    const E = D.events;
    if (!E) return;
    const rows = E.warnings;
    const sevCls = { FATAL: "error", WARNING_HI: "error", WARNING_LO: "warning" };
    $("#events-body").innerHTML = rows.length
      ? `<table class="t"><thead><tr><th>Event</th><th>Severity</th><th class="num">Count</th><th>First</th><th>Last</th><th>Used by</th><th>Message</th></tr></thead><tbody>` +
        rows.map((r) => `<tr><td class="mono">${esc(r.name)}</td><td>${sevCls[r.severity] ? `<span class="status"><span class="sev-dot" style="background:var(${SEV[sevCls[r.severity]].color})"></span>${esc(r.severity)}</span>` : esc(r.severity)}</td>
          <td class="num">${fmt(r.count)}</td><td class="mono small nowrap">${esc(r.first)}</td><td class="mono small nowrap">${esc(r.last)}</td>
          <td>${r.rules.length ? `<span class="mono">${esc(r.rules.join(", "))}</span>` : '<span class="small">not used</span>'}</td><td class="small">${esc(r.message)}</td></tr>`).join("") + "</tbody></table>"
      : `<p class="hint">✓ No warning or fatal events in ${fmt(E.lines)} events.</p>`;
    $("#events-card").hidden = false;
  })();
  (function findings() {
    const cats = [...new Set(D.findings.map((f) => f.category))].sort();
    $("#find-filters").innerHTML = ["error", "warning", "info"].map((s) => `<label><input type="checkbox" data-sev="${s}" checked> ${sevBadge(s)}</label>`).join("") +
      `<select id="f-cat"><option value="">All categories</option>${cats.map((c) => `<option>${esc(c)}</option>`).join("")}</select>` +
      (CMP ? `<label><input type="checkbox" id="f-changed"> Changes only</label>` : "") +
      `<label title="Collapse ${GROUP_MIN} or more findings of the same rule and severity"><input type="checkbox" id="f-group" checked> Group repeated findings</label>`;
    const draw = () => {
      const sev = new Set($$("#find-filters input[data-sev]").filter((x) => x.checked).map((x) => x.dataset.sev));
      const cat = $("#f-cat").value;
      const onlyChanged = CMP && $("#f-changed").checked;
      const list = D.findings.filter((f, i) => sev.has(f.severity) && (!cat || f.category === cat) && (!onlyChanged || changeOf(i) !== "unchanged"));
      const body = $("#f-group").checked ? groupedHTML(list) : list.map((f) => findingHTML(f, D.findings.indexOf(f))).join("");
      $("#findings").innerHTML = (list.length ? body : `<p class="hint">${D.findings.length ? "No findings match the filters." : "✓ No sizing findings."}</p>`)
        + resolvedHTML(sev, cat);
    };
    $$("#find-filters input, #find-filters select").forEach((x) => x.addEventListener("change", draw));
    $("#findings").addEventListener("click", (ev) => {
      const btn = ev.target.closest(".copy-hint");
      if (btn) { ev.preventDefault(); ev.stopPropagation(); copyHint(btn); return; }
      if (ev.target.closest(".hint-show, .group-head")) return;
      const row = ev.target.closest(".finding[data-fi]");
      if (row && !window.getSelection().toString()) jumpTo(D.findings[Number(row.dataset.fi)]);
    });
    draw();
  })();

  // ---------------------------------------------------------------- item tables
  function ubar(cur, need, sug) {
    if (cur == null || need == null) return "";
    const max = Math.max(cur, need, sug || 0, 1);
    const color = need > cur ? "var(--status-critical)" : "var(--series-1)";
    return `<span class="ubar" title="needed ${need} of ${cur}"><span class="fill" style="width:${Math.min(100, 100 * need / max)}%;background:${color}"></span><span class="tick" style="left:calc(${100 * cur / max}% - 1px)"></span></span>`;
  }
  function itemTable(items, opts) {
    opts = opts || {};
    if (!items.length) return `<p class="hint">None in this deployment.</p>`;
    return `<table class="t"><thead><tr><th>${opts.first || "Item"}</th>${opts.extraHead || ""}<th class="num">Current</th><th class="num">Needed</th><th>Need vs current</th><th class="num">Suggested</th><th>Status</th><th class="num">Memory</th><th class="num">At suggested</th><th>Basis</th></tr></thead><tbody>` +
      items.map((i) => `<tr class="${opts.click ? "clickable" : ""}" data-inst="${esc(i.target)}"><td class="mono">${esc(opts.labelFn ? opts.labelFn(i) : i.label)}</td>${opts.extraCell ? opts.extraCell(i) : ""}
        <td class="num">${fmt(i.current)}</td><td class="num">${fmt(i.needed)}${i.observed != null ? `<div class="small">obs. ${fmt(i.observed)}</div>` : ""}</td><td>${ubar(i.current, i.needed, i.suggested)}</td>
        <td class="num"><b>${fmt(i.suggested)}</b>${i.risk_suggested ? `<div class="small" title="Depth that rules out overflow from buffer pools or link reads; see the findings">risk ${fmt(i.risk_suggested)}</div>` : ""}</td><td>${statusBadge(i.status)}</td><td class="num">${fmtB(i.memory_current)}</td><td class="num">${fmtB(i.memory_suggested)}</td><td class="basis">${esc(i.basis)}</td></tr>`).join("") + "</tbody></table>";
  }
  function wireClicks(root) {
    $$("tr.clickable", root).forEach((tr) => tr.addEventListener("click", () => { selectTab("graph"); focusNode(tr.dataset.inst); }));
  }

  const statusOrder = { low: 0, risk: 1, high: 2, unknown: 3, ok: 4 };
  const queues = D.items.filter((i) => i.category === "queue").sort((a, b) => statusOrder[a.status] - statusOrder[b.status] || a.target.localeCompare(b.target));
  $("#queues-body").innerHTML = itemTable(queues, {
    first: "Instance", click: true, labelFn: (i) => i.target,
    extraHead: "<th>Kind</th><th class=\"num\">Msg size</th><th title='The constant the queue depth comes from; hover for its file and what it overrides'>Depth from</th>" + (P.length ? "<th>Paths</th>" : ""),
    extraCell: (i) => `<td>${esc(i.extra.kind)}</td><td class="num">${fmtB(i.extra.msg_size)}</td><td>${sizeSrcHTML(i.target, "queue_size")}</td>` + (P.length ? `<td>${pathLinks(pathsThrough(i.target), true, short(i.target))}</td>` : ""),
  });
  wireClicks($("#queues-body"));

  // buffer pools
  (function buffers() {
    const pools = D.items.filter((i) => i.category === "buffer-pool");
    if (!pools.length) { $("#buffers-body").innerHTML = `<div class="card"><p class="hint">No Svc.BufferManager instances in this deployment.</p></div>`; return; }
    $("#buffers-body").innerHTML = pools.map((p) => {
      const bins = p.extra.bins || [];
      const reqs = Object.entries(p.extra.requests || {});
      const maxSize = Math.max(1, ...bins.map((b) => b.size || 0), ...reqs.map(([, r]) => r.size || 0));
      const binRows = bins.map((b, i) => {
        const users = reqs.filter(([, r]) => r.size != null && b.size != null && r.size <= b.size).map(([a]) => short(a));
        return `<tr><td class="num">${i}</td><td class="num">${fmt(b.size)} B</td><td class="num">${fmt(b.count)}</td><td class="num">${fmtB((b.size || 0) * (b.count || 0))}</td>
          <td><span class="ubar" style="width:160px"><span class="fill" style="width:${100 * (b.size || 0) / maxSize}%"></span>${reqs.filter(([, r]) => r.size).map(([a, r]) => `<span class="tick" title="${esc(short(a))}: ${r.size} B" style="left:calc(${100 * r.size / maxSize}% - 1px)"></span>`).join("")}</span></td>
          <td class="basis">${users.length ? "fits " + esc(users.join(", ")) : "no modelled client"}</td><td class="small mono">${esc(b.size_expr)} × ${esc(b.count_expr)}</td></tr>`;
      }).join("");
      const reqRows = reqs.map(([a, r]) => `<tr class="clickable" data-inst="${esc(a)}"><td class="mono">${esc(a)}</td><td class="num">${r.size != null ? fmt(r.size) + " B" : "unknown"}</td><td class="num">${fmt(r.held)}</td><td class="basis">${esc(r.basis)}<div class="small">in flight: ${esc((r.path || []).join(" + "))}</div></td><td>${pathLinks(P.filter((x) => x.kind === "buffer" && x.subject === p.target && x.stages[0].instance === a)) || "–"}</td></tr>`).join("");
      const fs = findingsFor(p.target);
      return `<div class="card" data-inst="${esc(p.target)}"><h2 class="mono">${esc(p.target)}</h2>
        <div class="kv"><div>Buffers</div><div>${fmt(p.current)} total · ${fmtB(p.memory_current)}</div>
        <div>Needed</div><div>${fmt(p.needed)} <span class="small">(${esc(p.basis)})</span></div>
        <div>Suggested</div><div><b>${fmt(p.suggested)}</b>${p.extra.suggested_bin_size ? ` × ${p.extra.suggested_bin_size} B (${fmtB(p.memory_suggested)})` : ""} ${statusBadge(p.status)}</div>
        <div>Returned by</div><div class="mono">${esc((p.extra.returners || []).join(", ") || "–")}</div></div>
        <h3>Bins</h3><p class="hint">Bar = bin size; ticks = largest request of each client. BufferManager gives out the first free buffer that fits, scanning bins in order.</p>
        <table class="t"><thead><tr><th class="num">#</th><th class="num">Size</th><th class="num">Count</th><th class="num">Memory</th><th>Size vs requests</th><th>Used by</th><th>Configured as</th></tr></thead><tbody>${binRows}</tbody></table>
        <h3>Clients (allocators)</h3><table class="t"><thead><tr><th>Instance</th><th class="num">Largest request</th><th class="num">Max in flight</th><th>Basis</th><th>Paths</th></tr></thead><tbody>${reqRows || '<tr><td colspan="5" class="hint">No allocators connected.</td></tr>'}</tbody></table>
        ${fs.length ? "<h3>Findings</h3>" + fs.map((f) => findingHTML(f)).join("") : ""}</div>`;
    }).join("");
    wireClicks($("#buffers-body"));
  })();

  // ComQueue
  (function comq() {
    const items = D.items.filter((i) => i.category === "comqueue");
    $("#comqueue-body").innerHTML = itemTable(items, {
      first: "Entry", extraHead: "<th>Sources</th><th class=\"num\">Priority</th><th class=\"num\">Entry size</th>" + (P.length ? "<th>Paths</th>" : ""),
      extraCell: (i) => `<td class="mono">${esc((i.extra.sources || []).join(", ") || "–")}</td><td class="num">${fmt(i.extra.priority)}</td><td class="num">${fmtB(i.extra.entry_size)}</td>`
        + (P.length ? `<td>${pathLinks(P.filter((p) => p.kind === "downlink" && p.subject === i.target && i.label === `${p.subject} ${p.entry}`), true)}</td>` : ""),
    }) + D.comqueues.flatMap((c) => c.notes).map((n) => `<p class="hint">note: ${esc(n)}</p>`).join("");
  })();

  // Rate groups
  (function rgs() {
    if (!D.rate_groups.length) { $("#rategroups-body").innerHTML = `<p class="hint">No rate groups found.</p>`; return; }
    const note = dep.base_rate_inferred ? `<p class="hint">Driver tick inferred as ${dep.base_rate_hz} Hz from the rate group names and dividers (pass <code>--base-rate-hz</code> to override).</p>` : dep.base_rate_assumed ? `<p class="hint">Rates assume a 1 Hz driver tick (pass <code>--base-rate-hz</code> for real rates); dividers come from the deployment's <code>DividerSet</code>.</p>` : "";
    $("#rategroups-body").innerHTML = note + `<table class="t"><thead><tr><th>Rate group</th><th>Driver</th><th class="num">Divider</th><th class="num">Rate</th><th class="num">Priority</th><th class="num">Core</th><th>Members (in call order)</th><th>Findings</th></tr></thead><tbody>` +
      D.rate_groups.map((r) => `<tr class="clickable" data-inst="${esc(r.instance)}"><td class="mono">${esc(r.instance)}</td><td class="mono">${esc(r.driver ? short(r.driver) + (r.driver_index != null ? `[${r.driver_index}]` : "") : "–")}</td>
        <td class="num">${fmt(r.divider)}</td><td class="num">${r.rate_hz ? r.rate_hz.toPrecision(3) + " Hz" : "–"}</td><td class="num">${fmt(r.priority)}</td><td class="num">${instByName[r.instance] && instByName[r.instance].cpu != null ? instByName[r.instance].cpu : "any"}</td>
        <td class="mono small">${r.members.map(([i, p], k) => `${k}: ${esc(i)}.${esc(p)}${instByName[i] && instByName[i].kind !== "passive" ? " (async)" : ""}`).join("<br>")}</td>
        <td>${findingsFor(r.instance).map((f) => `<div title="${esc(f.message)}">${sevBadge(f.severity)} ${esc(f.title)}</div>`).join("") || "–"}</td></tr>`).join("") + "</tbody></table>";
    wireClicks($("#rategroups-body"));
  })();

  // Stack column of the task table: configured size, and measured use from the [stack_used] hints.
  function stackCell(t) {
    if (t.stack_default) return `<span title="No stack size set: the thread gets the OS default (S001)">OS default</span> ${statusBadge("risk")}`;
    if (t.stack_size == null) return "–";
    let h = fmtB(t.stack_size);
    if (t.stack_used != null) {
      const pct = (100 * t.stack_used / t.stack_size).toFixed(0);
      const sugg = t.stack_suggested != null && ["high", "low", "risk"].includes(t.stack_status) ? ` · suggested <b>${fmtB(t.stack_suggested)}</b>` : "";
      h += `<div class="small">${fmtB(t.stack_used)} used (${pct}%)${sugg} ${statusBadge(t.stack_status)}</div>`;
    }
    return h;
  }

  // Task priorities: every thread (active components and driver read threads), highest priority first.
  (function tasks() {
    const T = D.tasks || [];
    $("#tasks-card").style.display = T.length ? "" : "none";
    if (!T.length) return;
    const order = D.lower_priority_is_higher ? "lower number = higher priority" : "higher number = higher priority";
    const role = (t) => t.is_rate_group ? `rate group${t.rate_hz ? ` @ ${t.rate_hz.toPrecision(3)} Hz` : ""}`
      : t.driven_by.length ? `driven by ${t.driven_by.map((r) => esc(short(r))).join(", ")}` : "–";
    // Group by core (pinned cores in order, then unpinned threads); T is already sorted highest priority first.
    const groups = new Map();
    [...new Set(T.map((t) => t.cpu))].sort((x, y) => x == null ? 1 : y == null ? -1 : x - y)
      .forEach((c) => groups.set(c, T.filter((t) => t.cpu === c)));
    const body = [...groups].map(([cpu, ts]) => {
      const counts = {};
      ts.forEach((t) => { if (t.priority != null) counts[t.priority] = (counts[t.priority] || 0) + 1; });
      let rank = 0, prev;
      const head = cpu == null ? "Any core (not pinned; the scheduler can run these on any core, alongside the pinned threads)" : `Core ${cpu}`;
      return `<tr class="group-row"><th colspan="8">${head} · ${ts.length} thread${ts.length === 1 ? "" : "s"}</th></tr>` + ts.map((t, k) => {
        if (t.priority != null && t.priority !== prev) { rank = k + 1; prev = t.priority; }
        return `<tr class="clickable" data-inst="${esc(t.name)}"><td class="num">${t.priority == null ? "–" : rank}</td><td class="mono">${esc(t.name)}</td><td class="mono small">${esc(t.component)}</td>
        <td class="small">${esc(t.kind)}</td><td class="num">${t.priority == null ? "unknown" : fmt(t.priority)}${t.priority != null && counts[t.priority] > 1 ? ' <span class="small">(shared)</span>' : ""}</td>
        <td class="num">${stackCell(t)}</td><td class="num">${t.queue_size != null ? fmt(t.queue_size) : "–"}</td>
        <td class="small">${t.is_rate_group ? "<b>" + role(t) + "</b>" : role(t)}</td></tr>`;
      }).join("");
    }).join("");
    const unknown = T.filter((t) => t.priority == null).length;
    const measured = T.filter((t) => t.stack_used != null).length;
    $("#tasks-body").innerHTML = `<p class="hint">${fmt(T.length)} thread(s), grouped by core and sorted highest priority first within each core (${order}). Ranks are per core; ties share a rank and are marked "shared".${unknown ? ` ${unknown} priority(ies) unknown, listed last in their group.` : ""}
      ${measured ? `Stack use is measured for ${measured} thread(s) (<code>[stack_used]</code> hints).` : "Stack use is not measured; add peaks under <code>[stack_used]</code> in the hints file to check the stack sizes."}</p>` +
      `<table class="t"><thead><tr><th class="num">Rank</th><th>Task</th><th>Component</th><th>Type</th><th class="num">Priority</th><th class="num">Stack</th><th class="num">Queue</th><th>Role</th></tr></thead><tbody>` +
      body + "</tbody></table>";
    wireClicks($("#tasks-body"));
  })();

  // Static resources (StaticMemory blocks, telemetry packets)
  (function staticResources() {
    const mem = D.items.filter((i) => i.category === "static-memory");
    const pkts = D.items.filter((i) => i.category === "tlm-packet");
    $("#static-mem-card").style.display = mem.length ? "" : "none";
    $("#tlm-pkt-card").style.display = pkts.length ? "" : "none";
    $("#static-mem-body").innerHTML = itemTable(mem, {
      first: "Instance", click: true, labelFn: (i) => i.target,
      extraHead: "<th>Clients (largest request)</th>",
      extraCell: (i) => `<td class="mono small">${Object.entries((i.extra || {}).clients || {}).map(([c, r]) => `${esc(short(c))}: ${r.size != null ? fmt(r.size) + " B" : "unknown"}`).join("<br>") || "–"}</td>`,
    }) + mem.map((i) => i.extra && i.extra.block != null ? `<p class="hint">${esc(short(i.target))}: block size ${fmt(i.extra.block)} B</p>` : "").join("");
    wireClicks($("#static-mem-body"));
    $("#tlm-pkts-body").innerHTML = itemTable(pkts, { first: "Packet", labelFn: (i) => i.label.replace(/^telemetry packet /, "") });
  })();

  // Tables / config
  const srcOf = (k) => { const s = (D.config_sources || {})[k]; return s && typeof s === "object" ? s : null; };
  $("#tables-body").innerHTML = itemTable(D.items.filter((i) => i.category === "table"), {
    first: "Setting", extraHead: "<th>Defined at</th>",
    extraCell: (i) => `<td class="small">${whereHTML(srcOf(i.target) && { ...srcOf(i.target), value: i.current }, true)}</td>`,
  });
  const cfgRow = (k, v, kind) => { const s = srcOf(k); return `<tr data-q="${esc((k + " " + (s ? s.display : "") + " " + v).toLowerCase())}" data-ov="${s && changes(s, v) ? 1 : 0}"><td class="mono">${esc(k)}</td><td class="num">${fmt(v)}</td><td class="small" style="white-space:nowrap">${kind}</td><td class="small">${s ? whereHTML({ ...s, value: v }, true) : "–"}</td></tr>`; };
  const cfgEntries = [...Object.entries(D.constants).map(([k, v]) => [k, v, "FPP constant"]), ...Object.entries(D.config).map(([k, v]) => [k, v, "C++ header"])];
  const byFile = {};
  for (const e of cfgEntries) { const s = srcOf(e[0]); const f = s ? s.display : "(location unknown)"; (byFile[f] = byFile[f] || []).push(e); }
  const fileOrder = Object.keys(byFile).sort((a, b) => (a.startsWith("fprime/") - b.startsWith("fprime/")) || a.localeCompare(b));
  $("#config").innerHTML = (dep.build_dir ? `<p class="hint">Read as built in <span class="mono">${esc(dep.build_dir)}</span>: each value comes from the configuration file that build compiled, shown as the source file it was copied from.${(dep.build_checks || []).length ? ` <b>${dep.build_checks.length} file(s) differ from the source-tree resolution</b>; see the K001/K002 findings.` : " Every configuration file matches the source-tree resolution."}</p>` : "") +
    `<p class="hint">Each value comes from the file the F´ build uses: a <code>CONFIGURATION_OVERRIDES</code> file replaces the same-named file from F´, a library or a subtopology as a whole, and the last registration wins (platform → framework → libraries → project). Grouped by defining file, project files first. Hover a path for the full path.</p>` +
    `<div class="filters"><input type="search" id="config-filter" placeholder="Filter by name, file or value…" aria-label="Filter configuration values">` +
    `<label class="small"><input type="checkbox" id="config-ov"> only values an override changed</label> <span class="small" id="config-count"></span></div>` +
    `<table class="t" id="config-table"><thead><tr><th>Name</th><th class="num">Value</th><th>Kind</th><th>Defined at</th></tr></thead><tbody>` +
    fileOrder.map((f) => `<tr class="grp"><td colspan="4" class="mono small"><b>${esc(f)}</b> <span class="small">(${byFile[f].length})</span></td></tr>` +
      byFile[f].sort((x, y) => x[0].localeCompare(y[0])).map(([k, v, kind]) => cfgRow(k, v, kind)).join("")).join("") + "</tbody></table>";
  function filterConfig() {
    const q = $("#config-filter").value.trim().toLowerCase();
    const ov = $("#config-ov").checked;
    let grp = null, shown = 0, total = 0;
    const flush = () => { if (grp) grp.style.display = shown ? "" : "none"; };
    $$("#config-table tbody tr").forEach((tr) => {
      if (tr.classList.contains("grp")) { flush(); grp = tr; shown = 0; return; }
      // every space-separated term must match (name, file or value)
      const hit = q.split(/\s+/).every((t) => !t || tr.dataset.q.includes(t)) && (!ov || tr.dataset.ov === "1");
      tr.style.display = hit ? "" : "none"; shown += hit; total += hit;
    });
    flush();
    $("#config-count").textContent = q || ov ? `${fmt(total)} of ${fmt(cfgEntries.length)} shown` : `${fmt(cfgEntries.length)} values`;
  }
  $("#config-filter").addEventListener("input", filterConfig);
  $("#config-ov").addEventListener("change", filterConfig);
  filterConfig();
  // Configuration modules: every register_fprime_config found, in processing order, and which of its files the build uses.
  const MODS = dep.config_modules || [];
  $("#config-modules").innerHTML = MODS.length ? `<p class="hint">Every configuration module found, in the order the build processes them. A file marked <i>replaced</i> lost to a later registration of the same name. If a module of yours is missing, its <code>register_fprime_config</code> call was not found: it must be in a <code>CMakeLists.txt</code> under the project, a library, the framework or the deployment, and list its files literally or through <code>set()</code> / <code>list(APPEND)</code> / <code>file(GLOB)</code> variables of the same file.</p>` +
    `<table class="t"><thead><tr><th>Module</th><th>Tier</th><th>Files</th></tr></thead><tbody>` +
    MODS.map((m) => `<tr><td class="mono small">${esc(m.dir)}${m.how !== "cmake" ? ` <span class="small">(${esc(m.how.replace("_", " "))})</span>` : ""}</td><td class="small">${esc(m.tier)}</td><td class="small">${m.files.map((f) => `<span class="mono" title="${esc(f.display)}">${esc(f.name)}</span>${f.override ? ' <span class="small">override</span>' : ""}${f.used ? "" : ` <span class="small cfg-also" title="replaced by ${esc(f.replaced_by || "")}">replaced</span>`}`).join(" · ")}</td></tr>`).join("") + "</tbody></table>"
    : `<p class="hint">No configuration modules found.</p>`;

  // Parameters: one row per parameter, sortable by any column, largest first.
  (function parameters() {
    const rows = D.instances.flatMap((i) => (i.params || []).map((p) => ({ ...p, instance: i.name, component: i.component })));
    $("#params-card").style.display = rows.length ? "" : "none";
    if (!rows.length) return;
    const cap = D.constants.FW_PARAM_BUFFER_MAX_SIZE != null ? D.constants.FW_PARAM_BUFFER_MAX_SIZE : D.config.FW_PARAM_BUFFER_MAX_SIZE;
    const stored = rows.filter((p) => !p.external);
    const total = stored.reduce((a, p) => a + (p.bytes || 0), 0);
    const over = rows.filter((p) => cap != null && p.bytes != null && p.bytes > cap);
    const unknown = rows.filter((p) => p.bytes == null).length;
    const hex = (n) => n == null ? "–" : "0x" + n.toString(16).toUpperCase();
    const maxBytes = Math.max(1, cap || 0, ...rows.map((p) => p.bytes || 0));
    const COLS = [
      { key: "instance", label: "Instance" },
      { key: "name", label: "Parameter" },
      { key: "id", label: "ID", num: true },
      { key: "type", label: "Type" },
      { key: "bytes", label: "Size", num: true },
      { key: "bytes", label: cap != null ? `vs FW_PARAM_BUFFER_MAX_SIZE (${cap} B)` : "", bar: true },
      { key: "external", label: "Stored in" },
    ];
    let sortKey = "bytes", sortDir = -1, query = "";
    const cmp = (a, b) => {
      const x = a[sortKey], y = b[sortKey];
      if (x == null && y == null) return 0;
      if (x == null) return 1; // unknown sizes always sort last
      if (y == null) return -1;
      return sortDir * (typeof x === "string" ? x.localeCompare(y) : Number(x) - Number(y));
    };
    $("#params-summary").innerHTML = `${fmt(rows.length)} parameter${rows.length === 1 ? "" : "s"} on ${fmt(new Set(rows.map((p) => p.instance)).size)} instance(s).
      The parameter database holds ${fmt(stored.length)} of them, ${fmtB(total)} of serialized values; external parameters are stored by their component.` +
      (cap != null ? ` Each value must fit FW_PARAM_BUFFER_MAX_SIZE (${fmt(cap)} B)${over.length ? `: <b>${over.length} ${over.length === 1 ? "does" : "do"} not</b>` : ""}.` : "") +
      (unknown ? ` ${unknown} size(s) unknown.` : "");
    function render() {
      const q = query.trim().toLowerCase();
      const shown = rows.filter((p) => !q || [p.instance, p.name, p.type, p.component].some((v) => String(v).toLowerCase().includes(q)))
        .sort((a, b) => cmp(a, b) || a.instance.localeCompare(b.instance) || a.name.localeCompare(b.name));
      const head = COLS.map((c) => {
        if (c.bar) return `<th>${esc(c.label)}</th>`;
        const active = c.key === sortKey;
        const sort = active ? (sortDir < 0 ? "descending" : "ascending") : "none";
        return `<th class="sortable${c.num ? " num" : ""}" aria-sort="${sort}"><button type="button" data-key="${c.key}">${esc(c.label)}<span class="sort-ind">${active ? (sortDir < 0 ? "▼" : "▲") : "↕"}</span></button></th>`;
      }).join("");
      const body = shown.map((p) => {
        const big = cap != null && p.bytes != null && p.bytes > cap;
        const bar = p.bytes == null ? "" : `<span class="ubar" title="${p.bytes} B${cap != null ? ` of ${cap} B` : ""}"><span class="fill" style="width:${Math.min(100, 100 * p.bytes / maxBytes)}%;background:${big ? "var(--status-critical)" : "var(--series-1)"}"></span>${cap != null ? `<span class="tick" style="left:calc(${100 * cap / maxBytes}% - 1px)"></span>` : ""}</span>`;
        return `<tr class="clickable" data-inst="${esc(p.instance)}"><td class="mono">${esc(p.instance)}</td><td class="mono">${esc(p.name)}</td><td class="num mono">${hex(p.id)}</td><td class="mono">${esc(p.type)}</td>
          <td class="num">${p.bytes == null ? "unknown" : fmt(p.bytes) + " B"}</td><td>${bar}${big ? ` <span class="status" title="Larger than FW_PARAM_BUFFER_MAX_SIZE"><span class="sev-dot" style="background:var(--status-critical)"></span>▲ Exceeds buffer</span>` : ""}</td><td>${p.external ? "component (external)" : "parameter database"}</td></tr>`;
      }).join("");
      $("#params-body").innerHTML = `<table class="t" id="params-table"><thead><tr>${head}</tr></thead><tbody>${body || `<tr><td colspan="${COLS.length}" class="hint">No parameter matches “${esc(query)}”.</td></tr>`}</tbody></table>`;
      $$("th.sortable button", $("#params-body")).forEach((b) => b.addEventListener("click", () => {
        const k = b.dataset.key;
        if (k === sortKey) sortDir = -sortDir;
        else { sortKey = k; sortDir = k === "bytes" ? -1 : 1; }
        render();
      }));
      wireClicks($("#params-body"));
    }
    $("#params-filter").addEventListener("input", (e) => { query = e.target.value; render(); });
    render();
  })();

  // Hide tabs with nothing to show; put the relevant ones first for the deployment's profile.
  (function arrangeTabs() {
    const has = {
      queues: D.items.some((i) => i.category === "queue"),
      paths: P.length > 0,
      buffers: D.pools.length > 0,
      comqueue: D.comqueues.length > 0 && D.comqueues.some((c) => c.entries.length),
      rategroups: D.rate_groups.length > 0,
      static: D.items.some((i) => i.category === "static-memory" || i.category === "tlm-packet"),
    };
    for (const [tab, present] of Object.entries(has)) {
      const btn = $(`#tabs button[data-tab="${tab}"]`);
      if (btn && !present) { btn.style.display = "none"; $("#tab-" + tab).dataset.empty = "1"; }
    }
    if (baremetal) {
      const nav = $("#tabs");
      for (const tab of ["static", "tables"]) { const b = $(`#tabs button[data-tab="${tab}"]`); if (b) nav.insertBefore(b, nav.querySelector('[data-tab="graph"]')); }
    }
  })();

  // About / assumptions
  const sourcesHTML = B.repos.length
    ? `<h2>Sources</h2><p class="hint">Git state of every repository the analysis read files from. <em>Modified</em> lists inputs with uncommitted changes at analysis time.</p>
      <table class="t"><thead><tr><th>Repository</th><th>Tag / describe</th><th>Commit</th><th>Branch</th><th class="num">Files read</th><th>Modified</th></tr></thead><tbody>` +
      B.repos.map((r) => `<tr><td class="mono">${esc(r.path)}</td><td class="mono">${esc(r.tag || r.describe || "–")}</td><td class="mono">${esc(r.commit)}</td><td class="mono">${esc(r.branch || "–")}</td>
        <td class="num">${fmt(r.files)}</td><td class="mono">${r.modified.length ? `<span class="dirty">${r.modified.map(esc).join("<br>")}</span>` : "–"}</td></tr>`).join("") + "</tbody></table>"
    : `<h2>Sources</h2><p class="hint">No git information recorded (not a git checkout, git unavailable, or <code>--no-provenance</code>).</p>`;
  $("#about-body").innerHTML = sourcesHTML + `<h2>How the estimates are made</h2>
    <p>Every number is a model with its basis printed beside it. Treat suggestions as starting points, and confirm them with telemetry from a representative run (<code>--telemetry logs/</code>).</p>
    <ul>
    <li><b>Queues</b>: needed depth = messages that can arrive at once, summed over the async inputs: 1 per scheduler/caller connection, 1 per health pinger, one response per command source, 1 per internal port or async command. ComQueue inputs count telemetry packets per TlmChan run and an event burst of ${D.options.event_burst}. Override any port with <code>[burst]</code> in a hints file.</li>
    <li><b>Buffer pools</b>: each client's largest request comes from F´ component behaviour (framer header + FW_COM_BUFFER_MAX_SIZE, driver buffer_size, frame accumulator/detector limits). Buffers in flight are bounded by the queues on the buffer's path (an upper bound). With telemetry, HiBuffs replaces the static bound.</li>
    <li><b>ComQueue</b>: needed depth = per-source burst × ${D.options.burst_cycles} downlink cycles of backlog, or the telemetry high-water mark if larger.</li>
    <li><b>Tables</b>: CMD_DISPATCHER_DISPATCH_TABLE_SIZE ≥ opcodes, TLMCHAN_HASH_BUCKETS ≥ channels, PRMDB_NUM_DB_ENTRIES ≥ parameters; FW_*_BUFFER_MAX_SIZE ≥ largest serialized payload.</li>
    <li><b>Memory</b> estimates use approximate per-item overheads; they show where RAM goes rather than exact byte counts.</li>
    <li>Suggested = needed × margin ${D.options.margin}, rounded up.</li></ul>
    <li><b>GDS events</b>: warning events that show a limit was hit in the run (rules E001–E012) are findings of their own and are attached to the findings that predicted them. Throttled events (such as NoBuffsAvailable) undercount repeats.</li>
    ${D.telemetry ? `<h3>Telemetry</h3><ul>${D.telemetry.sources.map((s) => `<li class="mono">${esc(s)}</li>`).join("")}</ul>` : ""}
    ${D.events ? `<h3>Event logs</h3><ul>${D.events.sources.map((s) => `<li class="mono">${esc(s)}</li>`).join("")}</ul>` : ""}
    ${dep.notes.length ? `<h3>Ingestion notes</h3><ul>${dep.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
    <p class="small">Deployment: <span class="mono">${esc(dep.deployment_dir)}</span> · F´: <span class="mono">${esc(dep.fprime_root || "?")}</span>${D.options.hints_file ? ` · hints: <span class="mono">${esc(D.options.hints_file)}</span>` : ""} · ${esc(D.tool.name)} ${esc(D.tool.version)}</p>`;

  // ---------------------------------------------------------------- graph
  let cy = null;
  let fcoseOK = false;
  const worst = {};
  for (const f of D.findings) {
    const rank = { error: 3, warning: 2, info: 1 }[f.severity];
    if (!worst[f.target] || rank > worst[f.target]) worst[f.target] = rank;
  }
  // Instances with at least one finding of each severity, for the Errors / Warnings highlight.
  const sevTargets = { error: new Set(), warning: new Set() };
  for (const f of D.findings) if (sevTargets[f.severity] && instByName[f.target]) sevTargets[f.severity].add(f.target);
  const queueItem = Object.fromEntries(D.items.filter((i) => i.category === "queue").map((i) => [i.target, i]));
  const poolItem = Object.fromEntries(D.items.filter((i) => i.category === "buffer-pool").map((i) => [i.target, i]));

  function nodeLabel(i) {
    const w = worst[i.name];
    const mark = w === 3 ? "✖ " : w === 2 ? "▲ " : "";
    let l = mark + short(i.name);
    const qi = queueItem[i.name];
    const target = qi && (qi.status === "risk" ? qi.risk_suggested : qi.status !== "ok" ? qi.suggested : null);
    if (i.queue_size != null) l += `\nQ ${i.queue_size}` + (target != null ? ` → ${target}` : "");
    if (poolItem[i.name]) l += `\n${poolItem[i.name].current} bufs · ${fmtB(poolItem[i.name].memory_current)}`;
    return l;
  }

  function buildElements() {
    const showPattern = $("#g-pattern").checked, showPassive = $("#g-passive").checked, showIso = $("#g-isolated").checked;
    const conns = D.connections.filter((c) => showPattern || !c.pattern);
    const deg = {};
    conns.forEach((c) => { deg[c.src] = (deg[c.src] || 0) + 1; deg[c.dst] = (deg[c.dst] || 0) + 1; });
    const visible = new Set(D.instances.filter((i) => (showPassive || i.kind !== "passive" || poolItem[i.name]) && (showIso || deg[i.name])).map((i) => i.name));
    const els = [];
    const groups = [...new Set(D.instances.filter((i) => visible.has(i.name)).map((i) => i.group))];
    groups.forEach((g) => els.push({ data: { id: "grp:" + g, label: g }, classes: "group" }));
    D.instances.forEach((i) => {
      if (!visible.has(i.name)) return;
      const cls = [i.kind, i.component === "Svc.BufferManager" ? "pool" : "", i.component === "Svc.ComQueue" ? "comqueue" : "",
        worst[i.name] === 3 ? "sev-error" : worst[i.name] === 2 ? "sev-warning" : worst[i.name] === 1 ? "sev-info" : ""].filter(Boolean).join(" ");
      els.push({ data: { id: i.name, parent: "grp:" + i.group, label: nodeLabel(i) }, classes: cls });
    });
    const seen = new Map();
    conns.forEach((c) => {
      if (!visible.has(c.src) || !visible.has(c.dst) || c.src === c.dst) return;
      const kind = c.carries_buffer ? "buffer" : c.dst_kind === "async" ? "async" : "sync";
      const key = `${c.src}|${c.dst}|${kind}`;
      if (seen.has(key)) { seen.get(key).data.ports.push(`${c.src_port} → ${c.dst_port}`); return; }
      const e = { data: { id: "e" + seen.size, source: c.src, target: c.dst, ports: [`${c.src_port} → ${c.dst_port}`], ptype: c.port_type, qfull: c.queue_full }, classes: kind + (c.pattern ? " pattern" : "") };
      seen.set(key, e);
      els.push(e);
    });
    return els;
  }

  function graphStyle() {
    const v = (n) => css(n);
    return [
      { selector: "node", style: { "label": "data(label)", "text-wrap": "wrap", "text-valign": "center", "text-halign": "center", "font-size": 13, "color": v("--text-primary"),
        "shape": "round-rectangle", "width": (n) => labelW(n), "height": (n) => labelH(n), "padding": "8px", "background-color": v("--node-passive"), "border-width": 1, "border-color": v("--neutral-edge") } },
      { selector: "node.active", style: { "background-color": v("--node-active"), "border-color": v("--series-1"), "border-width": 1.5 } },
      { selector: "node.queued", style: { "background-color": v("--node-queued"), "border-color": v("--series-3"), "border-width": 1.5 } },
      { selector: "node.pool", style: { "shape": "barrel", "background-color": v("--node-pool"), "border-color": v("--series-2"), "border-width": 1.5, "padding": "10px" } },
      { selector: "node.comqueue", style: { "shape": "round-octagon", "padding": "11px" } },
      { selector: "node.sev-warning", style: { "border-color": v("--status-warning"), "border-width": 3 } },
      { selector: "node.sev-error", style: { "border-color": v("--status-critical"), "border-width": 3.5 } },
      { selector: "node.group", style: { "label": "data(label)", "text-valign": "top", "text-halign": "center", "font-size": 15, "font-weight": 600, "color": v("--text-secondary"),
        "background-color": v("--group-bg"), "background-opacity": 1, "border-width": 1, "border-style": "dashed", "border-color": v("--border"), "shape": "round-rectangle", "padding": "14px" } },
      { selector: "edge", style: { "width": 1.2, "curve-style": "bezier", "target-arrow-shape": "triangle", "arrow-scale": 0.8, "line-color": v("--neutral-edge"), "target-arrow-color": v("--neutral-edge"), "opacity": 0.85 } },
      { selector: "edge.async", style: { "line-color": v("--series-1"), "target-arrow-color": v("--series-1"), "width": 1.6 } },
      { selector: "edge.buffer", style: { "line-color": v("--series-2"), "target-arrow-color": v("--series-2"), "width": 2, "line-style": "dashed", "line-dash-pattern": [6, 3] } },
      { selector: "edge.pattern", style: { "opacity": 0.35, "width": 0.8 } },
      { selector: ".faded", style: { "opacity": 0.12 } },
      { selector: "node.hit-warning", style: { "underlay-color": v("--status-warning"), "underlay-opacity": 0.45, "underlay-padding": 9, "underlay-shape": "round-rectangle" } },
      { selector: "node.hit-error", style: { "underlay-color": v("--status-critical"), "underlay-opacity": 0.4, "underlay-padding": 9, "underlay-shape": "round-rectangle" } },
      { selector: "node.faded.hit-warning, node.faded.hit-error", style: { "underlay-opacity": 0.06 } },
      { selector: "node:selected", style: { "overlay-color": v("--series-1"), "overlay-opacity": 0.15, "overlay-padding": 4 } },
      { selector: "edge.hl", style: { "opacity": 1, "width": 2.6, "z-index": 10 } },
    ];
  }
  function labelW(n) { const l = String(n.data("label") || ""); return Math.max(40, Math.max(...l.split("\n").map((x) => x.length)) * 7.4); }
  function labelH(n) { return String(n.data("label") || "").split("\n").length * 16; }
  function styleGraph() { cy.style(graphStyle()); }

  function legend() {
    $("#g-legend").innerHTML = `
      <span class="item"><span class="box" style="background:var(--node-active);border-color:var(--series-1)"></span>active</span>
      <span class="item"><span class="box" style="background:var(--node-queued);border-color:var(--series-3)"></span>queued</span>
      <span class="item"><span class="box" style="background:var(--node-passive)"></span>passive</span>
      <span class="item"><span class="box" style="background:var(--node-pool);border-color:var(--series-2);border-radius:6px"></span>buffer pool</span>
      <span class="item"><span class="line" style="border-color:var(--series-1)"></span>async call</span>
      <span class="item"><span class="line" style="border-color:var(--neutral-edge)"></span>sync call</span>
      <span class="item"><span class="line" style="border-color:var(--series-2);border-top-style:dashed"></span>buffer flow</span>
      <span class="item"><span class="box" style="border-color:var(--status-critical);border-width:3px"></span>✖ error</span>
      <span class="item"><span class="box" style="border-color:var(--status-warning);border-width:3px"></span>▲ warning</span>`;
  }

  function layout() {
    const opts = { name: fcoseOK ? "fcose" : "cose", quality: "proof", animate: false, randomize: true,
      nodeDimensionsIncludeLabels: true, nodeRepulsion: 6500, idealEdgeLength: 70, edgeElasticity: 0.45, nestingFactor: 0.1, gravity: 0.35,
      gravityCompound: 2.0, gravityRangeCompound: 1.0, packComponents: true, tile: true, nodeSeparation: 40, padding: 20 };
    try { cy.layout(opts).run(); } catch (e) { cy.layout({ name: "cose", animate: false }).run(); }
  }

  function initGraph() {
    if (typeof cytoscapeFcose !== "undefined") { try { cytoscape.use(cytoscapeFcose); fcoseOK = true; } catch (e) { fcoseOK = true; } }
    legend();
    cy = cytoscape({ container: $("#cy"), elements: buildElements(), style: graphStyle(), minZoom: 0.1, maxZoom: 3 });
    layout();
    cy.on("tap", "node", (e) => {
      const n = e.target; if (n.hasClass("group")) return;
      // While filtering, the view is fitted to all matches; zoom in on the one that was clicked.
      if (activeSevs().length || $("#g-search").value.trim()) cy.stop(true).animate({ center: { eles: n }, zoom: Math.max(cy.zoom(), 1.3) }, { duration: 250 });
      select(n.id());
    });
    cy.on("tap", (e) => { if (e.target === cy) { clearHL(); applyFilters(); } });
    cy.on("mouseover", "edge", (e) => {
      const d = e.target.data();
      showTip(`<b>${esc(short(d.source))} → ${esc(short(d.target))}</b><br>${d.ports.map(esc).join("<br>")}<br><span class="small">${esc(d.ptype)}${d.qfull ? " · on full: " + esc(d.qfull) : ""}</span>`, e.originalEvent);
    });
    cy.on("mouseout", "edge", hideTip);
    cy.on("mouseover", "node", (e) => {
      const n = e.target; if (n.hasClass("group")) return;
      const i = instByName[n.id()];
      if (i) showTip(`<b>${esc(i.name)}</b><br>${esc(i.component)} · ${esc(i.kind)}${i.queue_size != null ? `<br>queue ${i.queue_size} × ${fmtB(i.msg_size)}` : ""}`, e.originalEvent);
    });
    cy.on("mouseout", "node", hideTip);
    const rebuild = () => { cy.elements().remove(); cy.add(buildElements()); layout(); applyFilters(); };
    ["#g-pattern", "#g-passive", "#g-isolated"].forEach((s) => $(s).addEventListener("change", rebuild));
    $("#g-fit").addEventListener("click", () => cy.fit(undefined, 30));
    $("#g-relayout").addEventListener("click", layout);
    $("#g-sev").innerHTML = ["error", "warning"].map((s) => {
      const n = sevTargets[s].size;
      return `<button class="btn sev-toggle" data-sev="${s}" aria-pressed="false"${n ? "" : " disabled"} title="Highlight the ${n} instance${n === 1 ? "" : "s"} with ${s === "error" ? "an error" : "a warning"}">` +
        `<span class="sev-dot" style="background:var(${SEV[s].color})"></span>${SEV[s].icon} ${SEV[s].label}s <span class="count">${n}</span></button>`;
    }).join("") + `<span class="small" id="g-sev-note"></span>`;
    $$("#g-sev .sev-toggle").forEach((b) => b.addEventListener("click", () => {
      b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") === "true" ? "false" : "true");
      const hits = applyFilters();
      if (hits && hits.length && activeSevs().length) cy.animate({ fit: { eles: hits, padding: 40 } }, { duration: 250 });
    }));
    $("#g-search").addEventListener("input", () => {
      const hits = applyFilters();
      if (hits && hits.length === 1 && $("#g-search").value.trim()) { cy.animate({ center: { eles: hits[0] }, zoom: Math.max(cy.zoom(), 1.1) }, { duration: 250 }); select(hits[0].id()); }
    });
  }

  const activeSevs = () => $$("#g-sev .sev-toggle").filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.dataset.sev);
  // Fade every instance that doesn't match the search text and the Errors / Warnings toggles; returns the matches.
  function applyFilters() {
    cy.elements().removeClass("faded hl hit-error hit-warning");
    const q = $("#g-search").value.trim().toLowerCase();
    const sevs = activeSevs();
    const flagged = new Set(sevs.flatMap((s) => [...sevTargets[s]]));
    const hidden = [...flagged].filter((name) => !cy.getElementById(name).length).length;
    $("#g-sev-note").textContent = hidden ? `${hidden} not shown: turn on Passive components or Unconnected instances` : "";
    if (!q && !sevs.length) return null;
    const hits = cy.nodes().filter((n) => !n.hasClass("group") && (!q || n.id().toLowerCase().includes(q)) && (!sevs.length || flagged.has(n.id())));
    cy.elements().not(hits).not(hits.ancestors()).not(hits.edgesWith(hits)).addClass("faded");
    hits.forEach((n) => { const s = sevs.find((x) => sevTargets[x].has(n.id())); if (s) n.addClass("hit-" + s); });
    return hits;
  }

  function clearHL() { cy.elements().removeClass("faded hl"); }

  function focusNode(name) {
    if (!cy) return;
    let n = cy.getElementById(name);
    if (!n.length) { $("#g-passive").checked = true; $("#g-isolated").checked = true; cy.elements().remove(); cy.add(buildElements()); layout(); applyFilters(); n = cy.getElementById(name); }
    if (n.length) { cy.animate({ center: { eles: n }, zoom: 1.3 }, { duration: 250 }); select(name); }
  }

  function select(name) {
    const n = cy.getElementById(name);
    clearHL();
    const hood = n.closedNeighborhood();
    cy.elements().not(hood).not(hood.ancestors()).addClass("faded");
    n.connectedEdges().addClass("hl");
    cy.$(":selected").unselect(); n.select();
    panel(name);
  }

  function panel(name) {
    const i = instByName[name];
    if (!i) return;
    const q = queueItem[name];
    const model = D.queue_models[name] || [];
    const fs = findingsFor(name);
    const ins = D.connections.filter((c) => c.dst === name && !c.pattern);
    const outs = D.connections.filter((c) => c.src === name && !c.pattern);
    const cnt = (o) => `${o.n_commands} cmds · ${o.n_channels} channels · ${o.n_events} events · ${o.n_params} params`;
    let h = `<h3>${esc(i.name)}</h3><div class="small">${esc(i.component)} · ${esc(i.kind)}${i.location ? ` · <span class="mono">${esc(i.location.split("/").slice(-2).join("/"))}</span>` : ""}</div>`;
    h += `<div class="kv">`;
    // Each value carries one short line naming the constant it comes from (file and overrides on hover).
    const via = (attr) => {
      const s = (i.size_sources || {})[attr];
      if (!s || !s.key) return "";
      const tip = `${s.display}:${s.line}` + (s.overrides || []).map((o) => `\noverrides ${o.display}:${o.line} = ${o.value != null ? o.value : o.expr}`).join("");
      return `<div class="small mono via" title="${esc(tip)}">${esc(s.key)}${changes(s, i[attr]) ? " ↺" : ""}</div>`;
    };
    if (i.queue_size != null) h += `<div>Queue</div><div>${i.queue_size} msgs × ${fmtB(i.msg_size)}${q ? ` · ${statusBadge(q.status)}` : ""}${via("queue_size")}</div>`;
    if (q) h += `<div>Needed</div><div>${fmt(q.needed)} → suggest <b>${fmt(q.suggested)}</b></div>`
      + (q.risk_suggested ? `<div>At risk</div><div>can overflow below <b>${fmt(q.risk_suggested)}</b> (see findings)</div>` : "")
      + `<div>Queue RAM</div><div>${fmtB(q.memory_current)} (at suggested ${fmtB(q.memory_suggested)})</div>`;
    if (i.stack_size != null) h += `<div>Stack</div><div>${fmtB(i.stack_size)}${via("stack_size")}</div>`;
    if (i.priority != null) h += `<div>Priority</div><div>${i.priority}${i.cpu != null ? ` · cpu ${i.cpu}` : ""}${via("priority")}</div>`;
    h += `<div>Dictionary</div><div>${cnt(i)}</div></div>`;
    if (fs.length) h += `<h3>Findings</h3>` + fs.map((f) => `<div style="margin-bottom:8px">${sevBadge(f.severity)} <b>${esc(f.title)}</b><div>${esc(f.message)}</div>${f.suggested != null ? `<div>Suggested: <b>${fmt(f.suggested)}</b> ${esc(f.unit)}</div>` : ""}</div>`).join("");
    const through = byWorst(pathsThrough(name));
    if (through.length) h += `<h3>Paths through this instance (${through.length})</h3><div class="p-links">${pathLinks(through)}</div>`;
    if (P.length) h += `<div class="p-trace-here small">Trace from here: <button class="btn btn-xs t-here" data-inst="${esc(name)}" data-dir="down">↓ downstream</button> <button class="btn btn-xs t-here" data-inst="${esc(name)}" data-dir="up">↑ upstream</button></div>`;
    if (model.length) {
      h += `<h3>Queue burst model</h3><table class="t"><thead><tr><th>Async input</th><th class="num">Burst</th><th>On full</th></tr></thead><tbody>` +
        model.map((m) => `<tr><td class="mono">${esc(m.port)}<div class="small">${esc(m.basis)}</div></td><td class="num">${m.burst}</td><td>${esc(m.queue_full)}</td></tr>`).join("") + `</tbody></table>`;
    }
    const pool = D.pools.find((p) => p.instance === name);
    if (pool) h += `<h3>Bins</h3>` + pool.bins.map((b, k) => `<div class="mono">[${k}] ${fmt(b.size)} B × ${fmt(b.count)}</div>`).join("") + `<div class="small">See the Buffer pools tab for clients and requests.</div>`;
    const cq = D.comqueues.find((c) => c.instance === name);
    if (cq) h += `<h3>Priority queues</h3>` + cq.entries.map((e) => `<div class="mono">${esc(e.port)}[${e.port_index}] depth ${fmt(e.depth)} prio ${fmt(e.priority)} ← ${esc(e.sources.map(short).join(", ") || "–")}</div>`).join("");
    const conn = (c, dir) => `<div class="mono small">${dir === "in" ? `${esc(c.src)}.${esc(c.src_port)} → ${esc(c.dst_port)}` : `${esc(c.src_port)} → ${esc(c.dst)}.${esc(c.dst_port)}`} <span class="small">(${esc(c.dst_kind)})</span></div>`;
    if (ins.length) h += `<h3>Inputs (${ins.length})</h3>` + ins.map((c) => conn(c, "in")).join("");
    if (outs.length) h += `<h3>Outputs (${outs.length})</h3>` + outs.map((c) => conn(c, "out")).join("");
    $("#panel").innerHTML = h;
  }

  // ---------------------------------------------------------------- paths tab
  // One route at a time, left to right: a card per instance, an arrow per connection. Built in paths.py.
  let currentPath = null;
  function openPath(id, filter) {
    selectTab("paths");
    $("#p-filter").value = filter || "";  // a link from a queue lists only the paths through it
    if (id && !pathById[id]) traceFromId(id);
    showPath(pathById[id] ? id : currentPath);
  }
  // Buttons that open a path, wherever they are (findings, tables, the topology panel). Capture phase, so the
  // row or finding they sit in does not also handle the click.
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest(".p-open, .p-item, .p-branch");
    if (!b) return;
    ev.preventDefault(); ev.stopPropagation();
    if (b.classList.contains("p-open")) openPath(b.dataset.path, b.dataset.filter);
    else showPath(b.dataset.path);
  }, true);

  // Paths that share a root and stand as one entry in the list (a rate group and its members).
  const byRoot = {};
  for (const p of P) (byRoot[p.root] = byRoot[p.root] || []).push(p);
  const family = (p) => (p.listed != null ? byRoot[p.root] : null) || [p];
  function pathSummary(p, whole) {
    const fam = whole ? family(p) : [p];
    const n = new Set(fam.flatMap((q) => q.findings.map((x) => x.i))).size;
    const queues = p.stages.filter((s) => (instByName[s.instance] || {}).queue_size != null).length;
    const size = whole && p.members != null ? `${p.members} member${p.members === 1 ? "" : "s"}` : `${p.stages.length} stage${p.stages.length === 1 ? "" : "s"}`;
    return [size, !whole || p.members == null ? (queues ? `${queues} queue${queues === 1 ? "" : "s"}` : "") : "",
      p.loop ? "loops back" : "", n ? `${n} finding${n === 1 ? "" : "s"}` : "no findings"].filter(Boolean).join(" · ");
  }
  // New or Worse since the baseline (--baseline), for any finding on the path (or its family).
  function pathChange(ps) {
    if (!CMP) return "";
    const st = new Set(ps.flatMap((p) => p.findings.map((x) => changeOf(x.i))));
    const c = st.has("new") ? "new" : st.has("worse") ? "worse" : null;
    return c ? ` <span class="chg ${CHANGE[c].cls}" title="A finding on this path is ${c === "new" ? "new since" : "worse than in"} the baseline">${CHANGE[c].label}</span>` : "";
  }
  let TRACE = [];  // the routes of the last "Trace your own", listed first
  function drawPathList() {
    const q = $("#p-filter").value.trim().toLowerCase();
    const all = TRACE.concat(P);
    const match = (p) => p.title.toLowerCase().includes(q) || p.group.toLowerCase().includes(q) || p.stages.some((s) => s.instance.toLowerCase().includes(q));
    // Unfiltered, a family shows once; a filter searches every path.
    const shown = all.filter((p) => q ? match(p) : p.listed !== false);
    const cur = pathById[currentPath];
    const entries = all.filter((p) => p.listed !== false).length;
    $("#p-count").textContent = q ? `${shown.length} of ${all.length} paths` : `${entries} entr${entries === 1 ? "y" : "ies"}, worst first in each group`;
    const groups = [...new Set(all.map((p) => p.group))];
    $("#p-list").innerHTML = groups.map((g) => {
      const ps = shown.filter((p) => p.group === g);
      return ps.length ? `<h3>${esc(g)}</h3>` + ps.map((p) => {
        const whole = !q && p.listed != null;
        const fam = whole ? family(p) : [p];
        const on = p.id === currentPath || (whole && cur && cur.root === p.root);
        const worst = Math.max(...fam.map((x) => x.worst));
        return `<button class="p-item" role="listitem" data-path="${esc(p.id)}"${on ? ' aria-current="true"' : ""} title="${esc(p.id)}">${rankDot(worst)}<span><span class="n">${esc(whole && p.label ? p.label : p.title)}</span>${pathChange(fam)}<br><span class="s">${esc(pathSummary(p, whole))}</span></span></button>`;
      }).join("") : "";
    }).join("") || `<p class="hint">No path matches.</p>`;
  }

  const RANK = { error: 3, warning: 2, info: 1 };
  const findingsAt = (p, k) => p.findings.filter((x) => x.stages.includes(k)).map((x) => ({ ...D.findings[x.i], idx: x.i }));
  const portName = (port, index) => esc(port) + (index != null ? `[${index}]` : "");
  function comqueueItem(name, entry) {
    const label = `${name} ${entry.port}[${entry.index}]`;
    return D.items.find((i) => i.category === "comqueue" && i.target === name && i.label === label);
  }
  function stageHTML(p, s, k) {
    const i = instByName[s.instance] || { name: s.instance, component: "?", kind: "" };
    const fs = findingsAt(p, k);
    const w = Math.max(0, ...fs.map((f) => RANK[f.severity] || 0));
    let kv = "";
    for (const a of s.allocates || []) kv += `<div>allocates</div><div>${a.size != null ? fmtB(a.size) : "? B"} from <span class="mono">${esc(short(a.pool))}</span></div>`;
    if (s.rate_group) {
      const r = s.rate_group;
      kv += `<div>rate</div><div>${r.rate_hz ? `${fmt(r.rate_hz)} Hz${r.assumed ? " (assumed base rate)" : ""}` : "unknown"}${r.divider != null ? ` · ÷${r.divider}` : ""}</div>`;
    }
    if (s.member) kv += `<div>called</div><div>${s.member.order + 1}${["st", "nd", "rd"][s.member.order] || "th"} of ${s.member.of} each cycle</div>`;
    if (s.holds) kv += `<div>holds</div><div>${s.holds.map((h) => h.what === "allocated" ? `${h.n} buffer` : `${h.n} in ${esc(h.what)}`).join(" + ")}</div>`;
    if (s.entry) {
      const ci = comqueueItem(i.name, s.entry);
      kv += `<div>entry</div><div><span class="mono">${portName(s.entry.port, s.entry.index)}</span> · depth ${fmt(s.entry.depth)} · prio ${fmt(s.entry.priority)}${ci ? `<br>${ubar(ci.current, ci.needed, ci.suggested)}<br>${statusBadge(ci.status)} <span class="small">needs ${fmt(ci.needed)}</span>` : ""}</div>`;
    }
    if (i.queue_size != null) {
      const q = queueItem[i.name];
      kv += `<div>queue</div><div>${i.queue_size} × ${fmtB(i.msg_size)}${q ? `<br>${ubar(q.current, q.needed, q.suggested)}<br>${statusBadge(q.status)} <span class="small">needs ${fmt(q.needed)}${q.risk_suggested ? `, ${fmt(q.risk_suggested)} at risk` : ""}</span>` : ""}</div>`;
    }
    const flags = fs.map((f) => `<div class="flag">${rankDot(RANK[f.severity])}<span><b>${esc(f.rule)}</b> ${esc(f.title)}${changeBadge(f.idx)}</span></div>`).join("");
    return `<div class="stage ${esc(i.kind)}${w === 3 ? " sev-error" : w === 2 ? " sev-warning" : ""}" data-stage="${k}" style="grid-column:${2 * k + 1}">
      <span class="num-badge">${k + 1}</span><button class="nm" data-inst="${esc(i.name)}" title="${esc(i.name)}: show in the topology">${esc(short(i.name))}</button>
      <div class="ty">${esc(i.component)}${i.kind ? " · " + esc(i.kind) : ""}${i.priority != null ? " · prio " + i.priority : ""}</div>
      ${kv ? `<div class="kv">${kv}</div>` : ""}${flags}</div>`;
  }
  function linkHTML(c, k) {
    const async = c.dst_kind === "async";
    const full = async && c.queue_full ? `<div><span class="full${c.queue_full === "assert" ? " assert" : ""}" title="What happens when ${esc(short(c.dst))}'s queue is full">${esc(c.queue_full)} when full</span></div>` : "";
    return `<div class="p-link${async ? " async" : ""}" style="grid-column:${2 * k}" title="${esc(c.port_type)}"><div class="ports mono">${portName(c.src_port, c.src_index)} → ${portName(c.dst_port, c.dst_index)}</div>
      <div class="arrow"></div><div class="kind">${esc(c.dst_kind)}</div>${full}</div>`;
  }
  // Inputs and outputs of a stage that are not on the path, as chips (two, then a count). Data connections come
  // first; buffer returns and pool allocations, which every buffer user has, go last.
  const plumbing = (c) => /return|dealloc|allocate/i.test(c.src_port + " " + c.dst_port) || ["Fw.BufferGet"].includes(c.port_type)
    || (instByName[c.src] || {}).component === "Svc.BufferManager" || (instByName[c.dst] || {}).component === "Svc.BufferManager";
  function chips(list, dir) {
    list = list.filter((c) => !plumbing(c)).concat(list.filter(plumbing));
    const tip = (c) => dir === "in" ? `${c.src}.${c.src_port} → ${c.dst_port} (${c.dst_kind})` : `${c.src_port} → ${c.dst}.${c.dst_port} (${c.dst_kind})`;
    const label = (c) => dir === "in" ? `+ <b>${esc(short(c.src))}</b>.${esc(c.src_port)}` : `+ ${esc(c.src_port)} → <b>${esc(short(c.dst))}</b>`;
    return list.slice(0, 2).map((c) => `<span class="p-chip" title="${esc(tip(c))}">${label(c)}</span>`).join("")
      + (list.length > 2 ? `<span class="p-chip" title="${esc(list.slice(2).map(tip).join("\n"))}">+ ${list.length - 2} more ${dir === "in" ? "inputs" : "outputs"}</span>` : "");
  }
  // Rows for spans [a, b] of stages, so that spans in one row don't touch: returns the row of each and the count.
  function packRows(spans) {
    const ends = [];
    const rows = spans.map(([a, b]) => {
      let r = ends.findIndex((e) => e < a);
      if (r < 0) { r = ends.length; ends.push(0); }
      ends[r] = b;
      return r;
    });
    return [rows, ends.length];
  }
  const col = (a, b) => `${2 * a + 1} / ${2 * b + 2}`;  // grid columns covering stages a..b
  function trackLabel(t) {
    return t.pool ? `${short(t.owner)} allocates from ${short(t.pool)}${t.size != null ? " · " + fmtB(t.size) : ""}` : `${short(t.owner)}'s own buffer`;
  }
  function returnHTML(t, row) {
    const r = t.return;
    const hops = r.via.map((ci) => D.connections[ci]);
    const text = hops.map((c) => `${c.src_port} → ${short(c.dst)}`).join(" · ");
    const full = hops.map((c) => `${c.src}.${c.src_port} → ${c.dst}.${c.dst_port}`).join("\n");
    const where = r.complete ? (t.pool ? `back to ${short(t.pool)}` : `back to ${short(t.owner)}`) : "";
    const tip = `${trackLabel(t)}: returned from ${short(hops.length ? hops[0].src : t.owner)}\n${full}` + (r.complete ? "" : "\nNo return to the pool found after this: a possible leak, or a component whose C++ was not followed.");
    const msg = r.complete ? `${esc(text)} <b>${esc(where)}</b>` : `${esc(text)}${text ? " · " : ""}<b>no return to ${esc(short(t.pool || t.owner))} found</b>`;
    return `<div class="p-ret ${t.pool ? "pool" : "own"}${r.complete ? "" : " broken"}" style="grid-column:${col(t.from, r.start)};grid-row:${row}" title="${esc(tip)}"><span>${msg}</span></div>`;
  }
  function laneHTML(p) {
    const n = p.stages.length;
    const cols = n > 1 ? `repeat(${n - 1}, minmax(150px, 185px) 118px) minmax(150px, 185px)` : "minmax(150px, 185px)";
    const tracks = showBuffers ? p.tracks : [];
    const [trackRow, nt] = packRows(tracks.map((t) => [t.from, t.to]));
    const [retRow, nr] = packRows(tracks.map((t) => [t.from, t.return.start]));
    let h = `<div class="lane" style="grid-template-columns:${cols};--r-in:${nt + 1};--r-stage:${nt + 2};--r-out:${nt + 3}">`;
    tracks.forEach((t, x) => {
      h += `<div class="p-track ${t.pool ? "pool" : "own"}" style="grid-column:${col(t.from, t.to)};grid-row:${trackRow[x] + 1}" title="${esc(trackLabel(t))}: stages ${t.from + 1} to ${t.to + 1}"><span>${esc(trackLabel(t))}</span></div>`;
      h += returnHTML(t, nt + 4 + retRow[x]);
    });
    p.stages.forEach((s, k) => {
      const next = p.stages[k + 1];
      const branches = p.branches.filter((b) => b.at === k);
      const skip = new Set([next ? next.via : null, ...branches.map((b) => b.via), p.loop ? p.loop.via : null]);
      const ins = D.connections.filter((c, ci) => c.dst === s.instance && !c.pattern && ci !== s.via);
      const outs = D.connections.filter((c, ci) => c.src === s.instance && !c.pattern && !skip.has(ci));
      if (s.via != null) h += linkHTML(D.connections[s.via], k);
      h += `<div class="offin" style="grid-column:${2 * k + 1}">${chips(ins, "in")}</div>`;
      h += stageHTML(p, s, k);
      // Up to three branches, then one chip that shows the rest (a rate group can call a dozen members).
      const more = branches.length > 4 ? branches.length - 3 : 0;
      h += `<div class="offout" style="grid-column:${2 * k + 1}">` + branches.map((b, x) => {
        const c = D.connections[b.via];
        return `<button class="p-chip p-branch${more && x >= 3 ? " p-hidden" : ""}" data-path="${esc(b.path)}" title="${p.kind === "rategroup" ? "Another member of this rate group" : "The data can also go here: follow this branch instead"}">⑂ ${p.kind === "rategroup" ? `${(c.src_index ?? 0) + 1}. <b>${esc(short(b.to))}</b>.${esc(c.dst_port)}` : `${esc(c.src_port)} → <b>${esc(short(b.to))}</b>`}</button>`;
      }).join("") + (more ? `<button class="p-chip p-more" title="${esc(branches.slice(3).map((b) => short(b.to)).join("\n"))}">⑂ ${more} more ${p.kind === "rategroup" ? "members" : "branches"}…</button>` : "") + chips(outs, "out") + `</div>`;
    });
    if (p.loop) {
      const c = D.connections[p.loop.via];
      h += `<div class="p-ret loop" style="grid-column:${col(p.loop.to, n - 1)};grid-row:${nt + 4 + nr}" title="${esc(`${c.src}.${c.src_port} → ${c.dst}.${c.dst_port} (${c.dst_kind})`)}"><span>↻ ${esc(c.src_port)} → <b>${esc(short(c.dst))}</b>.${esc(c.dst_port)} · back to stage ${p.loop.to + 1}</span></div>`;
    }
    return h + `</div>`;
  }
  function pathTableHTML(p) {
    const buf = p.kind === "buffer";
    return `<table class="t"><thead><tr><th class="num">#</th><th>Stage</th><th>Enters on</th><th>Call</th><th>Storage</th>${buf ? '<th class="num">Holds</th>' : ""}<th>When full</th></tr></thead><tbody>` +
      p.stages.map((s, k) => {
        const i = instByName[s.instance] || {};
        const c = s.via != null ? D.connections[s.via] : null;
        const store = [...(s.allocates || []).map((a) => `allocates ${a.size != null ? fmtB(a.size) : "? B"} from ${short(a.pool)}`),
          s.entry ? `entry ${s.entry.port}[${s.entry.index}], depth ${fmt(s.entry.depth)}` : "", i.queue_size != null ? `queue ${i.queue_size}` : ""].filter(Boolean).join("; ");
        const holds = (s.holds || []).reduce((a, x) => a + x.n, 0);
        return `<tr class="clickable" data-stage="${k}"><td class="num">${k + 1}</td><td class="mono">${esc(s.instance)}</td><td class="mono">${c ? portName(c.dst_port, c.dst_index) : "–"}</td>
          <td>${c ? esc(c.dst_kind) : "start"}</td><td>${esc(store || "–")}</td>${buf ? `<td class="num">${holds || "–"}</td>` : ""}<td>${c && c.dst_kind === "async" ? esc(c.queue_full || "–") : "–"}</td></tr>`;
      }).join("") + (p.loop ? (() => {
        const c = D.connections[p.loop.via];
        return `<tr class="clickable" data-stage="${p.loop.to}"><td class="num">↻</td><td class="mono">${esc(c.dst)} (stage ${p.loop.to + 1})</td><td class="mono">${portName(c.dst_port, c.dst_index)}</td><td>${esc(c.dst_kind)}</td><td>loops back</td>${buf ? "<td></td>" : ""}<td>${c.dst_kind === "async" ? esc(c.queue_full || "–") : "–"}</td></tr>`;
      })() : "") + "</tbody></table>" +
      (buf ? `<p class="small">Over all its routes, ${esc(short(p.stages[0].instance))} can have up to <b>${fmt(p.held_total)}</b> buffers in flight: the bound the buffer pool checks use.</p>` : "");
  }
  // Pool buffers the stages of a track can hold at once, against the buffers in the pool that fit its request.
  function budgetHTML(p) {
    const rows = p.tracks.filter((t) => t.budget).map((t) => {
      const b = t.budget;
      const segs = t.holds.map((x) => [`${short(p.stages[x.stage].instance)} ${x.n}`, x.n, `Stage ${x.stage + 1}, ${p.stages[x.stage].instance}: ${x.n} ${x.what}`]);
      const other = p.kind === "buffer" ? Math.max(0, p.held_total - b.held) : 0;
      const held = b.held + other;
      const scale = Math.max(held, b.fits, 1) * 1.05;
      const over = held > b.fits;
      const colors = ["--series-2", "--series-1", "--series-3", "--series-7", "--series-5"];
      const bar = segs.map(([l, n, tip], i) => `<span class="seg" style="width:${100 * n / scale}%;background:var(${colors[i % colors.length]})" title="${esc(tip)}">${esc(l)}</span>`).join("")
        + (other ? `<span class="seg other" style="width:${100 * other / scale}%" title="Held on ${esc(short(p.stages[0].instance))}'s other routes">other routes ${other}</span>` : "")
        + `<span class="cap" style="left:${100 * b.fits / scale}%" title="${b.fits} buffers fit"></span>`;
      const fitText = t.size != null ? `${b.fits} of ${b.pool_total} buffers are ≥ ${fmtB(t.size)}` : `${b.pool_total} buffers; request size unknown`;
      return `<div class="p-budget"><div class="small"><b class="fg">Buffers in flight</b><br>${esc(short(t.owner))} from <span class="mono">${esc(short(t.pool))}</span></div>
        <div class="bar">${bar}</div>
        <div class="small">${rankDot(over ? 3 : 0)} <b class="fg">${held} held, ${b.fits} fit</b>${other ? ` (${b.held} on this route)` : ""}<br>${esc(fitText)}</div></div>`;
    });
    return rows.length ? `<div class="p-budgets" title="Worst case: every queue on the way full of these buffers">${rows.join("")}</div>` : "";
  }
  // The path in the topology graph: its instances and connections highlighted, the rest faded.
  function showPathInGraph(p) {
    selectTab("graph", true);
    const names = p.stages.map((s) => s.instance);
    if (names.some((n) => !cy.getElementById(n).length)) {
      $("#g-passive").checked = true; $("#g-isolated").checked = true;
      cy.elements().remove(); cy.add(buildElements()); layout();
    }
    $("#g-search").value = "";
    $$("#g-sev .sev-toggle").forEach((b) => b.setAttribute("aria-pressed", "false"));
    applyFilters();
    const conns = p.stages.slice(1).map((s) => D.connections[s.via]);
    if (showBuffers) for (const t of p.tracks) for (const ci of t.return.via) conns.push(D.connections[ci]);
    if (p.loop) conns.push(D.connections[p.loop.via]);
    const nodes = cy.collection();
    names.forEach((n) => { nodes.merge(cy.getElementById(n)); });
    conns.forEach((c) => { const n = cy.getElementById(c.dst); if (n.length && !n.hasClass("group")) nodes.merge(n); });
    const edges = cy.edges().filter((e) => conns.some((c) => e.data("source") === c.src && e.data("target") === c.dst));
    cy.elements().not(nodes).not(nodes.ancestors()).not(edges).addClass("faded");
    edges.addClass("hl");
    cy.$(":selected").unselect();
    cy.animate({ fit: { eles: nodes, padding: 50 } }, { duration: 250 });
    $("#panel").innerHTML = `<h3>Path: ${esc(p.title)}</h3><div class="small">${esc(pathSummary(p))}</div>
      <ol class="p-panel-stages">${p.stages.map((s) => `<li><button class="linkish mono" data-inst="${esc(s.instance)}">${esc(s.instance)}</button></li>`).join("")}</ol>
      <button class="btn btn-xs p-open" data-path="${esc(p.id)}">← Back to the path</button>
      <p class="small">Click an instance for its sizing; click the background to clear the highlight.</p>`;
  }
  $("#panel").addEventListener("click", (ev) => {
    const b = ev.target.closest(".p-panel-stages [data-inst]");
    if (b) { const n = cy.getElementById(b.dataset.inst); cy.animate({ center: { eles: n }, zoom: Math.max(cy.zoom(), 1.2) }, { duration: 250 }); select(b.dataset.inst); }
  });
  // ---- Trace your own: a plain wiring walk from any instance, done here rather than in paths.py, so any
  // start works. It follows connections only (and a component's buffer forwards where the C++ gave them): no
  // queue model, no buffer ownership, no budgets.
  const TRACE_DEPTH = 8, TRACE_MAX = 40;
  const FOLLOW = { b: "buffers", a: "async messages", s: "sync calls" };
  const returnish = (port) => /return|dealloc/i.test(port);
  const isPoolMgr = (name) => (instByName[name] || {}).component === "Svc.BufferManager";
  function traceKind(c) { return c.carries_buffer ? "b" : c.dst_kind === "async" ? "a" : "s"; }
  function traceRoutes(start, dir, follow) {
    const ok = (c) => !c.pattern && instByName[c.src] && instByName[c.dst] && follow.includes(traceKind(c))
      && !returnish(c.src_port) && !returnish(c.dst_port) && c.port_type !== "Fw.BufferGet";
    // Where a buffer arriving on `port` goes next: the knowledge table, else the C++ (undefined if neither says).
    const fwd = (name, port) => {
      const i = instByName[name] || {};
      return (D.data_flows || {})[i.component]?.[port] ?? (i.settings || {}).buffer_forwards?.[port];
    };
    const idx = new Map(D.connections.map((c, i) => [c, i]));
    // Next connections from `name`, which the walk entered through connection `via` (null at the start).
    function next(name, via) {
      if (dir === "down") {
        let out = D.connections.filter((c) => c.src === name && ok(c));
        const f = via && via.carries_buffer ? fwd(name, via.dst_port) : null;
        if (f) out = out.filter((c) => !c.carries_buffer || f.includes(c.src_port));
        return out;
      }
      let ins = D.connections.filter((c) => c.dst === name && ok(c));
      if (via && via.carries_buffer) ins = ins.filter((c) => { const f = c.carries_buffer ? fwd(name, c.dst_port) : null; return !f || f.includes(via.src_port); });
      return ins;
    }
    const routes = [];
    (function go(name, route, seen) {
      if (routes.length >= TRACE_MAX) return;
      const via = route.length ? route[route.length - 1] : null;
      const nx = route.length >= TRACE_DEPTH || (route.length && isPoolMgr(name)) ? [] : next(name, via).filter((c) => !seen.has(dir === "down" ? c.dst : c.src));
      if (!nx.length) { routes.push(route); return; }
      for (const c of nx) {
        const to = dir === "down" ? c.dst : c.src;
        go(to, route.concat([c]), new Set([...seen, to]));
      }
    })(start, [], new Set([start]));
    // Stages in flow order: upstream routes are walked backwards, so turn them round.
    return routes.map((r) => {
      if (dir === "down") return [{ instance: start, via: null }].concat(r.map((c) => ({ instance: c.dst, via: idx.get(c) })));
      const rev = r.slice().reverse();
      return (rev.length ? [{ instance: rev[0].src, via: null }] : [{ instance: start, via: null }]).concat(rev.map((c) => ({ instance: c.dst, via: idx.get(c) })));
    });
  }
  function makeTrace(start, dir, follow) {
    const base = `trace:${dir}:${follow}:${start}`;
    const followText = [...follow].map((k) => FOLLOW[k]).join(", ");
    const group = `Trace ${dir === "up" ? "↑ to" : "↓ from"} ${short(start)}`;
    TRACE.forEach((p) => delete pathById[p.id]);
    TRACE = traceRoutes(start, dir, follow).map((stages, k) => {
      const findings = [];
      D.findings.forEach((f, i) => {
        const at = stages.map((s, x) => (s.instance === f.target ? x : -1)).filter((x) => x >= 0);
        if (at.length) findings.push({ i, stages: at });
      });
      const worst = Math.max(0, ...findings.map((x) => RANK[D.findings[x.i].severity] || 0));
      const ends = stages.length > 1 ? `${short(stages[0].instance)} → ${short(stages[stages.length - 1].instance)}` : `${short(start)} (nothing to follow)`;
      return { id: `${base}:${k}`, kind: "trace", group, title: ends, subject: start, root: base, dir, followText, stages, findings, worst, tracks: [], branches: [] };
    });
    // Branches, as paths.py works them out: where another route of this trace leaves this one.
    for (const p of TRACE) {
      const seen = new Set();
      for (const q of TRACE) {
        if (q === p) continue;
        let k = 0;
        while (k < Math.min(p.stages.length, q.stages.length) && p.stages[k].instance === q.stages[k].instance && p.stages[k].via === q.stages[k].via) k++;
        const key = `${k - 1}:${k < q.stages.length ? q.stages[k].via : ""}`;
        if (k > 0 && k < q.stages.length && !seen.has(key)) { seen.add(key); p.branches.push({ at: k - 1, path: q.id, via: q.stages[k].via, to: q.stages[k].instance }); }
      }
    }
    TRACE.forEach((p) => { pathById[p.id] = p; });
    return TRACE[0];
  }
  // A trace id (trace:<dir>:<follow>:<start>:<k>) from a link: walk it again.
  function traceFromId(id) {
    const m = /^trace:(down|up):([bas]+):(.+):(\d+)$/.exec(id || "");
    if (!m || !instByName[m[3]]) return;
    $("#p-trace").open = true;
    $("#t-start").value = m[3]; $("#t-dir").value = m[1];
    for (const k of ["b", "a", "s"]) $("#t-" + k).checked = m[2].includes(k);
    makeTrace(m[3], m[1], m[2]);
  }
  function runTrace(start, dir) {
    const follow = ["b", "a", "s"].filter((k) => $("#t-" + k).checked).join("") || "b";
    if (!instByName[start]) { $("#t-msg").textContent = "No instance called that: pick one from the list."; return; }
    $("#t-msg").textContent = "";
    $("#t-start").value = start; $("#t-dir").value = dir;
    $("#p-filter").value = "";
    const first = makeTrace(start, dir, follow);
    selectTab("paths");
    showPath(first.id);
  }

  let showBuffers = true;
  function showPath(id) {
    const p = pathById[id] || byWorst(P)[0] || TRACE[0];
    if (!p) return;
    currentPath = p.id;
    if (history.replaceState && $("#tab-paths").classList.contains("active")) history.replaceState(null, "", "#paths/" + encodeURIComponent(p.id));
    const sub = p.kind === "buffer" ? `Buffers from <span class="mono">${esc(p.subject)}</span> allocated by <span class="mono">${esc(p.stages[0].instance)}</span>`
      : p.kind === "downlink" ? `Through <span class="mono">${esc(p.subject)}</span> entry <span class="mono">${esc(p.entry)}</span> to the link`
      : p.kind === "uplink" ? `Data received by <span class="mono">${esc(p.subject)}</span>`
      : p.kind === "message" ? `Async messages from <span class="mono">${esc(p.subject)}</span>${p.loop ? ", back to an earlier stage" : ""}`
      : p.kind === "rategroup" ? `Member ${p.stages[p.stages.length - 1].member.order + 1} of ${p.members} of <span class="mono">${esc(p.subject)}</span>`
      : `<b>Plain wiring trace</b> ${p.dir === "up" ? "upstream to" : "downstream from"} <span class="mono">${esc(p.subject)}</span>, following ${esc(p.followText)}: no buffer tracks or budgets`;
    const link = location.href.split("#")[0] + "#paths/" + encodeURIComponent(p.id);
    const fl = p.findings.map((x) => `<div class="p-fstages small">Stage${x.stages.length > 1 ? "s" : ""} ${x.stages.map((k) => k + 1).join(", ")}</div>` + findingHTML(D.findings[x.i], x.i, { noPath: true })).join("");
    $("#p-view").innerHTML = `<div class="p-head"><div><h2>${esc(p.title)}</h2><div class="small">${sub} · ${esc(pathSummary(p))}</div></div>
      <div class="p-tools">${p.tracks.length ? `<label title="Bars above the cards show which buffer travels where; dashed lines below show how each one is returned"><input type="checkbox" id="p-buffers"${showBuffers ? " checked" : ""}> Buffers and returns</label>` : ""}
        <button class="btn" id="p-graph" title="Highlight this path in the topology graph">Show in topology</button>
        <button class="btn copy-hint" data-hint="${esc(link)}" title="Copy a link that opens this report on this path">⧉ Copy link</button></div></div>
      ${showBuffers ? budgetHTML(p) : ""}
      <div class="lane-wrap">${laneHTML(p)}</div>
      <div class="p-legend">${showBuffers && p.tracks.length ? `<span><span class="p-track pool lg">pool buffer</span> <span class="p-track own lg">own buffer</span> which buffer travels where</span>
        <span><span class="line" style="border-color:var(--series-2);border-top-style:dashed"></span>how it is returned (right to left)</span>` : ""}<span><span class="line" style="border-color:var(--series-1);border-top-width:3px"></span>async: enqueued on the receiver's queue</span>
        <span><span class="line" style="border-color:var(--neutral-edge)"></span>sync / guarded call</span>
        <span><span class="full assert">assert when full</span> <span class="full">drop / hook when full</span></span>
        <span><span class="p-chip">+ input</span> connection not on this path (hover for details); an active or queued stage serves these from the same queue</span>
        <span><span class="p-chip" style="border-style:solid;border-color:var(--series-1)">⑂ branch</span> follow it instead</span>
        ${p.loop ? `<span><span class="line" style="border-color:var(--series-3);border-top-style:dashed"></span>↻ loops back to an earlier stage</span>` : ""}</div>
      ${p.tracks.length ? `<p class="p-narrow small">On a narrow screen the stages run top to bottom; widen the window for buffer tracks and returns.</p>` : ""}
      <div class="p-below"><div><h3>Findings on this path (${p.findings.length})</h3>${fl || `<p class="hint">✓ None.</p>`}</div>
        <div><h3>Stages</h3><div class="p-table">${pathTableHTML(p)}</div></div></div>`;
    drawPathList();
  }
  (function pathsTab() {
    if (!P.length) return;
    $("#p-filter").addEventListener("input", drawPathList);
    $("#p-view").addEventListener("change", (ev) => {
      if (ev.target.id === "p-buffers") { showBuffers = ev.target.checked; showPath(currentPath); }
    });
    $("#p-view").addEventListener("click", (ev) => {
      if (ev.target.closest("#p-graph")) { showPathInGraph(pathById[currentPath]); return; }
      const copy = ev.target.closest(".copy-hint");
      if (copy) { ev.preventDefault(); copyHint(copy); return; }
      if (ev.target.closest(".hint-show")) return;
      const more = ev.target.closest(".p-more");
      if (more) { more.parentNode.querySelectorAll(".p-hidden").forEach((b) => b.classList.remove("p-hidden")); more.remove(); return; }
      const nm = ev.target.closest(".stage .nm");
      if (nm) { selectTab("graph", true); focusNode(nm.dataset.inst); return; }
      const row = ev.target.closest("tr[data-stage]");
      if (row) {
        const st = $(`#p-view .stage[data-stage="${row.dataset.stage}"]`);
        st.scrollIntoView({ block: "nearest", inline: "center" });
        st.classList.remove("flash"); void st.offsetWidth; st.classList.add("flash");
        return;
      }
      const f = ev.target.closest(".finding[data-fi]");
      if (f && !window.getSelection().toString()) jumpTo(D.findings[Number(f.dataset.fi)]);
    });
    $("#t-insts").innerHTML = D.instances.map((i) => `<option value="${esc(i.name)}">`).join("");
    $("#t-go").addEventListener("click", () => runTrace($("#t-start").value.trim(), $("#t-dir").value));
    $("#t-start").addEventListener("keydown", (ev) => { if (ev.key === "Enter") runTrace($("#t-start").value.trim(), $("#t-dir").value); });
    $("#panel").addEventListener("click", (ev) => {
      const b = ev.target.closest(".t-here");
      if (b) { $("#p-trace").open = true; runTrace(b.dataset.inst, b.dataset.dir); }
    });
    showPath(null);
  })();

  // deep links: report.html#queues, #graph, #buffers, ... open that tab
  const fromHash = () => {
    const [tab, ...rest] = location.hash.slice(1).split("/");
    if (tab === "paths" && P.length) openPath(rest.length ? decodeURIComponent(rest.join("/")) : null);
    else selectTab(tab);
  };
  window.addEventListener("hashchange", fromHash);
  fromHash();
})();
