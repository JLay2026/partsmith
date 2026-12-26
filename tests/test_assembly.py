# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Several named parts in one design (studio multi-part, phase A1).

Needs build123d (runs where test_helpers / test_section do, e.g. in the
image); the stdlib side (comment anchors, face lookup) is covered in
test_comments_store.py and test_studio.py.
"""

import base64
from pathlib import Path

import pytest

pytest.importorskip("build123d")

BOX = """
w = 2.0
body = Box(60, 40, 30, align=(Align.CENTER, Align.CENTER, Align.MIN)) - Pos(0, 0, w) * Box(
    56, 36, 30, align=(Align.CENTER, Align.CENTER, Align.MIN))
lid = Pos(0, 0, 30) * Box(60, 40, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))
latch = Pos(35, 0, 15) * Rot(0, 90, 0) * Cylinder(4, 10)
"""


@pytest.fixture
def engine(tmp_path: Path):
    from src.cad_engine import CADEngine

    return CADEngine(tmp_path)


def test_parts_build_one_design_with_named_parts(engine):
    r = engine.execute_code(
        BOX + 'result = parts(body=body, lid=as_part(lid, color="#5aa9e6"), latch=latch)',
        "box",
    )
    assert r["success"], r["error"]
    g = r["geometry"]
    assert [p["name"] for p in g["parts"]] == ["body", "lid", "latch"]
    assert g["parts"][1]["color"] == "#5aa9e6"
    assert g["parts"][1]["bounding_box"]["size"] == [60.0, 40.0, 3.0]
    # The whole design is still one shape for every other tool.
    assert g["face_count"] == sum(p["face_count"] for p in g["parts"])
    state = engine.get("box")
    assert [c.label for c in state.shape.children] == ["body", "lid", "latch"]

    assert engine.measure("box", part="lid")["bounding_box"]["height_mm"] == 3.0
    assert engine.measure("box")["parts"] == ["body", "lid", "latch"]
    assert "No part 'nope'" in engine.measure("box", part="nope")["error"]


def test_a_dict_result_is_parts_and_one_shape_is_unchanged(engine):
    r = engine.execute_code("result = {'a': Box(1, 1, 1), 'b': Pos(3, 0, 0) * Box(1, 1, 1)}", "d")
    assert [p["name"] for p in r["geometry"]["parts"]] == ["a", "b"]
    r = engine.execute_code("result = Box(1, 2, 3)", "one")
    assert "parts" not in r["geometry"] and engine.get("one").parts is None
    with pytest.raises(ValueError, match="single shape"):
        engine.export("one", "stl", part="a")


@pytest.mark.parametrize("bad, msg", [
    ("parts()", "at least one"),
    ("parts(**{'2lid': Box(1, 1, 1)})", "letters, digits"),
    ("parts({'a': Box(1, 1, 1)}, a=Box(1, 1, 1))", "used twice"),
    ("parts(a=3)", "not a shape"),
    ("parts(a=as_part(Box(1, 1, 1), color='blue'))", "color"),
])
def test_bad_parts_fail_the_build_with_a_reason(engine, bad, msg):
    r = engine.execute_code(f"result = {bad}", "bad")
    assert not r["success"] and msg in r["error"]


def test_print_orientation(engine):
    from build123d import Box, Cylinder, Pos, Rot

    from src.assembly import as_part, parts, print_orient

    cup = Box(40, 40, 30) - Pos(0, 0, 3) * Box(36, 36, 30)
    pin = Rot(90, 0, 0) * Cylinder(5, 60)  # modeled lying down
    lid = Pos(0, 0, 50) * Box(40, 40, 4)
    a = parts(cup=cup, pin=pin, lid=as_part(lid, print_rotation=(180, 0, 0)))
    out = {p.name: print_orient(p) for p in a.parts}

    shape, info = out["cup"]  # stays on its base, not on the floor inside
    bb = shape.bounding_box()
    assert info["orientation"] == "largest_flat_face" and info["face_normal"][2] == -1.0
    assert (round(bb.min.Z, 6), round(bb.size.Z, 3)) == (0.0, 30.0)

    shape, info = out["pin"]  # stands on a flat end
    assert round(shape.bounding_box().size.Z, 3) == 60.0

    shape, info = out["lid"]
    bb = shape.bounding_box()
    assert info == {"orientation": "print_rotation", "rotation": [180.0, 0.0, 0.0]}
    assert round(bb.min.Z, 6) == 0.0 and abs(bb.center().X) < 1e-6


def test_part_export_is_laid_flat_unless_as_modeled(engine):
    from build123d import import_stl

    engine.execute_code(BOX + "result = parts(body=body, lid=lid)", "box")
    flat = engine.export("box", "stl", part="lid")
    assert flat.name == "box_lid.stl"
    assert round(import_stl(str(flat)).bounding_box().min.Z, 3) == 0.0
    modeled = engine.export("box", "stl", part="lid", as_modeled=True)
    assert round(import_stl(str(modeled)).bounding_box().min.Z, 3) == 30.0


def test_mesh_has_ranges_per_part(engine):
    import numpy as np

    from src.mesh import shape_mesh

    engine.execute_code(BOX + "result = parts(body=body, lid=lid)", "box")
    state = engine.get("box")
    m = shape_mesh(state.shape, state.parts)
    body, lid = m["parts"]
    assert (body["name"], lid["name"]) == ("body", "lid")
    assert lid["face_start"] == body["face_count"] == 11
    assert len(m["faces"]) == body["face_count"] + lid["face_count"]
    first = m["faces"][lid["face_start"]]
    assert (first["part"], first["part_face"]) == (1, 0)
    idx = np.frombuffer(base64.b64decode(m["indices"]), dtype="<u4")
    lid_tris = idx[lid["tri_start"] * 3:(lid["tri_start"] + lid["tri_count"]) * 3]
    assert lid_tris.min() >= lid["vert_start"]
    assert lid_tris.max() < lid["vert_start"] + lid["vert_count"]

    one = shape_mesh(state.parts[0].shape)
    assert one["parts"] == [{**one["parts"][0], "name": None}]
    assert one["parts"][0]["face_count"] == 11


# ── motion (A2) ───────────────────────────────────────────

def test_motion_constructors_normalise_and_check():
    from src.assembly import check_motion, hinge, screw_in, slide_in, snap_in, twist_lock

    assert slide_in((0, 0, -5), travel=12) == {
        "kind": "slide", "direction": [0, 0, -1.0], "travel": 12.0}
    s = snap_in((3, 4, 0), travel=10, overshoot=1)
    assert s["direction"] == [0.6, 0.8, 0.0] and s["overshoot"] == 1.0
    assert hinge((1, 2, 3), (0, 2, 0), -100)["axis"] == [0.0, 1.0, 0.0]
    assert screw_in(turns=4, pitch=2)["kind"] == "screw"
    assert twist_lock(travel=5, angle=30)["angle"] == 30.0
    for bad in (lambda: slide_in((0, 0, 0)), lambda: slide_in(travel=0), lambda: screw_in(pitch=-1),
                lambda: hinge(point=(1, 2))):
        with pytest.raises(ValueError):
            bad()
    with pytest.raises(ValueError, match="slide_in, snap_in"):
        check_motion({"kind": "warp"})
    with pytest.raises(ValueError, match="missing"):
        check_motion({"kind": "slide", "direction": [0, 0, 1]})
    # A round trip through JSON is the same motion.
    assert check_motion(dict(s)) == s


def test_motion_and_step_on_parts(engine):
    from src.mesh import shape_mesh

    r = engine.execute_code(BOX + """
