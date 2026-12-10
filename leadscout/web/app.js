"use strict";
// Everything from the network is shown with textContent, never innerHTML: lead data comes from other websites.

const PAGE = 100, MAX_LEADS = 500;  // MAX_LEADS matches the server's cap on /leads
const state = { sources: [], runs: [], runId: null, run: null, draft: [], leads: [], leadLimit: PAGE, actionError: "", runSearch: "", querySearch: "", draftSearch: "", cities: null, citiesError: "", selCity: null, cityMarks: new Map(), batch: [], bs: null, dockOpen: true, queue: null, queueJson: "",
  cityFilter: { q: "", region: "", tier: "", status: "", sizes: [], city: "", state: "",
    rank: { min: "", max: "" }, pop: { min: "", max: "" }, leads: { min: "", max: "" } }, timer: null };
const main = document.getElementById("main");

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, "");
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: { "X-LeadScout": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = Array.isArray(j.detail) ? j.detail.map((d) => d.msg).join("; ") : j.detail || detail;
    } catch (e) { /* keep statusText */ }
    throw new Error(detail);
  }
  return res.json();
}

const badge = (status, text) => h("span", { class: "badge " + status }, text || status);
// In the public demo a template writes the queries; on your own computer Claude does.
const writer = () => (state.demo ? "The demo template" : "Claude");
const capMax = (input) => { if (state.demo) { input.max = state.demo.max_queries; input.value = Math.min(Number(input.value), state.demo.max_queries); } return input; };

// Links come from other websites, so only http(s) ones become clickable.
const isHttp = (u) => /^https?:\/\//i.test(u || "");
function hostOf(u) { try { return new URL(u).host.replace(/^www\./, ""); } catch (e) { return u; } }
const leadsPath = (id) => `/api/runs/${id}/leads?limit=${state.leadLimit}`;

// ---------------------------------------------------------------- run list
async function refreshRuns() {
  state.runs = await api("GET", "/api/runs");
  drawRuns();
}

// done/failed are counts out of total; returns a thin segmented bar.
function bar(done, failed, total, label) {
  const pct = (n) => (total ? (n / total) * 100 : 0);
  return h("span", { class: "bar", role: "progressbar", "aria-label": label, "aria-valuemin": 0, "aria-valuemax": total, "aria-valuenow": done },
    h("i", { style: `width:${pct(done)}%` }), failed ? h("i", { class: "bad", style: `width:${pct(failed)}%` }) : null);
}
const percent = (done, total) => (total ? Math.round((done / total) * 100) : 0);

const runTitle = (r) => r.request || r.name || "run " + r.id;
function shortDate(iso) {
  const d = new Date(iso);
  return isNaN(d) ? "" : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

const RUN_SECTIONS = [
  { key: "done", label: "Done", statuses: ["done"] },
  { key: "running", label: "Running", statuses: ["running", "paused", "stopped", "blocked", "error"] },
  { key: "queue", label: "Queue", statuses: ["queued"] },
  { key: "draft", label: "Draft", statuses: ["draft"] },
];

// Redraws only the list, never the search box, so typing is not interrupted by the 2 s refresh.
function drawRuns() {
  const list = document.getElementById("run-list"), count = document.getElementById("run-count");
  const waiting = state.runs.filter((r) => r.status === "queued" || r.status === "running").length;
  const badgeEl = document.getElementById("queue-count");
  badgeEl.textContent = String(waiting); badgeEl.hidden = !waiting;
  const terms = state.runSearch.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = state.runs.filter((r) => {
    const hay = [r.request, r.name, r.region, r.status, shortDate(r.created)].join(" ").toLowerCase();
    return terms.every((t) => hay.includes(t));
  });
  count.textContent = terms.length ? `${shown.length} of ${state.runs.length} runs` : `${state.runs.length} run${state.runs.length === 1 ? "" : "s"}`;
  if (!shown.length) {
    list.replaceChildren(h("li", { class: "none" }, state.runs.length ? `No runs match “${state.runSearch.trim()}”.` : "No runs yet. Start one with “New run”."));
    return;
  }
  const item = (r) =>
    h("li", {}, h("button", { class: r.id === state.runId ? "active" : "", "aria-current": r.id === state.runId ? "true" : false,
      onclick: () => openRun(r.id) },
      h("span", { class: "name", title: runTitle(r) }, runTitle(r)),
      h("span", { class: "meta" }, badge(r.status),
        [r.region && r.region.trim(), `${r.lead_count || 0} leads`, shortDate(r.created)].filter(Boolean).join(" · ")),
      r.tasks && r.tasks.total ? h("span", { class: "prog" }, bar(r.tasks.done, r.tasks.failed, r.tasks.total, "run progress"),
        `${percent(r.tasks.done, r.tasks.total)}%`) : null));
  // Sections in this order; a run with a status not listed (paused, stopped, ...) sits with Running, since it was started.
  const sectionOf = (r) => (RUN_SECTIONS.find((s) => s.statuses.includes(r.status)) || RUN_SECTIONS[1]).key;
  const rows = [];
  for (const sec of RUN_SECTIONS) {
    const mine = shown.filter((r) => sectionOf(r) === sec.key);
    if (sec.key === "queue") mine.sort((a, b) => (a.queue_position || 1e9) - (b.queue_position || 1e9));
    if (!mine.length) continue;
    rows.push(h("li", { class: "section", role: "presentation" }, h("span", {}, sec.label), h("span", { class: "n" }, String(mine.length))));
    rows.push(...mine.map(item));
  }
  list.replaceChildren(...rows);
}

function setSidebar(open) {
  document.body.classList.toggle("side-collapsed", !open);
  const t = document.getElementById("side-toggle");
  t.setAttribute("aria-expanded", String(open));
  t.setAttribute("aria-label", open ? "Hide sidebar" : "Show sidebar");
  try { localStorage.setItem("leadscout.sidebar", open ? "open" : "closed"); } catch (e) { /* private window: just don't remember */ }
}
const sidebarOpen = () => !document.body.classList.contains("side-collapsed");
document.getElementById("side-toggle").addEventListener("click", () => setSidebar(!sidebarOpen()));
document.getElementById("side-hide").addEventListener("click", () => setSidebar(false));
try { if (localStorage.getItem("leadscout.sidebar") === "closed") setSidebar(false); } catch (e) { /* default: open */ }

const searchBox = document.getElementById("run-search");
searchBox.addEventListener("input", () => { state.runSearch = searchBox.value; drawRuns(); });
searchBox.addEventListener("keydown", (e) => { if (e.key === "Escape") { searchBox.value = ""; state.runSearch = ""; drawRuns(); } });
document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
  if (e.key === "/" && !typing && !e.metaKey && !e.ctrlKey) { e.preventDefault(); setSidebar(true); searchBox.focus(); searchBox.select(); }
});

const setNav = (view) => {
  document.getElementById("open-cities").classList.toggle("active", view === "cities" || view === "batch");
  document.getElementById("open-queue").classList.toggle("active", view === "queue");
};

