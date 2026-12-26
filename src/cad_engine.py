# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
build123d wrapper.

execute_code() runs arbitrary Python in a namespace pre-loaded with
build123d. This is intentional and load-bearing — see SECURITY.md.
Do not deploy without an authenticating reverse proxy in front.

v0.2.5 (issue #1): auto-injects partsmith_helpers into the build123d
execution namespace. Tool calls can now use through_hole(), screw_hole(),
slot(), chamfer_edges(), etc. without explicit imports. See
partsmith_helpers.py for the full helper set.

v0.3.3 (issue #13): the geometry summary now carries B-rep topology
counts (face_count / edge_count / vertex_count) so a saved design's
snapshot lets the version diff report complexity deltas. B-rep counts
are deterministic, unlike mesh triangle counts (tessellation-dependent).
"""

from __future__ import annotations

import functools
import io
import sys
import threading
import time
import traceback
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .safe_paths import NAME_PATTERN, is_valid_name, safe_join

# v0.1: bound the in-memory model registry to prevent unbounded growth.
# 32 is plenty for batch CAD authoring; LRU eviction discards the
# oldest-touched entries first.
MAX_MODELS = 32

# #51: one build at a time (see CADEngine.build).
_BUILD_LOCK = threading.RLock()


def _one_at_a_time(fn):
    """Hold the build lock: tessellating for an export writes to the shape."""
    @functools.wraps(fn)
    def locked(*args, **kwargs):
        with _BUILD_LOCK:
            return fn(*args, **kwargs)

    return locked


def _user_traceback(exc: BaseException) -> str:
    """Traceback for the caller: frames from their code only.

    The submitted code is compiled as ``<string>``; server and library
    frames (and their file paths) are dropped. The exception line itself
    is kept, so a SyntaxError still shows its line and caret.
    """
    frames = [
        f for f in traceback.extract_tb(exc.__traceback__)
        if f.filename == "<string>"
    ]
    out = ""
    if frames:
        out = "Traceback (your code, most recent call last):\n"
        out += "".join(f"  line {f.lineno}, in {f.name}\n" for f in frames)
    return out + "".join(traceback.format_exception_only(type(exc), exc))


@dataclass
class ModelState:
    name: str
    code: str
    shape: Any = None  # build123d Shape / Part / Solid / Compound
    timestamp: float = field(default_factory=time.time)
    # Studio multi-part: the named parts when the code ended with
    # parts(...); ``shape`` is then their Compound. None = one shape.
    parts: Optional[list] = None

    def to_summary(self) -> dict:
        out: dict[str, Any] = {
            "name": self.name,
            "timestamp": self.timestamp,
            "geometry": None,
        }
        if self.shape is None:
            return out
        try:
            bb = self.shape.bounding_box()
            out["geometry"] = {
                "bounding_box": {
                    "min": [round(bb.min.X, 3), round(bb.min.Y, 3), round(bb.min.Z, 3)],
                    "max": [round(bb.max.X, 3), round(bb.max.Y, 3), round(bb.max.Z, 3)],
                    "size": [
                        round(bb.max.X - bb.min.X, 3),
                        round(bb.max.Y - bb.min.Y, 3),
                        round(bb.max.Z - bb.min.Z, 3),
                    ],
                },
                "volume_mm3": (
                    round(self.shape.volume, 3) if hasattr(self.shape, "volume") else None
                ),
                "surface_area_mm2": (
                    round(self.shape.area, 3) if hasattr(self.shape, "area") else None
                ),
            }
            # v0.3.3 (issue #13): B-rep topology counts. Inner try/except
            # so a count failure on odd geometry never costs us the
            # bbox/volume snapshot above. These persist into a saved
            # design's metadata.geometry and power the diff's
            # face_count_delta / edge_count_delta / vertex_count_delta.
            try:
                out["geometry"]["face_count"] = len(self.shape.faces())
                out["geometry"]["edge_count"] = len(self.shape.edges())
                out["geometry"]["vertex_count"] = len(self.shape.vertices())
            except Exception:
                pass
            if self.parts:
                out["geometry"]["parts"] = [p.summary() for p in self.parts]
        except Exception:
            pass
        return out

    def part_shape(self, part: Optional[str]) -> Any:
        """The whole shape, or one named part of it."""
        if not part:
            return self.shape
        from .assembly import find_part
        return find_part(self.parts, part).shape

    def print_shape(self, part: Optional[str]) -> Any:
        """The whole shape as modeled, or one part standing on the bed in
        its print orientation (what printability should judge)."""
        if not part:
            return self.shape
        from .assembly import find_part, print_orient
        return print_orient(find_part(self.parts, part))[0]


class CADEngine:
    """In-memory model registry + build123d code executor.

    Models are kept in an LRU OrderedDict bounded by ``MAX_MODELS``.
    """

    def __init__(self, workspace: Path = Path("/workspace")):
        self.workspace = Path(workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.models: OrderedDict[str, ModelState] = OrderedDict()
        self.active: Optional[str] = None

    def build(self, code: str, inject: Optional[dict] = None) -> dict:
        """Run build123d code and return the shape without registering it.

        #51: split out of execute_code so the studio can rebuild an
        old version (for its mesh) without replacing the loaded model.
        ``inject`` adds names to the namespace (``vars``, ``variant``,
        ``row``). Builds are serialized: the stdout swap below is
        process-wide, and OCCT is not safe to drive from two threads.

        Returns {"success", "stdout", "error", "shape", "parts"};
        ``parts`` is the list of PartSpec when the code ended with
        ``parts(...)`` (``shape`` is then their Compound), else None.
        """
        result: dict[str, Any] = {
            "success": False,
            "stdout": "",
            "error": None,
            "shape": None,
            "parts": None,
        }
        with _BUILD_LOCK:
            old_stdout, old_stderr = sys.stdout, sys.stderr
            sys.stdout = io.StringIO()
            sys.stderr = io.StringIO()

            namespace: dict[str, Any] = {"__name__": "__main__"}
            extra_stdout = ""
            try:
                exec("from build123d import *", namespace)
                exec("import numpy as np", namespace)

                # v0.2.5: inject partsmith_helpers into namespace.
                # Lazy import: keeps server-boot fast (helpers import is
                # only paid on first build; later calls hit the
                # interpreter's import cache for free).
                try:
                    from .partsmith_helpers import HELPERS as _PARTSMITH_HELPERS
                    namespace.update(_PARTSMITH_HELPERS)
                except ImportError:
                    # Should never happen in a healthy deploy; preserve
                    # legacy behavior (raw build123d only) if it does.
                    pass
                # Studio multi-part: result = parts(body=..., lid=as_part(...)).
                from .assembly import MOTION_HELPERS, as_part, parts
                namespace.update(parts=parts, as_part=as_part, **MOTION_HELPERS)
                if inject:
                    namespace.update(inject)

                exec(code, namespace)

                result["shape"], result["parts"] = self._extract(namespace)
                result["success"] = True
                if result["shape"] is None:
                    extra_stdout = (
                        "\n[Warning: no Shape found. Assign final result to "
                        "'result' variable.]"
                    )
            except Exception as e:
                result["error"] = f"{type(e).__name__}: {e}\n{_user_traceback(e)}"
            finally:
                result["stdout"] = sys.stdout.getvalue() + extra_stdout
                err = sys.stderr.getvalue()
                if err:
                    result["error"] = (err + "\n" + (result["error"] or "")).strip()
                sys.stdout, sys.stderr = old_stdout, old_stderr
        return result

    def execute_code(
        self, code: str, name: str = "default", inject: Optional[dict] = None,
    ) -> dict:
        """
        Run user-supplied build123d code. The code may assign the final
        shape to a variable named `result` (preferred), or any
        Part / Solid / Compound — the last one defined is captured.

        Returns:
            {"success": bool, "stdout": str, "error": str | None,
             "geometry": dict | None}
        """
        # Every caller lands here (REST validates in its schemas, MCP
        # does not), so this is the one check both surfaces share. The
        # name ends up in render and export filenames.
        if not is_valid_name(name):
            return {
                "success": False,
                "stdout": "",
                "error": f"Invalid model name {name!r}: must match {NAME_PATTERN}",
                "geometry": None,
            }

        built = self.build(code, inject=inject)
        result: dict[str, Any] = {
            "success": built["success"],
            "stdout": built["stdout"],
            "error": built["error"],
            "geometry": None,
        }
        shape = built["shape"]
        if shape is not None:
            state = ModelState(name=name, code=code, shape=shape, parts=built["parts"])
            self.models[name] = state
            self.models.move_to_end(name)  # touch -> most-recently-used
            # LRU eviction
            while len(self.models) > MAX_MODELS:
                evicted_name, _ = self.models.popitem(last=False)
                if self.active == evicted_name:
                    self.active = None
            self.active = name
            result["geometry"] = state.to_summary()["geometry"]
        return result

    def _extract(self, namespace: dict) -> tuple[Any, Optional[list]]:
        """(shape, parts): ``result = parts(...)`` (or a dict of name ->
        shape) makes a multi-part design; anything else is one shape."""
        from .assembly import Assembly, combine
        from .assembly import parts as make_parts

        res = namespace.get("result")
        if isinstance(res, dict) and res:
            res = make_parts(res)
        if isinstance(res, Assembly):
            return combine(res.parts), res.parts
        return self._extract_shape(namespace), None

    def _extract_shape(self, namespace: dict) -> Any:
        if "result" in namespace and namespace["result"] is not None:
            return namespace["result"]
        try:
            from build123d import Compound, Part, Shape, Solid
            shape_types = (Part, Solid, Compound, Shape)
        except ImportError:
            return None
        candidates = [
            (k, v) for k, v in namespace.items()
            if not k.startswith("_") and isinstance(v, shape_types)
        ]
        return candidates[-1][1] if candidates else None

    def get(self, name: Optional[str] = None) -> Optional[ModelState]:
        name = name or self.active
        if not name:
            return None
        state = self.models.get(name)
        if state is not None:
            # Touch on access so frequently-used models don't get evicted
            self.models.move_to_end(name)
        return state

    def list_all(self) -> list[dict]:
        return [
            {**state.to_summary(), "active": k == self.active}
            for k, state in self.models.items()
        ]

    def measure(self, name: Optional[str] = None, part: Optional[str] = None) -> dict:
        state = self.get(name)
        if state is None or state.shape is None:
            return {"error": f"No model '{name or 'active'}' found"}
        try:
            shape = state.part_shape(part)
        except ValueError as e:
            return {"error": str(e)}
        try:
            bb = shape.bounding_box()
            out: dict[str, Any] = {
                "bounding_box": {
                    "min": [round(bb.min.X, 3), round(bb.min.Y, 3), round(bb.min.Z, 3)],
                    "max": [round(bb.max.X, 3), round(bb.max.Y, 3), round(bb.max.Z, 3)],
                    "width_mm": round(bb.max.X - bb.min.X, 3),
                    "depth_mm": round(bb.max.Y - bb.min.Y, 3),
                    "height_mm": round(bb.max.Z - bb.min.Z, 3),
                },
                "volume_mm3": round(shape.volume, 3) if hasattr(shape, "volume") else None,
                "surface_area_mm2": (
                    round(shape.area, 3) if hasattr(shape, "area") else None
                ),
            }
            try:
                com = shape.center()
                out["center_of_mass"] = [round(com.X, 3), round(com.Y, 3), round(com.Z, 3)]
            except Exception:
                pass
            try:
                out["face_count"] = len(shape.faces())
                out["edge_count"] = len(shape.edges())
                out["vertex_count"] = len(shape.vertices())
            except Exception:
                pass
            if part:
                out["part"] = part
            elif state.parts:
                out["parts"] = [p.name for p in state.parts]
            return out
        except Exception as e:
            return {"error": str(e)}

    @_one_at_a_time
    def export(
        self,
        name: Optional[str] = None,
        format: str = "stl",
        part: Optional[str] = None,
        as_modeled: bool = False,
        all_parts: bool = False,
    ) -> Path:
        """Write the model (or one ``part`` of it) to the workspace.

        A part is exported standing on the bed in its print orientation
        (``as_modeled=True`` keeps where it sits in the assembly).
        ``all_parts`` (3MF): every part laid flat, side by side, one
        object each, as ``{name}_parts.3mf``.
        """
        state = self.get(name)
        if state is None or state.shape is None:
            raise ValueError(f"No model '{name or 'active'}' available")
        shape = state.shape
        stem = state.name
        if all_parts:
            return write_all_parts(state.parts, state.name, f"{state.name}_parts", format,
                                   self.workspace, part=part, as_modeled=as_modeled)
        if part:
            from .assembly import find_part, print_orient
            spec = find_part(state.parts, part)
            shape = spec.shape if as_modeled else print_orient(spec)[0]
            stem = f"{state.name}_{spec.name}"
        return write_shape(shape, stem, format, self.workspace)


    @_one_at_a_time
    def check_assembly(
        self,
        name: str,
        min_clearance_mm: float = 0.2,
        part_a: Optional[str] = None,
        part_b: Optional[str] = None,
    ) -> dict:
        """Fit between the parts of one loaded multi-part model, as
        assembled (see assembly.check_parts)."""
        from .assembly import check_parts

        state = self.get(name)
        if state is None or state.shape is None:
            raise ValueError(f"No model '{name}' available")
        out = check_parts(state.parts or [], min_clearance_mm, part_a, part_b)
        return {"name": state.name, **out}

    @_one_at_a_time
    def export_plate(
        self,
        names: list[str],
        bed_mm: Optional[list[float]] = None,
        layout: str = "arrange",
        gap_mm: float = 5.0,
    ) -> tuple[Path, dict]:
        """v0.4.0 (#26): several loaded models as one standard 3MF plate.

        ``layout="arrange"`` (default) lays parts out side by side on the
        bed; ``"as_modeled"`` keeps modeled positions as one rigid group.
        See plate_export for details. Raises ValueError if a model is
        missing, names repeat, or the parts can't be placed on the bed.
        Returns (path, placement info).
        """
        from .plate_export import plan_plate, plate_filename, write_3mf

        if not names:
            raise ValueError("names must list at least one model")
        if len(names) > 16:
            raise ValueError("at most 16 models per plate")
        if len(set(names)) != len(names):
            raise ValueError("names must not repeat")
        parts = []
        for n in names:
            state = self.get(n)
            if state is None or state.shape is None:
                raise ValueError(f"No model '{n}' available")
            if Path(state.name).name != state.name:
                raise ValueError(f"Unsafe model name: {state.name!r}")
            parts.append((state.name, state.shape))

        info = plan_plate(parts, bed_mm=bed_mm, layout=layout, gap_mm=gap_mm)
        path = safe_join(self.workspace, plate_filename([n for n, _ in parts]))
        offsets = [p["offset_mm"] for p in info["placements"]]
        write_3mf([(n, s, o) for (n, s), o in zip(parts, offsets)], path)
        return path, info


def write_all_parts(specs, prefix: str, stem: str, format: str, workspace: Path,
                    part: Optional[str] = None, as_modeled: bool = False) -> Path:
    """Every part of a multi-part model in one 3MF, laid flat side by side
    (assembly.side_by_side), as ``{workspace}/{stem}.3mf``."""
    from .assembly import side_by_side

    if part or as_modeled:
        raise ValueError("all_parts exports every part laid flat: leave out part and as_modeled")
    if format != "3mf":
        raise ValueError("all_parts writes one 3MF with an object per part: use format 3mf")
    return write_shape(None, stem, format, workspace, objects=side_by_side(prefix, specs))


def write_shape(shape: Any, stem: str, format: str, workspace: Path,
                objects: Optional[list] = None) -> Path:
    """Write one shape as ``{workspace}/{stem}.{format}`` (stl, step, 3mf);
    for 3MF, ``objects`` [(name, shape, offset)] writes several instead."""
    # Defense-in-depth: even though server.py validates `name` at the
    # request layer, refuse anything that could escape the workspace.
    # The stem comes from validated names, so this is belt+braces.
    safe_name = Path(stem).name  # strips any leading dirs
    if safe_name != stem or not safe_name:
        raise ValueError(f"Unsafe model name: {stem!r}")

    # Final guard: the joined path must stay under workspace
    path = safe_join(workspace, f"{safe_name}.{format}")

    if format == "stl":
        from build123d import export_stl
        export_stl(shape, str(path))
    elif format == "step":
        from build123d import export_step
        export_step(shape, str(path))
    elif format == "3mf":
        # v0.4.0 fix: build123d has no export_3mf, so the old
        # ImportError fallback silently wrote an STL for every 3MF
        # request. Mesher writes a real 3MF.
        from .plate_export import write_3mf
        write_3mf(objects or [(safe_name, shape, (0.0, 0.0, 0.0))], path)
    else:
        raise ValueError(f"Unsupported format: {format}")
    return path
