// SPDX-FileCopyrightText: 2026 JLay2026
// SPDX-License-Identifier: MIT
//
// partsmith studio: designs, their version timelines, comments pinned on
// the 3D model, and the variable tables designs read. Talks to the same
// REST API as every other client (header x-partsmith-client: ui).

import { html, render, useState, useEffect, useRef, useMemo, useCallback } from "./vendor/vendor.js";
import { Viewer, renderThumbnail } from "./viewer.js";

const BASE = location.pathname.replace(/\/ui(\/.*)?$/, "");

async function api(path, opts = {}) {
  const r = await fetch(BASE + path, {
    ...opts,
    headers: { "content-type": "application/json", "x-partsmith-client": "ui", ...(opts.headers || {}) },
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
  });
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const d = data?.detail;
    throw new Error(typeof d === "string" ? d : d ? JSON.stringify(d) : `${r.status} ${r.statusText}`);
  }
  return data;
}

// ── small helpers ─────────────────────────────────────────

function ago(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)}d ago`;
  return new Date(iso).toLocaleDateString();
}

const fmt = (n, d = 1) => (n == null ? "—" : Number(n).toLocaleString(undefined, { maximumFractionDigits: d }));
const viaLabel = { mcp: "Claude", ui: "Studio", rest: "API", "": "Saved" };

function parseHash() {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = raw.split("?");
  return { path, query: Object.fromEntries(new URLSearchParams(qs || "")) };
}

function go(path, query) {
  const qs = query ? new URLSearchParams(Object.entries(query).filter(([, v]) => v != null && v !== "")).toString() : "";
  const next = "#" + path + (qs ? "?" + qs : "");
  if (location.hash !== next) history.replaceState(null, "", next);
}

function parseValue(s) {
  const t = String(s).trim();
  if (t === "") return null;
  if (t === "true" || t === "false") return t === "true";
  const n = Number(t);
  return Number.isFinite(n) && /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(t) ? n : t;
}

function useTheme() {
  const [theme, setTheme] = useState(localStorage.getItem("partsmith.theme") || "dark");
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("partsmith.theme", theme);
    window.dispatchEvent(new Event("partsmith-theme"));
  }, [theme]);
  return [theme, () => setTheme(theme === "dark" ? "light" : "dark")];
}

const Logo = () => html`<svg viewBox="0 0 256 256" width="22" height="22" aria-hidden="true">
  <polygon points="128,36 177,65 128,93 79,65" fill="var(--accent)" />
  <polygon points="73,74 122,102 122,152 92,134 92,220 73,209" fill="var(--logo-a)" />
  <polygon points="133,102 182,74 182,123 133,152" fill="var(--logo-b)" />
