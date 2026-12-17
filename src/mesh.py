# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Browser mesh for the studio viewer (v0.5.0).

Tessellates a shape face by face so the viewer knows which B-rep face
every triangle belongs to (a comment pinned to a face names the real
face, not a triangle), and samples every B-rep edge so the model reads
like CAD rather than a blob. Units are mm, Z up, as modeled.

Payload (JSON; arrays are base64 little-endian)::

    positions  float32 xyz per vertex (vertices are per face: no sharing)
    indices    uint32, three per triangle
    faces      [{tri_start, tri_count, type, area, center, normal}]
    edges      float32 xyz pairs, one pair per line segment
    bbox       {min, max, size}
"""

from __future__ import annotations

import base64
import math
from typing import Any

import numpy as np


def _b64(arr: np.ndarray) -> str:
    little = arr.astype(arr.dtype.newbyteorder("<"))
    return base64.b64encode(little.tobytes()).decode("ascii")


def _r(v, n: int = 3) -> list[float]:
    return [round(float(v.X), n), round(float(v.Y), n), round(float(v.Z), n)]


def face_info(face: Any) -> dict:
    """Type, area, center and (for planes) outward normal of one face."""
    info: dict[str, Any] = {"type": str(face.geom_type).split(".")[-1].lower()}
    try:
        info["area"] = round(float(face.area), 3)
    except Exception:
        info["area"] = None
    try:
        c = face.center()
        info["center"] = _r(c)
        info["normal"] = _r(face.normal_at(c), 4)
    except Exception:
        info["center"] = info["normal"] = None
    try:
        bb = face.bounding_box()
        info["bbox"] = {"min": _r(bb.min), "max": _r(bb.max)}
    except Exception:
        pass
    return info


def shape_mesh(shape: Any) -> dict:
    bb = shape.bounding_box()
    size = [bb.max.X - bb.min.X, bb.max.Y - bb.min.Y, bb.max.Z - bb.min.Z]
    diag = math.sqrt(sum(s * s for s in size)) or 1.0
    tol = min(0.2, max(0.01, diag / 2000))

    positions: list[float] = []
    indices: list[int] = []
    faces = []
    for face in shape.faces():
        try:
            verts, tris = face.tessellate(tol, 0.2)
        except Exception:
            verts, tris = [], []
        base = len(positions) // 3
        start = len(indices) // 3
        for v in verts:
            positions.extend((v.X, v.Y, v.Z))
        for a, b, c in tris:
            indices.extend((base + a, base + b, base + c))
        info = face_info(face)
        info.update(tri_start=start, tri_count=len(tris))
        faces.append(info)

    seg: list[float] = []
    for edge in shape.edges():
        try:
            if str(edge.geom_type).endswith("LINE"):
                n = 1
            else:
                n = int(min(96, max(8, edge.length / max(tol * 10, 0.5))))
            pts = edge.positions([i / n for i in range(n + 1)])
        except Exception:
            continue
        for p, q in zip(pts, pts[1:]):
            seg.extend((p.X, p.Y, p.Z, q.X, q.Y, q.Z))

    return {
        "positions": _b64(np.asarray(positions, dtype=np.float32)),
        "indices": _b64(np.asarray(indices, dtype=np.uint32)),
        "edges": _b64(np.asarray(seg, dtype=np.float32)),
        "faces": faces,
        "triangle_count": len(indices) // 3,
        "tolerance_mm": round(tol, 4),
        "bbox": {
            "min": _r(bb.min),
            "max": _r(bb.max),
            "size": [round(s, 3) for s in size],
        },
    }
