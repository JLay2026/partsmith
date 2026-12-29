# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Headless renderer.

3D views and the multiview come from ``raster.py``, a depth-buffer
renderer in NumPy (issue #14). Flat views, sections and drawings are
matplotlib plots, and matplotlib's Agg backend writes every PNG. No Xvfb,
no VTK, no OSMesa — works in any vanilla container.

v0.2.6 (issue #8): adds render_section() — 2D cross-section through a
shape on the XY/XZ/YZ planes at a given offset. Highest-leverage move
for the iterate-by-AI-chat workflow: see inside designs without leaving
the chat.

v0.3.3 (issue #13): render_section() now fills the cut material so
solid vs. void reads at a glance. Fill is best-effort — any failure
falls back to the v0.2.6 outline-only render rather than erroring.

v0.3.4 (issue #12): adds render_drawing() — an engineering-style 2D
drawing with overall width/height dimension lines (extension lines +
arrowheads + measured values) and a title block. Answers "is this
bracket actually 50 mm wide?" from the render, before slicing. The
simple W/H text overlay on render_2d stays as-is.
"""

from __future__ import annotations

import io
from datetime import date
from typing import Any, Optional

import matplotlib

matplotlib.use("Agg")  # noqa: E402 — must precede pyplot import

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import trimesh  # noqa: E402
from matplotlib.collections import PolyCollection  # noqa: E402

from . import raster  # noqa: E402
from .meshing import to_trimesh  # noqa: E402

# View name -> (elev, azim), in degrees
VIEW_ANGLES_3D = {
    "front":    (0, -90),
    "back":     (0,  90),
    "left":     (0, 180),
    "right":    (0,   0),
    "top":      (90, -90),
    "bottom":   (-90, -90),
    "iso":      (30, -60),
    "iso_back": (30, 120),
}

# 2D orthographic projections: which two axes to keep, optional mirror
VIEW_PROJECTIONS_2D = {
    "front":  ((0, 2), (+1, +1), "X (mm)", "Z (mm)"),
    "back":   ((0, 2), (-1, +1), "X (mm)", "Z (mm)"),
    "right":  ((1, 2), (+1, +1), "Y (mm)", "Z (mm)"),
    "left":   ((1, 2), (-1, +1), "Y (mm)", "Z (mm)"),
    "top":    ((0, 1), (+1, +1), "X (mm)", "Y (mm)"),
    "bottom": ((0, 1), (+1, -1), "X (mm)", "Y (mm)"),
}

# v0.2.6: cross-section plane definitions. For each plane:
#   normal: unit vector perpendicular to the slice
#   axis_idx: index into a 3D point (X=0, Y=1, Z=2) corresponding to the
#             normal axis -- used to position the slice at `at` mm along it
#   plot_axes: (x_idx, y_idx) of the remaining axes to project for the
#              2D plot. Order matters: x_idx is plotted on horizontal,
#              y_idx on vertical.
#   xlabel, ylabel: axis labels for the 2D plot
#   normal_name: human label for the axis perpendicular to the slice
SECTION_PLANES = {
    "XY": ([0.0, 0.0, 1.0], 2, (0, 1), "X (mm)", "Y (mm)", "Z"),
    "XZ": ([0.0, 1.0, 0.0], 1, (0, 2), "X (mm)", "Z (mm)", "Y"),
    "YZ": ([1.0, 0.0, 0.0], 0, (1, 2), "Y (mm)", "Z (mm)", "X"),
}

# Flat views: muted blue-grey body, dark edges
DEFAULT_BASE_COLOR = "#9bb0c9"
DEFAULT_EDGE_COLOR = "#3a4a5e"
# Fill color for cut material in cross-sections (v0.3.3). Warmer than
# the body so a section reads as "this is the cut face" at a glance.
# Matches the logo's ember for light grounds (assets/icon-flat.svg).
DEFAULT_SECTION_FILL = "#e0702f"
# Dimension annotation color for engineering drawings (v0.3.4).
DEFAULT_DIM_COLOR = "#1a1a1a"
# X, Y, Z in the axes marker of 3D views.
AXIS_COLORS = ("#c0392b", "#2e8b57", "#2b6cb0")


def _fig_to_png(fig, tight: bool = True) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight" if tight else None, dpi=100)
    plt.close(fig)
    return buf.getvalue()


def _paint(fig, mesh: trimesh.Trimesh, view: str, box, scale=None, cut=None) -> None:
    """Draw ``view`` into ``box`` (left, bottom, width, height in pixels)."""
    left, bottom, width, height = box
    img = raster.render(
        mesh.vertices, mesh.faces, *VIEW_ANGLES_3D[view], (width, height),
        scale=scale, closed=bool(mesh.is_volume), cut=cut,
    )
    fig.figimage(img[::-1], left, bottom, origin="lower")


def _draw_axes_marker(fig, view: str, x: float, y: float, length: float) -> None:
    """Small X/Y/Z arrows, from pixel (x, y), showing which way is which."""
    cam = raster.camera(*VIEW_ANGLES_3D[view])
    for name, color, (dx, dy) in zip("XYZ", AXIS_COLORS, cam[:2].T * length):
        if np.hypot(dx, dy) < 0.2 * length:
            continue  # points at the viewer
        w, h = fig.bbox.size
        fig.add_artist(plt.Line2D([x / w, (x + dx) / w], [y / h, (y + dy) / h],
                                  color=color, linewidth=1.6))
        fig.text((x + 1.35 * dx) / w, (y + 1.35 * dy) / h, name,
                 color=color, fontsize=8, ha="center", va="center")


def render_3d(shape: Any, view: str = "iso", size: tuple[int, int] = (800, 600)) -> bytes:
    """Render a 3D view of a build123d Shape. Returns PNG bytes."""
    mesh = to_trimesh(shape)
    view = view if view in VIEW_ANGLES_3D else "iso"
    w, h = size
    caption = 28

    fig = plt.figure(figsize=(w / 100, h / 100), dpi=100)
    _paint(fig, mesh, view, (0, 0, w, h - caption))
    dx, dy, dz = np.ptp(mesh.vertices, axis=0)
    fig.text(0.5, 1 - caption / 2 / h,
             f"{view.upper()} view    X {dx:.1f}  Y {dy:.1f}  Z {dz:.1f} mm",
             ha="center", va="center", fontsize=9)
    _draw_axes_marker(fig, view, 34, 34, 22)
    return _fig_to_png(fig, tight=False)


def _add_size_label(ax, points: np.ndarray) -> None:
    """Write the W/H of ``points``, an (N, 2) array in mm, in the corner.

    Measured from the geometry. The axis limits include a margin.
    """
    width, height = np.ptp(points, axis=0)
    ax.text(
        0.02, 0.98,
        f"W: {width:.2f} mm\nH: {height:.2f} mm",
        transform=ax.transAxes,
        va="top", ha="left",
        bbox=dict(boxstyle="round", facecolor="white", alpha=0.8),
    )


def render_2d(
    shape: Any,
    view: str = "front",
    size: tuple[int, int] = (800, 600),
    with_dimensions: bool = True,
) -> bytes:
    """Render a 2D orthographic view. Returns PNG bytes."""
    mesh = to_trimesh(shape)
    axes, mirror, xlabel, ylabel = VIEW_PROJECTIONS_2D.get(
        view, VIEW_PROJECTIONS_2D["front"]
    )

    verts2d = mesh.vertices[:, list(axes)] * np.array(mirror)

    fig, ax = plt.subplots(figsize=(size[0] / 100, size[1] / 100), dpi=100)

    tris = verts2d[mesh.faces]
    pc = PolyCollection(
        tris,
        alpha=0.35,
        facecolor=DEFAULT_BASE_COLOR,
        edgecolor=DEFAULT_EDGE_COLOR,
        linewidth=0.3,
    )
    ax.add_collection(pc)

    ax.set_aspect("equal", adjustable="datalim")
    ax.autoscale_view()
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(f"{view.upper()} view")
    ax.grid(True, alpha=0.3, linestyle="--")

    if with_dimensions:
        _add_size_label(ax, verts2d)

    return _fig_to_png(fig)


def render_multiview(shape: Any, size: tuple[int, int] = (1200, 900)) -> bytes:
    """Composite: front + right + top at one scale, + iso. Returns PNG bytes."""
    mesh = to_trimesh(shape)
    dx, dy, dz = np.ptp(mesh.vertices, axis=0)
    w, h = size[0] // 2, size[1] // 2
    caption = 26
    pane = (w, h - caption)
    scale = min(
        raster.fit_scale(mesh.vertices, *VIEW_ANGLES_3D[v], pane)
        for v in ("front", "right", "top")
    )

    fig = plt.figure(figsize=(size[0] / 100, size[1] / 100), dpi=100)
    for view, text, left, bottom, px in (
        ("front", f"Front    X {dx:.1f}  Z {dz:.1f} mm", 0, h, scale),
        ("right", f"Right    Y {dy:.1f}  Z {dz:.1f} mm", w, h, scale),
        ("top", f"Top    X {dx:.1f}  Y {dy:.1f} mm", 0, 0, scale),
        ("iso", "Iso", w, 0, None),
    ):
        _paint(fig, mesh, view, (left, bottom, *pane), px)
        fig.text((left + w / 2) / size[0], (bottom + h - caption / 2) / size[1], text,
                 ha="center", va="center", fontsize=9)
        _draw_axes_marker(fig, view, left + 30, bottom + 30, 18)
    return _fig_to_png(fig, tight=False)


def contact_sheet(mesh: trimesh.Trimesh, title: str = "") -> bytes:
    """Six faces, iso, and iso cut open at mid X, Y and Z, in one PNG.

    The faces share one scale, and so do the iso views, so two versions of a
    part can be compared pane by pane.
    """
    (x0, y0, z0), (dx, dy, dz) = mesh.vertices.min(axis=0), np.ptp(mesh.vertices, axis=0)
    w, h, caption, header = 310, 290, 22, 26
    pane = (w, h - caption)
    faces = ("front", "back", "left", "right", "top", "bottom")
    scale = min(raster.fit_scale(mesh.vertices, *VIEW_ANGLES_3D[v], pane) for v in faces)
    cuts = [(axis, start + span / 2) for axis, (start, span)
            in enumerate(((x0, dx), (y0, dy), (z0, dz)))]
    panes = [(v, v.capitalize(), scale, None) for v in faces] + [("iso", "Iso", None, None)] + [
        ("iso", f"Cut at {'XYZ'[axis]} = {at:.1f}", None, (axis, at)) for axis, at in cuts
    ]

    width, height = 5 * w, 2 * h + header
    fig = plt.figure(figsize=(width / 100, height / 100), dpi=100)
    fig.text(0.5, 1 - header / 2 / height, f"{title}    X {dx:.1f}  Y {dy:.1f}  Z {dz:.1f} mm",
             ha="center", va="center", fontsize=10, weight="bold")
    for i, (view, text, px, cut) in enumerate(panes):
        left, bottom = i % 5 * w, (1 - i // 5) * h
        _paint(fig, mesh, view, (left, bottom, *pane), px, cut)
        fig.text((left + w / 2) / width, (bottom + h - caption / 2) / height, text,
                 ha="center", va="center", fontsize=9)
        _draw_axes_marker(fig, view, left + 24, bottom + 22, 14)
    return _fig_to_png(fig, tight=False)


def _fill_section(ax, section_path3d, plot_axes) -> bool:
    """Fill the interior of a cross-section (v0.3.3, issue #13).

    Builds a compound matplotlib Path from the section's discrete closed
    loops, projected to 2D via ``plot_axes``, and adds a translucent
    PathPatch so cut material reads as solid. Inner loops (holes, e.g. a
    tube's bore) come back as separate loops; the translucent fill keeps
    them legible even if winding doesn't perfectly cut them, and the
    crisp outline drawn on top always marks the true boundary.

    Best-effort: returns True if a fill patch was added, False if there
    was nothing fillable. Any exception is left to the caller's
    try/except so a fill failure degrades to outline-only.
    """
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MplPath

    loops = getattr(section_path3d, "discrete", None)
    if not loops:
        return False

    verts: list = []
    codes: list = []
    for loop in loops:
        pts = np.asarray(loop, dtype=float)
        if pts.ndim != 2 or pts.shape[0] < 3:
            continue
        loop2d = pts[:, list(plot_axes)]
        verts.append(loop2d[0])
        codes.append(MplPath.MOVETO)
        for p in loop2d[1:]:
            verts.append(p)
            codes.append(MplPath.LINETO)
        verts.append(loop2d[0])
        codes.append(MplPath.CLOSEPOLY)

    if not verts:
        return False

    compound = MplPath(np.asarray(verts), codes)
    ax.add_patch(
        PathPatch(
            compound,
            facecolor=DEFAULT_SECTION_FILL,
            edgecolor="none",
            alpha=0.45,
        )
    )
    return True


def render_section(
    shape: Any,
    plane: str = "YZ",
    at: float = 0.0,
    size: tuple[int, int] = (800, 600),
    with_dimensions: bool = True,
) -> bytes:
    """Render a 2D cross-section through a build123d Shape.

    Slices the mesh on the chosen plane at offset ``at`` and renders the
    resulting cut as a 2D PNG. Use to see inside designs without
    exporting STL + opening in a slicer — verify wall thickness,
    internal cavities, snap-fit clearances, screw-hole bottoms, ribs.

    Args:
        shape: build123d Shape / Part / Solid / Compound to section.
        plane: One of "XY" (horizontal slice, normal Z), "XZ" (vertical
            slice, normal Y), or "YZ" (vertical slice, normal X).
            Default "YZ" = right-side cross-section.
        at: Offset along the normal axis (mm). Default 0.0 = through
            origin. Use the geometry's bbox to pick interior values.
        size: Output PNG (width, height) in pixels.
        with_dimensions: Overlay W/H callout in the upper-left.

    Returns:
        PNG bytes.

    Raises:
        ValueError: If ``plane`` is not one of "XY"/"XZ"/"YZ".

    Notes:
        - If the plane doesn't intersect the geometry, returns a
          placeholder PNG with the bbox extent so the caller can pick
          a valid ``at``. Does not raise.
        - v0.3.3: the cut material is filled (translucent) so solid vs.
          void reads at a glance; the section outline is drawn on top.
          Holes (e.g. a tube bore) are marked by their outline and read
          as lighter regions. Fill is best-effort — if it fails the
          render degrades to outline-only (v0.2.6 behavior) rather than
          erroring.
    """
    if plane not in SECTION_PLANES:
        raise ValueError(
            f"plane must be 'XY', 'XZ', or 'YZ', got {plane!r}"
        )

    normal, axis_idx, plot_axes, xlabel, ylabel, normal_name = SECTION_PLANES[plane]
    mesh = to_trimesh(shape)

    plane_origin = [0.0, 0.0, 0.0]
    plane_origin[axis_idx] = float(at)

    fig, ax = plt.subplots(figsize=(size[0] / 100, size[1] / 100), dpi=100)

    # Compute the cross-section using trimesh's mesh-plane intersection.
    # Returns a Path3D (or None if the plane doesn't cut the mesh).
    section_path3d = mesh.section(
        plane_origin=plane_origin,
        plane_normal=normal,
    )

    if section_path3d is None:
        # No intersection — give a helpful placeholder rather than 500.
        # The caller (LLM) can re-run with a valid `at` from the bbox.
        bbox = mesh.bounds
        axis_min = bbox[0, axis_idx]
        axis_max = bbox[1, axis_idx]
        ax.text(
            0.5, 0.5,
            (
                f"No intersection at {normal_name}={at:.2f} mm.\n"
                f"Geometry spans {normal_name}={axis_min:.2f} to "
                f"{axis_max:.2f} mm.\nPick `at` within that range."
            ),
            transform=ax.transAxes,
            ha="center", va="center",
            fontsize=11,
            bbox=dict(boxstyle="round", facecolor="lightyellow", alpha=0.9),
        )
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(
            f"{plane} cross-section at {normal_name}={at:.2f} mm "
            f"(no intersection)"
        )
        return _fig_to_png(fig)

    # v0.3.3: fill the cut material first so the outline draws on top of
    # it. Best-effort — never let a fill failure break the render.
    try:
        _fill_section(ax, section_path3d, plot_axes)
    except Exception:
        pass

    # Project section vertices to 2D using the plot_axes indices.
    # This avoids trimesh.Path3D.to_planar()'s rotation matrix surprises;
    # axes stay aligned with the user's expectation.
    verts3d = section_path3d.vertices
    outline = []
    for entity in section_path3d.entities:
        # entity.points is an index array into vertices
        idx = entity.points
        if len(idx) < 2:
            continue
        points = verts3d[idx][:, list(plot_axes)]
        ax.plot(
            points[:, 0], points[:, 1],
            color=DEFAULT_EDGE_COLOR,
            linewidth=0.8,
        )
        outline.append(points)

    if not outline:
        # Should be rare (plane tangent to a single face); handle anyway
        ax.text(
            0.5, 0.5,
            f"Section at {normal_name}={at:.2f} produced no edges.\n"
            f"Try a slightly different `at`.",
            transform=ax.transAxes,
            ha="center", va="center",
            fontsize=11,
            bbox=dict(boxstyle="round", facecolor="lightyellow", alpha=0.9),
        )
        ax.set_xticks([])
        ax.set_yticks([])
    else:
        ax.set_aspect("equal", adjustable="datalim")
        ax.autoscale_view()

    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(f"{plane} cross-section at {normal_name}={at:.2f} mm")
    ax.grid(True, alpha=0.3, linestyle="--")

    if with_dimensions and outline:
        _add_size_label(ax, np.concatenate(outline))

    return _fig_to_png(fig)


# ── v0.3.4 (issue #12): engineering drawing with dimension lines ──────

def _draw_overall_dimensions(
    ax,
    xmin: float,
    xmax: float,
    ymin: float,
    ymax: float,
    color: str = DEFAULT_DIM_COLOR,
) -> None:
    """Draw overall width (bottom) + height (left) dimension lines.

    Engineering convention: extension lines run from the part edges out
    to the dimension line; the dimension line itself is a double-headed
    arrow spanning the measured extent; the measured value sits centered
    on it in a small white box so it stays legible over the part.

    Pure 2D matplotlib — operates on already-projected bbox extents, so
    it's view-agnostic and unit-testable without any CAD stack.
    """
    width = xmax - xmin
    height = ymax - ymin
    span = max(width, height, 1e-6)

    gap = 0.10 * span          # part edge -> dimension line offset
    overshoot = 0.03 * span    # extension line past the dimension line
    stub = 0.012 * span        # small gap between part and extension line

    arrowprops = dict(arrowstyle="<|-|>", color=color,
                      linewidth=1.0, mutation_scale=12, shrinkA=0, shrinkB=0)

    # ── Width dimension (below the part) ──
    dim_y = ymin - gap
    # Extension lines (vertical) from just below the part down past dim line
    for x in (xmin, xmax):
        ax.plot([x, x], [ymin - stub, dim_y - overshoot],
                color=color, linewidth=0.7)
    # Dimension line (double arrow)
    ax.annotate("", xy=(xmax, dim_y), xytext=(xmin, dim_y),
                arrowprops=arrowprops)
    # Measured value, centered, white box so it reads over the arrow
    ax.text((xmin + xmax) / 2.0, dim_y, f"{width:.2f}",
            ha="center", va="center", fontsize=10, color=color,
            bbox=dict(boxstyle="round,pad=0.2", facecolor="white",
                      edgecolor="none", alpha=0.9))

    # ── Height dimension (left of the part) ──
    dim_x = xmin - gap
    for y in (ymin, ymax):
        ax.plot([xmin - stub, dim_x - overshoot], [y, y],
                color=color, linewidth=0.7)
    ax.annotate("", xy=(dim_x, ymax), xytext=(dim_x, ymin),
                arrowprops=arrowprops)
    ax.text(dim_x, (ymin + ymax) / 2.0, f"{height:.2f}",
            ha="center", va="center", fontsize=10, color=color,
            rotation=90,
            bbox=dict(boxstyle="round,pad=0.2", facecolor="white",
                      edgecolor="none", alpha=0.9))


def _draw_title_block(
    ax,
    part_name: str,
    units: str,
    scale_text: str,
    view: str,
) -> None:
    """Draw a compact title block in the lower-right (axes coords)."""
    lines = (
        f"PART: {part_name}\n"
        f"VIEW: {view.upper()}    UNITS: {units}\n"
        f"SCALE: {scale_text}    DATE: {date.today().isoformat()}"
    )
    ax.text(
        0.99, 0.01, lines,
        transform=ax.transAxes,
        ha="right", va="bottom",
        fontsize=8, family="monospace", color=DEFAULT_DIM_COLOR,
        bbox=dict(boxstyle="square,pad=0.4", facecolor="white",
                  edgecolor=DEFAULT_DIM_COLOR, linewidth=0.8),
    )


def render_drawing(
    shape: Any,
    view: str = "front",
    size: tuple[int, int] = (1000, 750),
    part_name: Optional[str] = None,
) -> bytes:
    """Render an engineering-style dimensioned 2D drawing. Returns PNG.

    Unlike render_2d (which overlays a plain W/H text box), this draws
    proper overall dimension lines — extension lines, double-headed
    arrows, and the measured width/height centered on each — plus a
    title block. Use it to confirm a part's real size before slicing:
    "is this bracket actually 50 mm wide at the mounting face?".

    Args:
        shape: build123d Shape / Part / Solid / Compound.
        view: One of front/back/left/right/top/bottom (same ortho
            projections as render_2d). Default "front".
        size: Output PNG (width, height) in pixels.
        part_name: Title-block part name. Defaults to "—" if not given.

    Returns:
        PNG bytes.

    Notes:
        - Overall width + height only in v0.3.4. Feature callouts (hole
          diameters, center-to-center spacing) are a planned follow-up:
          reliable circle detection from a triangulated mesh is the
          risky part and is deferred until a real design needs it
          (issue #12).
        - Stays on matplotlib/Agg — no new dependency.
    """
    mesh = to_trimesh(shape)
    axes, mirror, xlabel, ylabel = VIEW_PROJECTIONS_2D.get(
        view, VIEW_PROJECTIONS_2D["front"]
    )
    verts2d = mesh.vertices[:, list(axes)] * np.array(mirror)

    xmin, ymin = verts2d.min(axis=0)
    xmax, ymax = verts2d.max(axis=0)
    width = float(xmax - xmin)
    height = float(ymax - ymin)
    span = max(width, height, 1e-6)

    fig, ax = plt.subplots(figsize=(size[0] / 100, size[1] / 100), dpi=100)

    # The part itself (light fill so dimension lines read clearly on top)
    tris = verts2d[mesh.faces]
    pc = PolyCollection(
        tris,
        alpha=0.25,
        facecolor=DEFAULT_BASE_COLOR,
        edgecolor=DEFAULT_EDGE_COLOR,
        linewidth=0.4,
    )
    ax.add_collection(pc)

    # Dimension annotations (operate on projected bbox extents)
    _draw_overall_dimensions(ax, float(xmin), float(xmax),
                             float(ymin), float(ymax))

    # Title block. Scale is 1:1 (drawing is in mm at true coords here).
    _draw_title_block(
        ax,
        part_name=part_name or "—",
        units="mm",
        scale_text="1:1",
        view=view,
    )

    # Expand limits so dimension lines + labels aren't clipped.
    pad = 0.22 * span
    ax.set_xlim(xmin - pad, xmax + 0.10 * span)
    ax.set_ylim(ymin - pad, ymax + 0.10 * span)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(f"{view.upper()} — dimensioned drawing")
    ax.grid(True, alpha=0.25, linestyle="--")

    return _fig_to_png(fig)
