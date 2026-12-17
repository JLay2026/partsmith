# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Studio services (v0.5.0): versions, variables and comments, shared by
the REST routes, the MCP tools and the optional web UI so all three
behave the same (REST/MCP parity).

- ``run`` builds code with the design's own variable tables in scope and, when
  autosave is on, records every successful build as the next version of
  the design, with a one-line message and the variable values it read.
- ``mesh`` rebuilds any version exactly as it was made (its recorded
  variable values are pinned) and caches the result. Thumbnails are drawn
  from that mesh by the studio's own viewer and cached here.
- ``feedback`` hands the agent open comment threads with the face each
  one is pinned to.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any, Optional

from .cad_engine import CADEngine
from .comments_store import CommentsStore
from .design_store import DesignStore
from .vars_store import VarsError, VarsStore, VarsView, stale_keys

UNSAVED_NAMES = frozenset(("default",))

# Meshes of old versions are rebuilt on demand. The studio can ask for a
# dozen at once; run them one at a time, so they can't starve the light
# requests of the GIL.
_DERIVE_LOCK = threading.Lock()

# Bumped when the mesh payload changes shape (2: per-part ranges), so
# cached meshes and thumbnails are made again.
MESH_FORMAT = 2


def autosave_default() -> bool:
    return os.environ.get("PARTSMITH_AUTOSAVE", "0").strip().lower() in ("1", "true", "yes", "on")