</svg>`;

// ── app shell ─────────────────────────────────────────────

function App() {
  const [route, setRoute] = useState(parseHash());
  const [theme, toggleTheme] = useTheme();
  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const { path, query } = route;
  const design = path.startsWith("/d/") ? decodeURIComponent(path.slice(3)) : null;
  return html`
    <header class="top">
      <a class="brand" href="#/"><${Logo} /> partsmith <span>studio</span></a>
      <nav></nav>
      <button class="ghost icon" title="Switch theme" onClick=${toggleTheme}>${theme === "dark" ? "☾" : "☀"}</button>
    </header>
    <main>
      ${design ? html`<${DesignPage} key=${design} name=${design} query=${query} />` : html`<${DesignsPage} />`}
    </main>`;
}

// ── designs ───────────────────────────────────────────────

// Thumbnails are drawn in the browser with the viewer's renderer the
// first time anyone needs one, then cached on the server. One at a time:
// each needs the version's mesh.
let thumbQueue = Promise.resolve();
function drawThumbnail(name, version) {
  const job = thumbQueue.then(async () => {
    const enc = encodeURIComponent(name);
    const mesh = await api(`/design/${enc}/mesh?version=${version}`);
    const blob = await renderThumbnail(mesh);
    fetch(`${BASE}/design/${enc}/thumbnail.png?version=${version}`, {
      method: "PUT", body: blob, headers: { "content-type": "image/png", "x-partsmith-client": "ui" },
    }).catch(() => {});
    return URL.createObjectURL(blob);
  });
  thumbQueue = job.catch(() => {});
  return job;
}

// Keyed by name + version by its parent, so a new version mounts afresh.
function Thumb({ name, version }) {
  const [src, setSrc] = useState(`${BASE}/design/${encodeURIComponent(name)}/thumbnail.png?version=${version}`);
  const [state, setState] = useState("loading");
  const img = useRef(null);
  // A cached image can finish loading before onLoad is attached.
  useEffect(() => { if (img.current?.complete && img.current.naturalWidth) setState("ok"); }, []);
  const missing = () => {
    if (state === "drawing" || state === "failed") return setState("failed");
    setState("drawing");
    drawThumbnail(name, version).then((url) => { setSrc(url); setState("ok"); }).catch(() => setState("failed"));
  };
  return html`<div class=${"thumb " + state}>
    ${state === "failed" ? html`<span class="muted small">No preview</span>`
      : html`<img ref=${img} src=${src} alt="" onLoad=${() => state !== "drawing" && setState("ok")} onError=${missing} />`}
    ${state === "drawing" && html`<span class="muted small thumb-note">Drawing…</span>`}
  </div>`;
}

function DesignsPage() {
  const [designs, setDesigns] = useState(null);
  const [error, setError] = useState(null);
  const [q, setQ] = useState("");
  useEffect(() => {
    api("/studio/designs").then((d) => setDesigns(d.designs)).catch((e) => setError(e.message));
    // Live: new designs and versions from an agent show up without a reload.
    const t = setInterval(() => {
      if (document.hidden) return;
      api("/studio/designs")
        .then((d) => setDesigns((prev) => (JSON.stringify(prev) === JSON.stringify(d.designs) ? prev : d.designs)))
        .catch(() => {});
    }, 5000);
    const wake = () => { if (!document.hidden) api("/studio/designs").then((d) => setDesigns(d.designs)).catch(() => {}); };
    document.addEventListener("visibilitychange", wake);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", wake); };
  }, []);
  if (error) return html`<div class="page"><p class="error">${error}</p></div>`;
  if (!designs) return html`<div class="page"><p class="muted">Loading designs…</p></div>`;
  const shown = designs.filter((d) => !q || d.name.toLowerCase().includes(q.toLowerCase()) || (d.description || "").toLowerCase().includes(q.toLowerCase()));
  return html`<div class="page">
    <div class="page-head">
      <h1>Designs <span class="count">${designs.length}</span></h1>
      <input class="search" placeholder="Filter" value=${q} onInput=${(e) => setQ(e.target.value)} />
    </div>
    ${designs.length === 0 && html`<div class="empty">
      <p>No designs yet.</p>
      <p class="muted">Ask Claude to build something with a name (e.g. <code>name="bracket"</code>).
      With <code>PARTSMITH_AUTOSAVE=1</code> every build is kept as a version and shows up here.</p></div>`}
    <div class="grid">
      ${shown.map((d) => html`<a class="card" key=${d.name} href=${"#/d/" + encodeURIComponent(d.name)}>
        <${Thumb} key=${d.name + "@" + d.version} name=${d.name} version=${d.version} />
        <div class="card-body">
          <div class="card-title"><strong>${d.name}</strong><span class="badge">v${d.version}</span></div>
          <p class="card-msg">${d.message || d.description || html`<span class="muted">No message</span>`}</p>
          <div class="card-meta">
            <span>${d.versions} version${d.versions === 1 ? "" : "s"}</span>
            <span>${ago(d.last_modified)}</span>
            ${d.comments.open > 0 && html`<span class="pill accent">${d.comments.open} open</span>`}
            ${d.stale_vars.length > 0 && html`<span class="pill warn" title=${d.stale_vars.join(", ")}>vars changed</span>`}
            ${d.variant_set && html`<span class="pill">per ${d.variant_set}</span>`}
          </div>
        </div>
      </a>`)}
    </div>
  </div>`;
}

// ── one design ────────────────────────────────────────────

function DesignPage({ name, query }) {
  const enc = encodeURIComponent(name);
  const [history, setHistory] = useState(null);
  const [error, setError] = useState(null);
  const [version, setVersion] = useState(query.v ? +query.v : null);
  const [compare, setCompare] = useState(query.cmp ? +query.cmp : null);
  const [variant, setVariant] = useState(query.variant || null);
  const [tab, setTab] = useState(query.c ? "comments" : localStorage.getItem("partsmith.tab") || "comments");
  const [feedback, setFeedback] = useState(null);
  const [filter, setFilter] = useState("open");
  const [selected, setSelected] = useState(query.c ? +query.c : null);
  const [commenting, setCommenting] = useState(false);
  const [draft, setDraft] = useState(null);
  const [loadingMesh, setLoadingMesh] = useState(false);
  const [meshError, setMeshError] = useState(null);
  const [meshInfo, setMeshInfo] = useState(null);
  const [varSets, setVarSets] = useState([]);
  const stageRef = useRef(null);
  const viewerRef = useRef(null);

  const loadHistory = useCallback(() =>
    api(`/design/${enc}/history`).then((d) => {
      setHistory(d.history);
      setVersion((v) => v ?? d.history[d.history.length - 1].version);
      return d.history;
    }).catch((e) => setError(e.message)), [enc]);
  const loadFeedback = useCallback(() => api(`/design/${enc}/comments?status=all&faces=false`).then(setFeedback).catch(() => {}), [enc]);

  const loadVars = useCallback(() => api(`/design/${enc}/vars`).then((d) => setVarSets(d.sets)).catch(() => {}), [enc]);
  useEffect(() => { loadHistory(); loadFeedback(); loadVars(); }, []);

  // A pasted or edited link (#/d/name?v=..&cmp=..&c=..) moves the page.
  useEffect(() => { if (query.v) setVersion(+query.v); }, [query.v]);
  useEffect(() => { setCompare(query.cmp ? +query.cmp : null); }, [query.cmp]);
  useEffect(() => { if (query.c) { setSelected(+query.c); setTab("comments"); } }, [query.c]);

  // Claude works while the page is open: pick up new versions and replies.
  // Viewing the latest version follows the latest when a new one lands.
  const followRef = useRef(true);
  useEffect(() => {
    followRef.current = !!history && version === history[history.length - 1].version;
  }, [history, version]);
  useEffect(() => {
    const t = setInterval(() => {
      if (document.hidden) return;
      api(`/design/${enc}/history`).then((d) => {
        setHistory((prev) => {
          if (prev && prev.length === d.history.length && prev[prev.length - 1].created_at === d.history[d.history.length - 1].created_at
            && JSON.stringify(prev.map((h) => h.stale_vars)) === JSON.stringify(d.history.map((h) => h.stale_vars))) return prev;
          if (followRef.current) setVersion(d.history[d.history.length - 1].version);
          return d.history;
        });
      }).catch(() => {});
      api(`/design/${enc}/comments?status=all&faces=false`).then((f) => setFeedback((prev) => (JSON.stringify(prev) === JSON.stringify(f) ? prev : f))).catch(() => {});
      api(`/design/${enc}/vars`).then((d) => setVarSets((prev) => (JSON.stringify(prev) === JSON.stringify(d.sets) ? prev : d.sets))).catch(() => {});
    }, 5000);
    return () => clearInterval(t);
  }, [enc]);
  useEffect(() => { localStorage.setItem("partsmith.tab", tab); }, [tab]);
  useEffect(() => { go("/d/" + enc, { v: version, cmp: compare, variant, c: selected }); }, [version, compare, variant, selected]);

  // Viewer lifecycle
  useEffect(() => {
    if (!stageRef.current) return;
    const v = new Viewer(stageRef.current);
    viewerRef.current = v;
    const restyle = () => setTimeout(() => v.restyle(), 0);
    window.addEventListener("partsmith-theme", restyle);
    return () => { window.removeEventListener("partsmith-theme", restyle); v.dispose(); };
  }, [history != null]);

  const meta = useMemo(() => history?.find((h) => h.version === version), [history, version]);

  // Mesh of the selected version (and the compare ghost)
  useEffect(() => {
    const v = viewerRef.current;
    if (!v || !version) return;
    setLoadingMesh(true);
    setMeshError(null);
    const qs = `version=${version}` + (variant ? `&variant=${variant}` : "");
    api(`/design/${enc}/mesh?${qs}`).then((m) => { v.setModel(m); setMeshInfo(m); })
      .catch((e) => setMeshError(e.message)).finally(() => setLoadingMesh(false));
  }, [version, variant, history != null]);
  useEffect(() => {
    const v = viewerRef.current;
    if (!v) return;
    if (!compare || compare === version) { v.setGhost(null); return; }
    api(`/design/${enc}/mesh?version=${compare}` + (variant ? `&variant=${variant}` : "")).then((m) => v.setGhost(m)).catch(() => v.setGhost(null));
  }, [compare, version, variant, history != null]);

  // Pins
  const threads = feedback?.threads || [];
  const shownThreads = threads.filter((t) => filter === "all" || t.status === filter);
  useEffect(() => {
    const v = viewerRef.current;
    if (!v) return;
    const list = shownThreads.map((t) => ({ id: t.id, point: t.anchor.point, normal: t.anchor.normal, status: t.status, other: t.version !== version }));
    if (draft) list.push({ id: "new", point: draft.point, normal: draft.normal, status: "draft" });
    v.setPins(list, { selected, onClick: (id) => selectThread(threads.find((t) => t.id === id)) });
  }, [feedback, filter, version, draft, selected, history != null]);
  useEffect(() => {
    const v = viewerRef.current;
    if (!v) return;
    const t = threads.find((t) => t.id === selected);
    v.setSelected(draft ? draft.face : t && t.version === version ? t.anchor.face : -1);
  }, [selected, draft, feedback, version, meshInfo, history != null]);

  // Keyboard: ←/→ step versions, C comment mode, Esc cancel
  useEffect(() => {
    const on = (e) => {
      if (/input|textarea|select/i.test(e.target.tagName)) return;
      if (!history) return;
      const i = history.findIndex((h) => h.version === version);
      if (e.key === "ArrowLeft" && i > 0) setVersion(history[i - 1].version);
      else if (e.key === "ArrowRight" && i < history.length - 1) setVersion(history[i + 1].version);
      else if (e.key === "c" || e.key === "C") setCommenting((c) => !c);
      else if (e.key === "Escape") { setCommenting(false); setDraft(null); }
      else if (e.key === "f" || e.key === "F") viewerRef.current?.fit();
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [history, version]);

  // Picking
  const down = useRef(null);
  const onPointerDown = (e) => { down.current = [e.clientX, e.clientY]; };
  const onPointerMove = (e) => {
    if (!commenting || e.buttons) return;
    const hit = viewerRef.current?.pick(e.clientX, e.clientY);
    viewerRef.current?.setHover(hit ? hit.face : -1);
  };
  const onPointerUp = (e) => {
    if (!commenting || !down.current) return;
    const moved = Math.hypot(e.clientX - down.current[0], e.clientY - down.current[1]);
    if (moved > 4) return;
    const hit = viewerRef.current?.pick(e.clientX, e.clientY);
    if (!hit) return;
    viewerRef.current.setHover(-1);
    setDraft(hit);
    setSelected(null);
    setTab("comments");
    setCommenting(false);
  };

  const selectThread = (t) => {
    setSelected(t.id);
    setDraft(null);
    if (t.version !== version && history?.some((h) => h.version === t.version)) setVersion(t.version);
    viewerRef.current?.focus(t.anchor.point);
  };

  if (error) return html`<div class="page"><p class="error">${error}</p><p><a href="#/">Back to designs</a></p></div>`;
  if (!history) return html`<div class="page"><p class="muted">Loading ${name}…</p></div>`;

  const latest = history[history.length - 1];
  const variantRows = meta?.variant_set ? varSets.find((s) => s.name === meta.variant_set)?.rows || [] : [];
  const openCount = threads.filter((t) => t.status === "open").length;

  return html`<div class=${"design" + (tab === "vars" ? " wide" : "")}>
    <section class="stage-wrap">
      <div class="stage-head">
        <a class="back" href="#/">← Designs</a>
        <h1>${name}</h1>
        <span class="badge">v${version}${version !== latest.version ? html` <em>of ${latest.version}</em>` : ""}</span>
        ${meta?.stale_vars?.length > 0 && version === latest.version && html`<${RebuildButton} name=${name} meta=${meta} onDone=${(r) => loadHistory().then(() => setVersion(r.version))} />`}
        <div class="spacer" />
        ${variantRows.length > 0 && html`<label class="variant">
          <span>${meta.variant_set}</span>
          <select value=${variant || meta.variant || variantRows[0].key} onChange=${(e) => setVariant(e.target.value)}>
            ${variantRows.map((r) => html`<option value=${r.key}>${r.label || r.key}</option>`)}
          </select></label>`}
        <label class="variant"><span>Compare</span>
          <select value=${compare || ""} onChange=${(e) => setCompare(e.target.value ? +e.target.value : null)}>
            <option value="">Off</option>
            ${history.filter((h) => h.version !== version).map((h) => html`<option value=${h.version}>v${h.version}</option>`)}
          </select></label>
      </div>
      <div class=${"stage" + (commenting ? " commenting" : "")}
        onPointerDown=${onPointerDown} onPointerMove=${onPointerMove} onPointerUp=${onPointerUp}>
        <div class="viewport" ref=${stageRef}></div>
        <div class="toolbar">
          <button class=${commenting ? "on" : ""} onClick=${() => { setCommenting(!commenting); setDraft(null); }} title="Comment on the model (C)">✎ Comment</button>
          <span class="sep" />
          ${["iso", "front", "top", "right"].map((vw) => html`<button onClick=${() => viewerRef.current?.fit(vw)}>${vw}</button>`)}
          <button onClick=${() => viewerRef.current?.fit()} title="Fit (F)">fit</button>
        </div>
        ${commenting && html`<div class="hint">Click the model where your comment belongs. Esc to cancel.</div>`}
        ${loadingMesh && html`<div class="hint right">Building v${version}…</div>`}
        ${meshError && html`<div class="mesh-error">${meshError}</div>`}
        ${compare && compare !== version && html`<div class="legend"><span class="sw ghost"></span> v${compare} <span class="sw solid"></span> v${version}</div>`}
      </div>
      <${Timeline} history=${history} version=${version} compare=${compare} setVersion=${setVersion} threads=${threads} />
    </section>
    <aside class="panel">
      <div class="tabs">
        ${[["comments", `Comments${openCount ? ` (${openCount})` : ""}`], ["vars", "Variables"], ["history", "History"], ["source", "Source"], ["details", "Details"]].map(([k, l]) => html`<button class=${tab === k ? "on" : ""} onClick=${() => setTab(k)}>${l}</button>`)}
      </div>
      <div class="panel-body">
        ${tab === "comments" && html`<${Comments} name=${name} version=${version} variant=${variant || meta?.variant} threads=${threads} filter=${filter} setFilter=${setFilter}
            selected=${selected} selectThread=${selectThread} draft=${draft} setDraft=${setDraft} reload=${loadFeedback} setSelected=${setSelected} />`}
        ${tab === "vars" && html`<${DesignVars} name=${name} sets=${varSets} meta=${meta} latest=${latest}
            onChanged=${(r) => { loadVars(); if (r?.rebuilt?.version) loadHistory().then(() => setVersion(r.rebuilt.version)); else loadHistory(); }} />`}
        ${tab === "history" && html`<${History} name=${name} history=${history} version=${version} setVersion=${setVersion} setCompare=${setCompare} />`}
        ${tab === "source" && html`<${Source} name=${name} meta=${meta} />`}
        ${tab === "details" && html`<${Details} meta=${meta} mesh=${meshInfo} name=${name} />`}
      </div>
    </aside>
  </div>`;
}

function RebuildButton({ name, meta, onDone }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const run = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api(`/design/${encodeURIComponent(name)}/rebuild`, { method: "POST", body: {} });
      if (!r.success) throw new Error(r.error || "Build failed");
      onDone(r);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  return html`<span class="stale" title=${meta.stale_vars.join(", ")}>
    Variables changed since v${meta.version}
    <button class="small accent" disabled=${busy} onClick=${run}>${busy ? "Rebuilding…" : "Rebuild"}</button>
    ${err && html`<span class="error">${err}</span>`}
  </span>`;
}

function Timeline({ history, version, compare, setVersion, threads }) {
  const ref = useRef(null);
  useEffect(() => {
    ref.current?.querySelector(".tl-item.on")?.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
  }, [version]);
  const byVersion = {};
  for (const t of threads) if (t.status === "open") byVersion[t.version] = (byVersion[t.version] || 0) + 1;
  return html`<div class="timeline" ref=${ref}>
    ${history.map((h, i) => html`<button class=${`tl-item ${h.version === version ? "on" : ""} ${h.version === compare ? "cmp" : ""}`}
      onClick=${() => setVersion(h.version)} title=${h.message || ""}>
      <span class="tl-dot"></span>
      ${i > 0 && html`<span class="tl-line"></span>`}
      <span class="tl-v">v${h.version}${byVersion[h.version] ? html` <b>${byVersion[h.version]}</b>` : ""}</span>
      <span class="tl-msg">${h.message || (h.version === 1 ? "First version" : "—")}</span>
      <span class="tl-meta">${viaLabel[h.via || ""] || h.via} · ${ago(h.created_at)}</span>
    </button>`)}
  </div>`;
}

function Comments({ name, version, variant, threads, filter, setFilter, selected, selectThread, draft, setDraft, reload, setSelected }) {
  const [author, setAuthor] = useState(localStorage.getItem("partsmith.author") || "");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const selRef = useRef(null);
  useEffect(() => { selRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [selected]);
  const shown = threads.filter((t) => filter === "all" || t.status === filter).slice().reverse();
  const post = async () => {
    setBusy(true);
    setErr(null);
    try {
      localStorage.setItem("partsmith.author", author);
      const t = await api(`/design/${encodeURIComponent(name)}/comments`, {
        method: "POST",
        body: { body, version, point: draft.point, normal: draft.normal, face: draft.face, variant: variant || null, author },
      });
      setBody("");
      setDraft(null);
      await reload();
      setSelected(t.id);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  return html`<div class="comments">
    ${draft && html`<div class="composer">
      <div class="composer-head">New comment on v${version} · face ${draft.face}</div>
      <textarea autofocus placeholder="What should change here?" value=${body} onInput=${(e) => setBody(e.target.value)}
        onKeyDown=${(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && body.trim()) post(); }} />
      <div class="row">
        <input class="name" placeholder="Your name" value=${author} onInput=${(e) => setAuthor(e.target.value)} />
        <div class="spacer" />
        <button class="ghost small" onClick=${() => setDraft(null)}>Cancel</button>
        <button class="small accent" disabled=${busy || !body.trim()} onClick=${post}>Comment</button>
      </div>
      ${err && html`<p class="error">${err}</p>`}
    </div>`}
    <div class="filters">
      ${["open", "resolved", "all"].map((f) => html`<button class=${filter === f ? "on" : ""} onClick=${() => setFilter(f)}>${f}</button>`)}
    </div>
    ${shown.length === 0 && !draft && html`<p class="muted empty-note">No ${filter === "all" ? "" : filter + " "}comments. Press <kbd>C</kbd> or ✎ Comment, then click the model.</p>`}
    ${shown.map((t) => html`<div ref=${t.id === selected ? selRef : null}>
      <${Thread} t=${t} name=${name} selected=${t.id === selected} onSelect=${() => selectThread(t)} reload=${reload} author=${author} version=${version} />
    </div>`)}
  </div>`;
}

function Thread({ t, name, selected, onSelect, reload, author, version }) {
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async (resolve) => {
    setBusy(true);
    try {
      await api(`/design/${encodeURIComponent(name)}/comments/${t.id}`, {
        method: "POST",
        body: { body: reply, resolve, author, resolved_in: resolve ? version : null },
      });
      setReply("");
      await reload();
    } finally { setBusy(false); }
  };
  const remove = async () => {
    if (!confirm(`Delete thread ${t.id}? This can't be undone.`)) return;
    await api(`/design/${encodeURIComponent(name)}/comments/${t.id}`, { method: "DELETE" });
    await reload();
  };
  return html`<div class=${`thread ${t.status} ${selected ? "sel" : ""}`} onClick=${onSelect}>
    <div class="thread-head">
      <span class="num">${t.id}</span>
      <span class="badge">v${t.version}</span>
      ${t.anchor.face != null && html`<span class="muted small">face ${t.anchor.face}</span>`}
      <div class="spacer" />
      ${t.status === "resolved" && html`<span class="pill ok">resolved${t.resolved_in ? ` in v${t.resolved_in}` : ""}</span>`}
    </div>
    ${t.comments.map((c) => html`<div class=${`msg ${c.via === "mcp" ? "claude" : ""}`}>
      <div class="msg-head"><strong>${c.author}</strong> <span class="muted">${ago(c.created_at)}</span></div>
      <div class="msg-body">${c.body}</div>
    </div>`)}
    ${selected && html`<div class="reply" onClick=${(e) => e.stopPropagation()}>
      <textarea placeholder="Reply" value=${reply} onInput=${(e) => setReply(e.target.value)} rows="2" />
      <div class="row">
        <button class="ghost small danger" onClick=${remove}>Delete</button>
        <div class="spacer" />
        ${t.status === "open"
          ? html`<button class="ghost small" disabled=${busy} onClick=${() => send(true)}>Resolve</button>`
          : html`<button class="ghost small" disabled=${busy} onClick=${() => send(false)}>Reopen</button>`}
        <button class="small accent" disabled=${busy || !reply.trim()} onClick=${() => send(null)}>Reply</button>
      </div>
    </div>`}
  </div>`;
}

