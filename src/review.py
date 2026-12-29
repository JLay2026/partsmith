# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""One look at a part before printing it: the numbers, what is wrong, and a
contact sheet (issue #14)."""

from __future__ import annotations

from typing import Any, Optional, Sequence

import numpy as np

from .meshing import to_trimesh
from .printability import analyze_mesh
from .renderer import contact_sheet


def review(
    shape: Any,
    title: str = "",
    bodies: int = 1,
    min_wall_thickness_mm: float = 0.8,
    bed_mm: Optional[Sequence[float]] = None,
) -> tuple[dict, bytes]:
    """The printability check plus bodies, cavities and a contact sheet (PNG).

    ``bodies`` is how many separate pieces the part is meant to have.
    """
    mesh = to_trimesh(shape)
    out = analyze_mesh(mesh, min_wall_thickness_mm, bed_mm)
    issues = out["issues"]

    # Each closed shell is a piece, or, if it is inside out, a cavity in one.
    volumes = [float(part.volume) for part in mesh.split(only_watertight=False)]
    pieces = sorted((v for v in volumes if v > 0), reverse=True)
    out["bodies"] = len(pieces)
    out["body_volumes_mm3"] = [round(v, 3) for v in pieces[:8]]
    out["sealed_cavities"] = sum(v < 0 for v in volumes)
    center = np.asarray(mesh.center_mass, dtype=float)  # not finite without a volume
    out["center_of_mass"] = center.round(3).tolist() if np.isfinite(center).all() else None
    if len(pieces) != bodies:
        issues.append(
            f"{len(pieces)} separate bodies, expected {bodies}. Parts that only touch, "
            "or that miss each other, are not joined: overlap them before the union."
        )
    out["notes"] = []
    if out["sealed_cavities"]:
        out["notes"].append(
            f"Sealed cavities: {out['sealed_cavities']}. Nothing inside can be "
            "removed after printing, supports included."
        )
    out["ok"] = out.pop("printable") and not issues
    return out, contact_sheet(mesh, title)
