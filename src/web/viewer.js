// SPDX-FileCopyrightText: 2026 JLay2026
// SPDX-License-Identifier: MIT
//
// Studio 3D viewer: one design version as CAD (faces + edges), an
// optional ghost of a second version to compare against, comment pins,
// and picking that knows which B-rep face was clicked.

import { THREE, OrbitControls } from "./vendor/vendor.js";

const b64 = (s, Type) => {
  const bin = atob(s);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Type(bytes.buffer);
};

function cssColor(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return new THREE.Color(v || fallback);
}

// Distinct part colours for multi-part designs (a part's own `color`
// wins). A single shape keeps the theme's model colour.
const PALETTE = ["#aab3bd", "#5aa9e6", "#e6a85a", "#7cc49a", "#c48ad6", "#e07a7a", "#d6cf6a", "#6ad6cf"];

export function partColors(payload) {
  const parts = payload.parts || [];
  return parts.map((p, i) => p.color || (parts.length > 1 ? PALETTE[i % PALETTE.length] : null));
}

// The payload's parts; a mesh cached before parts existed is one part.
function partRanges(payload, nVerts, nTris, nSegs) {
  if (payload.parts?.length) return payload.parts;
  return [{
    name: null, face_start: 0, face_count: payload.faces.length, tri_start: 0, tri_count: nTris,
    vert_start: 0, vert_count: nVerts, edge_start: 0, edge_count: nSegs,
  }];
}

// One version: a group per part, each a mesh with per-vertex colour (so
// faces can be painted) plus its B-rep edges; shared by the viewer and
// the thumbnails. `base(i)` is part i's colour.
function buildModel(payload, c, { ghost = false, base = () => c.body } = {}) {
  const positions = b64(payload.positions, Float32Array);
  const indices = b64(payload.indices, Uint32Array);
  const edges = b64(payload.edges, Float32Array);
  const group = new THREE.Group();
  const parts = partRanges(payload, positions.length / 3, indices.length / 3, edges.length / 6).map((p, i) => {
    const pos = positions.slice(p.vert_start * 3, (p.vert_start + p.vert_count) * 3);
    const idx = new Uint32Array(p.tri_count * 3);
    for (let k = 0; k < idx.length; k++) idx[k] = indices[p.tri_start * 3 + k] - p.vert_start;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setIndex(new THREE.BufferAttribute(idx, 1));
    geo.computeVertexNormals();
    let mat;
    if (ghost) {
      mat = new THREE.MeshBasicMaterial({
        color: c.ghost, transparent: true, opacity: 0.12, depthWrite: false,
      });
    } else {
      const colors = new Float32Array(pos.length);
      const col = base(i);
      for (let k = 0; k < colors.length; k += 3) col.toArray(colors, k);
      geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
      mat = new THREE.MeshStandardMaterial({
        vertexColors: true, roughness: 0.62, metalness: 0.05,
        polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1,
        side: THREE.DoubleSide,
      });
    }
    const mesh = new THREE.Mesh(geo, mat);
    mesh.userData.part = i;
    const eg = new THREE.BufferGeometry();
    eg.setAttribute("position", new THREE.BufferAttribute(edges.slice(p.edge_start * 6, (p.edge_start + p.edge_count) * 6), 3));
    const lines = new THREE.LineSegments(eg, new THREE.LineBasicMaterial({
      color: ghost ? c.ghost : c.edge,
      transparent: ghost, opacity: ghost ? 0.85 : 1,
      depthTest: !ghost,
    }));
    const pg = new THREE.Group();
    pg.add(mesh, lines);
    group.add(pg);
    // This part's faces, triangles counted from its own first one.
    const faces = payload.faces.slice(p.face_start, p.face_start + p.face_count).map((f) => {
      const t0 = f.tri_start - p.tri_start;
      let lo = Infinity, hi = -1;
      for (let k = t0 * 3; k < (t0 + f.tri_count) * 3; k++) {
        if (idx[k] < lo) lo = idx[k];
        if (idx[k] > hi) hi = idx[k];
      }
      return { ...f, tri_start: t0, vstart: lo, vend: hi };
    });
    pg.matrixAutoUpdate = false;
    return {
      name: p.name, group: pg, mesh, lines, faces, faceStart: p.face_start, visible: true,
      motion: p.motion || null, step: p.step ?? null,
    };
  });
  return { group, parts };
}