// ---------------------------------------------------------------- new run
function showNew(prefill = {}) {
  stopPolling();
  state.runId = null;
  state.view = "new";
  setNav("new");
  refreshRuns();
  const request = h("textarea", { id: "request", placeholder: "find me all retail shops" });
  const region = h("input", { type: "text", id: "region", placeholder: "Patna, Bihar", value: prefill.region || "" });
  const max = capMax(h("input", { type: "number", id: "max", min: 1, max: 100, value: 20 }));
  const error = h("div", { class: "notice bad", hidden: true });
  const go = h("button", { class: "primary", type: "submit" }, "Generate queries");
  const picks = state.sources.map((s) => {
    const box = h("input", { type: "checkbox", value: s.name, checked: s.default !== false });
    return h("label", { class: "check" }, box, s.label, s.verified ? null : badge("unverified", "unverified: not yet checked on the live site"));
  });
  const form = h("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const chosen = picks.map((p) => p.querySelector("input")).filter((i) => i.checked).map((i) => i.value);
    error.hidden = true;
    if (!chosen.length) {
      error.textContent = "Tick at least one site under “Sites to search”.";
      error.hidden = false;
      return;
    }
    go.disabled = true; go.textContent = `${writer()} is writing queries…`;
    try {
      const run = await api("POST", "/api/runs", { request: request.value, region: region.value, max_queries: Number(max.value), sources: chosen });
      await openRun(run.id);
    } catch (err) {
      error.textContent = err.message; error.hidden = false;
      go.disabled = false; go.textContent = "Generate queries";
    }
  } },
    h("h2", {}, "New run"),
    h("label", {}, "What do you want to find?", request),
    h("div", { class: "row" },
      h("label", {}, "Region", region),
      h("label", {}, "Max queries", max)),
    h("div", { class: "sources" }, h("h3", {}, "Sites to search"), picks),
    error, h("div", { class: "actions" }, go));
  main.replaceChildren(form);
  if (prefill.region) request.focus();
}

// ---------------------------------------------------------------- open a run
async function openRun(id) {
  stopPolling();
  state.runId = id;
  state.view = "run";
  setNav("run");
  state.leadLimit = PAGE;
  state.actionError = "";
  state.querySearch = state.draftSearch = "";
  state.run = await api("GET", `/api/runs/${id}`);
  if (state.run.status === "draft") state.draft = state.run.queries.map((q) => q.text);
  state.leads = state.run.status === "draft" ? [] : await api("GET", leadsPath(id));
  render();
  refreshRuns();
  if (needsPolling()) state.timer = setInterval(poll, 2000);
}

const needsPolling = () => state.run && (state.run.status === "running" || state.run.status === "queued");
function stopPolling() { if (state.timer) clearInterval(state.timer); state.timer = null; }

async function poll() {
  try {
    state.run = await api("GET", `/api/runs/${state.runId}`);
    state.leads = await api("GET", leadsPath(state.runId));
    render();
    if (!needsPolling()) { stopPolling(); refreshRuns(); }
  } catch (e) { /* server restarting; try again on the next tick */ }
}

// The page redraws every 2 s while a run is active; keep the tables where the person scrolled them.
let renderedRunId = null;
function render() {
  const keep = renderedRunId === state.runId ? [...main.querySelectorAll(".scroll, .qscroll")].map((e) => [e.scrollLeft, e.scrollTop]) : [];
  const f = document.activeElement;
  const focus = f && f.dataset && f.dataset.keep && main.contains(f) ? { id: f.id, a: f.selectionStart, b: f.selectionEnd } : null;
  state.run.status === "draft" ? renderDraft() : renderRun();
  if (focus) { const el = document.getElementById(focus.id); if (el) { el.focus(); try { el.setSelectionRange(focus.a, focus.b); } catch (e) { /* not a text field */ } } }
  main.querySelectorAll(".scroll, .qscroll").forEach((e, i) => { if (keep[i]) { e.scrollLeft = keep[i][0]; e.scrollTop = keep[i][1]; } });
  renderedRunId = state.runId;
  document.title = state.run.status === "running" ? `${state.run.task_total ? Math.round((state.run.task_counts.done / state.run.task_total) * 100) : 0}% · Lead collector` : "Lead collector";
}

// "Queries  [50]        [search queries]" heading used by both the review step and the run page.
function queryHead(shown, total, value, onsearch, overall) {
  const box = h("input", { type: "search", id: "query-search", "data-keep": "1", placeholder: "Search queries", "aria-label": "Search queries",
    autocomplete: "off", value, oninput: (e) => onsearch(e.target.value) });
  return h("div", { class: "card-head" },
    h("h3", {}, "Queries", h("span", { class: "count", "aria-live": "polite" }, shown === total ? String(total) : `${shown} of ${total}`)),
    overall ? h("div", { class: "overall", title: "Queries whose every site has finished" },
      h("span", { class: "ring", style: `--p:${percent(overall.done, overall.total)}`, role: "img", "aria-label": `${percent(overall.done, overall.total)} percent of queries done` },
        h("span", {}, percent(overall.done, overall.total) + "%")),
      h("span", {}, `${overall.done} of ${overall.total} queries done`, overall.failed ? h("span", { class: "bad" }, ` · ${overall.failed} failed`) : null)) : null,
    box);
}

