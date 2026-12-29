# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Orthographic depth-buffer renderer for triangle meshes, NumPy only.

Why not matplotlib: it sorts whole triangles by depth, so some are drawn over
others that are nearer, and lines behind the part show through it. Here each
pixel keeps the nearest surface, and an edge is drawn only where it is seen.
"""

from __future__ import annotations

from typing import Iterator, Optional

import numpy as np

BODY = np.array([0x9B, 0xB0, 0xC9]) / 255
EDGE = np.array([0x2A, 0x36, 0x46]) / 255
CUT = np.array([0xE0, 0x70, 0x2F]) / 255  # as in render_section
AMBIENT = 0.38
# From the viewer's upper left, so faces read the same from every side.
LIGHT = np.array([-0.35, 0.55, 0.76])
# Faces that meet at a sharper angle than this get a line between them.
FEATURE_DEG = 30.0
# Fine pixels per output pixel, each way. They are averaged to smooth edges.
SUPERSAMPLE = 2
# Share of the image the part may fill.
FILL = 0.92


def camera(elev: float, azim: float) -> np.ndarray:
    """Rows: right, up, towards the viewer. Angles as in matplotlib."""
    e, a = np.radians([elev, azim])
    back = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    right = np.array([-np.sin(a), np.cos(a), 0.0])
    return np.array([right, np.cross(back, right), back])


def fit_scale(verts: np.ndarray, elev: float, azim: float, size: tuple[int, int]) -> float:
    """Pixels per mm at which the part fills an image of ``size``."""
    span = np.maximum(np.ptp(verts @ camera(elev, azim).T, axis=0), 1e-6)
    return FILL * min(size[0] / span[0], size[1] / span[1])


def _edges(faces: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Edges between two faces (vertex pairs, face pairs), then open edges."""
    e = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    owner = np.tile(np.arange(len(faces)), 3)
    order = np.lexsort((e[:, 1], e[:, 0]))
    e, owner = e[order], owner[order]
    same = (e[1:] == e[:-1]).all(axis=1)
    alone = ~(np.r_[same, False] | np.r_[False, same])
    i = np.flatnonzero(same)
    return e[i], np.stack([owner[i], owner[i + 1]], axis=1), e[alone]


def _fragments(tri: np.ndarray, w: int, h: int, chunk: int = 500_000) -> Iterator[tuple]:
    """Yield (pixel, depth, triangle) for each pixel centre in each triangle.

    In batches of about ``chunk`` candidate pixels, to bound the memory.
    """
    lo = np.clip(np.ceil(tri[..., :2].min(1) - 0.5), 0, [w, h]).astype(int)
    hi = np.clip(np.floor(tri[..., :2].max(1) - 0.5) + 1, 0, [w, h]).astype(int)
    box = np.maximum(hi - lo, 0)
    count = box[:, 0] * box[:, 1]
    d1, d2 = tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    area = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    use = np.flatnonzero((count > 0) & (np.abs(area) > 1e-9))
    batch = np.cumsum(count[use]) // chunk
    for ids in np.split(use, np.flatnonzero(np.diff(batch)) + 1):
        n = count[ids]
        f = np.repeat(ids, n)
        k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
        x, y = lo[f, 0] + k % box[f, 0], lo[f, 1] + k // box[f, 0]
        dx, dy = x + 0.5 - tri[f, 0, 0], y + 0.5 - tri[f, 0, 1]
        u = (dx * d2[f, 1] - dy * d2[f, 0]) / area[f]
        v = (dy * d1[f, 0] - dx * d1[f, 1]) / area[f]
        inside = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
        f, u, v = f[inside], u[inside], v[inside]
        yield y[inside] * w + x[inside], tri[f, 0, 2] + u * d1[f, 2] + v * d2[f, 2], f