// ── motion ───────────────────────────────────────────────
// A part's pose at progress p of its motion: 0 where it starts, 1 in its
// modeled (assembled) place. Mirrors src/assembly.py's motion kinds.

const ease = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x));
const vec = (a) => new THREE.Vector3(...a);
const move = (dir, d) => new THREE.Matrix4().makeTranslation(dir[0] * d, dir[1] * d, dir[2] * d);
function turn(point, axis, deg) {
  return new THREE.Matrix4().makeTranslation(...point)
    .multiply(new THREE.Matrix4().makeRotationAxis(vec(axis), THREE.MathUtils.degToRad(deg)))
    .multiply(new THREE.Matrix4().makeTranslation(-point[0], -point[1], -point[2]));
}

// `settle` false (exploding) skips the snap's click.
export function motionMatrix(m, p, settle = true) {
  if (!m) return new THREE.Matrix4();
  switch (m.kind) {
    case "slide":
      return move(m.direction, -m.travel * (1 - ease(p)));
    case "snap": {
      let d;
      if (!settle || p < 0.75) d = m.travel * (1 - ease(settle ? p / 0.75 : p));
      else if (p < 0.87) d = -m.overshoot * ease((p - 0.75) / 0.12);
      else d = -m.overshoot * (1 - ease((p - 0.87) / 0.13));
      return move(m.direction, -d);
    }
    case "hinge":
      return turn(m.point, m.axis, m.angle * (1 - ease(p)));
    case "screw": {
      const q = 1 - Math.min(Math.max(p, 0), 1);
      return move(m.axis, -m.turns * m.pitch * q).multiply(turn(m.point, m.axis, -360 * m.turns * q));
    }
    case "twist": {
      const push = ease(Math.min(p / 0.6, 1)), lock = ease((p - 0.6) / 0.4);
      return move(m.axis, -m.travel * (1 - push)).multiply(turn(m.point, m.axis, -m.angle * (1 - lock)));
    }
    default:
      return new THREE.Matrix4();
  }
}

export const motionVerb = {
  slide: "slides in", snap: "snaps in", hinge: "swings shut", screw: "screws in", twist: "pushes in and twists",
};

// Moving parts grouped by step, in order: [{step, parts: [index]}].
export function assemblySteps(parts = []) {
  const groups = new Map();
  let order = 0;
  parts.forEach((p, i) => {
    if (!p.motion) return;
    order += 1;
    const k = p.step ?? order;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(i);
  });
  return [...groups.entries()].sort((a, b) => a[0] - b[0]).map(([step, idx]) => ({ step, parts: idx }));
}

function addLights(scene) {
  scene.add(new THREE.HemisphereLight(0xffffff, 0x404040, 1.6));
  const key = new THREE.DirectionalLight(0xffffff, 1.6);
  scene.add(key, key.target);
  return key;
}

// ── thumbnails ───────────────────────────────────────────
// Drawn here, with the viewer's look, on one shared offscreen WebGL
// context (browsers cap how many a page may hold), then cached on the
// server. Fixed colours, transparent background: one image serves both
// themes.

const THUMB_COLORS = {
  body: new THREE.Color("#b9bec4"), edge: new THREE.Color("#1f2124"),
};
let thumbRenderer = null;