// ---------------------------------------------------------------- draft: review the queries
function renderDraft() {
  const run = state.run;
  const live = () => state.draft.map((q) => q.trim()).filter(Boolean);
  const summary = h("p", { class: "muted" });
  const error = h("div", { class: "notice bad", hidden: true });
  const start = h("button", { class: "primary" }, "Approve and start");
  const rows = h("div", { class: "sources qscroll" });
  const head = h("div", { class: "card-head" });

  const update = () => {
    const n = live().length, tasks = n * run.sources.length;
    const perQuery = run.sources.reduce((sum, name) => sum + ((state.sources.find((x) => x.name === name) || {}).seconds || 10), 0);
    const mins = Math.round((n * perQuery) / 60);
    const when = mins < 1 ? "under a minute" : `about ${mins} min`;
    summary.textContent = `${n} of ${run.max_queries} queries on ${run.sources.length} site(s) = ${tasks} tasks, ${when} at the current pacing.`;
    start.disabled = n === 0 || n > run.max_queries;
  };
  const draw = () => {
    const term = state.draftSearch.trim().toLowerCase();
    const idx = state.draft.map((q, i) => i).filter((i) => !term || state.draft[i].toLowerCase().includes(term));
    rows.replaceChildren(...idx.map((i) =>
      h("div", { class: "qrow" }, h("span", { class: "n" }, String(i + 1)),
        h("input", { type: "text", value: state.draft[i], "aria-label": "query " + (i + 1), oninput: (e) => { state.draft[i] = e.target.value; update(); } }),
        h("button", { "aria-label": "remove query " + (i + 1), onclick: () => { state.draft.splice(i, 1); draw(); update(); } }, "Remove"))));
    if (!idx.length) rows.replaceChildren(h("p", { class: "empty" }, state.draft.length ? `No queries match “${state.draftSearch.trim()}”.` : "No queries. Add one below."));
    const search = queryHead(idx.length, state.draft.length, state.draftSearch, (v) => { state.draftSearch = v; draw(); });
    const had = document.activeElement && document.activeElement.id === "query-search";
    head.replaceChildren(...search.childNodes);
    if (had) { const el = document.getElementById("query-search"); el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
    update();
  };
  start.addEventListener("click", async () => {
    start.disabled = true; error.hidden = true;
    try {
      await api("PUT", `/api/runs/${run.id}/queries`, { queries: live() });
      await api("POST", `/api/runs/${run.id}/start`);
      await openRun(run.id);
    } catch (e) { error.textContent = e.message; error.hidden = false; update(); }
  });
  draw();
  main.replaceChildren(h("div", { class: "card" },
    h("h2", {}, "Review the queries"),
    h("p", {}, `“${run.request}”`, run.region ? " in " + run.region : ""),
    h("p", { class: "muted" }, `${writer()} wrote these. Edit, remove or add before anything opens in the browser. Limit: ${run.max_queries}.`),
    head,
    rows,
    h("div", { class: "actions" },
      h("button", { onclick: () => { state.draftSearch = ""; state.draft.push(""); draw(); rows.lastChild.querySelector("input").focus(); } }, "Add a query")),
    summary, error, h("div", { class: "actions" }, start,
      h("button", { title: "Run this after anything already running, one at a time", onclick: async (e) => {
        e.target.disabled = true; error.hidden = true;
        try {
          await api("PUT", `/api/runs/${run.id}/queries`, { queries: live() });
          await api("POST", `/api/runs/${run.id}/queue`);
          await showQueue();
        } catch (err) { error.textContent = err.message; error.hidden = false; e.target.disabled = false; }
      } }, "Add to queue"))));
}

// ---------------------------------------------------------------- running / finished
async function control(action) {
  try { state.run = await api("POST", `/api/runs/${state.runId}/${action}`); state.actionError = ""; }
  catch (e) { state.actionError = e.message; }
  render();
  stopPolling();
  if (needsPolling()) state.timer = setInterval(poll, 2000);
  refreshRuns();
}

function chip(t) {
  const label = `${t.source}: ${t.status}` + (t.status === "done" ? ` · ${t.found}` : "");
  return h("span", { class: "chip " + t.status, title: t.error || "" }, label);
}

function renderRun() {
  const run = state.run, c = run.task_counts;
  const pct = run.task_total ? Math.round((c.done / run.task_total) * 100) : 0;
  const active = run.status === "running";
  const pausing = active && run.control;
  const resumable = ["paused", "stopped", "blocked", "error"].includes(run.status);
  const queuedBox = run.status === "queued" ? h("div", { class: "notice" },
    `Waiting in the queue${run.queue_position ? ` (number ${run.queue_position})` : ""}. It starts by itself once the runs ahead of it have finished.`,
    h("div", { class: "actions" },
      h("button", { class: "danger", onclick: async () => {
        try { await api("DELETE", `/api/runs/${run.id}`); await refreshRuns(); await showQueue(); }
        catch (e) { state.actionError = e.message; render(); }
      } }, "Remove from queue"),
      h("button", { onclick: showQueue }, "See the queue"))) : null;
  const warn = [
    queuedBox,
    state.actionError ? h("div", { class: "notice bad", role: "alert" }, state.actionError) : null,
    run.note ? h("div", { class: "notice" + (run.status === "error" ? " bad" : "") }, run.note) : null,
  ];
  const left = active && run.estimate_minutes > 0 ? ` · about ${run.estimate_minutes < 1 ? "under a minute" : Math.round(run.estimate_minutes) + " min"} left` : "";

  const qterm = state.querySearch.trim().toLowerCase();
  const matches = (q) => !qterm || [q.position, q.text, ...q.tasks.flatMap((t) => [t.source, t.status])].join(" ").toLowerCase().includes(qterm);
  const shownQueries = run.queries.filter(matches);
  const overall = {
    total: run.queries.length,
    done: run.queries.filter((q) => q.tasks.length && q.tasks.every((t) => t.status === "done")).length,
    failed: run.queries.filter((q) => q.tasks.some((t) => t.status === "failed")).length,
  };
  const qrows = shownQueries.map((q) => {
    const done = q.tasks.some((t) => t.status === "done");
    const nDone = q.tasks.filter((t) => t.status === "done").length, nFailed = q.tasks.filter((t) => t.status === "failed").length;
    return h("tr", {}, h("td", { class: "num" }, String(q.position)), h("td", {}, q.text),
      h("td", {}, h("div", { class: "pcell" }, bar(nDone, nFailed, q.tasks.length, "query progress"), `${nDone}/${q.tasks.length}`)),
      h("td", {}, h("div", { class: "chips" }, q.tasks.map(chip))),
      h("td", {}, done ? h("a", { href: `/api/runs/${run.id}/csv/${q.id}`, download: "" }, "CSV") : ""));
  });
  const leadRows = state.leads.map((l) => h("tr", {}, [
    h("td", {}, l.name || ""),
    h("td", { class: "phone" }, l.phone || ""),
    h("td", { class: "clip" }, isHttp(l.website) ? h("a", { href: l.website, target: "_blank", rel: "noopener", title: l.website }, hostOf(l.website)) : l.website || ""),
    h("td", {}, l.address || ""),
    h("td", {}, l.sources || ""),
    h("td", {}, isHttp(l.source_url) ? h("a", { href: l.source_url, target: "_blank", rel: "noopener" }, "Open") : ""),
  ]));
  const canMore = state.leads.length >= state.leadLimit && run.lead_count > state.leads.length && state.leadLimit < MAX_LEADS;
  const showMore = async () => {
    state.leadLimit = Math.min(state.leadLimit + PAGE, MAX_LEADS);
    try { state.leads = await api("GET", leadsPath(run.id)); } catch (e) { state.actionError = e.message; }
    render();
  };
  const leadsNote = run.lead_count > state.leads.length && state.leadLimit >= MAX_LEADS
    ? h("p", { class: "muted" }, `Showing the first ${state.leads.length} of ${run.lead_count}. Download a CSV to see them all.`) : null;

  main.replaceChildren(
    h("div", { class: "card" },
      h("div", { class: "actions" }, h("h2", {}, run.request), badge(run.status, pausing ? (run.control === "stop" ? "stopping" : "pausing") + " after this page" : run.status)),
      h("p", { class: "muted" }, run.region || "", " · ", `${c.done} of ${run.task_total} tasks done · ${run.lead_count} leads${left}`),
      h("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, h("div", { style: `width:${pct}%` })),
      warn,
      (active || resumable) ? h("div", { class: "actions" },
        active ? h("button", { disabled: !!pausing, onclick: () => control("pause") }, "Pause") : null,
        active ? h("button", { class: "danger", disabled: !!pausing, onclick: () => control("stop") }, "Stop") : null,
        resumable ? h("button", { class: "primary", onclick: () => control("start") }, "Resume") : null) : null,
      run.lead_count ? h("div", { class: "downloads" },
        h("span", { class: "label" }, "DOWNLOAD"),
        h("a", { class: "btn primary", href: `/api/runs/${run.id}/csv/combined`, download: "",
          title: "Every query's CSV merged into one file: duplicate phone numbers removed, sorted A to Z by name" }, "Combined CSV"),
        h("a", { class: "btn", href: `/api/runs/${run.id}/csv/zip`, download: "", title: "One CSV per query, in a zip" }, "All CSVs (.zip)"),
        h("a", { class: "btn", href: `/api/runs/${run.id}/csv/all`, download: "", title: "All leads, merged by website or phone, in the order found" }, "all_leads.csv")) : null,
      h("div", { class: "path" }, run.folder)),
    h("div", { class: "card" },
      queryHead(shownQueries.length, run.queries.length, state.querySearch, (v) => { state.querySearch = v; render(); }, overall),
      qrows.length
        ? h("div", { class: "scroll tall q" }, h("table", {},
            h("thead", {}, h("tr", {}, ["#", "Query", "Progress", "Sites", "File"].map((x) => h("th", {}, x)))), h("tbody", {}, qrows)))
        : h("p", { class: "empty" }, `No queries match “${state.querySearch.trim()}”.`)),
    h("div", { class: "card" },
      h("div", { class: "card-head" }, h("h3", {}, "Leads", h("span", { class: "count" }, leadRows.length === run.lead_count ? String(run.lead_count) : `${leadRows.length} of ${run.lead_count}`))),
      leadRows.length
        ? h("div", { class: "scroll tall" }, h("table", {},
            h("thead", {}, h("tr", {}, ["Name", "Phone", "Website", "Address", "Found on", "Link"].map((x) => h("th", {}, x)))), h("tbody", {}, leadRows)))
        : h("p", { class: "empty" }, active ? "No leads yet. They appear here as each query finishes." : "This run found no leads with a phone, website or email."),
      leadsNote,
      canMore ? h("div", { class: "actions" }, h("button", { onclick: showMore }, `Show ${Math.min(PAGE, run.lead_count - state.leads.length)} more`)) : null));
}

// ---------------------------------------------------------------- city map
const SVGNS = "http://www.w3.org/2000/svg";
function sv(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v != null && v !== false) el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
// A plain longitude/latitude plot: with 339 dots India's outline appears on its own, and it needs no map files.
const MAP = { lon0: 68, lat1: 36.2, k: 0.93, s: 19 };
MAP.w = Math.round((98 - MAP.lon0) * MAP.k * MAP.s);
MAP.h = Math.round((MAP.lat1 - 6.5) * MAP.s);
const mapX = (lon) => (lon - MAP.lon0) * MAP.k * MAP.s;
const mapY = (lat) => (MAP.lat1 - lat) * MAP.s;
const dotR = (pop) => 2.2 + (Math.sqrt(pop) / 3464) * 11;
const cityKey = (c) => c.city + "|" + c.state;
const fmtPop = (n) => n.toLocaleString("en-IN");

// Cities that already have leads from a run: a run counts for a city when the Region typed on it contains the
// city's name. This only suggests "done"; the person's own tick (or untick) always wins.
function cityLeads() {
  const m = new Map();
  for (const c of state.cities) {
    const name = c.city.toLowerCase();
    const leads = state.runs.filter((r) => (r.lead_count || 0) > 0 && (r.region || "").toLowerCase().includes(name))
      .reduce((n, r) => n + r.lead_count, 0);
    if (leads) m.set(cityKey(c), leads);
  }
  return m;
}

async function showCities() {
  stopPolling();
  state.runId = null;
  renderedRunId = null;
  state.view = "cities";
  setNav("cities");
  document.title = "City map · Lead collector";
  if (!state.cities) {
    try { state.cities = await api("GET", "/api/cities"); } catch (e) { state.cities = []; state.citiesError = e.message; }
  }
  try { state.cityMarks = new Map((await api("GET", "/api/city-marks")).map((m) => [m.city + "|" + m.state, m.done])); } catch (e) { /* keep what we had */ }
  await refreshRuns();  // the run list tells us which cities already have leads
  renderCities();
}

function parseNum(text) {
  const m = String(text || "").trim().toLowerCase().replace(/,/g, "").match(/^(\d+(?:\.\d+)?)\s*([kml]?)$/);
  return m ? parseFloat(m[1]) * { "": 1, k: 1e3, l: 1e5, m: 1e6 }[m[2]] : null;  // not a number: that end is ignored
}
const inRange = (value, r) => { const lo = parseNum(r.min), hi = parseNum(r.max); return (lo === null || value >= lo) && (hi === null || value <= hi); };
const EMPTY_FILTER = () => ({ q: "", region: "", tier: "", status: "", sizes: [], city: "", state: "",
  rank: { min: "", max: "" }, pop: { min: "", max: "" }, leads: { min: "", max: "" } });

// ---- the batch box: cities picked to run one after another (kept in this browser so a reload does not lose them)
const BATCH_MAX = 100;
function loadBatch() {
  try { const a = JSON.parse(localStorage.getItem("leadscout.batch") || "[]"); return Array.isArray(a) ? a.filter((x) => typeof x === "string") : []; }
  catch (e) { return []; }
}
function saveBatch() { try { localStorage.setItem("leadscout.batch", JSON.stringify(state.batch)); } catch (e) { /* not remembered */ } }
state.batch = loadBatch();

const SIZE_ORDER = ["Small town (20k-50k)", "Town (50k-100k)", "Small city (100k-250k)", "Medium city (250k-500k)", "Large city (500k-1M)", "Very large city (1M+)"];
const SIZE_DOT = [5, 7, 9, 11, 14, 17];

function renderCities() {
  const cities = state.cities, f = state.cityFilter;
  if (!cities.length) {
    main.replaceChildren(h("div", { class: "card" }, h("h2", {}, "City map"),
      h("p", { class: "muted" }, state.citiesError || "No city list found. Build it with: python3 scripts/build_city_list.py")));
    return;
  }
  const leads = cityLeads();
  const isDone = (c) => { const k = cityKey(c); return state.cityMarks.has(k) ? state.cityMarks.get(k) : leads.has(k); };
  const totalPop = cities.reduce((n, c) => n + c.population, 0);

  const tip = h("div", { class: "tip", hidden: true });
  const mapHolder = h("div", { class: "mapwrap" });
  const detail = h("div");
  const tableHolder = h("div");
  const statsHolder = h("div", { class: "stats" });
  const regionHolder = h("div", { class: "regions" });
  const chipHolder = h("div", { class: "filterbar" });
  const doneHolder = h("div", { class: "donebox" });
  const errBox = h("div", { class: "notice bad", role: "alert", hidden: true });
  const count = h("span", { class: "count", "aria-live": "polite" });
  const infoBox = h("div", { class: "notice", role: "status", hidden: true });
  const say = (text) => { infoBox.textContent = text; infoBox.hidden = !text; };
  const byKey = new Map(cities.map((c) => [cityKey(c), c]));
  const inBatch = (c) => state.batch.includes(cityKey(c));
  const batchChanged = () => { saveBatch(); draw(); };
  function addCities(list, extra = "") {
    let added = 0, dup = 0, full = 0;
    for (const c of list) {
      const k = cityKey(c);
      if (state.batch.includes(k)) dup++;
      else if (state.batch.length >= BATCH_MAX) full++;
      else { state.batch.push(k); added++; }
    }
    say(list.length > 1 || full || extra ? `Added ${added} to the batch box${dup ? `, ${dup} already there` : ""}${full ? `, ${full} left out (a batch holds at most ${BATCH_MAX})` : ""}${extra}.` : "");
    batchChanged();
  }
  const toggleBatch = (c) => {
    if (inBatch(c)) state.batch = state.batch.filter((k) => k !== cityKey(c)); else addCities([c]);
    say(""); batchChanged();
  };

  // The batch box floats at the bottom right, so a row can be dragged into it from anywhere in the table.
  const dock = h("aside", { class: "dock", "aria-label": "Batch of cities to run" });
  dock.addEventListener("dragover", (e) => { e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = "copy"; dock.classList.add("over"); });
  dock.addEventListener("dragleave", (e) => { if (!dock.contains(e.relatedTarget)) dock.classList.remove("over"); });
  dock.addEventListener("drop", (e) => {
    e.preventDefault();
    dock.classList.remove("over", "dragging");
    const c = byKey.get(e.dataTransfer ? e.dataTransfer.getData("text/plain") : "");
    if (c) { addCities([c]); }
  });
  function drawDock() {
    const items = state.batch.map((k) => byKey.get(k)).filter(Boolean);
    dock.replaceChildren(
      h("div", { class: "dock-head", role: "button", tabindex: "0", "aria-expanded": String(state.dockOpen),
        onclick: () => { state.dockOpen = !state.dockOpen; drawDock(); },
        onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); state.dockOpen = !state.dockOpen; drawDock(); } } },
        h("strong", {}, "Batch box"), h("span", { class: "count" }, String(items.length)),
        h("span", { class: "chev", "aria-hidden": "true" }, state.dockOpen ? "▾" : "▴")),
      state.dockOpen ? h("div", { class: "dock-body" },
        items.length
          ? h("ol", { class: "dock-list" }, items.map((c, i) => h("li", {},
              h("span", { class: "n" }, String(i + 1)), h("span", { class: "nm", title: `${c.city}, ${c.state}` }, `${c.city}, ${c.state}`),
              isDone(c) ? h("span", { class: "tag", title: "You marked this city as done" }, "done") : null,
              h("button", { class: "x", "aria-label": `Remove ${c.city} from the batch`, onclick: () => { state.batch = state.batch.filter((k) => k !== cityKey(c)); batchChanged(); } }, "×"))))
          : h("p", { class: "drop-hint muted" }, "Drag cities here from the table, or press + on a row."),
        h("div", { class: "actions" },
          h("button", { class: "primary", disabled: !items.length, onclick: showBatchSetup },
            items.length ? `Next: ${items.length} ${items.length === 1 ? "city" : "cities"}` : "Next"),
          h("button", { disabled: !items.length, onclick: () => { state.batch = []; say(""); batchChanged(); } }, "Clear"))) : null);
  }

  const ranged = (r) => r.min.trim() || r.max.trim();
  const filtersOn = () => !!(f.q.trim() || f.region || f.tier || f.status || f.sizes.length || f.city.trim() || f.state
    || ranged(f.rank) || ranged(f.pop) || ranged(f.leads));
  const match = (c) => {
    const q = f.q.trim().toLowerCase();
    return (!q || `${c.city} ${c.state}`.toLowerCase().includes(q))
      && (!f.region || c.region === f.region) && (!f.tier || String(c.tier) === f.tier)
      && (!f.status || (f.status === "yes") === isDone(c))
      && (!f.sizes.length || f.sizes.includes(c.size_band))
      && (!f.city.trim() || c.city.toLowerCase().includes(f.city.trim().toLowerCase()))
      && (!f.state || c.state === f.state)
      && inRange(c.rank, f.rank) && inRange(c.population, f.pop) && inRange(leads.get(cityKey(c)) || 0, f.leads);
  };
  const choose = (c) => {
    state.selCity = cityKey(c);
    draw();
    const row = tableHolder.querySelector("tr.sel");
    if (row) row.scrollIntoView({ block: "nearest" });
  };

  // Ticks are saved on the server so they survive a reload; the screen updates first and rolls back if the save fails.
  async function setDone(c, value) {
    const k = cityKey(c), had = state.cityMarks.has(k), prev = state.cityMarks.get(k);
    state.cityMarks.set(k, value);
    errBox.hidden = true;
    draw();
    try {
      await api("POST", "/api/city-marks", { city: c.city, state: c.state, done: value });
    } catch (e) {
      if (had) state.cityMarks.set(k, prev); else state.cityMarks.delete(k);
      errBox.textContent = "Could not save that tick: " + e.message; errBox.hidden = false;
      draw();
    }
  }
  const tick = (c, where) => h("input", { type: "checkbox", checked: isDone(c), "data-focus": `${where}:${cityKey(c)}`,
    "aria-label": `Mark ${c.city} as done`, onclick: (e) => e.stopPropagation(), onchange: (e) => setDone(c, e.target.checked) });

  function draw() {
    const active = document.activeElement;
    const refocus = active && active.dataset ? active.dataset.focus : null;
    syncControls();
    const shown = cities.filter(match);
    const doneCities = cities.filter(isDone);
    count.textContent = shown.length === cities.length ? String(cities.length) : `${shown.length} of ${cities.length}`;

    // summary tiles + region coverage
    const donePop = doneCities.reduce((n, c) => n + c.population, 0);
    statsHolder.replaceChildren(
      h("div", { class: "stat" }, h("b", {}, String(cities.length)), h("span", {}, "cities and towns (20k+ people)")),
      h("div", { class: "stat" }, h("b", {}, String(doneCities.length)), h("span", {}, "marked done")),
      h("div", { class: "stat" }, h("b", {}, `${totalPop ? (donePop / totalPop * 100).toFixed(1) : 0}%`), h("span", {}, "of their population covered")));
    regionHolder.replaceChildren(...regions.map((r) => {
      const list = cities.filter((c) => c.region === r), n = list.filter(isDone).length;
      return h("div", { class: "row2" }, h("span", {}, r), bar(n, 0, list.length, `${r} cities done`), h("span", {}, `${n}/${list.length}`));
    }));

    // clickable filter chips
    const chip = (id, pressed, onclick, ...kids) => h("button", { class: "chip2", "aria-pressed": String(pressed), "data-focus": id, onclick }, ...kids);
    const nDone = doneCities.length;
    chipHolder.replaceChildren(
      h("div", { class: "group" }, h("span", { class: "glabel" }, "Status"),
        chip("st:yes", f.status === "yes", () => { f.status = f.status === "yes" ? "" : "yes"; refilter(); },
          h("i", { class: "fill", style: "width:11px;height:11px" }), "Done ", h("small", {}, String(nDone))),
        chip("st:no", f.status === "no", () => { f.status = f.status === "no" ? "" : "no"; refilter(); },
          h("i", { style: "width:11px;height:11px" }), "Not done ", h("small", {}, String(cities.length - nDone)))),
      h("div", { class: "group" }, h("span", { class: "glabel" }, "City size"),
        SIZE_ORDER.map((band, i) => chip("sz:" + band, f.sizes.includes(band),
          () => { f.sizes = f.sizes.includes(band) ? f.sizes.filter((b) => b !== band) : [...f.sizes, band]; refilter(); },
          h("i", { style: `width:${SIZE_DOT[i]}px;height:${SIZE_DOT[i]}px` }), band.split(" (")[0], " ",
          h("small", {}, band.match(/\((.*)\)/)[1].replace("-", "–")), " ", h("small", {}, String(cities.filter((c) => c.size_band === band).length))))),
      h("button", { class: "showall", disabled: !filtersOn(), "data-focus": "showall", onclick: () => {
        Object.assign(f, EMPTY_FILTER());
        refilter();
      } }, filtersOn() ? `Show all cities (${cities.length - shown.length} hidden)` : "Showing all cities"));

    // map
    const place = (e) => { const r = mapHolder.getBoundingClientRect(); tip.style.left = Math.min(e.clientX - r.left + 12, r.width - 190) + "px"; tip.style.top = e.clientY - r.top + 12 + "px"; };
    const dots = [...shown].sort((a, b) => b.population - a.population).map((c) => sv("circle", {
      cx: mapX(c.lon).toFixed(1), cy: mapY(c.lat).toFixed(1), r: dotR(c.population).toFixed(1),
      class: "dot" + (isDone(c) ? " covered" : "") + (cityKey(c) === state.selCity ? " sel" : ""),
      onclick: () => choose(c),
      onmouseenter: (e) => {
        tip.replaceChildren(h("b", {}, c.city), `, ${c.state}`, h("br"), `${fmtPop(c.population)} people`, h("br"),
          isDone(c) ? "Done" + (leads.has(cityKey(c)) ? ` · ${leads.get(cityKey(c))} leads` : "") : "Not done yet");
        tip.hidden = false; place(e);
      },
      onmousemove: place, onmouseleave: () => { tip.hidden = true; },
    }));
    const labels = shown.filter((c) => c.tier === 1 || isDone(c) || cityKey(c) === state.selCity)
      .map((c) => sv("text", { x: (mapX(c.lon) + dotR(c.population) + 3).toFixed(1), y: (mapY(c.lat) + 3).toFixed(1),
        class: "maplabel" + (isDone(c) ? " covered" : "") }, c.city));
    mapHolder.replaceChildren(sv("svg", { viewBox: `0 0 ${MAP.w} ${MAP.h}`, role: "img",
      "aria-label": `Map of ${shown.length} Indian cities. The table below lists the same cities.` }, dots, labels), tip);

    // selected city
    const c = cities.find((x) => cityKey(x) === state.selCity);
    detail.replaceChildren(c ? h("div", { class: "detail" },
      h("h3", {}, c.city),
      h("dl", {}, h("dt", {}, "State"), h("dd", {}, `${c.state} (${c.region})`),
        h("dt", {}, "Population"), h("dd", {}, `${fmtPop(c.population)} (${c.pop_source})`),
        h("dt", {}, "Size"), h("dd", {}, `${c.size_band}, tier ${c.tier}`),
        h("dt", {}, "Leads"), h("dd", {}, leads.has(cityKey(c)) ? `${leads.get(cityKey(c))} collected` : "None yet")),
      h("label", { class: "check" }, tick(c, "detail"), "Mark as done"),
      h("div", { class: "actions" },
        h("button", { class: "primary", onclick: () => showNew({ region: c.search_region }) }, `Start a run in ${c.city}`),
        h("button", { "data-focus": `batch:${cityKey(c)}`, onclick: () => toggleBatch(c) }, inBatch(c) ? "Remove from batch" : "Add to batch"),
        h("button", { onclick: () => { state.selCity = null; draw(); } }, "Clear")))
      : h("p", { class: "muted" }, "Click a dot or a row to see a city, tick it as done, or start a run there."));

    // the person's done list
    doneHolder.replaceChildren(
      h("h3", {}, "Cities done", h("span", { class: "count" }, String(nDone))),
      nDone ? h("div", { class: "donelist" }, [...doneCities].sort((a, b) => b.population - a.population).map((x) =>
        h("label", { class: "donerow" }, tick(x, "list"), `${x.city}, ${x.state}`,
          h("span", { class: "meta2" }, state.cityMarks.has(cityKey(x)) ? (leads.has(cityKey(x)) ? `${leads.get(cityKey(x))} leads` : "") : "from runs"))))
        : h("p", { class: "muted" }, "Nothing ticked yet. Tick a city in the table or its detail panel."));

    // table body (the header and its filter row are built once, so typing in them is never interrupted)
    tbody.replaceChildren(...(shown.length ? shown.map((x) => h("tr", { class: cityKey(x) === state.selCity ? "sel" : "", draggable: "true", onclick: () => choose(x),
      ondragstart: (e) => { e.dataTransfer.setData("text/plain", cityKey(x)); e.dataTransfer.effectAllowed = "copy"; dock.classList.add("dragging"); state.dockOpen = true; drawDock(); },
      ondragend: () => dock.classList.remove("dragging", "over") },
      h("td", { class: "tick" }, tick(x, "table")),
      h("td", { class: "tick" }, h("button", { class: "plus" + (inBatch(x) ? " on" : ""), "data-focus": `batch:${cityKey(x)}`, "aria-pressed": String(inBatch(x)),
        "aria-label": inBatch(x) ? `Remove ${x.city} from the batch` : `Add ${x.city} to the batch`,
        title: inBatch(x) ? "In the batch box. Click to remove." : "Add to the batch box (or drag this row into it)",
        onclick: (e) => { e.stopPropagation(); toggleBatch(x); } }, inBatch(x) ? "✓" : "+")),
      h("td", { class: "num" }, String(x.rank)),
      h("td", {}, h("button", { class: "linklike", onclick: (e) => { e.stopPropagation(); choose(x); } }, x.city)),
      h("td", {}, x.state), h("td", {}, x.region),
      h("td", { class: "r" }, fmtPop(x.population)), h("td", {}, String(x.tier)),
      h("td", { class: "r" }, leads.has(cityKey(x)) ? `${leads.get(cityKey(x))} leads` : "–")))
      : [h("tr", {}, h("td", { colspan: 9, class: "empty" }, "No cities match these filters."))]));

    drawDock();
    if (refocus) { const el = main.querySelector(`[data-focus="${CSS.escape(refocus)}"]`); if (el) el.focus(); }
  }

  const regions = [...new Set(cities.map((c) => c.region))].sort();
  const states = [...new Set(cities.map((c) => c.state))].sort();

  // Every filter control is registered so that draw() can set it from the filter state. That keeps the side
  // panel, the chips and the column filters showing the same thing.
  const controls = [];
  const reg = (el, get) => { controls.push([el, get]); return el; };
  // Only a text box that is being typed in is left alone; dropdowns always follow the filter state.
  function syncControls() { for (const [el, get] of controls) if (el.tagName === "SELECT" || document.activeElement !== el) el.value = get(); }
  const tbody = h("tbody");
  const scroller = h("div", { class: "scroll tall cities" });
  const refilter = () => { scroller.scrollTop = 0; draw(); };  // a new filter starts the table from the top

  const opts = (options) => options.map(([v, t]) => h("option", { value: v }, t));
  const pick = (key, label, options) => reg(h("select", { "aria-label": label, onchange: (e) => { f[key] = e.target.value; refilter(); } }, opts(options)), () => f[key]);
  const text = (key, label, ph) => reg(h("input", { type: "search", "aria-label": label, placeholder: ph, autocomplete: "off",
    oninput: (e) => { f[key] = e.target.value; refilter(); } }), () => f[key]);
  const range = (key, label) => h("div", { class: "range" }, ["min", "max"].map((end) => reg(h("input", {
    type: "text", inputmode: "numeric", "aria-label": `${label} ${end}`, placeholder: end, autocomplete: "off",
    title: "A number. k, m and l (lakh) work too, for example 500k, 1m or 5l.",
    oninput: (e) => { f[key][end] = e.target.value; refilter(); } }), () => f[key][end])));

  const regionOpts = [["", "All regions"], ...regions.map((r) => [r, r])];
  const tierOpts = [["", "All tiers"], ["1", "1 (big metros)"], ["2", "2 (500k+)"], ["3", "3 (100k–500k)"], ["4", "4 (towns, 20k–100k)"]];
  const regionLabel = h("label", {}, "Region", pick("region", "Region", regionOpts));
  const tierLabel = h("label", {}, "Tier", pick("tier", "Tier", tierOpts));
  const search = reg(h("input", { type: "search", placeholder: "Search city or state", "aria-label": "Search cities", autocomplete: "off",
    oninput: (e) => { f.q = e.target.value; refilter(); } }), () => f.q);

  scroller.replaceChildren(h("table", {},
    h("thead", {},
      h("tr", {}, ["Done", "Batch", "#", "City", "State", "Region", "Population", "Tier", "Leads"].map((x) => h("th", {}, x))),
      h("tr", { class: "fr" },
        h("th", {}, pick("status", "Filter by done", [["", "All"], ["yes", "Done"], ["no", "Not done"]])),
        h("th", {}, h("button", { title: `Add every city shown to the batch box (skips cities you marked done; the box holds ${BATCH_MAX})`, onclick: () => {
          const shown = cities.filter(match), fresh = shown.filter((c) => !isDone(c)), skipped = shown.length - fresh.length;
          addCities(fresh, skipped ? ` (${skipped} marked done skipped)` : "");
        } }, "+ all shown")),
        h("th", {}, range("rank", "Rank")),
        h("th", {}, text("city", "Filter by city name", "city")),
        h("th", {}, pick("state", "Filter by state", [["", "All states"], ...states.map((x) => [x, x])])),
        h("th", {}, pick("region", "Filter by region", regionOpts)),
        h("th", {}, range("pop", "Population")),
        h("th", {}, pick("tier", "Filter by tier", tierOpts)),
        h("th", {}, range("leads", "Leads")))),
    tbody));
  tableHolder.replaceChildren(scroller);

  main.replaceChildren(
    h("div", { class: "card" },
      h("div", { class: "card-head" }, h("h3", {}, "City map", count)),
      errBox, infoBox, statsHolder,
      h("div", {}, chipHolder),
      h("div", { class: "citygrid" },
        mapHolder,
        h("div", { class: "side-panel" },
          h("div", { class: "filters" }, h("div", { class: "wide" }, search), regionLabel, tierLabel),
          detail, doneHolder,
          h("div", {}, h("h3", {}, "Coverage by region"), regionHolder)))),
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", {}, "All cities")), tableHolder,
      h("p", { class: "muted" }, "Drag a row into the batch box (bottom right) or press + to pick cities, then press Next. Cities of 100,000+ people are 2011 Census figures; smaller towns (20,000+) come from GeoNames (geonames.org, CC BY 4.0), whose numbers are mostly Census-based. Cities that already have leads from your runs start out ticked; tick or untick any city yourself and your choice is kept.")),
    dock);
  draw();
}