function History({ name, history, version, setVersion, setCompare }) {
  const [open, setOpen] = useState(null);
  const [diff, setDiff] = useState(null);
  useEffect(() => {
    setDiff(null);
    if (!open) return;
    const h = history.find((x) => x.version === open);
    const from = h.parent || open - 1;
    if (from < 1) return;
    api(`/design/${encodeURIComponent(name)}/diff?v1=${from}&v2=${open}`).then(setDiff).catch((e) => setDiff({ error: e.message }));
  }, [open]);
  return html`<div class="history">
    ${history.slice().reverse().map((h) => {
      const g = h.geometry || {};
      return html`<div class=${`ver ${h.version === version ? "on" : ""}`}>
        <div class="ver-head" onClick=${() => setVersion(h.version)}>
          <span class="badge">v${h.version}</span>
          <span class="via">${viaLabel[h.via || ""] || h.via}</span>
          <span class="muted">${ago(h.created_at)}</span>
          <div class="spacer" />
          ${h.stale_vars?.length > 0 && html`<span class="pill warn" title=${h.stale_vars.join(", ")}>vars changed</span>`}
        </div>
        <p class="ver-msg">${h.message || html`<span class="muted">${h.version === 1 ? "First version" : "No message"}</span>`}</p>
        <div class="ver-meta muted">
          ${g.bounding_box && html`<span>${g.bounding_box.size.map((x) => fmt(x)).join(" × ")} mm</span>`}
          ${g.volume_mm3 != null && html`<span>${fmt(g.volume_mm3 / 1000, 2)} cm³</span>`}
          ${h.variant && html`<span>${h.variant_set}: ${h.variant}</span>`}
        </div>
        <div class="row">
          <button class="ghost small" onClick=${() => setVersion(h.version)}>View</button>
          ${h.version !== version && html`<button class="ghost small" onClick=${() => setCompare(h.version)}>Compare with v${version}</button>`}
          ${h.version > 1 && html`<button class="ghost small" onClick=${() => setOpen(open === h.version ? null : h.version)}>${open === h.version ? "Hide changes" : "Changes"}</button>`}
        </div>
        ${open === h.version && html`<${DiffView} diff=${diff} />`}
      </div>`;
    })}
  </div>`;
}