export async function renderThumbnail(payload, width = 480, height = 360) {
  if (!thumbRenderer) {
    thumbRenderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    thumbRenderer.setPixelRatio(1.5);
  }
  thumbRenderer.setSize(width, height, false);
  thumbRenderer.setClearColor(0x000000, 0);
  const scene = new THREE.Scene();
  const key = addLights(scene);
  const cols = partColors(payload);
  const { group } = buildModel(payload, THUMB_COLORS, {
    base: (i) => (cols[i] ? new THREE.Color(cols[i]) : THUMB_COLORS.body),
  });
  scene.add(group);

  const camera = new THREE.PerspectiveCamera(30, width / height, 0.1, 100000);
  camera.up.set(0, 0, 1);
  const b = payload.bbox;
  const center = new THREE.Vector3(
    (b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2, (b.min[2] + b.max[2]) / 2,
  );
  const dir = new THREE.Vector3(1, -1, 0.8).normalize();
  let dist = Math.max(Math.hypot(...b.size) / 2, 1) / Math.sin(THREE.MathUtils.degToRad(15));
  // Frame the box's corners, not its bounding sphere: fill the picture.
  const corners = [];
  for (const x of [b.min[0], b.max[0]]) for (const y of [b.min[1], b.max[1]])
    for (const z of [b.min[2], b.max[2]]) corners.push(new THREE.Vector3(x, y, z));
  for (let pass = 0; pass < 3; pass++) {
    camera.position.copy(center).addScaledVector(dir, dist);
    camera.near = dist / 1000;
    camera.far = dist * 100;
    camera.lookAt(center);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    let extent = 0;
    for (const c of corners) {
      const v = c.clone().project(camera);
      extent = Math.max(extent, Math.abs(v.x), Math.abs(v.y));
    }
    dist *= extent / 0.86;
  }
  camera.position.copy(center).addScaledVector(dir, dist);
  camera.lookAt(center);
  key.position.copy(camera.position);
  key.target.position.copy(center);

  thumbRenderer.render(scene, camera);
  const blob = await new Promise((ok) => thumbRenderer.domElement.toBlob(ok, "image/png"));
  group.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); });
  return blob;
}

export class Viewer {
  constructor(container) {
    this.container = container;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100000);
    this.camera.up.set(0, 0, 1);
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.appendChild(this.renderer.domElement);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.15;

    this.key = addLights(this.scene);

    this.model = new THREE.Group();
    this.ghost = new THREE.Group();
    this.scene.add(this.model, this.ghost);
    this.grid = null;

