# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Several named parts in one design (studio, multi-part phase A1).

A design's code can end with several parts instead of one shape::

    result = parts(
        body=body,
        lid=as_part(lid, color="#5aa9e6"),
    )

Parts are modeled where they sit when assembled (the CAD convention).
Each one keeps its own name, export, print orientation and comments,
while every existing tool (render, measure, section, export without
``part``) still sees the whole design as one Compound. A script that
ends with one shape is unchanged: a one-part design.

Print orientation: ``as_part(..., print_rotation=(rx, ry, rz))`` in
degrees, or by default the part lies on its largest flat face that can
touch the bed.

Motion (phase A2): ``as_part(..., motion=snap_in((0, 0, -1), travel=12))``
says how a part reaches its place: ``slide_in``, ``snap_in``, ``hinge``,
``screw_in`` or ``twist_lock``. Motions are plain data (directions, axes,
distances, angles) that the studio plays in order -- ``step=`` groups
parts that move together -- without rebuilding anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

PART_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
MAX_PARTS = 32
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass
class PartSpec:
    name: str
    shape: Any
    color: Optional[str] = None
    print_rotation: Optional[tuple[float, float, float]] = None
    motion: Optional[dict] = None
    step: Optional[int] = None

    def summary(self) -> dict:
        out: dict[str, Any] = {"name": self.name}
        if self.color:
            out["color"] = self.color
        if self.print_rotation is not None:
            out["print_rotation"] = list(self.print_rotation)
        if self.motion:
            out["motion"] = self.motion
        if self.step is not None:
            out["step"] = self.step
        try:
            bb = self.shape.bounding_box()
            out["bounding_box"] = {
                "min": [round(bb.min.X, 3), round(bb.min.Y, 3), round(bb.min.Z, 3)],
                "max": [round(bb.max.X, 3), round(bb.max.Y, 3), round(bb.max.Z, 3)],
                "size": [round(bb.size.X, 3), round(bb.size.Y, 3), round(bb.size.Z, 3)],
            }
            out["volume_mm3"] = round(self.shape.volume, 3)
            out["face_count"] = len(self.shape.faces())
        except Exception:
            pass
        return out


@dataclass
class _Options:
    """What ``as_part`` returns: a shape plus its part options."""
    shape: Any
    color: Optional[str] = None
    print_rotation: Optional[tuple[float, float, float]] = None
    motion: Optional[dict] = None
    step: Optional[int] = None


@dataclass
class Assembly:
    """What ``parts(...)`` returns; the engine turns it into parts."""
    parts: list[PartSpec] = field(default_factory=list)


def _as_shape(obj: Any, name: str) -> Any:
    from build123d import Shape

    # BuildPart / BuildSketch builders carry their result on .part / .sketch
    if not isinstance(obj, Shape):
        for attr in ("part", "sketch", "line"):
            inner = getattr(obj, attr, None)
            if isinstance(inner, Shape):
                return inner
        raise TypeError(f"part '{name}' is not a shape ({type(obj).__name__})")
    return obj


def as_part(
    shape: Any,
    color: Optional[str] = None,
    print_rotation: Optional[Sequence[float]] = None,
    motion: Optional[dict] = None,
    step: Optional[int] = None,
) -> _Options:
    """A part with options, for ``parts(name=as_part(shape, ...))``.

    Args:
        shape: the part's shape, modeled where it sits when assembled.
        color: "#rrggbb" for the studio viewer (default: a palette).
        print_rotation: (rx, ry, rz) degrees, applied in X, Y, Z order,
            to stand the part on the bed for printing. Default: lie on
            its largest flat face that can touch the bed.
        motion: how it goes in: slide_in(...), snap_in(...), hinge(...),
            screw_in(...) or twist_lock(...). None: it doesn't move.
        step: when it moves (1, 2, ...); parts with the same step move
            together. Default: in the order the parts are listed.
    """
    if color is not None and not _COLOR.match(str(color)):
        raise ValueError(f"color must look like '#5aa9e6', got {color!r}")
    rot = None
    if print_rotation is not None:
        rot = tuple(float(x) for x in print_rotation)
        if len(rot) != 3:
            raise ValueError("print_rotation must be (rx, ry, rz) in degrees")
    if step is not None and (not isinstance(step, int) or isinstance(step, bool) or step < 1):
        raise ValueError(f"step must be a whole number from 1, got {step!r}")
    return _Options(shape=shape, color=color, print_rotation=rot,
                    motion=check_motion(motion) if motion is not None else None, step=step)