// ---------------------------------------------------------------- batch: one request, many cities
const GEN_AT_ONCE = 3;  // how many cities Claude writes queries for at the same time
const lines = (text) => text.split("\n").map((l) => l.trim()).filter(Boolean);

function newBatchState() {
  const byKey = new Map(state.cities.map((c) => [cityKey(c), c]));
  return {
    phase: "form", request: "", max: 20, error: "", cancel: false,
    sources: new Set(state.sources.filter((x) => x.default !== false).map((x) => x.name)),
    items: state.batch.map((k) => byKey.get(k)).filter(Boolean).map((c) => (
      { key: cityKey(c), city: c.city, state: c.state, region: c.search_region, runId: 0, text: "", status: "waiting", error: "" })),
  };
}

function showBatchSetup() {
  stopPolling();
  state.runId = null; renderedRunId = null;
  state.view = "batch"; setNav("batch");
  document.title = "Batch · Lead collector";
  // Come back to a batch that is half set up (queries already written) instead of starting over.
  if (!state.bs || state.bs.phase === "form") state.bs = newBatchState();
  renderBatch();
}

async function leaveBatch() {  // forget queries that were written but never scheduled
  const bs = state.bs;
  if (bs) for (const it of bs.items) if (it.runId && it.status !== "queued") { try { await api("DELETE", `/api/runs/${it.runId}`); } catch (e) { /* already gone */ } }
  state.bs = null;
  await refreshRuns();
  showCities();
}