class Studio:
    def __init__(
        self,
        engine: CADEngine,
        store: DesignStore,
        renders_dir: Path,
    ):
        self.engine = engine
        self.store = store
        self.comments = CommentsStore(store)
        self.cache_dir = Path(renders_dir) / "studio-cache"

    def vars_for(self, name: str) -> VarsStore:
        """A design's own variable sets (``{designs_dir}/{name}/vars.json``)."""
        return VarsStore(self.store._design_dir(name) / "vars.json")

    # ── building ───────────────────────────────────────────

    def _inject(
        self,
        name: str,
        variant_set: Optional[str],
        variant: Optional[str],
        pinned: Optional[dict] = None,
    ) -> tuple[VarsView, dict, Optional[str]]:
        view = VarsView(self.vars_for(name).list_sets(), pinned)
        inject: dict[str, Any] = {"vars": view, "variant": None, "row": None}
        if variant_set:
            table = view[variant_set]
            keys = table.keys()
            if not keys:
                raise VarsError(f"vars.{variant_set} has no rows to build variants from")
            variant = variant or keys[0]
            inject["variant"] = variant
            inject["row"] = table[variant]
        elif variant:
            raise ValueError("variant needs variant_set (the table it is a row of)")
        return view, inject, variant

    def _latest(self, name: str):
        try:
            return self.store.load(name)
        except (FileNotFoundError, ValueError):
            return None, None

    def run(
        self,
        code: str,
        name: str,
        message: str = "",
        via: str = "mcp",
        save: Optional[bool] = None,
        variant_set: Optional[str] = None,
        variant: Optional[str] = None,
        description: Optional[str] = None,
    ) -> dict:
        """Build code as model ``name``; with autosave, keep it as a version.

        ``variant_set`` defaults to the latest version's, so a design built
        per printer stays that way without the caller repeating it.
        """
        save = autosave_default() if save is None else save
        latest_code, latest_meta = self._latest(name)
        if variant_set is None and latest_meta is not None:
            variant_set = latest_meta.variant_set
        try:
            view, inject, variant = self._inject(name, variant_set, variant)
        except (VarsError, ValueError) as e:
            return {"success": False, "error": str(e), "stdout": "", "geometry": None}

        result = self.engine.execute_code(code, name, inject=inject)
        result["vars_used"] = view.used
        if variant_set:
            result["variant_set"], result["variant"] = variant_set, variant

        if not save:
            return result
        if name in UNSAVED_NAMES:
            result["version_note"] = (
                f"Not saved as a version: '{name}' is a scratch name. Give the "
                "model a real name to keep its history."
            )
            return result
        if not (result["success"] and result["geometry"]):
            result["version_note"] = "Not saved: the build failed or made no shape."
            return result

        if (
            latest_meta is not None
            and latest_code == code
            and (latest_meta.vars_used or {}) == view.used
            and latest_meta.variant_set == variant_set
        ):
            result["version"] = latest_meta.version
            result["version_note"] = "Unchanged from the latest version; nothing new saved."
            return result

        meta = self.store.save(
            name,
            code,
            description=description if description is not None else (
                latest_meta.description if latest_meta else ""
            ),
            geometry=result["geometry"],
            message=(message or "").strip()[:300],
            via=via,
            parent=latest_meta.version if latest_meta else None,
            vars_used=view.used or None,
            variant_set=variant_set,
            variant=variant,
        )
        result["version"] = meta.version
        result["saved"] = True
        state = self.engine.models.get(name)
        shape = getattr(state, "shape", None)
        if shape is not None:
            threading.Thread(
                target=self._warm,
                args=(name, meta.version, variant, shape, getattr(state, "parts", None)),
                daemon=True,
            ).start()
        return result

    def _warm(
        self, name: str, version: int, variant: Optional[str], shape: Any,
        parts: Optional[list] = None,
    ) -> None:
        """Cache a new version's mesh from the shape the build just made,
        after the response, so the studio never rebuilds it."""
        try:
            from .mesh import shape_mesh

            _, _, _, variant, key = self._resolve(name, version, variant)
            with _DERIVE_LOCK:
                mesh_path = self._cache(name, f"v{version}-{key}.mesh.json")
                if not mesh_path.exists():
                    payload = shape_mesh(shape, parts)
                    payload.update(name=name, version=version, variant=variant)
                    mesh_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:  # a cache miss later is fine; never fail a build over it
            pass

    @staticmethod
    def _pins(meta, variant: Optional[str]) -> tuple[dict, Optional[str]]:
        """Values to pin when rebuilding ``meta``; another row of its
        variant table pins only what isn't that row's own values."""
        pinned = dict(meta.vars_used or {})
        if variant and variant != meta.variant:
            prefix = f"{meta.variant_set}."
            pinned = {k: v for k, v in pinned.items() if not k.startswith(prefix)}
        return pinned, variant or meta.variant

    def _resolve(self, name: str, version: Optional[int], variant: Optional[str]):
        code, meta = self.store.load(name, version=version)
        pinned, variant = self._pins(meta, variant)
        key = hashlib.sha256(
            json.dumps(
                [code, pinned, meta.variant_set, variant, MESH_FORMAT], sort_keys=True,
            ).encode()
        ).hexdigest()[:16]
        return code, meta, pinned, variant, key

    def provenance(self, name: str, result: dict, message: str, via: str) -> dict:
        """Metadata for an explicit save (save_design) of a ``run`` result."""
        _, latest = self._latest(name)
        return {
            "message": (message or "").strip()[:300],
            "via": via,
            "parent": latest.version if latest else None,
            "vars_used": result.get("vars_used") or None,
            "variant_set": result.get("variant_set"),
            "variant": result.get("variant"),
        }

    def build_version(
        self, name: str, version: Optional[int] = None, variant: Optional[str] = None,
    ) -> tuple[Any, Any, Optional[str], Optional[list]]:
        """Rebuild a saved version with the variable values it was made with.

        Returns (shape, metadata, variant, parts); parts is None for a
        single-shape design.
        """
        code, meta, pinned, variant, _ = self._resolve(name, version, variant)
        _, inject, variant = self._inject(name, meta.variant_set, variant, pinned)
        built = self.engine.build(code, inject=inject)
        if not built["success"] or built["shape"] is None:
            raise RuntimeError(
                f"{name} v{meta.version} no longer builds: {built['error'] or 'no shape'}"
            )
        return built["shape"], meta, variant, built.get("parts")

    def export_version(
        self,
        name: str,
        version: Optional[int] = None,
        variant: Optional[str] = None,
        part: Optional[str] = None,
        format: str = "stl",
        as_modeled: bool = False,
    ) -> Path:
        """Write a saved version (or one part of it) to the workspace.

        A part comes out standing on the bed in its print orientation,
        unless ``as_modeled``. Named ``{name}_v{N}[_{part}].{format}``.
        """
        from .assembly import find_part, print_orient
        from .cad_engine import write_shape

        if format not in ("stl", "step", "3mf"):
            raise ValueError("format must be stl, step or 3mf")
        with _DERIVE_LOCK:
            shape, meta, variant, parts = self.build_version(name, version, variant)
        stem = f"{name}_v{meta.version}"
        if variant and meta.variant_set:
            stem += f"_{variant}"
        if part:
            spec = find_part(parts, part)
            shape = spec.shape if as_modeled else print_orient(spec)[0]
            stem += f"_{spec.name}"
        return write_shape(shape, stem, format, self.engine.workspace)

    def fit_version(
        self,
        name: str,
        version: Optional[int] = None,
        variant: Optional[str] = None,
        min_clearance_mm: float = 0.2,
    ) -> dict:
        """Fit between the parts of a saved version, as assembled. Booleans
        are slow, so it runs on demand and is cached per version."""
        from .assembly import check_parts

        _, meta, _, variant, key = self._resolve(name, version, variant)
        path = self._cache(name, f"v{meta.version}-{key}.fit-{min_clearance_mm:g}.json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        with _DERIVE_LOCK:
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
            _, meta, variant, parts = self.build_version(name, meta.version, variant)
            out = {"name": name, "version": meta.version, "variant": variant,
                   **check_parts(parts or [], min_clearance_mm)}
            try:
                path.write_text(json.dumps(out), encoding="utf-8")
            except OSError:
                pass
        return out

    def plate_version(
        self,
        name: str,
        version: Optional[int] = None,
        variant: Optional[str] = None,
        bed_mm: Optional[list] = None,
        gap_mm: float = 5.0,
    ) -> tuple[Path, dict]:
        """Every part of a saved version on one 3MF plate, each standing in
        its print orientation, laid out side by side."""
        from .assembly import plate_parts

        with _DERIVE_LOCK:
            shape, meta, variant, parts = self.build_version(name, version, variant)
        stem = f"{name}_v{meta.version}" + (f"_{variant}" if variant and meta.variant_set else "")
        items = plate_parts(stem, parts) if parts else [(stem, shape)]
        return self.engine._plate(items, [stem], bed_mm, "arrange", gap_mm)

    def forget(self, name: str, version: Optional[int] = None) -> None:
        """Drop cached meshes, thumbnails and fit checks of a deleted design
        (or one deleted version), so a new design of the same name doesn't
        show the old one's."""
        d = self.cache_dir / name
        if not d.is_dir() or d.parent != self.cache_dir:
            return
        for f in d.iterdir():
            if version is None or f.name.startswith(f"v{version}-"):
                f.unlink(missing_ok=True)
        if version is None:
            try:
                d.rmdir()
            except OSError:
                pass

    def _cache(self, name: str, fname: str) -> Path:
        d = self.cache_dir / name
        d.mkdir(parents=True, exist_ok=True)
        return d / fname

    def mesh(self, name: str, version: Optional[int] = None, variant: Optional[str] = None) -> dict:
        _, meta, _, variant, key = self._resolve(name, version, variant)
        path = self._cache(name, f"v{meta.version}-{key}.mesh.json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        from .mesh import shape_mesh  # numpy: keep it off the import path

        with _DERIVE_LOCK:
            if path.exists():  # made while this request waited
                return json.loads(path.read_text(encoding="utf-8"))
            shape, meta, variant, parts = self.build_version(name, meta.version, variant)
            payload = shape_mesh(shape, parts)
            payload.update(name=name, version=meta.version, variant=variant)
            try:
                path.write_text(json.dumps(payload), encoding="utf-8")
            except OSError:
                pass
        return payload

    # The studio draws thumbnails in the browser with its 3D viewer (a
    # real depth buffer; matplotlib's painter's algorithm mangles CAD
    # tessellation) and stores them here, keyed like the mesh they were
    # drawn from, so each version is drawn once.

    def _thumb_path(self, name: str, version: Optional[int]) -> Path:
        _, meta, _, _, key = self._resolve(name, version, None)
        return self._cache(name, f"v{meta.version}-{key}.view.png")

    def thumbnail(self, name: str, version: Optional[int] = None) -> bytes:
        path = self._thumb_path(name, version)
        if not path.exists():
            raise FileNotFoundError(f"No thumbnail yet for {name}")
        return path.read_bytes()

    def save_thumbnail(self, name: str, version: Optional[int], png: bytes) -> None:
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Thumbnail must be a PNG")
        path = self._thumb_path(name, version)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(png)
        tmp.replace(path)

    # ── listing ───────────────────────────────────────────

    def designs(self) -> list[dict]:
        out = []
        for meta in self.store.list_all():
            d = meta.to_dict()
            d["versions"] = len(self.store.list_versions(meta.name))
            d["comments"] = self.comments.counts(meta.name)
            d["stale_vars"] = stale_keys(meta.vars_used, self.vars_for(meta.name).snapshot())
            out.append(d)
        out.sort(key=lambda d: d.get("last_modified") or "", reverse=True)
        return out

    def history(self, name: str) -> list[dict]:
        if not self.store.list_versions(name):
            raise FileNotFoundError(f"Design not found: {name}")
        current = self.vars_for(name).snapshot()
        out = []
        for meta in self.store.history(name):
            d = meta.to_dict()
            d["stale_vars"] = stale_keys(meta.vars_used, current)
            out.append(d)
        return out

    # ── variables ─────────────────────────────────────────

    def set_vars(
        self,
        name: str,
        set_name: str,
        values: dict,
        rebuild: bool = True,
        via: str = "mcp",
        **kwargs,
    ) -> dict:
        """Merge values into one of a design's variable sets and, when the
        design has a version that read a changed value, rebuild it as the
        next version (``rebuild=False`` leaves it marked out of date)."""
        saved, changes = self.vars_for(name).set_values(set_name, values, **kwargs)
        out: dict[str, Any] = {"set": saved, "changes": changes}
        return self._after_vars_change(name, out, [c["key"] for c in changes], rebuild, via)

    def put_vars(self, name: str, set_name: str, data: dict, rebuild: bool = True,
                 via: str = "ui") -> dict:
        """Replace a whole set (adding/removing rows and columns)."""
        store = self.vars_for(name)
        before = store.snapshot()
        saved = store.put(set_name, data)
        after = store.snapshot()
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        return self._after_vars_change(name, {"set": saved, "changed": changed}, changed,
                                       rebuild, via)

    def delete_vars(self, name: str, set_name: str) -> bool:
        return self.vars_for(name).delete(set_name)

    def _after_vars_change(self, name, out, keys, rebuild, via) -> dict:
        _, latest = self._latest(name)
        hit = sorted(set(keys) & set((latest.vars_used or {}) if latest else {}))
        out["affects_latest"] = hit
        if rebuild and hit:
            out["rebuilt"] = self.rebuild(name, via=via)
        return out

    def rebuild(self, name: str, message: str = "", via: str = "ui") -> dict:
        """Build the latest source again with today's variable values and
        keep it as a new version (always saved, whatever autosave says)."""
        code, meta = self.store.load(name)
        if not message:
            current = self.vars_for(name).snapshot()
            changed = stale_keys(meta.vars_used, current)
            message = "Variables changed: " + ", ".join(
                f"{k} {meta.vars_used.get(k)}→{current.get(k)}" for k in changed
            ) if changed else "Rebuilt with current variables"
        out = self.run(
            code, name, message=message, via=via, save=True,
            variant_set=meta.variant_set, variant=meta.variant,
        )
        return out

    # ── comments ──────────────────────────────────────────

    def feedback(self, name: str, status: str = "open", faces: bool = True) -> dict:
        """Comment threads for the agent, each with its face resolved
        (``faces=False`` skips that: it may rebuild old versions)."""
        threads = self.comments.list(name, status=status)
        latest = self.store.list_versions(name)[-1]
        meshes: dict = {}
        out = []
        for t in threads:
            t = json.loads(json.dumps(t))
            face_idx = t["anchor"].get("face")
            if faces and face_idx is not None:
                mkey = (t["version"], t.get("variant"))
                try:
                    if mkey not in meshes:
                        meshes[mkey] = self.mesh(name, t["version"], t.get("variant"))
                    f = _face_of(meshes[mkey], t["anchor"].get("part"), face_idx)
                    if f is not None:
                        f = dict(f)
                        for k in ("tri_start", "tri_count", "part", "part_face"):
                            f.pop(k, None)
                        t["anchor"]["face_info"] = f
                except Exception as e:  # an old version that no longer builds
                    t["anchor"]["face_error"] = str(e)
            t["on_latest"] = t["version"] == latest
            out.append(t)
        return {
            "name": name,
            "latest_version": latest,
            "threads": out,
            "how_to": (
                "Points and normals are mm in model coordinates (Z up). "
                "anchor.face is the index into shape.faces() of the version the "
                "thread was left on -- of the part named by anchor.part, when the "
                "design is made of parts(...); face_info gives its type, area, "
                "center and normal so you can find it in the source. Fix the source, build it "
                "under the same name with a message (a new version), then reply to "
                "each thread with what you changed and resolve it."
            ),
        }


def _face_of(mesh: dict, part: Optional[str], face: int) -> Optional[dict]:
    """A comment's face in a mesh payload: ``face`` counts within ``part``
    (None: a single-shape design, or a thread from before parts)."""
    faces = mesh.get("faces") or []
    if part is None:
        return faces[face] if 0 <= face < len(faces) else None
    for p in mesh.get("parts") or []:
        if p.get("name") == part:
            if 0 <= face < p["face_count"]:
                return faces[p["face_start"] + face]
            return None
    return None
