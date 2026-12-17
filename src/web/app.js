// SPDX-FileCopyrightText: 2026 JLay2026
// SPDX-License-Identifier: MIT
//
// partsmith studio: designs, their version timelines, comments pinned on
// the 3D model, and the variable tables designs read. Talks to the same
// REST API as every other client (header x-partsmith-client: ui).

import { h, render, useState, useEffect, useRef, useMemo, useCallback } from "./vendor/vendor.js";
import { bind } from "./html.js";
import { Viewer, renderThumbnail, partColors, assemblySteps, motionVerb } from "./viewer.js";

const html = bind(h);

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
const touch = matchMedia("(pointer: coarse)").matches;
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
            ${d.geometry?.parts?.length > 0 && html`<span class="pill" title=${d.geometry.parts.map((p) => p.name).join(", ")}>${d.geometry.parts.length} parts</span>`}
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
  const [draftBody, setDraftBody] = useState("");
  const commentingRef = useRef(false);
  commentingRef.current = commenting;
  const [loadingMesh, setLoadingMesh] = useState(false);
  const [meshError, setMeshError] = useState(null);
  const [meshInfo, setMeshInfo] = useState(null);
  const [varSets, setVarSets] = useState([]);
  const [hiddenParts, setHiddenParts] = useState(() => new Set());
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
    const list = shownThreads.map((t) => ({ id: t.id, point: t.anchor.point, normal: t.anchor.normal, part: t.anchor.part, status: t.status, other: t.version !== version }));
    if (draft) list.push({ id: "new", point: draft.point, normal: draft.normal, status: "draft" });
    v.setPins(list, { selected, onClick: (id) => selectThread(threads.find((t) => t.id === id)) });
  }, [feedback, filter, version, draft, selected, history != null]);
  useEffect(() => {
    const v = viewerRef.current;
    if (!v) return;
    const t = threads.find((t) => t.id === selected);
    v.setSelected(draft ? draft.gface : t && t.version === version ? v.faceIndex(t.anchor.part, t.anchor.face) : -1);
  }, [selected, draft, feedback, version, meshInfo, history != null]);

  // Keyboard: ←/→ step versions, C comment mode, Esc cancel, F fit.
  // Alt held shows which face an Alt-click would comment on.
  useEffect(() => {
    const on = (e) => {
      if (/input|textarea|select/i.test(e.target.tagName)) return;
      if (!history || e.metaKey || e.ctrlKey || e.altKey) return;
      const i = history.findIndex((h) => h.version === version);
      if (e.key === "ArrowLeft" && i > 0) setVersion(history[i - 1].version);
      else if (e.key === "ArrowRight" && i < history.length - 1) setVersion(history[i + 1].version);
      else if (e.key === "c" || e.key === "C") setCommenting((c) => !c);
      else if (e.key === "Escape") { setCommenting(false); setDraft(null); setDraftBody(""); }
      else if (e.key === "f" || e.key === "F") viewerRef.current?.fit();
    };
    const up = (e) => { if (e.key === "Alt" && !commentingRef.current) viewerRef.current?.setHover(-1); };
    window.addEventListener("keydown", on);
    window.addEventListener("keyup", up);
    return () => { window.removeEventListener("keydown", on); window.removeEventListener("keyup", up); };
  }, [history, version]);

  // Picking
  const down = useRef(null);
  const onPointerDown = (e) => { down.current = [e.clientX, e.clientY]; };
  const onPointerMove = (e) => {
    if (e.buttons) return;
    if (!commenting && !e.altKey) { if (!commenting) viewerRef.current?.setHover(-1); return; }
    const hit = viewerRef.current?.pick(e.clientX, e.clientY);
    viewerRef.current?.setHover(hit ? hit.gface : -1);
  };
  // C then click, or Alt-click, drops a pin and opens the comment box
  // there with the cursor in it. A plain click on empty space closes an
  // empty box.
  const onPointerUp = (e) => {
    if (!down.current) return;
    const moved = Math.hypot(e.clientX - down.current[0], e.clientY - down.current[1]);
    down.current = null;
    if (moved > 4) return;
    const hit = viewerRef.current?.pick(e.clientX, e.clientY);
    if (!commenting && !e.altKey) {
      if (draft && !hit && !draftBody.trim()) setDraft(null);
      return;
    }
    if (!hit) return;
    viewerRef.current.setHover(-1);
    setDraft(hit);
    setSelected(null);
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
  // The Fit tab exists only for multi-part versions.
  const hasParts = meta?.geometry?.parts?.length > 1;
  const shownTab = tab === "fit" && !hasParts ? "comments" : tab;

  return html`<div class=${"design" + (shownTab === "vars" ? " wide" : "")}>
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
          <button class=${commenting ? "on" : ""} onClick=${() => { setCommenting(!commenting); setDraft(null); }} title="Comment on the model (C, or Alt-click)">✎ Comment</button>
          <span class="sep" />
          ${["iso", "front", "top", "right"].map((vw) => html`<button onClick=${() => viewerRef.current?.fit(vw)}>${vw}</button>`)}
          <button onClick=${() => viewerRef.current?.fit()} title="Fit (F)">fit</button>
        </div>
        ${commenting && html`<div class="hint">${touch ? "Tap the model where your comment belongs." : "Click the model where your comment belongs. Esc to cancel."}</div>`}
        ${draft && html`<${FloatingComposer} name=${name} version=${version} variant=${variant || meta?.variant} draft=${draft}
            body=${draftBody} setBody=${setDraftBody} viewer=${viewerRef.current}
            onCancel=${() => { setDraft(null); setDraftBody(""); }}
            onPosted=${async (t) => { setDraftBody(""); setDraft(null); await loadFeedback(); setSelected(t.id); setTab("comments"); }} />`}
        ${loadingMesh && html`<div class="hint right">Building v${version}…</div>`}
        ${meshError && html`<div class="mesh-error">${meshError}</div>`}
        ${meshInfo?.parts?.length > 1 && html`<${PartsList} name=${name} version=${version} variant=${variant || meta?.variant}
            mesh=${meshInfo} viewer=${viewerRef.current} hidden=${hiddenParts} setHidden=${setHiddenParts} />`}
        ${meshInfo?.parts?.some((p) => p.motion) && html`<${AssemblyBar} mesh=${meshInfo} viewer=${viewerRef.current} />`}
        ${compare && compare !== version && html`<div class="legend"><span class="sw ghost"></span> v${compare} <span class="sw solid"></span> v${version}</div>`}
      </div>
      <${Timeline} history=${history} version=${version} compare=${compare} setVersion=${setVersion} threads=${threads} />
    </section>
    <aside class="panel">
      <div class="tabs">
        ${[["comments", `Comments${openCount ? ` (${openCount})` : ""}`], ...(meta?.geometry?.parts?.length > 1 ? [["fit", "Fit"]] : []),
          ["vars", "Variables"], ["history", "History"], ["source", "Source"], ["details", "Details"]].map(([k, l]) => html`<button class=${shownTab === k ? "on" : ""} onClick=${() => setTab(k)}>${l}</button>`)}
      </div>
      <div class="panel-body">
        ${shownTab === "comments" && html`<${Comments} name=${name} version=${version} variant=${variant || meta?.variant} threads=${threads} filter=${filter} setFilter=${setFilter}
            selected=${selected} selectThread=${selectThread} drafting=${!!draft} reload=${loadFeedback} />`}
        ${shownTab === "vars" && html`<${DesignVars} name=${name} sets=${varSets} meta=${meta} latest=${latest}
            onChanged=${(r) => { loadVars(); if (r?.rebuilt?.version) loadHistory().then(() => setVersion(r.rebuilt.version)); else loadHistory(); }} />`}
        ${shownTab === "history" && html`<${History} name=${name} history=${history} version=${version} setVersion=${setVersion} setCompare=${setCompare} />`}
        ${shownTab === "source" && html`<${Source} name=${name} meta=${meta} />`}
        ${shownTab === "fit" && html`<${Fit} name=${name} version=${version} variant=${variant || meta?.variant} viewer=${viewerRef.current}
            parts=${(meta?.geometry?.parts || []).map((p) => p.name)} setHidden=${setHiddenParts} />`}
        ${shownTab === "details" && html`<${Details} meta=${meta} mesh=${meshInfo} name=${name} />`}
      </div>
    </aside>
  </div>`;
}