function DiffView({ diff }) {
  if (!diff) return html`<p class="muted small">Loading…</p>`;
  if (diff.error) return html`<p class="error">${diff.error}</p>`;
  const deltas = [
    ["Volume", diff.volume_delta_mm3 != null ? `${diff.volume_delta_mm3 > 0 ? "+" : ""}${fmt(diff.volume_delta_mm3)} mm³` : null],
    ["Size", diff.bbox_size_delta_mm ? diff.bbox_size_delta_mm.map((x) => (x > 0 ? "+" : "") + fmt(x, 2)).join(" / ") + " mm" : null],
    ["Faces", diff.face_count_delta != null ? `${diff.face_count_delta > 0 ? "+" : ""}${diff.face_count_delta}` : null],
  ].filter(([, v]) => v);
  return html`<div class="diff">
    ${deltas.length > 0 && html`<div class="deltas">${deltas.map(([k, v]) => html`<span><b>${k}</b> ${v}</span>`)}</div>`}
    <pre class="code">${(diff.source_diff || "No source changes.").split("\n").map((l) =>
      html`<span class=${l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "hunk" : ""}>${l + "\n"}</span>`)}</pre>
  </div>`;
}

function Source({ name, meta }) {
  const [code, setCode] = useState(null);
  useEffect(() => {
    setCode(null);
    if (meta) api(`/design/${encodeURIComponent(name)}?version=${meta.version}`).then((d) => setCode(d.code));
  }, [meta?.version]);
  if (!meta || code == null) return html`<p class="muted">Loading…</p>`;
  const download = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([code], { type: "text/x-python" }));
    a.download = `${name}_v${meta.version}.py`;
    a.click();
  };
  return html`<div class="source">
    <div class="row"><span class="muted">build123d source, v${meta.version}</span><div class="spacer" />
      <button class="ghost small" onClick=${() => navigator.clipboard.writeText(code)}>Copy</button>
      <button class="ghost small" onClick=${download}>Download .py</button></div>
    <pre class="code numbered">${code.split("\n").map((l, i) => html`<span><i>${i + 1}</i>${l + "\n"}</span>`)}</pre>
  </div>`;
}

