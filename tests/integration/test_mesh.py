# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Integration: meshes keep to PARTSMITH_MESH_TOLERANCE_MM, and STL and
3MF agree. Real OpenCascade; needs no CAD library on this side."""

import base64
import io
import math
import struct
import time
import xml.etree.ElementTree as ET
import zipfile

from .test_cad_limits import _call

RADIUS = 60.0
TOLERANCE = 0.1

# A shell lofted smoothly through spline sections: the kind of part that took
# minutes and gigabytes to mesh with a tolerance relative to edge length.
SMOOTH = """import math
def dome(y, grow):
    h = 60 + grow - 20 * (y / 60) ** 2
    pts = [(-50 - grow + (100 + 2 * grow) * i / 24,
            h * math.sin(math.pi * i / 24) ** 0.5 if 0 < i < 24 else 0) for i in range(25)]
    with BuildSketch(Plane.XZ.offset(-y)) as sk:
        with BuildLine():
            Spline(*pts)
            Line(pts[-1], pts[0])
        make_face()
    return sk.sketch.faces()[0]
ys = [-60, -57, -50, -30, 0, 30, 50, 57, 60]
result = loft([dome(y, 3) for y in ys]) - loft([dome(y * 1.1, 0) for y in ys])
"""


def _export(url, name, fmt):
    r = _call(url, "partsmith_export", name=name, format=fmt)
    return base64.b64decode(r["data_b64"])


def _stl_triangles(data):
    n = struct.unpack_from("<I", data, 80)[0]
    for i in range(n):
        v = struct.unpack_from("<12f", data, 84 + 50 * i)
        yield v[3:6], v[6:9], v[9:12]


def _3mf_triangles(data):
    root = ET.fromstring(zipfile.ZipFile(io.BytesIO(data)).read("3D/3dmodel.model"))
    ns = {"m": root.tag[1:].split("}")[0]}
    for mesh in root.iterfind(".//m:mesh", ns):
        points = [tuple(float(v.get(k)) for k in "xyz") for v in mesh.iterfind(".//m:vertex", ns)]
        for t in mesh.iterfind(".//m:triangle", ns):
            yield tuple(points[int(t.get(k))] for k in ("v1", "v2", "v3"))


def _worst_gap(triangles):
    """How far the outline of a cylinder's mesh falls inside the true circle."""
    worst = 0.0
    for tri in triangles:
        if max(p[2] for p in tri) - min(p[2] for p in tri) < 1:
            continue  # an end cap: its edges cross the circle
        for a, b in zip(tri, tri[1:] + tri[:1]):
            on_wall = all(abs(math.hypot(p[0], p[1]) - RADIUS) < 0.01 for p in (a, b))
            if on_wall and abs(a[2] - b[2]) < 1e-6:  # along the rim
                worst = max(worst, RADIUS - math.hypot((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    return worst


def test_stl_and_3mf_keep_to_the_tolerance(partsmith_url):
    r = _call(partsmith_url, "partsmith_create_model", name="ci-disc",
              code=f"result = Cylinder({RADIUS}, 10)")
    assert r["success"], r
    stl = list(_stl_triangles(_export(partsmith_url, "ci-disc", "stl")))
    tmf = list(_3mf_triangles(_export(partsmith_url, "ci-disc", "3mf")))
    assert len(stl) == len(tmf) > 100
    for triangles in (stl, tmf):
        # Within the limit, and not far finer than asked for.
        assert TOLERANCE / 4 < _worst_gap(triangles) <= TOLERANCE * 1.01


def test_round_parts_are_watertight(partsmith_url):
    """Poles and cone tips left collapsed triangles that read as holes (#66)."""
    code = ("result = Sphere(5) + Pos(30, 0, 0) * Cone(10, 0, 15) "
            "+ Pos(60, 0, 0) * fillet(Box(20, 20, 10).edges(), 3)")
    r = _call(partsmith_url, "partsmith_create_model", name="ci-round", code=code)
    assert r["success"], r
    check = _call(partsmith_url, "partsmith_analyze_printability", name="ci-round")
    assert check["is_watertight"] and check["is_volume"] and check["printable"], check


def test_not_watertight_says_whether_there_are_holes(partsmith_url):
    for name, code, says in (
        ("ci-sheet", "result = Plane.XY * Rectangle(50, 20)", "open edges"),
        ("ci-touch", "result = Box(10, 10, 10) + Pos(10, 10, 0) * Box(10, 10, 10)", "no holes"),
    ):
        assert _call(partsmith_url, "partsmith_create_model", name=name, code=code)["success"]
        check = _call(partsmith_url, "partsmith_analyze_printability", name=name)
        assert says in " ".join(check["issues"]), check


def test_volume_of_trimmed_spline_faces(partsmith_url):
    """The kernel's default integration is 2% off here, and was 4% on #66."""
    code = SMOOTH + "result = result & (Cylinder(45, 300) - Cylinder(40, 300))\n"
    r = _call(partsmith_url, "partsmith_create_model", name="ci-ring", code=code)
    assert r["success"], r
    mesh = _call(partsmith_url, "partsmith_analyze_printability", name="ci-ring")
    exact = _call(partsmith_url, "partsmith_measure_model", name="ci-ring")
    for key in ("volume_mm3", "surface_area_mm2"):
        assert abs(exact[key] / mesh[key] - 1) < 0.005, (key, exact[key], mesh[key])
        assert exact[key] == r["geometry"][key]


def test_a_smooth_loft_meshes_quickly(partsmith_url):
    r = _call(partsmith_url, "partsmith_create_model", name="ci-smooth", code=SMOOTH)
    assert r["success"] and r["geometry"]["volume_mm3"] > 1000, r
    t = time.monotonic()
    check = _call(partsmith_url, "partsmith_analyze_printability", name="ci-smooth")
    assert "error" not in check, check
    render = _call(partsmith_url, "partsmith_render_multiview", name="ci-smooth")
    assert "error" not in render, render.get("error")
    assert time.monotonic() - t < 20
    n = struct.unpack_from("<I", _export(partsmith_url, "ci-smooth", "stl"), 80)[0]
    assert 500 < n < 200_000, n