// A multi-part design's parts, over the viewer: colour, show/hide,
// solo (click the name), and each part's file, laid flat for printing.
function PartsList({ name, version, variant, mesh, viewer, hidden, setHidden }) {
  const parts = mesh.parts;
  const colors = partColors(mesh);
  // Open by default, except on a phone where it would cover the model.
  const [open, setOpen] = useState(() => {
    const saved = localStorage.getItem("partsmith.parts");
    return saved ? saved === "open" : !matchMedia("(max-width: 600px)").matches;
  });
  const flipOpen = () => setOpen((o) => { localStorage.setItem("partsmith.parts", o ? "closed" : "open"); return !o; });
  // The viewer rebuilds per version: re-apply what is hidden.
  useEffect(() => { for (const p of parts) viewer?.setPartVisible(p.name, !hidden.has(p.name)); }, [mesh, hidden]);
  const toggle = (n) => setHidden((h) => { const x = new Set(h); x.has(n) ? x.delete(n) : x.add(n); return x; });
  const solo = (n) => setHidden((h) => {
    const others = parts.filter((p) => p.name !== n).map((p) => p.name);
    const already = !h.has(n) && others.every((o) => h.has(o));
    return already ? new Set() : new Set(others);
  });
  const file = (p, fmt) => `${BASE}/design/${encodeURIComponent(name)}/export?` + new URLSearchParams(
    { version, part: p, format: fmt, ...(variant ? { variant } : {}) });
  const allParts = `${BASE}/design/${encodeURIComponent(name)}/export?` + new URLSearchParams(
    { version, all_parts: "true", format: "3mf", ...(variant ? { variant } : {}) });
  const stop = (e) => e.stopPropagation();
  return html`<div class=${"parts-list" + (open ? "" : " closed")} onPointerDown=${stop} onPointerUp=${stop} onWheel=${stop}>
    <button class="parts-head" onClick=${flipOpen}>
      <span>Parts <span class="count">${parts.length}</span></span><span class="muted">${open ? "▾" : "▸"}</span>
    </button>
    ${open && html`<ul>${parts.map((p, i) => html`<li class=${hidden.has(p.name) ? "off" : ""}>
      <button class="ghost icon eye" title=${hidden.has(p.name) ? "Show" : "Hide"} onClick=${() => toggle(p.name)}>${hidden.has(p.name) ? "○" : "●"}</button>
      <span class="chip" style=${`background:${colors[i]}`}></span>
      <button class="ghost pname" title="Show only this part (click again for all)" onClick=${() => solo(p.name)}>${p.name}</button>
      <a class="dl" href=${file(p.name, "stl")} title="STL, laid flat for printing" download>STL</a>
      <a class="dl" href=${file(p.name, "3mf")} title="3MF, laid flat for printing" download>3MF</a>
    </li>`)}</ul>
    <a class="all" href=${allParts} download title="Every part laid flat, side by side, one object each: lay them out on plates in the slicer or Parsec">All parts · 3MF</a>`}
  </div>`;
}