function renderBatch() {
  const bs = state.bs;
  if (!bs.items.length && bs.phase === "form") {
    main.replaceChildren(h("div", { class: "card" }, h("h2", {}, "Set up the batch"),
      h("p", { class: "muted" }, "The batch box is empty. Pick some cities first."), h("div", { class: "actions" }, h("button", { onclick: showCities }, "Back to the city map"))));
    return;
  }
  bs.phase === "form" ? renderBatchForm() : renderBatchRuns();
}

function renderBatchForm() {
  const bs = state.bs;
  const error = h("div", { class: "notice bad", role: "alert", hidden: !bs.error }, bs.error);
  const request = h("textarea", { id: "batch-request", placeholder: "find me all retail shops: kirana, general, clothing, mobile, hardware, footwear", oninput: (e) => { bs.request = e.target.value; } }, bs.request);
  if (state.demo) bs.max = Math.min(bs.max, state.demo.max_queries);
  const max = capMax(h("input", { type: "number", min: 1, max: 100, value: bs.max, oninput: (e) => { bs.max = Number(e.target.value); } }));
  const picks = state.sources.map((x) => h("label", { class: "check" },
    h("input", { type: "checkbox", checked: bs.sources.has(x.name), onchange: (e) => { e.target.checked ? bs.sources.add(x.name) : bs.sources.delete(x.name); } }),
    x.label, x.verified ? null : badge("unverified", "unverified")));
  const go = h("button", { class: "primary", onclick: () => {
    bs.request = request.value.trim();
    if (!bs.request) { bs.error = "Say what you want to find. It is used for every city."; return renderBatchForm(); }
    if (!bs.sources.size) { bs.error = "Tick at least one site."; return renderBatchForm(); }
    if (!(bs.max >= 1 && bs.max <= 100)) { bs.error = "Max queries per city must be between 1 and 100."; return renderBatchForm(); }
    bs.error = "";
    generateAll();
  } }, `Generate queries for ${bs.items.length} ${bs.items.length === 1 ? "city" : "cities"}`);
  const pills = bs.items.map((it) => h("span", { class: "pill" }, `${it.city}, ${it.state}`,
    h("button", { "aria-label": `Remove ${it.city}`, onclick: () => {
      state.batch = state.batch.filter((k) => k !== it.key); saveBatch();
      bs.items = bs.items.filter((x) => x.key !== it.key); renderBatch();
    } }, "×")));
  main.replaceChildren(h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h3", {}, "Set up the batch", h("span", { class: "count" }, String(bs.items.length)))),
    h("p", { class: "muted" }, `You write the request once. ${writer()} writes the search queries for each city, you check them, and then the cities run one after another in this order.`),
    h("div", { class: "chiprow" }, pills),
    h("label", {}, "What do you want to find? (used for every city)", request),
    h("div", { class: "row" }, h("label", {}, "Max queries per city", max)),
    h("div", { class: "sources" }, h("h3", {}, "Sites to search"), picks),
    error,
    h("p", { class: "muted" }, state.demo ? "Queries for every city are ready in a moment. Nothing opens in the browser yet." : `Claude writes queries for ${GEN_AT_ONCE} cities at a time, roughly 20 to 60 seconds each. Nothing opens in the browser yet.`),
    h("div", { class: "actions" }, go, h("button", { onclick: showCities }, "Back to the city map"))));
}

