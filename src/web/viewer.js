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

// One version as a mesh with per-vertex colour (so faces can be painted)
// plus its B-rep edges; shared by the viewer and the thumbnails.
function buildModel(payload, c, { ghost = false } = {}) {
  const positions = b64(payload.positions, Float32Array);
  const indices = b64(payload.indices, Uint32Array);
  const edges = b64(payload.edges, Float32Array);
  const group = new THREE.Group();

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geo.setIndex(new THREE.BufferAttribute(indices, 1));
  geo.computeVertexNormals();
  let mat;
  if (ghost) {
    mat = new THREE.MeshBasicMaterial({
      color: c.ghost, transparent: true, opacity: 0.12, depthWrite: false,
    });
  } else {
    const colors = new Float32Array(positions.length);
    for (let i = 0; i < colors.length; i += 3) c.body.toArray(colors, i);
    geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    mat = new THREE.MeshStandardMaterial({
      vertexColors: true, roughness: 0.62, metalness: 0.05,
      polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1,
      side: THREE.DoubleSide,
    });
  }
  const mesh = new THREE.Mesh(geo, mat);
  group.add(mesh);

  const eg = new THREE.BufferGeometry();
  eg.setAttribute("position", new THREE.BufferAttribute(edges, 3));
  const em = new THREE.LineBasicMaterial({
    color: ghost ? c.ghost : c.edge,
    transparent: ghost, opacity: ghost ? 0.85 : 1,
    depthTest: !ghost,
  });
  group.add(new THREE.LineSegments(eg, em));
  return { group, mesh };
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
  const { group } = buildModel(payload, THUMB_COLORS);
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

    this.faces = [];
    this.mesh = null;
    this.hoverFace = -1;
    this.selectedFace = -1;
    this.pins = [];
    this.pinLayer = document.createElement("div");
    this.pinLayer.className = "pins";
    container.appendChild(this.pinLayer);
    this.raycaster = new THREE.Raycaster();
    this.fitted = false;

    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(container);
    this.resize();
    this.running = true;
    const tick = () => {
      if (!this.running) return;
      this.controls.update();
      this.key.position.copy(this.camera.position);
      this.key.target.position.copy(this.controls.target);
      this.renderer.render(this.scene, this.camera);
      this._placePins();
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

  _build(payload, { ghost = false } = {}) {
    return buildModel(payload, this.colors(), { ghost });
  }

  setModel(payload) {
    this.model.clear();
    const { group, mesh } = this._build(payload);
    this.model.add(group);
    this.mesh = mesh;
    // Vertex range of each B-rep face (vertices are per face, in order).
    const idx = mesh.geometry.index.array;
    this.faces = payload.faces.map((f) => {
      let lo = Infinity, hi = -1;
      for (let i = f.tri_start * 3; i < (f.tri_start + f.tri_count) * 3; i++) {
        if (idx[i] < lo) lo = idx[i];
        if (idx[i] > hi) hi = idx[i];
      }
      return { ...f, vstart: lo, vend: hi };
    });
    this.hoverFace = this.selectedFace = -1;
    this.bbox = payload.bbox;
    this._grid(payload.bbox);
    if (!this.fitted) {
      this.fit();
      this.fitted = true;
    }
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

  fit(view = "iso") {
    const b = this.bbox;
    if (!b) return;
    const center = new THREE.Vector3(
      (b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2, (b.min[2] + b.max[2]) / 2,
    );
    const radius = Math.max(Math.hypot(...b.size) / 2, 1);
    const dist = radius / Math.sin(THREE.MathUtils.degToRad(this.camera.fov / 2)) * 1.05;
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
    if (i < 0 || !this.mesh || !this.faces[i]) return;
    const attr = this.mesh.geometry.getAttribute("color");
    const { vstart, vend } = this.faces[i];
    for (let v = vstart; v <= vend; v++) color.toArray(attr.array, v * 3);
    attr.needsUpdate = true;
  }

  _repaint() {
    const c = this.colors();
    for (const i of this._painted || []) this._paintFace(i, c.body);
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
    if (!this.mesh) return null;
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(
      ((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1,
    );
    this.raycaster.setFromCamera(ndc, this.camera);
    const hit = this.raycaster.intersectObject(this.mesh, false)[0];
    if (!hit) return null;
    // Triangle -> B-rep face (faces are sorted by tri_start).
    let lo = 0, hi = this.faces.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (this.faces[mid].tri_start <= hit.faceIndex) lo = mid;
      else hi = mid - 1;
    }
    const n = hit.face.normal.clone();
    // Outward: point the normal back toward the viewer.
    if (n.dot(this.raycaster.ray.direction) > 0) n.negate();
    return {
      point: hit.point.toArray().map((x) => +x.toFixed(4)),
      normal: n.toArray().map((x) => +x.toFixed(4)),
      face: lo,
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
      v.set(...p.point).project(this.camera);
      const facing = p.normal ? n.set(...p.normal).dot(camDir) < 0.2 : true;
      p.el.style.display = v.z < 1 ? "" : "none";
      p.el.style.transform = `translate(${(v.x * 0.5 + 0.5) * w}px, ${(-v.y * 0.5 + 0.5) * h}px)`;
      p.el.classList.toggle("behind", !facing);
    }
  }

  restyle() {
    // Theme changed: rebuild colours from CSS variables.
    const c = this.colors();
    if (this.mesh) {
      const attr = this.mesh.geometry.getAttribute("color");
      for (let i = 0; i < attr.array.length; i += 3) c.body.toArray(attr.array, i);
      attr.needsUpdate = true;
      this.model.children[0]?.children[1]?.material.color.copy(c.edge);
      this._painted = [];
      this._repaint();
    }
    if (this.bbox) this._grid(this.bbox);
  }
}