// How the parts go together: ▶ plays each step in turn (A), the scrubber
// stops anywhere, Explode backs every moving part out at once.
function AssemblyBar({ mesh, viewer }) {
  const steps = useMemo(() => assemblySteps(mesh.parts), [mesh]);
  const [pose, setPose] = useState({ mode: "assemble", t: 1 });
  const [playing, setPlaying] = useState(false);
  const apply = (p) => { viewer?.stop(); setPlaying(false); setPose(p); viewer?.setPose(p); };
  const play = () => {
    if (playing) { viewer?.stop(); setPlaying(false); return; }
    const from = pose.mode === "assemble" && pose.t < 1 ? pose.t : 0;
    setPlaying(true);
    viewer?.play(from, Math.max(1.4, steps.length * 1.3), (t) => {
      setPose({ mode: "assemble", t });
      if (t >= 1) setPlaying(false);
    });
  };
  // A new version or a new viewer: put the parts where the bar says.
  useEffect(() => { viewer?.setPose(pose); }, [mesh, viewer]);
  // Others (the Fit tab) can ask for a pose.
  useEffect(() => {
    const on = (e) => apply(e.detail);
    window.addEventListener("partsmith-pose", on);
    return () => window.removeEventListener("partsmith-pose", on);
  }, [viewer]);
  useEffect(() => () => viewer?.stop(), [viewer]);
  const playRef = useRef(play);
  playRef.current = play;
  useEffect(() => {
    const on = (e) => {
      if (/input|textarea|select/i.test(e.target.tagName) || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "a" || e.key === "A") playRef.current();
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
  const n = steps.length;
  const current = pose.mode === "assemble" && pose.t < 1 ? Math.min(Math.floor(pose.t * n), n - 1) : -1;
  const stop = (e) => e.stopPropagation();
  return html`<div class="assembly-bar" onPointerDown=${stop} onPointerUp=${stop} onWheel=${stop}>
    <div class="row">
      <button class=${"small" + (playing ? "" : " accent")} onClick=${play} title="Play the assembly (A)">${playing ? "❚❚" : "▶"} Assemble</button>
      <input class="scrub" type="range" min="0" max="1000" value=${pose.mode === "assemble" ? Math.round(pose.t * 1000) : 1000}
        onInput=${(e) => apply({ mode: "assemble", t: +e.target.value / 1000 })} title="Scrub through the steps" />
      <label class="explode" title="Back every moving part out at once">Explode
        <input type="range" min="0" max="100" value=${pose.mode === "explode" ? Math.round(pose.t * 100) : 0}
          onInput=${(e) => apply({ mode: "explode", t: +e.target.value / 100 })} /></label>
    </div>
    <ol class="steps">${steps.map((s, k) => html`<li class=${k === current ? "on" : pose.mode === "assemble" && k < pose.t * n ? "done" : ""}
        onClick=${() => apply({ mode: "assemble", t: (k + 1) / n })} title="Show the assembly after this step">
      <b>${k + 1}</b> ${s.parts.map((i) => html`<span>${mesh.parts[i].name} ${motionVerb[mesh.parts[i].motion.kind] || "moves"}</span>`)}
    </li>`)}</ol>
  </div>`;
}

// Do the parts fit together where they're modeled? Runs on demand (slow
// booleans, cached per version). A pair: show just those two, assembled,
// with any overlap boxed in red.
function Fit({ name, version, variant, viewer, parts, setHidden }) {
  const [clearance, setClearance] = useState(localStorage.getItem("partsmith.clearance") || "0.2");
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [sel, setSel] = useState(null);
  useEffect(() => { setResult(null); setSel(null); viewer?.setMarker(null); }, [version, variant]);
  useEffect(() => () => viewer?.setMarker(null), [viewer]);
  const run = async () => {
    setBusy(true);
    setErr(null);
    localStorage.setItem("partsmith.clearance", clearance);
    try {
      const qs = new URLSearchParams({ version, min_clearance_mm: clearance || "0", ...(variant ? { variant } : {}) });
      setResult(await api(`/design/${encodeURIComponent(name)}/fit?${qs}`));
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const show = (p, i) => {
    if (sel === i) {
      setSel(null); setHidden(new Set()); viewer?.setMarker(null); return;
    }
    setSel(i);
    setHidden(new Set(parts.filter((n) => n !== p.a && n !== p.b)));
    window.dispatchEvent(new CustomEvent("partsmith-pose", { detail: { mode: "assemble", t: 1 } }));
    viewer?.setMarker(p.interference_bbox);
    const c = p.interference_bbox
      ? p.interference_bbox.min.map((v, k) => (v + p.interference_bbox.max[k]) / 2)
      : p.closest_points.a.map((v, k) => (v + p.closest_points.b[k]) / 2);
    viewer?.focus(c);
  };
  const label = { interferes: "overlap", tight: "too tight", touching: "touching", clear: "clear" };
  return html`<div class="fit">
    <p class="muted small">Checks each pair of parts that come close, where they're modeled (assembled).
      Touching is usually a part seated on another; overlap and too tight are problems.</p>
    <div class="row">
      <label class="muted small">Min clearance <input class="num" value=${clearance} onInput=${(e) => setClearance(e.target.value)}
        onKeyDown=${(e) => e.key === "Enter" && run()} /> mm</label>
      <div class="spacer" />
      <button class="small accent" disabled=${busy} onClick=${run}>${busy ? "Checking…" : result ? "Check again" : "Check fit"}</button>
    </div>
    ${err && html`<p class="error small">${err}</p>`}
    ${result && html`<p class=${result.ok ? "ok small" : "error small"}>${result.ok ? `All ${result.pairs.length} close pairs fit.` : `${result.issues.length} problem${result.issues.length === 1 ? "" : "s"}.`}
      ${result.far_pairs > 0 && html` <span class="muted">${result.far_pairs} pairs are too far apart to touch.</span>`}</p>
      <ul class="pairs">${result.pairs.map((p, i) => html`<li class=${`${p.fit} ${sel === i ? "sel" : ""}`} onClick=${() => show(p, i)}
          title="Show just these two parts (click again for all)">
        <span class="pair"><code>${p.a}</code> · <code>${p.b}</code></span>
        <span class=${"pill " + (p.fit === "interferes" || p.fit === "tight" ? "bad" : p.fit === "clear" ? "ok" : "")}>${label[p.fit]}</span>
        <span class="muted small">${p.fit === "interferes" ? `${fmt(p.interference_volume_mm3, 2)} mm³` : `${fmt(p.min_distance_mm, 2)} mm`}</span>
      </li>`)}</ul>`}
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

// The new-comment box, on the model beside its pin. The viewer moves it
// with the camera; the cursor is in it as soon as it opens.
function FloatingComposer({ name, version, variant, draft, body, setBody, viewer, onCancel, onPosted }) {
  const [author, setAuthor] = useState(localStorage.getItem("partsmith.author") || "");
  const [editName, setEditName] = useState(!localStorage.getItem("partsmith.author"));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const box = useRef(null);
  const text = useRef(null);
  useEffect(() => {
    viewer?.track(box.current, draft.point, draft.part);
    text.current?.focus({ preventScroll: true });
    return () => viewer?.track(null);
  }, [draft, viewer]);
  const post = async () => {
    if (!body.trim() || busy) return;
    setBusy(true);
    setErr(null);
    try {
      localStorage.setItem("partsmith.author", author);
      const t = await api(`/design/${encodeURIComponent(name)}/comments`, {
        method: "POST",
        body: { body, version, point: draft.point, normal: draft.normal, face: draft.face, part: draft.part ?? null, variant: variant || null, author },
      });
      await onPosted(t);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  const stop = (e) => e.stopPropagation();
  return html`<div class="float-composer" ref=${box} onPointerDown=${stop} onPointerUp=${stop} onWheel=${stop}>
    <textarea ref=${text} rows="3" placeholder="What should change here?" value=${body}
      onInput=${(e) => setBody(e.target.value)}
      onKeyDown=${(e) => {
        if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); post(); }
        else if (e.key === "Escape") { e.preventDefault(); onCancel(); }
      }} />
    <div class="row">
      ${editName
        ? html`<input class="name" placeholder="Your name" value=${author} onInput=${(e) => setAuthor(e.target.value)}
            onKeyDown=${(e) => { if (e.key === "Enter") { e.preventDefault(); text.current?.focus(); } }} />`
        : html`<button class="ghost small as" title="Change name" onClick=${() => setEditName(true)}>as ${author}</button>`}
      <div class="spacer" />
      <button class="small accent" disabled=${busy || !body.trim()} onClick=${post}>${busy ? "Posting…" : "Comment"}</button>
    </div>
    <div class="muted small where"><span>v${version} · ${draft.part ? html`<b>${draft.part}</b> · ` : ""}face ${draft.face}</span>${!touch && html`<span>↵ post · ⇧↵ new line · esc</span>`}</div>
    ${err && html`<p class="error small">${err}</p>`}
  </div>`;
}

function Comments({ name, version, threads, filter, setFilter, selected, selectThread, drafting, reload }) {
  const author = localStorage.getItem("partsmith.author") || "";
  const selRef = useRef(null);
  useEffect(() => { selRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [selected]);
  const shown = threads.filter((t) => filter === "all" || t.status === filter).slice().reverse();
  return html`<div class="comments">
    <div class="filters">
      ${["open", "resolved", "all"].map((f) => html`<button class=${filter === f ? "on" : ""} onClick=${() => setFilter(f)}>${f}</button>`)}
    </div>
    ${shown.length === 0 && !drafting && html`<p class="muted empty-note">No ${filter === "all" ? "" : filter + " "}comments. ${touch ? html`Tap ✎ Comment, then the model.` : html`Press <kbd>C</kbd> and click the model, or <kbd>Alt</kbd>-click it.`}</p>`}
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
      ${t.anchor.part && html`<span class="pill">${t.anchor.part}</span>`}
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
          ${g.parts?.length > 0 && html`<span title=${g.parts.map((p) => p.name).join(", ")}>${g.parts.length} parts</span>`}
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
    ${g.parts?.length > 0 && html`<h3>Parts</h3>
      <table class="mini"><thead><tr><th>Part</th><th>Size (mm)</th><th>Volume</th><th>Faces</th></tr></thead><tbody>
        ${g.parts.map((p) => html`<tr><td><code>${p.name}</code></td>
          <td>${p.bounding_box ? p.bounding_box.size.map((x) => fmt(x)).join(" × ") : "—"}</td>
          <td>${p.volume_mm3 != null ? `${fmt(p.volume_mm3 / 1000, 2)} cm³` : "—"}</td>
          <td>${p.face_count ?? "—"}</td></tr>`)}
      </tbody></table>`}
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