function Details({ meta, mesh, name }) {
  if (!meta) return null;
  const g = meta.geometry || {};
  const vars = Object.entries(meta.vars_used || {});
  return html`<div class="details">
    ${meta.description && html`<p>${meta.description}</p>`}
    <dl>
      <dt>Version</dt><dd>v${meta.version}${meta.parent ? ` (from v${meta.parent})` : ""} · ${viaLabel[meta.via || ""] || meta.via} · ${new Date(meta.created_at).toLocaleString()}</dd>
      ${g.bounding_box && html`<dt>Size</dt><dd>${g.bounding_box.size.map((x) => fmt(x, 2)).join(" × ")} mm</dd>`}
      ${g.volume_mm3 != null && html`<dt>Volume</dt><dd>${fmt(g.volume_mm3, 0)} mm³ (${fmt(g.volume_mm3 / 1000, 2)} cm³)</dd>`}
      ${g.surface_area_mm2 != null && html`<dt>Surface</dt><dd>${fmt(g.surface_area_mm2, 0)} mm²</dd>`}
      ${g.face_count != null && html`<dt>Topology</dt><dd>${g.face_count} faces · ${g.edge_count} edges · ${g.vertex_count} vertices</dd>`}
      ${mesh && html`<dt>Mesh</dt><dd>${fmt(mesh.triangle_count, 0)} triangles at ${mesh.tolerance_mm} mm</dd>`}
      ${meta.variant_set && html`<dt>Built per</dt><dd>row of ${meta.variant_set} (saved as ${meta.variant})</dd>`}
    </dl>
    <h3>Variables read</h3>
    ${vars.length === 0 ? html`<p class="muted small">This version reads no variables. Code can read the design's tables as <code>vars.set.row.column</code>; see the Variables tab.</p>`
      : html`<table class="mini"><tbody>${vars.map(([k, v]) => html`<tr class=${meta.stale_vars?.includes(k) ? "stale-row" : ""}>
          <td><code>${k}</code></td><td>${String(v)}</td><td class="muted small">${meta.stale_vars?.includes(k) ? "changed since" : ""}</td></tr>`)}</tbody></table>`}
  </div>`;
}

// ── variables ─────────────────────────────────────────────

function DesignVars({ name, sets, meta, latest, onChanged }) {
  const [adding, setAdding] = useState(false);
  const [status, setStatus] = useState(null);
  const base = `/design/${encodeURIComponent(name)}/vars`;
  const send = async (method, set, body) => {
    setStatus({ busy: true });
    try {
      const r = await api(`${base}/${set}`, { method, body });
      setStatus(r.rebuilt ? (r.rebuilt.success ? { note: `Rebuilt as v${r.rebuilt.version}` } : { error: r.rebuilt.error })
        : r.affects_latest?.length === 0 ? { note: "Saved. The latest version doesn't read that value." } : { note: "Saved." });
      onChanged(r);
    } catch (e) { setStatus({ error: e.message }); throw e; }
  };
  return html`<div class="design-vars">
    <p class="muted small">This design's numbers. Its code reads them as <code>vars.set.row.column</code>
      (<code>vars.set.name</code> for a values set). Change a value and the latest version is rebuilt as a new one.
      Claude reads and edits these over MCP too.</p>
    ${latest && meta && meta.version !== latest.version && html`<p class="muted small">Values shown are current; you're viewing v${meta.version}.</p>`}
    ${status?.busy && html`<p class="muted small">Saving and rebuilding…</p>`}
    ${status?.note && html`<p class="ok small">${status.note}</p>`}
    ${status?.error && html`<p class="error small">${status.error}</p>`}
    ${sets.map((s) => html`<${VarSet} key=${s.name} set=${s} send=${send} />`)}
    ${sets.length === 0 && !adding && html`<p class="muted">No variables yet.</p>`}
    ${adding ? html`<${NewSet} onCreate=${async (set, body) => { await send("PUT", set, body); setAdding(false); }} onCancel=${() => setAdding(false)} />`
      : html`<button class="small" onClick=${() => setAdding(true)}>New variable set</button>`}
  </div>`;
}

function NewSet({ onCreate, onCancel }) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState("table");
  const [description, setDescription] = useState("");
  const [err, setErr] = useState(null);
  const create = async () => {
    try { await onCreate(name, { kind, description, columns: [], rows: [] }); } catch (e) { setErr(e.message); }
  };
  return html`<div class="varset new">
    <div class="row">
      <input placeholder="set name, e.g. printers" value=${name} onInput=${(e) => setName(e.target.value.replace(/[^A-Za-z0-9_]/g, "_"))} />
      <select value=${kind} onChange=${(e) => setKind(e.target.value)}>
        <option value="table">table (rows × columns)</option>
        <option value="values">values (named numbers)</option>
      </select>
      <input class="grow" placeholder="What it's for" value=${description} onInput=${(e) => setDescription(e.target.value)} />
      <button class="ghost small" onClick=${onCancel}>Cancel</button>
      <button class="small accent" disabled=${!name} onClick=${create}>Create</button>
    </div>
    ${err && html`<p class="error">${err}</p>`}
  </div>`;
}

function VarSet({ set, send }) {
  const [newCol, setNewCol] = useState({ key: "", unit: "mm" });
  const [newRow, setNewRow] = useState({ key: "", label: "" });
  const patch = (body) => send("PATCH", set.name, body).catch(() => {});
  const putSet = (next) => send("PUT", set.name, next).catch(() => {});
  const isValues = set.kind === "values";
  const setCell = (row, col, raw) => {
    const v = parseValue(raw);
    const cur = set.rows.find((r) => r.key === row)?.values[col];
    if (v === cur || (v === null && cur === undefined)) return;
    if (v === null) {
      putSet({ ...set, rows: set.rows.map((r) => (r.key === row ? { ...r, values: Object.fromEntries(Object.entries(r.values).filter(([k]) => k !== col)) } : r)) });
      return;
    }
    patch({ values: isValues ? { [col]: v } : { [row]: { [col]: v } } });
  };
  const addCol = () => {
    if (!newCol.key) return;
    patch({ values: {}, columns: [{ key: newCol.key, unit: newCol.unit }] });
    setNewCol({ key: "", unit: "mm" });
  };
  const addRow = () => {
    if (!newRow.key) return;
    patch({ values: { [newRow.key]: {} }, row_labels: { [newRow.key]: newRow.label } });
    setNewRow({ key: "", label: "" });
  };
  const removeCol = (key) => {
    if (!confirm(`Remove column ${key}? If the code reads it, the next build fails.`)) return;
    putSet({ ...set, columns: set.columns.filter((c) => c.key !== key), rows: set.rows.map((r) => ({ ...r, values: Object.fromEntries(Object.entries(r.values).filter(([k]) => k !== key)) })) });
  };
  const removeRow = (key) => {
    if (!confirm(`Remove row ${key}?`)) return;
    putSet({ ...set, rows: set.rows.filter((r) => r.key !== key) });
  };
  const removeSet = async () => {
    if (!confirm(`Delete the variable set ${set.name}? If the code reads it, the next build fails. This can't be undone.`)) return;
    await send("DELETE", set.name).catch(() => {});
  };
  const Cell = ({ row, col }) => {
    const v = set.rows.find((r) => r.key === row)?.values[col];
    return html`<input class="cell" value=${v ?? ""} placeholder="—"
      onBlur=${(e) => setCell(row, col, e.target.value)}
      onKeyDown=${(e) => { if (e.key === "Enter") e.target.blur(); if (e.key === "Escape") { e.target.value = v ?? ""; e.target.blur(); } }} />`;
  };
  return html`<section class="varset">
    <div class="varset-head">
      <h2>${set.name}</h2><span class="pill">${set.kind}</span>
      <span class="muted">${set.description}</span>
      <div class="spacer" />
      <button class="ghost small danger" onClick=${removeSet}>Delete set</button>
    </div>
    ${isValues ? html`<table class="vars"><thead><tr><th>Name</th><th>Value</th><th>Unit</th><th></th></tr></thead><tbody>
        ${set.columns.map((c) => html`<tr><td><code>${c.key}</code>${c.description && html`<div class="muted small">${c.description}</div>`}</td>
          <td><${Cell} row="value" col=${c.key} /></td><td class="muted">${c.unit}</td>
          <td><button class="ghost small icon" title="Remove" onClick=${() => removeCol(c.key)}>×</button></td></tr>`)}
        <tr class="add"><td><input placeholder="new name" value=${newCol.key} onInput=${(e) => setNewCol({ ...newCol, key: e.target.value.replace(/[^A-Za-z0-9_]/g, "_") })} /></td>
          <td></td><td><input class="unit" value=${newCol.unit} onInput=${(e) => setNewCol({ ...newCol, unit: e.target.value })} /></td>
          <td><button class="small" disabled=${!newCol.key} onClick=${addCol}>Add</button></td></tr>
      </tbody></table>`
    : html`<div class="table-scroll"><table class="vars"><thead><tr><th class="rowh">Row</th>
        ${set.columns.map((c) => html`<th title=${c.description}><code>${c.key}</code> <span class="muted">${c.unit}</span>
          <button class="ghost small icon" title="Remove column" onClick=${() => removeCol(c.key)}>×</button></th>`)}
        <th class="add"><input placeholder="new column" value=${newCol.key} onInput=${(e) => setNewCol({ ...newCol, key: e.target.value.replace(/[^A-Za-z0-9_]/g, "_") })}
          onKeyDown=${(e) => e.key === "Enter" && addCol()} />
          <input class="unit" value=${newCol.unit} onInput=${(e) => setNewCol({ ...newCol, unit: e.target.value })} />
          <button class="small" disabled=${!newCol.key} onClick=${addCol}>+</button></th>
      </tr></thead><tbody>
        ${set.rows.map((r) => html`<tr><th class="rowh"><code>${r.key}</code>${r.label && html` <span class="muted">${r.label}</span>`}
            <button class="ghost small icon" title="Remove row" onClick=${() => removeRow(r.key)}>×</button></th>
          ${set.columns.map((c) => html`<td><${Cell} row=${r.key} col=${c.key} /></td>`)}<td></td></tr>`)}
        <tr class="add"><th class="rowh"><input placeholder="new row key" value=${newRow.key} onInput=${(e) => setNewRow({ ...newRow, key: e.target.value.replace(/[^A-Za-z0-9_]/g, "_") })}
          onKeyDown=${(e) => e.key === "Enter" && addRow()} />
          <input placeholder="label" value=${newRow.label} onInput=${(e) => setNewRow({ ...newRow, label: e.target.value })} />
          <button class="small" disabled=${!newRow.key} onClick=${addRow}>+</button></th></tr>
      </tbody></table></div>
      ${set.rows.length > 0 && set.columns.length > 0 && html`<p class="muted small">In code: <code>vars.${set.name}.${set.rows[0].key}.${set.columns[0].key}</code>, or build a design per row with <code>variant_set="${set.name}"</code> and read <code>row.${set.columns[0].key}</code>.</p>`}`}
  </section>`;
}

render(html`<${App} />`, document.getElementById("app"));