async function generateOne(it) {
  const bs = state.bs;
  it.status = "working"; it.error = "";
  try {
    const run = await api("POST", "/api/runs", { request: bs.request, region: it.region, max_queries: bs.max, sources: [...bs.sources] });
    it.runId = run.id; it.text = run.queries.map((q) => q.text).join("\n"); it.status = "ok";
  } catch (e) { it.status = "failed"; it.error = e.message; }
}

async function generateAll() {
  const bs = state.bs;
  bs.phase = "generating"; bs.cancel = false;
  renderBatch();
  let next = 0;
  const worker = async () => {
    while (!bs.cancel && state.bs === bs) {
      const it = bs.items[next++];
      if (!it) return;
      if (it.status !== "waiting" && it.status !== "failed") continue;
      await generateOne(it);
      if (state.bs === bs && state.view === "batch") renderBatch();
    }
  };
  await Promise.all(Array.from({ length: GEN_AT_ONCE }, worker));
  if (state.bs === bs) { bs.phase = "review"; if (state.view === "batch") renderBatch(); }
}

function renderBatchRuns() {
  const bs = state.bs, generating = bs.phase === "generating", scheduling = bs.phase === "scheduling";
  const done = bs.items.filter((i) => i.status === "ok" || i.status === "queued").length;
  const ready = bs.items.filter((i) => i.status === "ok");
  const cards = bs.items.map((it, n) => {
    const count = h("span", { class: "muted" }, "");
    const setCount = () => { count.textContent = `${lines(it.text).length} queries`; };
    setCount();
    return h("div", { class: "citycard" + (it.status === "failed" || it.error ? " bad" : "") },
      h("div", { class: "top" }, h("h3", {}, `${n + 1}. ${it.city}, ${it.state}`),
        it.status === "working" ? badge("running", "writing queries…") : null,
        it.status === "waiting" ? badge("queued", generating ? "waiting" : "not written") : null,
        it.status === "queued" ? badge("done", "scheduled") : null,
        it.status === "ok" ? count : null,
        h("span", { style: "margin-left:auto" }),
        (it.status === "ok" || it.status === "failed" || it.status === "waiting") && !generating && !scheduling
          ? h("button", { onclick: async () => {
              if (it.runId) { try { await api("DELETE", `/api/runs/${it.runId}`); } catch (e) { /* already gone */ } }
              state.batch = state.batch.filter((k) => k !== it.key); saveBatch();
              bs.items = bs.items.filter((x) => x !== it); renderBatch();
            } }, "Remove city") : null),
      it.error ? h("div", { class: "notice bad", role: "alert" }, it.error) : null,
      it.status === "ok" ? h("textarea", { "aria-label": `Queries for ${it.city}`, oninput: (e) => { it.text = e.target.value; setCount(); } }, it.text) : null,
      (it.status === "failed" || it.status === "waiting") && !generating && !scheduling
        ? h("div", { class: "actions" }, h("button", { onclick: async () => { await generateOne(it); renderBatch(); } }, it.status === "failed" ? "Try again" : "Write queries")) : null);
  });
  main.replaceChildren(h("div", { class: "card" },
    h("div", { class: "card-head" },
      h("h3", {}, generating ? `${writer()} is writing the queries` : scheduling ? "Scheduling" : "Review the queries", h("span", { class: "count" }, `${done} of ${bs.items.length}`))),
    generating ? h("div", {}, bar(done, bs.items.filter((i) => i.status === "failed").length, bs.items.length, "queries written")) : null,
    h("p", { class: "muted" }, generating
      ? "You can leave this page open; each city appears below as soon as its queries are ready."
      : "Edit any list (one query per line), remove a city, or retry one that failed. Nothing runs until you press Schedule."),
    h("div", { class: "citygrid2" }, cards),
    h("div", { class: "stickybar" },
      generating ? h("button", { onclick: () => { bs.cancel = true; } }, "Stop writing") : null,
      !generating ? h("button", { class: "primary", disabled: !ready.length || scheduling, onclick: scheduleAll },
        `Schedule ${ready.length} ${ready.length === 1 ? "run" : "runs"}`) : null,
      !generating && !scheduling ? h("button", { class: "danger", onclick: leaveBatch }, "Discard and go back") : null,
      h("span", { class: "muted" }, "They run one at a time, in this order."))));
}

