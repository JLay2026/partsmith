# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Shape to triangles, at one precision for everything: renders, printability,
STL and 3MF. What is checked is then what is printed.

build123d meshes with a tolerance relative to each edge's length. Short
edges get a very small one, so a part with many of them (a smooth loft
through spline sections, say) can take minutes and all the memory there is.
Here the tolerance is a distance in mm, whatever the size of the edge.
"""

from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

# Furthest a triangle may lie from the true surface.
TOLERANCE_MM = float(os.environ.get("PARTSMITH_MESH_TOLERANCE_MM", "0.1"))
if not 0.001 <= TOLERANCE_MM <= 5:
    raise ValueError(f"PARTSMITH_MESH_TOLERANCE_MM must be 0.001 to 5, got {TOLERANCE_MM}")
# Largest turn between neighbouring triangles, in radians. It keeps small
# curves round, where the tolerance alone would allow a few flat sides.
ANGLE_RAD = 0.2


def write_stl(shape: Any, path: Path) -> None:
    """Write ``shape`` as a binary STL."""
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StlAPI import StlAPI_Writer

    # shape, tolerance, relative, angle, parallel
    BRepMesh_IncrementalMesh(shape.wrapped, TOLERANCE_MM, False, ANGLE_RAD, True).Perform()
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    if not writer.Write(shape.wrapped, str(path)):
        raise OSError(f"STL could not be written: {path}")


def to_trimesh(shape: Any) -> Any:
    """``shape`` as a trimesh.Trimesh, via a temporary STL."""
    import trimesh

    fd, tmp = tempfile.mkstemp(suffix=".stl")
    os.close(fd)
    try:
        write_stl(shape, Path(tmp))
        mesh = trimesh.load(tmp, force="mesh")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if isinstance(mesh, trimesh.Scene):
        mesh = trimesh.util.concatenate(mesh.dump())
    # At a pole or a cone's tip, corners a hair apart become one vertex and
    # leave triangles that are only a line. They have no area, but their edges
    # made a closed mesh look open (#66).
    a, b, c = mesh.faces.T
    mesh.update_faces((a != b) & (b != c) & (a != c))
    return mesh


@contextmanager
def absolute_mesher() -> Iterator[Any]:
    """A build123d ``Mesher`` whose tolerance is in mm, for 3MF.

    ``Mesher`` hard-codes the relative mode and offers no setting for it, so
    its mesh call is replaced while the context is open. The worker runs one
    job at a time, so nothing else sees that.
    ``tests/integration/test_mesh.py`` fails if a new build123d moves the call.
    """
    from build123d import mesher as module

    original = module.BRepMesh_IncrementalMesh

    def absolute(theShape, theLinDeflection, isRelative, theAngDeflection, isInParallel):
        return original(theShape, theLinDeflection, False, theAngDeflection, isInParallel)

    module.BRepMesh_IncrementalMesh = absolute
    try:
        yield module.Mesher()
    finally:
        module.BRepMesh_IncrementalMesh = original