def parts(*args: Any, **named: Any) -> Assembly:
    """Several named parts as one design: ``result = parts(body=b, lid=l)``.

    Each value is a shape or ``as_part(shape, color=..., print_rotation=...)``.
    A dict works too: ``parts({"body": b, "lid": l})``. Names must be
    identifiers (letters, digits, _), unique; order is kept.
    """
    items: list[tuple[str, Any]] = []
    for a in args:
        if not isinstance(a, dict):
            raise TypeError("parts() takes name=shape arguments, or one dict")
        items.extend(a.items())
    items.extend(named.items())
    if not items:
        raise ValueError("parts() needs at least one part")
    if len(items) > MAX_PARTS:
        raise ValueError(f"at most {MAX_PARTS} parts per design")
    seen: set[str] = set()
    out: list[PartSpec] = []
    for name, value in items:
        if not isinstance(name, str) or not PART_NAME.match(name):
            raise ValueError(
                f"part name {name!r}: use letters, digits and _, starting with a letter"
            )
        if name in seen:
            raise ValueError(f"part name {name!r} is used twice")
        seen.add(name)
        opts = value if isinstance(value, _Options) else _Options(shape=value)
        out.append(PartSpec(
            name=name, shape=_as_shape(opts.shape, name),
            color=opts.color, print_rotation=opts.print_rotation,
            motion=opts.motion, step=opts.step,
        ))
    return Assembly(parts=out)


# ── motion (phase A2) ─────────────────────────────────────
# Each motion says where the part starts and how it reaches its modeled
# (assembled) place. Directions and axes are unit vectors in model
# coordinates; distances in mm, angles in degrees.