async function scheduleAll() {
  const bs = state.bs;
  bs.phase = "scheduling";
  let failed = 0;
  for (const it of bs.items.filter((i) => i.status === "ok")) {
    it.error = "";
    renderBatch();
    try {
      await api("PUT", `/api/runs/${it.runId}/queries`, { queries: lines(it.text) });
      await api("POST", `/api/runs/${it.runId}/queue`);
      it.status = "queued";
      state.batch = state.batch.filter((k) => k !== it.key);
    } catch (e) { it.error = e.message; failed++; }
  }
  saveBatch();
  if (failed) { bs.phase = "review"; renderBatch(); return; }
  state.bs = null;
  await refreshRuns();
  showQueue();
}

// ---------------------------------------------------------------- the queue
async function showQueue() {
  stopPolling();
  state.runId = null; renderedRunId = null;
  state.view = "queue"; setNav("queue");
  document.title = "Queue · Lead collector";
  state.queueJson = ""; state.queueError = "";
  await pollQueue();
  state.timer = setInterval(pollQueue, 2000);
}

async function pollQueue() {
  try {
    const q = await api("GET", "/api/queue");
    const json = JSON.stringify(q);
    if (state.view !== "queue") return;
    if (json !== state.queueJson) { state.queueJson = json; state.queue = q; renderQueue(); }  // untouched while nothing changed, so a click is never lost
    refreshRuns();
  } catch (e) { /* server restarting; next tick */ }
}

