# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Integration: every render path returns a verifiable PNG.

render_section and render_drawing are covered in test_mcp_tools.py; this
file exercises render_3d, render_2d and render_multiview, so the whole
matplotlib/Agg -> Pillow encode path runs against the image's locked
Pillow (0.4.3: Pillow 13). Each PNG must decode, carry the v0.3.5
integrity metadata, and have a plausible size for the view requested.
"""

import base64
import hashlib
import struct

import pytest

from .test_mcp_tools import _call, _create, _initialize

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _png_size(png: bytes) -> tuple[int, int]:
    assert png[:8] == _PNG_MAGIC, "not a PNG"
    assert png[12:16] == b"IHDR", "first chunk is not IHDR"
    w, h = struct.unpack(">II", png[16:24])
    return w, h


def _render(partsmith_url, tool, args, req_id) -> bytes:
    r = _call(partsmith_url, tool, args, req_id)
    assert "error" not in r, r
    assert r.get("inline") is True and r.get("content_type") == "image/png", r
    assert "url_path" not in r, "render PNGs travel inline only"
    png = base64.b64decode(r["data_b64"])
    assert len(png) == r["size_bytes"]
    assert hashlib.sha256(png).hexdigest() == r["sha256"]
    return png


@pytest.fixture
def part(partsmith_url):
    """A loaded model with an internal pocket, so every view has detail.

    Function-scoped: partsmith_url is, and re-creating the model costs a
    few tens of milliseconds.
    """
    assert _initialize(partsmith_url).status_code == 200
    name = "ci-render-bracket"
    code = (
        "from build123d import *\n"
        "result = Box(60, 30, 20) - Pos(0, 0, 5) * Box(40, 18, 12)\n"
    )
    _create(partsmith_url, code, name, req_id=2)
    return name


@pytest.mark.parametrize("view", ["iso", "front", "top", "iso_back"])
def test_render_3d(partsmith_url, part, view):
    png = _render(partsmith_url, "partsmith_render_3d", {"name": part, "view": view}, 3)
    w, h = _png_size(png)
    # 800x600 at 100 dpi, less bbox_inches="tight" trimming.
    assert 500 <= w <= 800 and 350 <= h <= 600, (w, h)


@pytest.mark.parametrize("view", ["front", "right", "top", "bottom"])
def test_render_2d(partsmith_url, part, view):
    png = _render(
        partsmith_url,
        "partsmith_render_2d",
        {"name": part, "view": view, "with_dimensions": True},
        4,
    )
    w, h = _png_size(png)
    assert 500 <= w <= 800 and 350 <= h <= 600, (w, h)


def test_render_2d_without_dimensions_differs(partsmith_url, part):
    a = _render(partsmith_url, "partsmith_render_2d", {"name": part, "view": "front"}, 5)
    b = _render(
        partsmith_url,
        "partsmith_render_2d",
        {"name": part, "view": "front", "with_dimensions": False},
        6,
    )
    assert a != b, "with_dimensions had no effect on the render"


# Runs inside the server's CAD worker, where the label can be read as text
# instead of from the pixels of the PNG. A wrong label fails the build.
_READ_LABELS = """from build123d import *
from matplotlib.axes import Axes
from src import renderer

part = Pos(7, 3, 11) * Box(50, 30, 20)
seen = []
original = Axes.text

def spy(self, x, y, s, *args, **kwargs):
    seen.append(s)
    return original(self, x, y, s, *args, **kwargs)

Axes.text = spy
try:
    renderer.render_2d(part, view="front")
    renderer.render_2d(part, view="left")
    renderer.render_section(part, plane="XY", at=11)
finally:
    Axes.text = original
labels = [s for s in seen if s.startswith("W: ")]
want = [f"W: {w}.00 mm\\nH: {h}.00 mm" for w, h in [(50, 20), (30, 20), (50, 30)]]
assert labels == want, labels
result = part
"""


def test_size_label_is_the_size_of_the_part(partsmith_url):
    """Not of the plot, which has a margin around the part."""
    assert _initialize(partsmith_url).status_code == 200
    _create(partsmith_url, _READ_LABELS, "ci-size-label", req_id=9)


# Also runs in the CAD worker, to check the pixels before they are a PNG.
_CHECK_3D = """from build123d import *
import numpy as np
from src import raster
from src.meshing import to_trimesh

def image(shape, elev, azim, closed=True):
    m = to_trimesh(shape)
    return raster.render(m.vertices, m.faces, elev, azim, (400, 300), scale=3, closed=closed)

# The block is nearer than the plate under it, but further than the middle of
# the plate: sorting whole triangles hides it. 10 x 10 mm at 3 px/mm = 900 px.
plate = Rot(0, 45, 0) * Box(100, 60, 2)
block = Pos(25, 0, -15) * Box(10, 10, 10)
up = raster.LIGHT[2] / np.linalg.norm(raster.LIGHT)
top = np.round((raster.AMBIENT + (1 - raster.AMBIENT) * up) * raster.BODY * 255)
found = int((np.abs(image(Compound([plate, block]), 90, -90) - top) <= 1).all(axis=2).sum())
assert 700 <= found <= 900, found

# A closed cavity can't be seen, so it changes nothing.
solid = Box(60, 40, 30)
assert (image(solid, 30, -60) == image(solid - Box(40, 20, 10), 30, -60)).all()

# A surface has no inside: it is drawn from behind too.
sheet = Plane.XY * Rectangle(50, 20)
assert (image(sheet, -90, -90, closed=False) < 250).any(axis=2).sum() >= 9000

# Cut at mid Y, the cavity shows as a hole in 60 x 30 - 40 x 10 mm of solid.
m = to_trimesh(solid - Box(40, 20, 10))
cut = raster.render(m.vertices, m.faces, 0, -90, (400, 300), scale=3, cut=(1, 0.0))
orange = int((np.abs(cut - np.round(raster.CUT * 255)) <= 1).all(axis=2).sum())
assert 11500 <= orange <= 12600, orange
result = solid
"""


def test_3d_shows_the_nearest_surface(partsmith_url):
    assert _initialize(partsmith_url).status_code == 200
    _create(partsmith_url, _CHECK_3D, "ci-raster", req_id=10)


def test_render_multiview(partsmith_url, part):
    png = _render(partsmith_url, "partsmith_render_multiview", {"name": part}, 7)
    w, h = _png_size(png)
    # 1200x900 composite, tight-trimmed.
    assert 900 <= w <= 1200 and 600 <= h <= 900, (w, h)


def test_render_unknown_model_is_an_error(partsmith_url):
    assert _initialize(partsmith_url).status_code == 200
    r = _call(partsmith_url, "partsmith_render_3d", {"name": "ci-no-such-model"}, 8)
    assert "error" in r, r