result = parts(body=body,
               lid=as_part(lid, motion=snap_in((0, 0, -1), travel=20)),
               latch=as_part(latch, motion=slide_in((-1, 0, 0), 25), step=1))
""", "box")
    assert r["success"], r["error"]
    summary = {p["name"]: p for p in r["geometry"]["parts"]}
    assert "motion" not in summary["body"]
    assert summary["lid"]["motion"]["kind"] == "snap" and "step" not in summary["lid"]
    assert summary["latch"]["step"] == 1
    state = engine.get("box")
    mp = shape_mesh(state.shape, state.parts)["parts"]
    assert mp[2]["motion"] == summary["latch"]["motion"] and mp[2]["step"] == 1

    bad = engine.execute_code(BOX + "result = parts(a=as_part(lid, step=0))", "bad")
    assert not bad["success"] and "step must be" in bad["error"]


# ── fit between parts, all parts in one 3MF (A3) ──────────

def test_check_parts_names_each_pair(engine):
    from src.assembly import check_parts

    engine.execute_code(BOX + """
plug = Pos(0, 0, 25) * Box(56.4, 36, 5, align=(Align.CENTER, Align.CENTER, Align.MIN))
far = Pos(200, 0, 0) * Box(5, 5, 5)
gap = Pos(0, 0, 33.1) * Box(10, 10, 2, align=(Align.CENTER, Align.CENTER, Align.MIN))
result = parts(body=body, lid=lid, latch=latch, plug=plug, far=far, gap=gap)
""", "box")
    specs = engine.get("box").parts
    out = check_parts(specs, min_clearance_mm=0.2)
    fits = {(p["a"], p["b"]): p["fit"] for p in out["pairs"]}
    assert fits[("body", "lid")] == "touching"
    assert fits[("body", "latch")] == "touching"
    assert fits[("body", "plug")] == "interferes"
    assert fits[("lid", "gap")] == "tight"
    assert not any("far" in pair for pair in fits) and out["far_pairs"] == 10  # of 15 pairs
    assert not out["ok"] and any(i.startswith("body / plug") for i in out["issues"])

    one = check_parts(specs, 0.2, part_a="lid", part_b="gap")
    assert [(p["a"], p["b"]) for p in one["pairs"]] == [("lid", "gap")]
    assert check_parts(specs, 0.05, part_a="lid", part_b="gap")["ok"]
    with pytest.raises(ValueError, match="different parts"):
        check_parts(specs, part_a="lid", part_b="lid")
    with pytest.raises(ValueError, match="No part 'nope'"):
        check_parts(specs, part_a="nope")
    with pytest.raises(ValueError, match="two or more parts"):
        check_parts(specs[:1])


def test_all_parts_laid_flat_side_by_side_without_a_bed(engine):
    import zipfile

    from src.assembly import side_by_side

    # Longer than any bed: nothing checks a bed size.
    engine.execute_code(
        BOX + "big = Pos(0, 0, 40) * Box(600, 20, 10, align=(Align.CENTER,) * 2 + (Align.MIN,))\n"
        "result = parts(body=body, lid=as_part(lid, print_rotation=(180, 0, 0)), big=big)", "box")
    specs = engine.get("box").parts
    row = side_by_side("box", specs, gap_mm=5)
    assert [n for n, _, _ in row] == ["box_body", "box_lid", "box_big"]
    boxes = []
    for _, shape, off in row:
        bb = shape.bounding_box()
        boxes.append((bb.min.X + off[0], bb.max.X + off[0], bb.min.Z + off[2], bb.max.Z + off[2]))
    # Each lies on z = 0 (the lid too, not up at its assembled 30 mm) ...
    assert all(round(b[2], 6) == 0.0 for b in boxes) and round(boxes[1][3], 3) == 3.0
    # ... in a row 5 mm apart, centred on the origin.
    assert [round(boxes[i + 1][0] - boxes[i][1], 3) for i in range(2)] == [5.0, 5.0]
    assert abs(boxes[0][0] + boxes[-1][1]) < 1e-6

    path = engine.export("box", "3mf", all_parts=True)
    assert path.name == "box_parts.3mf"
    model = zipfile.ZipFile(path).read("3D/3dmodel.model").decode()
    assert all(f'name="box_{p}"' in model for p in ("body", "lid", "big"))
    assert 'name="lid"' not in model  # one name per object, not the label too
    for bad in ({"format": "stl"}, {"part": "lid"}, {"as_modeled": True}):
        with pytest.raises(ValueError, match="all_parts"):
            engine.export("box", **{"format": "3mf", **bad}, all_parts=True)
    engine.execute_code("result = Box(1, 1, 1)", "one")
    with pytest.raises(ValueError, match="single shape"):
        engine.export("one", "3mf", all_parts=True)