async function queueAction(path, method = "POST") {
  state.queueError = "";
  try { await api(method, path); } catch (e) { state.queueError = e.message; }
  state.queueJson = ""; await pollQueue();
}

function qpct(it) { return percent(it.tasks.done, it.tasks.total); }
function renderQueue() {
  const q = state.queue, now = q.running[0];
  const place = (it) => (it.region || it.request || "run").trim();
  const open = (it) => h("button", { class: "linklike", onclick: () => openRun(it.id) }, "Open");
  const empty = !q.running.length && !q.queued.length;
  main.replaceChildren(
    h("div", { class: "card" },
      h("div", { class: "card-head" }, h("h3", {}, "Queue", h("span", { class: "count" }, String(q.queued.length + q.running.length))),
        h("div", { class: "actions" },
          q.paused ? h("button", { class: "primary", onclick: () => queueAction("/api/queue/resume") }, "Resume queue")
            : h("button", { onclick: () => queueAction("/api/queue/pause"), title: "The run in progress carries on; the next one waits" }, "Pause queue"))),
      state.queueError ? h("div", { class: "notice bad", role: "alert" }, state.queueError) : null,
      q.paused && q.note ? h("div", { class: "notice", role: "status" }, q.note) : null,
      h("p", { class: "muted" }, "Cities run one at a time, in this order. Remove one before its turn to take it out of the queue.")),
    now ? h("div", { class: "now" },
      h("div", { class: "actions" }, badge("running", "running now"), now.from_queue ? null : badge("unverified", "started by hand")),
      h("h3", {}, place(now)),
      h("p", { class: "muted" }, now.request),
      bar(now.tasks.done, now.tasks.failed, now.tasks.total, "progress of the current run"),
      h("p", {}, `${qpct(now)}% · ${now.tasks.done} of ${now.tasks.total} searches done · ${now.lead_count} leads so far`),
      h("div", { class: "actions" }, h("button", { onclick: () => openRun(now.id) }, "Open this run")))
      : h("div", { class: "card" }, h("p", { class: "muted" }, empty ? "Nothing is running and nothing is waiting. Pick cities on the city map to add some."
          : q.paused ? "Nothing is running. The queue is paused." : "Starting the next run…")),
    q.queued.length ? h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", {}, "Up next", h("span", { class: "count" }, String(q.queued.length)))),
      q.queued.map((it, i) => h("div", { class: "qitem" },
        h("span", { class: "n" }, String(i + 1)),
        h("span", { class: "what" }, h("b", { title: place(it) }, place(it)), h("span", { title: it.request }, `${it.queries} queries · ${it.request}`)),
        badge("queued", i === 0 && !q.paused && !now ? "starting" : "waiting"),
        h("span", { class: "actions" }, open(it),
          h("button", { class: "danger", "aria-label": `Remove ${place(it)} from the queue`, onclick: () => queueAction(`/api/runs/${it.id}`, "DELETE") }, "Remove"))))) : null,
    q.finished.length ? h("div", { class: "card" }, h("div", { class: "card-head" }, h("h3", {}, "Finished")),
      q.finished.map((it) => h("div", { class: "qitem" },
        h("span", { class: "n" }, ""),
        h("span", { class: "what" }, h("b", { title: place(it) }, place(it)), h("span", {}, `${it.lead_count} leads · ${it.tasks.done} of ${it.tasks.total} searches`)),
        badge(it.status),
        h("span", { class: "actions" }, open(it))))) : null);
}

// ---------------------------------------------------------------- start
document.getElementById("new-run").addEventListener("click", () => showNew());
document.getElementById("open-cities").addEventListener("click", showCities);
document.getElementById("open-queue").addEventListener("click", showQueue);
(async function init() {
  const s = await api("GET", "/api/sources");
  state.sources = s.sources;
  state.demo = s.demo;
  if (state.demo) {
    document.getElementById("where").replaceChildren("live demo: searches a built-in fake shop directory, never real websites · ",
      h("a", { href: "https://github.com/walkingshadow911/lead-scout", target: "_blank", rel: "noopener" }, "source on GitHub"));
  }
  await refreshRuns();
  if (state.runs.length) await openRun(state.runs[0].id);
  else showNew();
  setInterval(() => { refreshRuns().catch(() => {}); }, 5000);  // keeps the sidebar's statuses and queue count current
})();