    this.parts = []; // [{name, group, mesh, lines, faces, faceStart, visible}]
    this.hoverFace = -1;
    this.selectedFace = -1;
    this.pins = [];
    this.pinLayer = document.createElement("div");
    this.pinLayer.className = "pins";
    container.appendChild(this.pinLayer);
    this.raycaster = new THREE.Raycaster();
    this.fitted = false;
    this.tracked = null;

    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(container);
    this.resize();
    this.running = true;
    const tick = () => {
      if (!this.running) return;
      this.controls.update();
      this._animate();
      this.key.position.copy(this.camera.position);
      this.key.target.position.copy(this.controls.target);
      this.renderer.render(this.scene, this.camera);
      this._placePins();
      this._placeTracked();
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  dispose() {
    this.running = false;
    this.resizeObserver.disconnect();
    this.controls.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }

  resize() {
    const { clientWidth: w, clientHeight: h } = this.container;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  colors() {
    return {
      body: cssColor("--model", "#b9bec4"),
      edge: cssColor("--model-edge", "#1b1d20"),
      hover: cssColor("--accent-soft", "#f7b68f"),
      select: cssColor("--accent", "#f5894a"),
      ghost: cssColor("--ghost", "#5aa9e6"),
    };
  }

  _base(i) {
    const hex = this.partHex?.[i];
    return hex ? new THREE.Color(hex) : this.colors().body;
  }

  _build(payload, { ghost = false } = {}) {
    return buildModel(payload, this.colors(), { ghost, base: (i) => this._base(i) });
  }

  setModel(payload) {
    this.model.clear();
    this.partHex = partColors(payload);
    const hidden = new Set(this.parts.filter((p) => !p.visible).map((p) => p.name));
    const { group, parts } = this._build(payload);
    this.model.add(group);
    this.parts = parts;
    // Parts hidden before keep hidden across versions (by name).
    for (const p of parts) if (p.name != null && hidden.has(p.name)) this.setPartVisible(p.name, false);
    this.steps = assemblySteps(parts);
    this.setPose(this.pose || { mode: "assemble", t: 1 });
    this.hoverFace = this.selectedFace = -1;
    this._painted = [];
    this.bbox = payload.bbox;
    this._grid(payload.bbox);
    if (!this.fitted) {
      this.fit();
      this.fitted = true;
    }
  }

  // Faces are numbered across the whole design (a part's faces follow
  // the previous part's): part + its own face index <-> that number.
  faceIndex(part, face) {
    const p = this.parts.find((x) => x.name === (part ?? null)) || (part == null ? this.parts[0] : null);
    return p && face != null && face < p.faces.length ? p.faceStart + face : -1;
  }

  _face(g) {
    for (const p of this.parts) if (g >= p.faceStart && g < p.faceStart + p.faces.length) return [p, p.faces[g - p.faceStart]];
    return [null, null];
  }

  // Where the moving parts are: "assemble" plays the steps in order over
  // t in 0..1 (each step in its own slice); "explode" backs every moving
  // part out together by t (0 assembled, 1 fully apart).
  setPose(pose) {
    this.pose = pose;
    const n = this.steps?.length || 0;
    this.parts.forEach((p, i) => {
      let prog = 1;
      if (p.motion && pose.mode === "explode") prog = 1 - pose.t;
      else if (p.motion && n) {
        const k = this.steps.findIndex((s) => s.parts.includes(i));
        prog = Math.min(Math.max(pose.t * n - k, 0), 1);
      }
      p.group.matrix.copy(motionMatrix(p.motion, prog, pose.mode !== "explode"));
      p.group.matrixWorldNeedsUpdate = true;
    });
  }

  // Animate t from `from` to 1 over `seconds`; onFrame(t) each frame.
  play(from, seconds, onFrame) {
    this.stop();
    const t0 = performance.now();
    this.anim = { from, seconds, t0, onFrame };
  }

  stop() { this.anim = null; }

  _animate() {
    const a = this.anim;
    if (!a) return;
    const t = Math.min(a.from + (performance.now() - a.t0) / 1000 / a.seconds * (1 - a.from), 1);
    this.setPose({ mode: "assemble", t });
    a.onFrame?.(t);
    if (t >= 1) this.anim = null;
  }

  // A red box where two parts overlap (model coordinates), or null.
  setMarker(bbox) {
    if (this.marker) { this.scene.remove(this.marker); this.marker.geometry?.dispose(); this.marker = null; }
    if (!bbox) return;
    const box = new THREE.Box3(vec(bbox.min), vec(bbox.max));
    box.expandByScalar(0.15);
    this.marker = new THREE.Box3Helper(box, cssColor("--danger", "#e5484d"));
    this.marker.material.depthTest = false;
    this.marker.renderOrder = 10;
    this.scene.add(this.marker);
  }

  _partMatrix(name) {
    const p = name != null ? this.parts.find((x) => x.name === name) : null;
    return p ? p.group.matrix : null;
  }

  setPartVisible(name, visible) {
    const p = this.parts.find((x) => x.name === name);
    if (!p) return;
    p.visible = visible;
    p.group.visible = visible;
  }

  setGhost(payload) {
    this.ghost.clear();
    if (payload) this.ghost.add(this._build(payload, { ghost: true }).group);
  }

  _grid(bbox) {
    if (this.grid) this.scene.remove(this.grid);
    const span = Math.max(bbox.size[0], bbox.size[1], 20) * 1.6;
    const step = span > 400 ? 50 : span > 100 ? 10 : 5;
    const n = Math.ceil(span / step);
    const c = cssColor("--grid", "#33363a");
    this.grid = new THREE.GridHelper(n * step, n, c, c);
    this.grid.rotation.x = Math.PI / 2;
    this.grid.position.set(
      (bbox.min[0] + bbox.max[0]) / 2, (bbox.min[1] + bbox.max[1]) / 2, bbox.min[2] - 0.01,
    );
    this.grid.material.transparent = true;
    this.grid.material.opacity = 0.5;
    this.scene.add(this.grid);
  }

  // Frames what is shown: visible parts, where they are now (exploded or
  // mid-assembly), falling back to the version's box.
  _shownBox() {
    const box = new THREE.Box3();
    this.model.updateMatrixWorld(true);
    for (const p of this.parts) if (p.visible) box.expandByObject(p.mesh);
    if (box.isEmpty()) return this.bbox;
    const size = box.getSize(new THREE.Vector3());
    return { min: box.min.toArray(), max: box.max.toArray(), size: size.toArray() };
  }

  fit(view = "iso") {
    if (!this.bbox) return;
    const b = this._shownBox();
    const center = new THREE.Vector3(
      (b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2, (b.min[2] + b.max[2]) / 2,
    );
    const radius = Math.max(Math.hypot(...b.size) / 2, 1);
    // Fit the narrower of the two fields of view, so a tall phone screen
    // doesn't crop the sides.
    const vHalf = THREE.MathUtils.degToRad(this.camera.fov / 2);
    const hHalf = Math.atan(Math.tan(vHalf) * this.camera.aspect);
    const dist = radius / Math.sin(Math.min(vHalf, hHalf)) * 1.05;
    const dirs = {
      iso: [1, -1, 0.8], front: [0, -1, 0], back: [0, 1, 0], right: [1, 0, 0],
      left: [-1, 0, 0], top: [0, -0.0001, 1], bottom: [0, 0.0001, -1],
    };
    const d = new THREE.Vector3(...(dirs[view] || dirs.iso)).normalize();
    this.camera.position.copy(center).addScaledVector(d, dist);
    this.camera.near = dist / 1000;
    this.camera.far = dist * 100;
    this.camera.updateProjectionMatrix();
    this.controls.target.copy(center);
  }

  focus(point) {
    const p = new THREE.Vector3(...point);
    const offset = this.camera.position.clone().sub(this.controls.target);
    this.controls.target.copy(p);
    this.camera.position.copy(p).add(offset);
  }

  _paintFace(i, color) {
    if (i < 0) return;
    const [p, f] = this._face(i);
    if (!f) return;
    color = color || this._base(this.parts.indexOf(p));
    const attr = p.mesh.geometry.getAttribute("color");
    const { vstart, vend } = f;
    for (let v = vstart; v <= vend; v++) color.toArray(attr.array, v * 3);
    attr.needsUpdate = true;
  }

  _repaint() {
    const c = this.colors();
    for (const i of this._painted || []) this._paintFace(i, null);
    this._painted = [];
    if (this.hoverFace >= 0) {
      this._paintFace(this.hoverFace, c.hover);
      this._painted.push(this.hoverFace);
    }
    if (this.selectedFace >= 0) {
      this._paintFace(this.selectedFace, c.select);
      this._painted.push(this.selectedFace);
    }
  }

  setHover(i) {
    if (i === this.hoverFace) return;
    this.hoverFace = i;
    this._repaint();
  }

  setSelected(i) {
    this.selectedFace = i ?? -1;
    this._repaint();
  }

  pick(clientX, clientY) {
    const meshes = this.parts.filter((p) => p.visible).map((p) => p.mesh);
    if (!meshes.length) return null;
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(
      ((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1,
    );
    this.raycaster.setFromCamera(ndc, this.camera);
    const hit = this.raycaster.intersectObjects(meshes, false)[0];
    if (!hit) return null;
    const part = this.parts[hit.object.userData.part];
    // Triangle -> B-rep face of that part (faces are sorted by tri_start).
    const faces = part.faces;
    let lo = 0, hi = faces.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (faces[mid].tri_start <= hit.faceIndex) lo = mid;
      else hi = mid - 1;
    }
    // Back into model coordinates: a moved part's comment belongs where
    // the part sits when assembled.
    const toModel = part.group.matrix.clone().invert();
    const point = hit.point.clone().applyMatrix4(toModel);
    const n = hit.face.normal.clone(); // already in the part's own frame
    // Outward: point the normal back toward the viewer.
    const seen = n.clone().transformDirection(part.group.matrix);
    if (seen.dot(this.raycaster.ray.direction) > 0) n.negate();
    return {
      point: point.toArray().map((x) => +x.toFixed(4)),
      normal: n.toArray().map((x) => +x.toFixed(4)),
      face: lo,
      part: part.name,
      gface: part.faceStart + lo,
    };
  }

  // Pins are DOM buttons over the canvas, placed every frame here so
  // the page doesn't re-render as the camera moves.
  setPins(pins, { selected = null, onClick = null } = {}) {
    this.pinLayer.replaceChildren();
    this.pins = pins.map((p) => {
      const el = document.createElement("button");
      el.className = `pin ${p.status}${p.other ? " other" : ""}${p.id === selected ? " sel" : ""}`;
      el.textContent = p.id === "new" ? "+" : String(p.id);
      if (p.other) el.title = "Left on another version";
      el.addEventListener("pointerdown", (e) => e.stopPropagation());
      el.addEventListener("pointerup", (e) => e.stopPropagation());
      if (onClick && p.id !== "new") el.addEventListener("click", () => onClick(p.id));
      this.pinLayer.appendChild(el);
      return { ...p, el };
    });
  }

  _placePins() {
    if (!this.pins.length) return;
    const r = this.renderer.domElement;
    const w = r.clientWidth, h = r.clientHeight;
    const camDir = new THREE.Vector3();
    this.camera.getWorldDirection(camDir);
    const v = new THREE.Vector3(), n = new THREE.Vector3();
    for (const p of this.pins) {
      const owner = p.part != null ? this.parts.find((x) => x.name === p.part) : null;
      v.set(...p.point);
      if (owner) v.applyMatrix4(owner.group.matrix);
      v.project(this.camera);
      if (p.normal) {
        n.set(...p.normal);
        if (owner) n.transformDirection(owner.group.matrix);
      }
      const facing = p.normal ? n.dot(camDir) < 0.2 : true;
      p.el.style.display = v.z < 1 && (!owner || owner.visible) ? "" : "none";
      p.el.style.transform = `translate(${(v.x * 0.5 + 0.5) * w}px, ${(-v.y * 0.5 + 0.5) * h}px)`;
      p.el.classList.toggle("behind", !facing);
    }
  }

  // An overlay (the comment box) that follows a model point as the
  // camera moves: beside the point, flipped to stay inside the stage.
  track(el, point, part = null) {
    this.tracked = el && point ? { el, point, part } : null;
    this._placeTracked();
  }

  _placeTracked() {
    const t = this.tracked;
    if (!t || !t.el.isConnected) return;
    const r = this.renderer.domElement;
    const w = r.clientWidth, h = r.clientHeight;
    const v = new THREE.Vector3(...t.point);
    const m = this._partMatrix(t.part);
    if (m) v.applyMatrix4(m);
    v.project(this.camera);
    const x = (v.x * 0.5 + 0.5) * w, y = (-v.y * 0.5 + 0.5) * h;
    const bw = t.el.offsetWidth, bh = t.el.offsetHeight, pad = 10;
    let left, top;
    if (x + 26 + bw <= w - pad || x - 26 - bw >= pad) {
      // Beside the pin, right if it fits, else left.
      left = x + 26 + bw <= w - pad ? x + 26 : x - bw - 26;
      top = y - 34;
    } else {
      // Narrow stage (a phone): below the pin, or above it.
      left = x - bw / 2;
      top = y + 14 + bh <= h - pad ? y + 14 : y - 40 - bh;
    }
    left = Math.max(pad, Math.min(left, w - bw - pad));
    top = Math.max(pad, Math.min(top, h - bh - pad));
    t.el.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
  }

  restyle() {
    // Theme changed: rebuild colours from CSS variables.
    const c = this.colors();
    this.parts.forEach((p, i) => {
      const attr = p.mesh.geometry.getAttribute("color");
      const col = this._base(i);
      for (let k = 0; k < attr.array.length; k += 3) col.toArray(attr.array, k);
      attr.needsUpdate = true;
      p.lines.material.color.copy(c.edge);
    });
    this._painted = [];
    this._repaint();
    if (this.bbox) this._grid(this.bbox);
  }
}