def render(
    verts: np.ndarray,
    faces: np.ndarray,
    elev: float,
    azim: float,
    size: tuple[int, int],
    scale: Optional[float] = None,
    closed: bool = True,
    cut: Optional[tuple[int, float]] = None,
) -> np.ndarray:
    """Render a mesh on white. Returns an (h, w, 3) uint8 image.

    ``scale`` is in pixels per mm; by default the part fills the image.
    ``closed`` says the mesh has no openings, so faces turned away are never
    seen and are skipped. Pass False for a surface, or a mesh with holes.
    ``cut`` is (axis 0-2, position in mm): the viewer's side of that plane is
    removed, and solid material it cuts through is shown in ``CUT``.
    """
    ss = SUPERSAMPLE
    w, h = size[0] * ss, size[1] * ss
    cam = camera(elev, azim)
    scale = (scale or fit_scale(verts, elev, azim, size)) * ss
    p = verts @ cam.T
    middle = (p.min(0) + p.max(0)) / 2
    p = (p - middle) * scale * [1, -1, 1] + [w / 2, h / 2, 0]

    def kept(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
        """Whether points of the image are on the far side of the cut."""
        axis, at = cut
        view = np.stack([x - w / 2, h / 2 - y, z], axis=1) / scale + middle
        beyond = view @ cam[:, axis] - at
        return beyond <= 0 if cam[2, axis] > 0 else beyond >= 0

    corners = verts[faces]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    front = normal @ cam[2] > 0

    depth = np.full(w * h, -np.inf)
    seen = np.full(w * h, -1)
    drawn = np.flatnonzero(front) if closed and cut is None else np.arange(len(faces))
    for px, z, f in _fragments(p[faces[drawn]], w, h):
        if cut is not None:
            keep = kept(px % w + 0.5, px // w + 0.5, z)
            px, z, f = px[keep], z[keep], f[keep]
        order = np.lexsort((z, px))
        px, z, f = px[order], z[order], drawn[f[order]]
        nearest = np.r_[px[1:] != px[:-1], True][: len(px)]
        px, z, f = px[nearest], z[nearest], f[nearest]
        win = z > depth[px]
        depth[px[win]], seen[px[win]] = z[win], f[win]

    facing = np.where(front, 1, -1) * (normal @ (cam.T @ (LIGHT / np.linalg.norm(LIGHT))))
    shade = AMBIENT + (1 - AMBIENT) * np.clip(facing, 0, 1)
    img = np.ones((w * h, 3))
    hit = seen >= 0
    img[hit] = shade[seen[hit], None] * BODY
    # Through the cut, the inside of a face means solid material was opened.
    opened = hit & ~front[seen] if closed and cut is not None else np.zeros_like(hit)
    img[opened] = CUT
    img = img.reshape(h, w, 3)

    # Lines: sharp edges, outlines (one face towards us, one away), openings.
    pairs, owners, open_edges = _edges(faces)
    a, b = owners.T
    sharp = (normal[a] * normal[b]).sum(1) < np.cos(np.radians(FEATURE_DEG))
    lines = np.concatenate([pairs[sharp | (front[a] != front[b])], open_edges])
    start, step = p[lines[:, 0]], p[lines[:, 1]] - p[lines[:, 0]]
    n = np.ceil(np.abs(step[:, :2]).max(1, initial=0)).astype(int) + 1
    i = np.repeat(np.arange(len(lines)), n)
    k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    q = start[i] + step[i] * (k / np.maximum(n - 1, 1)[i])[:, None]
    if cut is not None:
        q = q[kept(*q.T)]
    x = np.clip(np.floor(q[:, 0]).astype(int), 0, w - 1)
    y = np.clip(np.floor(q[:, 1]).astype(int), 0, h - 1)
    # Seen if level with the surface at its pixel or at one beside it.
    d = np.pad(depth.reshape(h, w), 1, constant_values=-np.inf)
    around = [d[y + 1 + j, x + 1 + m] for j in (-1, 0, 1) for m in (-1, 0, 1)]
    vis = q[:, 2] >= np.min(around, axis=0) - 1.0
    x, y = x[vis], y[vis]
    for o in range(ss):
        img[y, np.minimum(x + o, w - 1)] = EDGE
        img[np.minimum(y + o, h - 1), x] = EDGE

    opened = opened.reshape(h, w)
    img[:, 1:][opened[:, 1:] != opened[:, :-1]] = EDGE
    img[1:][opened[1:] != opened[:-1]] = EDGE

    img = img.reshape(size[1], ss, size[0], ss, 3).mean((1, 3))
    return (img * 255).round().astype(np.uint8)
