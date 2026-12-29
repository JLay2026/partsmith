# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
The CAD worker: the one process that loads build123d and holds shapes.

Started by ``cad_host.CADHost`` as ``python -m src.cad_worker <job fd>
<trace fd>``. It answers one job at a time over the job socket and can be
killed at any moment: everything it knows can be rebuilt from source.

This is a reliability boundary, not a security one. The worker runs as
the same user in the same container as the server; see SECURITY.md.
"""

from __future__ import annotations

import faulthandler
import importlib
import logging
import os
import signal
import sys
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from .cad_engine import CADEngine

# Operations that take shapes, as (module, function). Imported on first
# use, so a worker that only builds never loads matplotlib or trimesh.
SHAPE_OPS = {
    "render_2d": ("renderer", "render_2d"),
    "render_3d": ("renderer", "render_3d"),
    "render_drawing": ("renderer", "render_drawing"),
    "render_multiview": ("renderer", "render_multiview"),
    "render_section": ("renderer", "render_section"),
    "printability": ("printability", "analyze"),
    "review": ("review", "review"),
    "check_fit": ("fit_check", "check_fit"),
}


def _build(engine: CADEngine, code: str, name: str) -> tuple[dict, bool]:
    """Run code; also say whether it registered a new model."""
    before = engine.models.get(name)
    try:
        result = engine.execute_code(code, name)
    except SystemExit as e:  # exit() in a script ends the script, not us
        result = {
            "success": False, "stdout": "", "geometry": None,
            "error": f"SystemExit: {e.code}",
        }
    after = engine.models.get(name)
    return result, after is not None and after is not before


def _run(engine: CADEngine, op: str, names: list[str], args: tuple, kwargs: dict) -> Any:
    if op == "build":
        return _build(engine, *args)
    if op in SHAPE_OPS:
        module, function = SHAPE_OPS[op]
        fn = getattr(importlib.import_module(f".{module}", __package__), function)
        return fn(*(engine.models[n].shape for n in names), **kwargs)
    if op in ("measure", "export", "export_plate"):
        return getattr(engine, op)(*args, **kwargs)
    raise ValueError(f"Unknown operation: {op}")


def main(job_fd: int, trace_fd: int, workspace: str) -> None:
    # If the container runs out of memory, the kernel should pick this
    # process and not the server. Raising the score needs no privilege.
    try:
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    # The host asks for a stack with SIGUSR1 before it kills us. The handler
    # is C code: it answers even while native code holds the interpreter lock.
    faulthandler.enable(file=trace_fd)
    faulthandler.register(signal.SIGUSR1, file=trace_fd, all_threads=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    import build123d  # noqa: F401  slow; do it before saying we are ready

    engine = CADEngine(workspace=Path(workspace))
    conn = Connection(job_fd)
    conn.send(("ready", None))
    while True:
        try:
            op, names, args, kwargs = conn.recv()
        except EOFError:
            return  # the server is gone
        # The host tracks what is loaded here, but the LRU cap can differ.
        missing = [n for n in names if engine.get(n) is None]
        if missing:
            conn.send(("missing", missing))
            continue
        try:
            reply = ("ok", _run(engine, op, names, args, kwargs))
        except Exception as e:
            kind = next(
                (c.__name__ for c in (ValueError, OSError) if isinstance(e, c)), "RuntimeError"
            )
            text = str(e) if kind != "RuntimeError" else f"{type(e).__name__}: {e}"
            reply = ("error", (kind, text))
        conn.send(reply)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), os.environ["PARTSMITH_WORKER_WORKSPACE"])