def _unit(v: Any, what: str) -> list[float]:
    import math

    try:
        x, y, z = (float(c) for c in v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{what} must be (x, y, z)") from e
    n = math.sqrt(x * x + y * y + z * z)
    if n < 1e-9:
        raise ValueError(f"{what} must not be (0, 0, 0)")
    return [round(x / n, 6), round(y / n, 6), round(z / n, 6)]


def _point(v: Any, what: str) -> list[float]:
    try:
        x, y, z = (float(c) for c in v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{what} must be (x, y, z)") from e
    return [round(x, 4), round(y, 4), round(z, 4)]


def _positive(v: Any, what: str) -> float:
    v = float(v)
    if v <= 0:
        raise ValueError(f"{what} must be more than 0")
    return round(v, 4)


def slide_in(direction: Sequence[float] = (0, 0, -1), travel: float = 20) -> dict:
    """Moves straight in along ``direction`` (the way it travels going in),
    starting ``travel`` mm back from its place."""
    return {"kind": "slide", "direction": _unit(direction, "direction"),
            "travel": _positive(travel, "travel")}


def snap_in(direction: Sequence[float] = (0, 0, -1), travel: float = 20,
            overshoot: float = 0.6) -> dict:
    """Like slide_in, then goes ``overshoot`` mm past its place and settles
    back: the click of a snap fit."""
    m = slide_in(direction, travel)
    m.update(kind="snap", overshoot=round(max(0.0, float(overshoot)), 4))
    return m


def hinge(point: Sequence[float] = (0, 0, 0), axis: Sequence[float] = (1, 0, 0),
          angle: float = 90) -> dict:
    """Swings shut about ``axis`` through ``point``, from ``angle`` degrees
    open (right-hand rule about the axis) to its place."""
    return {"kind": "hinge", "point": _point(point, "point"), "axis": _unit(axis, "axis"),
            "angle": round(float(angle), 4)}


def screw_in(point: Sequence[float] = (0, 0, 0), axis: Sequence[float] = (0, 0, -1),
             turns: float = 3, pitch: float = 1.0) -> dict:
    """Turns ``turns`` times about ``axis`` through ``point`` while
    advancing along it (``pitch`` mm per turn), like a right-hand thread."""
    return {"kind": "screw", "point": _point(point, "point"), "axis": _unit(axis, "axis"),
            "turns": _positive(turns, "turns"), "pitch": _positive(pitch, "pitch")}


def twist_lock(point: Sequence[float] = (0, 0, 0), axis: Sequence[float] = (0, 0, -1),
               travel: float = 5, angle: float = 30) -> dict:
    """Pushes in ``travel`` mm along ``axis`` turned ``-angle`` degrees,
    then turns ``angle`` about the axis to lock (a bayonet)."""
    return {"kind": "twist", "point": _point(point, "point"), "axis": _unit(axis, "axis"),
            "travel": _positive(travel, "travel"), "angle": round(float(angle), 4)}


_MOTIONS = {
    "slide": lambda m: slide_in(m["direction"], m["travel"]),
    "snap": lambda m: snap_in(m["direction"], m["travel"], m.get("overshoot", 0.6)),
    "hinge": lambda m: hinge(m.get("point", (0, 0, 0)), m["axis"], m["angle"]),
    "screw": lambda m: screw_in(m.get("point", (0, 0, 0)), m["axis"], m["turns"], m["pitch"]),
    "twist": lambda m: twist_lock(m.get("point", (0, 0, 0)), m["axis"], m["travel"], m["angle"]),
}


def check_motion(m: Any) -> dict:
    """A motion as the constructors make it (a dict with a known kind)."""
    if not isinstance(m, dict) or m.get("kind") not in _MOTIONS:
        raise ValueError(
            "motion must come from slide_in, snap_in, hinge, screw_in or twist_lock"
        )
    try:
        return _MOTIONS[m["kind"]](m)
    except KeyError as e:
        raise ValueError(f"{m['kind']} motion is missing {e}") from e


MOTION_HELPERS = {
    "slide_in": slide_in, "snap_in": snap_in, "hinge": hinge,
    "screw_in": screw_in, "twist_lock": twist_lock,
}


def combine(specs: list[PartSpec]) -> Any:
    """The whole design as one Compound, each child labelled with its part."""
    from build123d import Compound

    children = []
    for p in specs:
        s = p.shape
        try:
            s.label = p.name
        except Exception:
            pass
        children.append(s)
    return Compound(children=children)


def find_part(specs: Optional[list[PartSpec]], part: str) -> PartSpec:
    if not specs:
        raise ValueError(f"No part '{part}': this design is a single shape")
    for p in specs:
        if p.name == part:
            return p
    raise ValueError(f"No part '{part}'. Parts: {', '.join(p.name for p in specs)}")


# ── print orientation ─────────────────────────────────────

def _rotation_to_down(n) -> Any:
    """A Location rotating unit vector ``n`` onto -Z."""
    import math

    from build123d import Location, Vector

    down = Vector(0, 0, -1)
    n = Vector(n).normalized()
    dot = max(-1.0, min(1.0, n.dot(down)))
    if dot > 1 - 1e-9:
        return Location()
    if dot < -1 + 1e-9:  # facing up: flip about X
        return Location((0, 0, 0), (1, 0, 0), 180)
    axis = n.cross(down).normalized()
    angle = math.degrees(math.acos(dot))
    return Location((0, 0, 0), (axis.X, axis.Y, axis.Z), angle)


def print_orient(spec: PartSpec) -> tuple[Any, dict]:
    """The part stood on the bed: rotated, dropped to Z=0, centred on XY.

    Returns (shape, info) where info says how it was oriented.
    """
    from build123d import Location, Rot

    shape = spec.shape
    info: dict[str, Any] = {}
    if spec.print_rotation is not None:
        rx, ry, rz = spec.print_rotation
        shape = Rot(rx, ry, rz) * shape
        info = {"orientation": "print_rotation", "rotation": list(spec.print_rotation)}
    else:
        shape, info = _lay_flat(shape)
    bb = shape.bounding_box()
    shape = Location((-(bb.min.X + bb.max.X) / 2, -(bb.min.Y + bb.max.Y) / 2, -bb.min.Z)) * shape
    return shape, info


def _lay_flat(shape: Any, tries: int = 8) -> tuple[Any, dict]:
    """Rotate so the largest planar face that can rest on the bed faces
    down. A face can rest on the bed when, turned down, it is the
    lowest point of the part (no concave floor inside a cup)."""
    try:
        planar = [f for f in shape.faces() if str(f.geom_type).split(".")[-1].upper() == "PLANE"]
    except Exception:
        planar = []
    planar.sort(key=lambda f: f.area, reverse=True)
    for f in planar[:tries]:
        try:
            n = f.normal_at(f.center())
            rot = _rotation_to_down(n)
            turned = rot * shape
            z_face = (rot * f).bounding_box()
            z_all = turned.bounding_box()
            if abs(z_face.max.Z - z_all.min.Z) < 0.05 and abs(z_face.min.Z - z_all.min.Z) < 0.05:
                return turned, {
                    "orientation": "largest_flat_face",
                    "face_normal": [round(n.X, 4), round(n.Y, 4), round(n.Z, 4)],
                    "face_area_mm2": round(f.area, 2),
                }
        except Exception:
            continue
    return shape, {"orientation": "as_modeled"}


# ── fit between parts, print plate (phase A3) ─────────────

def _box_gap(a: Any, b: Any) -> float:
    """Gap between two bounding boxes (0 when they overlap)."""
    import math

    ba, bb = a.bounding_box(), b.bounding_box()
    d = [
        max(0.0, bb.min.X - ba.max.X, ba.min.X - bb.max.X),
        max(0.0, bb.min.Y - ba.max.Y, ba.min.Y - bb.max.Y),
        max(0.0, bb.min.Z - ba.max.Z, ba.min.Z - bb.max.Z),
    ]
    return math.sqrt(sum(x * x for x in d))


def check_parts(
    specs: list[PartSpec],
    min_clearance_mm: float = 0.2,
    part_a: Optional[str] = None,
    part_b: Optional[str] = None,
    near_mm: float = 2.0,
) -> dict:
    """Do the parts of one design fit together where they are modeled
    (assembled)? Every pair whose bounding boxes come within
    ``min_clearance_mm + near_mm`` is checked with fit_check; pairs
    further apart can't touch and are only counted.

    Each pair gets a ``fit``: "interferes" (they overlap: an issue),
    "tight" (closer than min_clearance_mm without touching: an issue),
    "touching" (they meet: usually a part seated on another, not an
    issue) or "clear". ``part_a`` / ``part_b`` narrow it to one part's
    pairs or one pair.
    """
    from .fit_check import check_fit

    if not specs or len(specs) < 2:
        raise ValueError("Fit between parts needs a design made of two or more parts")
    if min_clearance_mm < 0:
        raise ValueError("min_clearance_mm must be >= 0")
    for want in (part_a, part_b):
        if want is not None:
            find_part(specs, want)
    if part_a and part_b and part_a == part_b:
        raise ValueError("part_a and part_b must be different parts")
    pairs, far = [], 0
    for i, a in enumerate(specs):
        for b in specs[i + 1:]:
            names = {a.name, b.name}
            if part_a and part_a not in names:
                continue
            if part_b and part_b not in names:
                continue
            if _box_gap(a.shape, b.shape) > min_clearance_mm + near_mm:
                far += 1
                continue
            r = check_fit(a.shape, b.shape, min_clearance_mm=min_clearance_mm)
            r.pop("offset_b", None)
            if r["interferes"]:
                fit = "interferes"
            elif r["contact"]:
                fit = "touching"
            elif not r["ok"]:
                fit = "tight"
            else:
                fit = "clear"
            pairs.append({"a": a.name, "b": b.name, "fit": fit, **r})
    issues = [f"{p['a']} / {p['b']}: {msg}" for p in pairs if p["fit"] in ("interferes", "tight")
              for msg in p["issues"]]
    return {
        "min_clearance_mm": min_clearance_mm,
        "pairs": pairs,
        "far_pairs": far,
        "ok": not issues,
        "issues": issues,
    }


def side_by_side(prefix: str, specs: list[PartSpec], gap_mm: float = 5.0) -> list[tuple]:
    """Every part laid flat in its print orientation, placed in a row
    along X ``gap_mm`` apart and centred on the origin, as
    ``[(f"{prefix}_{part}", shape, offset_xyz)]`` for one 3MF. No bed
    size: laying parts out on plates is the slicer's (or Parsec's) job."""
    if not specs:
        raise ValueError(
            "all_parts needs a design made of parts(...); this one is a single shape"
        )
    row, x = [], 0.0
    for p in specs:
        shape = print_orient(p)[0]
        bb = shape.bounding_box()
        row.append((f"{prefix}_{p.name}", shape, [x - bb.min.X, -(bb.min.Y + bb.max.Y) / 2, 0.0]))
        x += bb.size.X + gap_mm
    shift = (x - gap_mm) / 2
    return [(n, s, (o[0] - shift, o[1], o[2])) for n, s, o in row]
