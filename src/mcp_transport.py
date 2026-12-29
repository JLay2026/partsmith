# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
MCP Streamable-HTTP transport for partsmith.

v0.2.4: design store tools (save/load/list/delete).
v0.2.6 (issue #8): partsmith_render_section.
v0.2.7 (issue #3): partsmith_list_versions, partsmith_diff_designs.
                   save/load/delete tools accept optional version.
v0.3.4 (issue #12): partsmith_render_drawing (dimensioned 2D drawing).
v0.3.5 (issue #18): robust artifact delivery. Every file response now
                   carries sha256 + size_bytes so a client can verify
                   the bytes it materializes (catches silent truncation,
                   e.g. a shell-heredoc write that got cut off), and
                   exports always expose a fetchable url_path fallback,
                   not just files over the inline cap.
v0.3.6 (issue #20): create/modify/load preview is now opt-in
                   (include_preview, default False) and, when requested,
                   downscaled + capped so it can never blow the client's
                   response token budget. Previously every create
                   embedded a full 800x600 iso PNG unconditionally.
v0.4.0: build-volume fit in analyze_printability (bed_fit); save_design
                   warns when the name carries its own version suffix
                   (steers the caller toward same-name auto-versioning).
                   partsmith_check_fit (issue #25): interference +
                   clearance between two models. partsmith_get_design:
                   read saved source (parity with REST GET /design/{name}).
                   partsmith_export_plate (issue #26): several models in
                   one standard 3MF plate, laid out side by side.
v0.7.0 (issue #14): partsmith_review: metrics, issues and a contact
                   sheet, sent as an image the client can show, not as
                   base64 text.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import os
from pathlib import Path
from typing import Optional, Union

import anyio
from mcp.server.fastmcp import FastMCP, Image

from . import __version__
from .cad_host import (
    CADHost,
    CADStopped,
    analyze_printability,
    budgeted,
    check_fit,
    render_2d,
    render_3d,
    render_drawing,
    render_multiview,
    render_section,
    review,
)
from .design_store import DesignStore, versioned_name_warning
from .versions import Versions

INLINE_MAX_BYTES = int(
    os.environ.get("PARTSMITH_INLINE_MAX_BYTES", str(8 * 1024 * 1024))
)

# v0.3.6: opt-in create/modify/load preview. Rendered small and capped
# well below the chat-client response budget so it can never overflow it
# (a full 800x600 iso PNG was ~75-150 KB -> ~25k+ tokens of base64).
PREVIEW_SIZE = (384, 288)
PREVIEW_INLINE_MAX = int(
    os.environ.get("PARTSMITH_PREVIEW_INLINE_MAX", str(48 * 1024))
)

# Extensions that GET /workspace/{filename} will actually serve (the
# server's own allow-list). url_path is only advertised for these; render
# PNGs live in the renders dir, are not persisted to the workspace, and
# must travel inline.
_FETCHABLE_EXTS = frozenset(("stl", "step", "3mf"))

# Guidance attached to every inline payload. Read by the calling agent.
_INTEGRITY_NOTE = (
    "Verify before trusting: decode data_b64 to bytes, then assert "
    "len(bytes) == size_bytes AND sha256(bytes) == sha256. Materialize "
    "with a real binary write (e.g. base64 -d, or Python "
    "open(path,'wb').write(...)). Do NOT paste via a shell heredoc / "
    "echo -- long base64 truncates silently that way. On any mismatch, "
    "call this tool again rather than keeping the partial file."
)


def _file_response(data: bytes, filename: str, content_type: str) -> dict:
    """Build a file-delivery dict for an MCP tool result.

    v0.3.5: always includes ``size_bytes`` + ``sha256`` so the caller can
    verify whatever it writes to disk; always includes ``url_path`` for
    workspace-servable exports (stl/step/3mf) as a transcription-free
    fallback. Small files still inline ``data_b64`` by default for
    back-compat; large files (> INLINE_MAX_BYTES) are url-only.
    """
    size = len(data)
    sha256 = hashlib.sha256(data).hexdigest()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    out: dict = {
        "filename": filename,
        "content_type": content_type,
        "size_bytes": size,
        "sha256": sha256,
        "inline": size <= INLINE_MAX_BYTES,
    }

    # Fetchable fallback for anything the workspace endpoint can serve.
    if ext in _FETCHABLE_EXTS:
        out["url_path"] = f"/workspace/{filename}"

    if out["inline"]:
        out["data_b64"] = base64.b64encode(data).decode("ascii")
        out["integrity_note"] = _INTEGRITY_NOTE
    else:
        note = (
            f"File ({size} bytes) exceeds the {INLINE_MAX_BYTES}-byte "
            "inline cap. "
        )
        if "url_path" in out:
            note += (
                "Fetch it via GET on the partsmith base URL + url_path "
                "(same auth headers as this MCP call), then verify "
                "sha256 + size_bytes."
            )
        else:
            note += (
                "This artifact is not workspace-servable; re-request with "
                "a smaller output or a different format."
            )
        out["note"] = note

    return out


def build_mcp(
    engine: CADHost,
    workspace_dir: Path,
    store: DesignStore,
    versions: Versions,
) -> FastMCP:
    """Build a FastMCP server exposing partsmith tools."""
    mcp = FastMCP("partsmith")

    def tool(fn, **options):
        """Register a tool that runs in a thread, under one time limit.

        FastMCP calls plain functions on the event loop, where one that
        waits for the CAD worker would hold up every other request.
        """

        @budgeted
        def limited(**kwargs):
            try:
                return fn(**kwargs)
            except CADStopped as e:
                return {"error": str(e), "troubleshooting": e.troubleshooting}

        @functools.wraps(fn)
        async def run(**kwargs):
            return await anyio.to_thread.run_sync(functools.partial(limited, **kwargs))

        return mcp.tool(**options)(run)

    def _do_create(
        code: str,
        name: str,
        include_preview: bool = False,
        message: str = "",
        save: Optional[bool] = False,
    ) -> dict:
        result = versions.run(code, name, message=message, via="mcp", save=save)
        if include_preview and result.get("success") and result.get("geometry"):
            state = engine.get(name)
            if state and state.shape:
                try:
                    png = render_3d(state.shape, view="iso", size=PREVIEW_SIZE)
                    if len(png) <= PREVIEW_INLINE_MAX:
                        result["preview_data_b64"] = base64.b64encode(png).decode(
                            "ascii"
                        )
                        result["preview_content_type"] = "image/png"
                        result["preview_size_bytes"] = len(png)
                        result["preview_sha256"] = hashlib.sha256(png).hexdigest()
                    else:
                        result["preview_note"] = (
                            f"Preview ({len(png)} bytes) exceeds the "
                            f"{PREVIEW_INLINE_MAX}-byte inline cap; call "
                            "partsmith_render_3d for a full render."
                        )
                except Exception as e:
                    result["preview_error"] = str(e)
        return result

    def _need_shape(name: str):
        state = engine.get(name)
        if not state or not state.shape:
            return None, {"error": f"No model '{name}' found"}
        return state, None

    @mcp.tool()
    def partsmith_health() -> dict:
        """Liveness check. Returns server status, version, and transport.

        ``worker`` is the CAD process: ``state`` (idle, busy, or not started),
        ``jobs_stopped`` since the server started, and ``last_stop``.
        """
        return {
            "status": "ok",
            "version": __version__,
            "transport": "mcp/streamable-http",
            "worker": engine.status(),
        }

    @tool
    def partsmith_create_model(
        code: str,
        name: str = "default",
        include_preview: bool = False,
        message: str = "",
        save: Optional[bool] = None,
    ) -> dict:
        """Execute build123d Python code and register the resulting shape.

        Execution namespace includes ``from build123d import *``,
        ``import numpy as np``, plus seven partsmith_helpers
        (through_hole, screw_hole, hex_hole, slot, chamfer_edges,
        fillet_top_edges, screw_pattern).

        Models are in-memory only. Use partsmith_save_design to persist
        source code that survives container restart (versioned), or have
        this build kept: with ``save=True``, or for every build when the
        server runs with PARTSMITH_AUTOSAVE=1, a successful build becomes
        the next version of the design ``name`` and the result carries
        ``version``. Pass a one-line ``message`` saying what changed
        ("indent the +X face 2 mm"); partsmith_list_versions with
        ``history=True`` shows it. A build identical to the latest version
        saves nothing, and the scratch name "default" is never saved.

        Naming: pick one stable name per part ("bracket", not
        "bracket_v2") and keep re-using it as you iterate. The design
        store versions automatically; encoding a version in the name
        defeats that and breaks partsmith_diff_designs.

        On failure, ``success`` is false and ``troubleshooting`` gives the
        line, the operation, the likely cause and what to ``try``, in order.
        Follow it before sending code again: a build that was stopped at the
        time or memory limit will stop again unchanged. Any earlier good
        model of the same name is still loaded.

        Args:
            code: build123d source. Assign the final shape to ``result``.
            name: Model identifier (default "default").
            include_preview: When True, embed a small inline iso PNG
                (preview_data_b64 + preview_sha256/size_bytes), capped so
                it can't overflow the response. Default False -- keeps the
                response light; call partsmith_render_3d when you actually
                want to see the model.
            message: What this build changed, one line (for its version).
            save: Keep this build as a version; default PARTSMITH_AUTOSAVE.
        """
        return _do_create(
            code, name, include_preview=include_preview, message=message, save=save,
        )

    @tool
    def partsmith_modify_model(
        code: str,
        name: str = "default",
        include_preview: bool = False,
        message: str = "",
        save: Optional[bool] = None,
    ) -> dict:
        """Re-execute build123d code under an existing model name.

        See partsmith_create_model for ``include_preview`` (default
        False; opt in for a small inline preview), ``message`` and
        ``save``. When builds are kept as versions, always pass a
        one-line ``message`` saying what changed.
        """
        return _do_create(
            code, name, include_preview=include_preview, message=message, save=save,
        )

    @tool
    def partsmith_list_models() -> dict:
        """List all currently-loaded models with summary geometry."""
        return {"models": engine.list_all()}

    @tool
    def partsmith_measure_model(name: str = "default") -> dict:
        """Return bounding box, volume, surface area, and topology counts."""
        return engine.measure(name)

    @tool
    def partsmith_render_3d(name: str = "default", view: str = "iso") -> dict:
        """Render a 3D shaded view of a loaded model.

        Args:
            name: Model identifier (default "default").
            view: One of front, back, left, right, top, bottom, iso,
                  iso_back. Defaults to iso.
        """
        state, err = _need_shape(name)
        if err:
            return err
        png = render_3d(state.shape, view=view)
        return _file_response(png, f"{name}_3d_{view}.png", "image/png")

    @tool
    def partsmith_render_2d(
        name: str = "default",
        view: str = "front",
        with_dimensions: bool = True,
    ) -> dict:
        """Render a 2D orthographic projection of a loaded model."""
        state, err = _need_shape(name)
        if err:
            return err
        png = render_2d(state.shape, view=view, with_dimensions=with_dimensions)
        return _file_response(png, f"{name}_2d_{view}.png", "image/png")

    @tool
    def partsmith_render_multiview(name: str = "default") -> dict:
        """Render a 2x2 composite -- front + right + top + iso shaded."""
        state, err = _need_shape(name)
        if err:
            return err
        png = render_multiview(state.shape)
        return _file_response(png, f"{name}_multiview.png", "image/png")

    @tool
    def partsmith_render_section(
        name: str = "default",
        plane: str = "YZ",
        at: float = 0.0,
        with_dimensions: bool = True,
    ) -> dict:
        """Render a 2D cross-section through a loaded model.

        Use this to see INSIDE a design -- internal cavities, wall
        thickness, snap-fit clearances. Plane conventions:
            "XY" - horizontal slice (normal Z), at = Z-coord.
            "XZ" - front-view vertical slice (normal Y), at = Y-coord.
            "YZ" - right-view vertical slice (normal X), at = X-coord.
                   DEFAULT, through origin.

        Pair with partsmith_measure_model to pick `at` values from bbox.
        """
        state, err = _need_shape(name)
        if err:
            return err
        try:
            png = render_section(
                state.shape, plane=plane, at=at,
                with_dimensions=with_dimensions,
            )
        except ValueError as e:
            return {"error": str(e)}
        at_label = f"{at:.2f}".replace(".", "p").replace("-", "neg")
        return _file_response(
            png, f"{name}_section_{plane}_{at_label}.png", "image/png",
        )

    @tool
    def partsmith_render_drawing(
        name: str = "default",
        view: str = "front",
        part_name: str = "",
    ) -> dict:
        """Render an engineering-style dimensioned 2D drawing.

        Unlike partsmith_render_2d (which overlays a plain W/H text box),
        this draws proper overall dimension lines -- extension lines,
        double-headed arrows, and the measured width/height centered on
        each -- plus a title block. Use it to confirm a part's real size
        before slicing ("is this bracket actually 50 mm wide?").

        Args:
            name: Model identifier (default "default").
            view: One of front, back, left, right, top, bottom.
                  Default "front".
            part_name: Title-block part name. Defaults to the model name.

        Overall width + height only in v0.3.4. Feature callouts (hole
        diameters, center-to-center spacing) are a planned follow-up.
        """
        state, err = _need_shape(name)
        if err:
            return err
        png = render_drawing(
            state.shape, view=view, part_name=(part_name or name),
        )
        return _file_response(png, f"{name}_drawing_{view}.png", "image/png")

    @tool
    def partsmith_export(name: str = "default", format: str = "stl") -> dict:
        """Export a loaded model to STL, STEP, or 3MF.

        Returns a file-delivery dict (v0.3.5):
            filename, content_type, size_bytes, sha256, inline,
            url_path (for stl/step/3mf), and data_b64 when inline.

        IMPORTANT -- materialize safely: decode ``data_b64`` to bytes and
        verify ``len == size_bytes`` and ``sha256`` matches before
        trusting the file. Write the bytes with a real binary write
        (``base64 -d``, or Python ``open(p,'wb').write(...)``). Do NOT
        paste base64 through a shell heredoc / echo -- it truncates
        silently for non-trivial files. If verification fails, just call
        partsmith_export again (the server is the source of truth; never
        keep a partial file). For larger exports, fetch ``url_path`` over
        HTTP instead of transcribing inline.
        """
        if format not in ("stl", "step", "3mf"):
            return {
                "error": f"Unsupported format '{format}'. Use stl, step, or 3mf."
            }
        try:
            path = engine.export(name, format)
        except (ValueError, RuntimeError) as e:
            return {"error": str(e)}
        except OSError as e:
            return {
                "error": (
                    f"Export write failed: {e}. Check that {workspace_dir} "
                    "is writable by uid 1000."
                )
            }
        try:
            data = path.read_bytes()
        except OSError as e:
            return {"error": f"Export read-back failed: {e}"}
        content_type = {
            "stl": "model/stl",
            "step": "application/STEP",
            "3mf": "model/3mf",
        }[format]
        return _file_response(data, path.name, content_type)

    @tool
    def partsmith_export_plate(
        names: list[str],
        layout: str = "arrange",
        gap_mm: float = 5.0,
        bed_mm: Optional[list[float]] = None,
    ) -> dict:
        """v0.4.0: export several loaded models as ONE standard 3MF plate.

        Each model becomes a separate, named object -- the slicer
        (Bambu Studio, OrcaSlicer, ...) imports them as separate parts on
        one plate, and you assign filaments there. No slicer-specific
        settings are written.

        layout:
            "arrange" (default): lay parts out side by side for printing
                -- each dropped to the bed, placed left to right in the
                order given with ``gap_mm`` between them, wrapping to new
                rows; the layout is centered on the bed. Nothing is
                rotated. Use this for mating parts too: they're usually
                modeled in assembly positions, which is where they can't
                be printed (check their fit with partsmith_check_fit).
            "as_modeled": keep modeled positions as one rigid group
                centered on the bed; rejected if any parts overlap.

        Errors (instead of writing a file) if a part or the layout doesn't
        fit the bed -- split the parts across more than one call.

        Returns the file-delivery dict (same contract as partsmith_export:
        verify sha256 + size_bytes; url_path fallback) plus ``plate``:
        layout, bed_mm, layout_size_mm, placements [{name, offset_mm,
        bbox_min_mm, bbox_max_mm}].

        Args:
            names: Loaded models to place, 1-16, in layout order.
            layout: "arrange" (default) or "as_modeled".
            gap_mm: Spacing between arranged parts (default 5).
            bed_mm: [x, y, z] override; default PARTSMITH_BED_MM or X1C.
        """
        if bed_mm is not None and (
            len(bed_mm) != 3 or any(b <= 0 for b in bed_mm)
        ):
            return {"error": "bed_mm must be [x, y, z] in mm, each > 0"}
        try:
            path, info = engine.export_plate(
                names, bed_mm=bed_mm, layout=layout, gap_mm=gap_mm,
            )
        except ValueError as e:
            return {"error": str(e)}
        except OSError as e:
            return {
                "error": (
                    f"Export write failed: {e}. Check that {workspace_dir} "
                    "is writable by uid 1000."
                )
            }
        try:
            data = path.read_bytes()
        except OSError as e:
            return {"error": f"Export read-back failed: {e}"}
        out = _file_response(data, path.name, "model/3mf")
        out["plate"] = info
        return out

    @tool
    def partsmith_analyze_printability(
        name: str = "default",
        min_wall_thickness_mm: float = 0.8,
        bed_mm: Optional[list[float]] = None,
    ) -> dict:
        """Run a trimesh-based printability check on a loaded model.

        Checks: watertight, closed volume, degenerate faces, smallest
        bounding-box dimension vs ``min_wall_thickness_mm`` (a whole-
        part thinness check, NOT local wall thickness), and -- v0.4.0 --
        build-volume fit.

        ``bed_fit`` in the result reports ``fits_as_oriented``,
        ``fits_any_orientation`` (90-degree axis swaps), the
        ``best_orientation`` dims, and per-axis ``overage_mm``. Run this
        before exporting anything near the bed size; a part that fits in
        no orientation is an ``issues`` entry and ``printable`` is False.

        Args:
            name: Model identifier (default "default").
            min_wall_thickness_mm: Threshold for the thinness check.
            bed_mm: [x, y, z] build volume override. Default comes from
                ``PARTSMITH_BED_MM`` (server env) or the Bambu X1C
                256 x 256 x 256.
        """
        state, err = _need_shape(name)
        if err:
            return err
        if bed_mm is not None and (
            len(bed_mm) != 3 or any(b <= 0 for b in bed_mm)
        ):
            return {"error": "bed_mm must be [x, y, z] in mm, each > 0"}
        return analyze_printability(
            state.shape,
            min_wall_thickness_mm=min_wall_thickness_mm,
            bed_mm=bed_mm,
        )

    @functools.partial(tool, structured_output=False)
    def partsmith_review(
        name: str = "default",
        bodies: int = 1,
        min_wall_thickness_mm: float = 0.8,
        bed_mm: Optional[list[float]] = None,
    ):
        """Review a loaded model in one call. Use it after each change.

        Returns the numbers as JSON, then one picture: six faces, an
        isometric view, and that view cut open at mid X, Y and Z, where
        solid material is orange. The picture is for looking at; for a PNG
        file use the render tools.

        Read ``issues`` first; ``ok`` is true when there are none. They
        cover everything partsmith_analyze_printability checks, and parts
        that came out as more or fewer separate bodies than intended (a
        union that didn't join). ``sealed_cavities`` counts closed voids.
        Local wall thickness is not measured: look at the cuts, or use
        partsmith_render_section.

        Args:
            name: Model identifier (default "default").
            bodies: Separate pieces the model is meant to have (default 1).
            min_wall_thickness_mm: Threshold for the whole-part thinness
                check.
            bed_mm: [x, y, z] build volume override, as in
                partsmith_analyze_printability.
        """
        state, err = _need_shape(name)
        if err:
            return err
        if bed_mm is not None and (
            len(bed_mm) != 3 or any(b <= 0 for b in bed_mm)
        ):
            return {"error": "bed_mm must be [x, y, z] in mm, each > 0"}
        report, png = review(
            state.shape, title=name, bodies=bodies,
            min_wall_thickness_mm=min_wall_thickness_mm, bed_mm=bed_mm,
        )
        return [report, Image(data=png, format="png")]

    @tool
    def partsmith_check_fit(
        name_a: str,
        name_b: str,
        min_clearance_mm: float = 0.2,
        offset_b: Optional[list[float]] = None,
    ) -> dict:
        """v0.4.0: check whether two loaded models collide or have room.

        Use this on mating parts before printing either one -- a hole
        that must land on a boss, a peg in a socket, a retainer on a
        post. Parts are compared in the coordinates they were modeled
        in, so parts designed in one shared assembly frame need nothing
        else. For a part modeled at the origin, pass ``offset_b`` to
        translate model b into place first (translation only).

        Returns:
            interferes, interference_volume_mm3, interference_bbox
                (where the overlap is), min_distance_mm, closest_points
                {a, b}, contact (touching, no overlap), ok, issues.
            ``ok`` means no overlap AND min_distance_mm >=
            min_clearance_mm. Use ~0.2 mm for slip fits on FDM parts,
            0 to only forbid overlap.

        Args:
            name_a: First model (must be loaded).
            name_b: Second model (must be loaded).
            min_clearance_mm: Required gap in mm (>= 0). Default 0.2.
            offset_b: Optional [x, y, z] mm translation applied to b.
        """
        state_a, err = _need_shape(name_a)
        if err:
            return err
        state_b, err = _need_shape(name_b)
        if err:
            return err
        if min_clearance_mm < 0:
            return {"error": "min_clearance_mm must be >= 0"}
        if offset_b is not None and len(offset_b) != 3:
            return {"error": "offset_b must be [x, y, z] in mm"}
        out = check_fit(
            state_a.shape, state_b.shape,
            min_clearance_mm=min_clearance_mm, offset_b=offset_b,
        )
        return {"name_a": name_a, "name_b": name_b, **out}

    # -- v0.2.4 + v0.2.7: design store tools ----------------

    @tool
    def partsmith_get_design(
        name: str,
        version: Optional[int] = None,
    ) -> dict:
        """v0.4.0: read a saved design's source code + metadata.

        Does NOT execute it (use partsmith_load_design for that). Use
        this to see or reuse the build123d source of an earlier design.
        Parity with REST ``GET /design/{name}``.

        Args:
            name: Design identifier.
            version: Specific version, or None (default) for latest.

        Returns:
            code (str), metadata (dict including version).
        """
        try:
            code, metadata = store.load(name, version=version)
        except FileNotFoundError:
            return {"error": f"Design not found: {name}"}
        except ValueError as e:
            return {"error": f"Invalid name or version: {e}"}
        return {"code": code, "metadata": metadata.to_dict()}

    @tool
    def partsmith_save_design(
        name: str,
        code: str,
        description: str = "",
        version: Union[int, str] = "auto",
        message: str = "",
    ) -> dict:
        """Save a design version to disk.

        v0.2.7: designs are now versioned. The file layout is
        ``{workspace}/designs/{name}/v1.py``, ``v2.py``, ``v3.py``, etc.
        plus matching ``.json`` sidecars.

        USE ONE NAME PER PART AND RE-SAVE IT. Iterating "bracket" ->
        "bracket" -> "bracket" yields v1, v2, v3 and unlocks
        partsmith_diff_designs / partsmith_list_versions. Iterating
        "bracket_v1" -> "bracket_v2" -> "bracket_v3" creates three
        unrelated designs each stuck at version 1 and nothing can be
        diffed. v0.4.0: a name with a version suffix still saves, but
        the response carries a ``warning`` naming the base you should
        have used.

        Args:
            name: Design identifier (NAME_PATTERN-validated).
            code: build123d Python source. Stored verbatim.
            description: Optional free-form description (max 500 chars).
            version: "auto" (default) appends the next unused version;
                an int targets that specific version, overwriting any
                existing content at that slot. Use "auto" for normal
                iteration; use an explicit int only to fix a previously
                bad version in place.
            message: One line on what changed in this version.

        Side effect: also executes the code as a model under ``name`` so
        the result is immediately available for render / measure /
        export. If execution fails the save still succeeds (source is
        the source of truth; user can fix and re-save).

        Returns:
            saved (bool), execution (dict with success/error/geometry),
            metadata (dict including version, created_at, last_modified).
        """
        geometry = None
        execution_result = engine.execute_code(code, name)
        if execution_result.get("success") and execution_result.get("geometry"):
            geometry = execution_result["geometry"]

        try:
            metadata = versions.save(
                name, code, description=description, geometry=geometry,
                version=version, message=message, via="mcp",
            )
        except ValueError as e:
            return {"error": f"Invalid name or version: {e}"}
        except OSError as e:
            return {
                "error": (
                    f"Save failed: {e}. Check that {store.designs_dir} is "
                    "writable by uid 1000 (the container user)."
                )
            }

        out = {
            "saved": True,
            "execution": {
                "success": execution_result.get("success", False),
                "error": execution_result.get("error"),
                "geometry": execution_result.get("geometry"),
            },
            "metadata": metadata.to_dict(),
        }
        if "troubleshooting" in execution_result:
            out["execution"]["troubleshooting"] = execution_result["troubleshooting"]
        warning = versioned_name_warning(store, name)
        if warning:
            out["warning"] = warning
        return out

    @tool
    def partsmith_load_design(
        name: str,
        version: Optional[int] = None,
        include_preview: bool = False,
    ) -> dict:
        """Load a saved design from disk and execute it as a model.

        v0.2.7: optional version (default = latest). Pre-v0.2.7 designs
        in the legacy flat layout are exposed as version 1
        transparently.

        Args:
            name: Design identifier (must exist in the design store).
            version: Specific version int, or None (default) for latest.
            include_preview: When True, embed a small inline iso PNG
                (default False; see partsmith_create_model).

        Returns same shape as partsmith_create_model plus:
            loaded_from: "design_store"
            design_metadata: persisted metadata (includes version)
        """
        try:
            code, metadata = store.load(name, version=version)
        except FileNotFoundError:
            return {"error": f"Design not found: {name}"}
        except ValueError as e:
            return {"error": f"Invalid name or version: {e}"}

        result = _do_create(code, name, include_preview=include_preview)
        result["loaded_from"] = "design_store"
        result["design_metadata"] = metadata.to_dict()
        return result

    @tool
    def partsmith_list_designs() -> dict:
        """List all saved designs (latest version of each).

        Returns one entry per design name. Use partsmith_list_versions
        to see all versions of a specific design.
        """
        return {"designs": [m.to_dict() for m in store.list_all()]}

    @tool
    def partsmith_list_versions(name: str, history: bool = False) -> dict:
        """v0.2.7: list version numbers for a saved design.

        Args:
            name: Design identifier.
            history: Also return every version's metadata. Ask for it
                before a diff, or when picking a version to roll back
                to; leave it off to find the latest number.

        Returns:
            name, versions (list[int], sorted ascending).
            Empty list if the design has no saved versions.
            With history: history (list, oldest first), each version's
            message, via (mcp / rest), parent, created_at, geometry.
        """
        try:
            numbers = store.list_versions(name)
        except ValueError as e:
            return {"error": f"Invalid name: {e}"}
        out = {"name": name, "versions": numbers}
        if history:
            out["history"] = versions.history(name)
        return out

    @tool
    def partsmith_diff_designs(
        name: str,
        v1: int,
        v2: int,
    ) -> dict:
        """v0.2.7: diff two versions of a saved design.

        Compares v1 (older) to v2 (newer) and returns:
            source_diff: unified diff text (3 lines of context)
            volume_delta_mm3: v2 volume - v1 volume (or null)
            surface_area_delta_mm2: v2 - v1 (or null)
            bbox_size_delta_mm: [dx, dy, dz] (v2 - v1) or null
            face_count_delta / edge_count_delta / vertex_count_delta:
                B-rep topology deltas (v0.3.3; null if not captured)
            v1_metadata, v2_metadata: full metadata dicts

        Negative deltas mean v2 is smaller/lighter than v1.

        Use partsmith_list_versions(name) first to see available
        version numbers. Both v1 and v2 must already exist.

        Args:
            name: Design identifier.
            v1: From-version (older), positive int.
            v2: To-version (newer), positive int.
        """
        try:
            return store.diff(name, v1=v1, v2=v2)
        except FileNotFoundError as e:
            return {"error": str(e)}
        except ValueError as e:
            return {"error": str(e)}

    @tool
    def partsmith_delete_design(
        name: str,
        version: Optional[int] = None,
    ) -> dict:
        """Delete a saved design version(s) from disk.

        v0.2.7: optional version param.
            version=None (default): delete ALL versions (and the
                design directory).
            version=int: delete just that version (leaves others
                intact).

        Does NOT remove any in-memory model with the same name; that
        survives until the next partsmith_create_model call overwrites
        it, container restart, or LRU eviction.

        Args:
            name: Design identifier.
            version: Specific version to delete, or None for all.

        Returns:
            deleted (bool): True if anything was removed.
            name (str): echoed back.
            version: echoed back (None means all).
        """
        try:
            deleted = store.delete(name, version=version)
        except ValueError as e:
            return {"error": f"Invalid name or version: {e}"}
        except OSError as e:
            return {"error": f"Delete failed: {e}"}
        return {"deleted": deleted, "name": name, "version": version}

    return mcp
