# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
The server's side of the CAD worker (``cad_worker.py``).

Why: OpenCascade calls can run for minutes or never return, they hold the
interpreter lock while they do, and they can use all the memory there is.
Run inside the server, one such call stopped every request, /health
included, until the container was restarted.

``CADHost`` has ``CADEngine``'s methods, but the work happens in a separate
process with a time and a memory limit. Past either, the process is killed
and a new one started. The server keeps each model's source, so a model the
old worker held is rebuilt when it is next used.

One job runs at a time; others wait, and the wait counts toward their limit.
"""

from __future__ import annotations

import contextvars
import functools
import hashlib
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, Callable, Optional

from .cad_engine import MAX_MODELS
from .troubleshooting import advise, advise_on_error

log = logging.getLogger("partsmith.cad")

# Below the 60 s after which MCP gateways and clients commonly give up, so
# the caller gets our error and not theirs.
OP_TIMEOUT_S = float(os.environ.get("PARTSMITH_OP_TIMEOUT_S", "45"))
# Resident memory of the worker, MiB; 0 turns the check off. Keep it below
# the container's own limit.
WORKER_MEMORY_MB = int(os.environ.get("PARTSMITH_WORKER_MEMORY_MB", "1536"))

_POLL_S = 0.1
_MIN_RUN_S = 0.5
# Operations that turn a shape into triangles before anything else.
_MESHES = {
    "render_2d", "render_3d", "render_drawing", "render_multiview", "render_section",
    "printability", "review", "export", "export_plate",
}
BUSY = "earlier CAD work used up the time limit, so this request never ran. Send it again."
_deadline: contextvars.ContextVar[Optional[float]] = contextvars.ContextVar(
    "partsmith_deadline", default=None
)


class CADStopped(Exception):
    """A CAD job did not finish. ``kind`` is timeout, memory, crashed or busy."""

    TITLES = {
        "timeout": "BuildTimeout",
        "memory": "BuildOutOfMemory",
        "crashed": "WorkerCrashed",
        "busy": "ServerBusy",
    }

    def __init__(self, kind: str, message: str, **details):
        self.kind = kind
        self.troubleshooting = advise(kind, **details)
        super().__init__(f"{self.TITLES[kind]}: {message}")


@dataclass
class ShapeRef:
    """Stands in for a shape that lives in the worker."""

    host: CADHost
    name: str


@dataclass
class ModelRecord:
    """What the server keeps of a model: enough to list it and rebuild it."""

    name: str
    code: str
    geometry: Optional[dict]
    shape: ShapeRef
    timestamp: float = field(default_factory=time.time)

    def to_summary(self) -> dict:
        return {"name": self.name, "timestamp": self.timestamp, "geometry": self.geometry}


def budgeted(fn: Callable) -> Callable:
    """Give everything ``fn`` asks of the worker one shared time limit."""

    @functools.wraps(fn)
    def run(*args, **kwargs):
        if _deadline.get() is not None:
            return fn(*args, **kwargs)
        token = _deadline.set(time.monotonic() + OP_TIMEOUT_S)
        try:
            return fn(*args, **kwargs)
        finally:
            _deadline.reset(token)

    return run


class CADHost:
    """``CADEngine``'s interface over a worker process that can be killed."""

    def __init__(self, workspace: Path = Path("/workspace")):
        self.workspace = Path(workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.models: OrderedDict[str, ModelRecord] = OrderedDict()
        self.active: Optional[str] = None
        self._registry = threading.RLock()  # models, active
        self._job = threading.Lock()  # the worker: one job at a time
        self._proc: Optional[subprocess.Popen] = None
        self._conn: Optional[Connection] = None
        self._trace: Any = None
        self._ready = False
        self._loaded: set[str] = set()
        self._stops = 0
        self._last_stop: Optional[dict] = None

    # ── CADEngine's interface ───────────────────────────────

    def execute_code(self, code: str, name: str = "default") -> dict:
        try:
            result, _ = self._submit("build", [], code, name, source=code)
        except CADStopped as e:
            return {
                "success": False, "stdout": "", "error": str(e), "geometry": None,
                "troubleshooting": e.troubleshooting,
            }
        if not result["success"]:
            result["troubleshooting"] = advise_on_error(result["error"] or "", code)
        return result

    def get(self, name: Optional[str] = None) -> Optional[ModelRecord]:
        with self._registry:
            name = name or self.active
            record = self.models.get(name) if name else None
            if record is not None:
                self.models.move_to_end(name)
            return record

    def list_all(self) -> list[dict]:
        with self._registry:
            return [
                {**r.to_summary(), "active": k == self.active} for k, r in self.models.items()
            ]

    def measure(self, name: Optional[str] = None) -> dict:
        record = self.get(name)
        if record is None:
            return {"error": f"No model '{name or 'active'}' found"}
        return self._submit("measure", [record.name], record.name)

    def export(self, name: Optional[str] = None, format: str = "stl") -> Path:
        record = self.get(name)
        if record is None:
            raise ValueError(f"No model '{name or 'active'}' available")
        return self._submit("export", [record.name], record.name, format)

    def export_plate(self, names: list[str], **kwargs) -> tuple[Path, dict]:
        for n in names:
            if self.get(n) is None:
                raise ValueError(f"No model '{n}' available")
        # A list the engine will refuse is not worth loading models for.
        needed = names if len(set(names)) == len(names) <= 16 else []
        return self._submit("export_plate", needed, names, **kwargs)

    def status(self) -> dict:
        """The worker's state, for health checks. Never waits for a job."""
        proc = self._proc  # read once: a job may replace it
        if self._job.locked():
            state = "busy"
        elif proc is None or proc.poll() is not None:
            state = "not started"  # the next job starts one
        else:
            state = "idle"
        return {"state": state, "jobs_stopped": self._stops, "last_stop": self._last_stop}

    def stop(self) -> None:
        """Stop the worker. The next job starts a new one."""
        with self._job:
            self._kill()

    # ── running a job ───────────────────────────────────────

    @budgeted
    def _submit(self, op: str, names: list[str], *args, source: str = "", **kwargs) -> Any:
        """Run ``op`` in the worker once every model in ``names`` is loaded there."""
        deadline = _deadline.get()
        asked = time.monotonic()
        if not self._job.acquire(timeout=max(0.0, deadline - asked)):
            raise CADStopped("busy", BUSY)
        try:
            waited = time.monotonic() - asked
            self._await_worker(deadline)
            if deadline - time.monotonic() < _MIN_RUN_S:
                raise CADStopped("busy", BUSY)  # don't start what can't finish
            for _ in range(2):  # twice only if the worker had dropped a model
                for n in names:
                    self._load(n, deadline, waited)
                status, value = self._exchange(
                    (op, names, args, kwargs), deadline, waited, op, source
                )
                if status != "missing":
                    break
                self._loaded.difference_update(value)
            if status == "error":
                kind, text = value
                raise {"ValueError": ValueError, "OSError": OSError}.get(kind, RuntimeError)(text)
            if status == "missing":
                raise RuntimeError(f"Models could not be kept loaded: {', '.join(value)}")
            if op == "build" and value[1]:
                # Before the next job can run, so that the source kept here
                # is always the one the worker's shape was made from.
                self._register(name=args[1], code=source, geometry=value[0]["geometry"])
            self._recycle_if_large()
            return value
        finally:
            self._job.release()

    def _register(self, name: str, code: str, geometry: Optional[dict]) -> None:
        self._loaded.add(name)
        with self._registry:
            self.models[name] = ModelRecord(name, code, geometry, ShapeRef(self, name))
            self.models.move_to_end(name)  # touch -> most-recently-used
            while len(self.models) > MAX_MODELS:
                evicted, _ = self.models.popitem(last=False)
                if self.active == evicted:
                    self.active = None
            self.active = name

    def _load(self, name: str, deadline: float, waited: float) -> None:
        """Rebuild a model the current worker does not hold."""
        if name in self._loaded:
            return
        with self._registry:
            code = self.models[name].code if name in self.models else None
        if code is None:
            raise ValueError(f"No model '{name}' available")
        _, (result, registered) = self._exchange(
            ("build", [], (code, name), {}), deadline, waited, f"rebuilding model '{name}'", code
        )
        if not registered:
            raise ValueError(f"Model '{name}' could not be rebuilt: {result['error']}")
        self._loaded.add(name)

    def _exchange(
        self, job: tuple, deadline: float, waited: float, doing: str, source: str
    ) -> tuple:
        """Send one job and wait for the reply, the deadline or the memory limit."""
        started = time.monotonic()
        os.ftruncate(self._trace.fileno(), 0)
        try:
            self._conn.send(job)
            while True:
                left = deadline - time.monotonic()
                if self._conn.poll(max(0.0, min(_POLL_S, left))):
                    return self._conn.recv()
                if left <= 0:
                    kind = "timeout"
                    break
                if WORKER_MEMORY_MB and self._memory_mb() > WORKER_MEMORY_MB:
                    kind = "memory"
                    break
        except (EOFError, OSError):
            kind = "crashed"
        ran = time.monotonic() - started
        where = self._where(source, ask=kind != "crashed")
        code = self._kill()
        self._start()  # ready sooner for whoever is next

        # An operation on a loaded shape has no line of the caller's code.
        operation = where.get("operation") or ("mesh" if job[0] in _MESHES else job[0])
        self._stops += 1
        self._last_stop = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind, "operation": operation, "line": where.get("line"),
        }
        with self._registry:
            named = job[2][1] if job[0] == "build" else None
            kept = "kept" if named in self.models else "none" if named else None
        place = f" at line {where['line']}, in {where['operation']}" if where else f" ({doing})"
        if kind == "timeout":
            message = f"stopped after {ran:.0f} s{place}; the limit is {OP_TIMEOUT_S:g} s"
            if waited > 1:
                message += f", of which {waited:.0f} s went on waiting for earlier work"
        elif kind == "memory":
            message = f"stopped after {ran:.0f} s{place}; it used more than {WORKER_MEMORY_MB} MiB"
        elif code == -signal.SIGKILL:
            message = f"the CAD process was killed after {ran:.0f} s{place}, most likely for memory"
        else:
            message = f"the CAD process ended after {ran:.0f} s{place} (exit code {code})"
        message += ". The server is running and earlier models are kept."
        # Not the code itself: the hash is enough to match a caller's copy.
        log.warning(
            "CAD job stopped: kind=%s job=%s line=%s operation=%s ran_s=%.1f waited_s=%.1f "
            "code_sha256=%s",
            kind, doing, where.get("line"), where.get("operation"), ran, waited,
            hashlib.sha256(source.encode()).hexdigest() if source else None,
        )
        limit = {
            "timeout": {"limit_s": OP_TIMEOUT_S}, "memory": {"limit_mb": WORKER_MEMORY_MB},
        }.get(kind)
        raise CADStopped(
            kind, message, operation=operation, line=where.get("line"),
            source=where.get("source", ""), ran_s=ran, waited_s=waited, limit=limit,
            previous_model=kept,
        )

    # ── the worker process ──────────────────────────────────

    def _start(self) -> None:
        self._trace = tempfile.TemporaryFile()
        ours, theirs = socket.socketpair()
        root = str(Path(__file__).resolve().parent.parent)
        path = os.pathsep.join(p for p in (os.environ.get("PYTHONPATH"), root) if p)
        with theirs:
            self._proc = subprocess.Popen(
                [
                    sys.executable, "-m", f"{__package__}.cad_worker",
                    str(theirs.fileno()), str(self._trace.fileno()),
                ],
                pass_fds=(theirs.fileno(), self._trace.fileno()),
                stdin=subprocess.DEVNULL,
                env={
                    **os.environ,
                    "PYTHONPATH": path,
                    "PARTSMITH_WORKER_WORKSPACE": str(self.workspace),
                },
                start_new_session=True,  # so a kill takes any children too
            )
        self._conn = Connection(ours.detach())
        self._ready = False
        self._loaded = set()

    def _await_worker(self, deadline: float) -> None:
        """Have a live, ready worker, or raise. A slow start is not killed."""
        if self._proc is not None and self._proc.poll() is not None:
            log.warning("CAD worker had exited with code %s; starting another", self._kill())
        if self._proc is None:
            self._start()
        if self._ready:
            return
        try:
            if not self._conn.poll(max(0.0, deadline - time.monotonic())):
                raise CADStopped("busy", "the CAD process is still starting. Send it again.")
            self._conn.recv()
        except (EOFError, OSError):
            raise CADStopped(
                "crashed", f"the CAD process failed to start (exit code {self._kill()})."
            ) from None
        self._ready = True

    def _kill(self) -> Optional[int]:
        """Kill the worker and its children; returns its exit code."""
        proc, self._proc = self._proc, None
        if proc is None:
            return None
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        code = proc.wait()
        self._conn.close()
        self._trace.close()
        self._loaded = set()
        return code

    def _memory_mb(self) -> int:
        try:
            with open(f"/proc/{self._proc.pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1]) // 1024
        except (OSError, ValueError):
            pass  # not Linux, or the worker has just died
        return 0

    def _recycle_if_large(self) -> None:
        """OpenCascade does not give all its memory back; a new process does."""
        if WORKER_MEMORY_MB and self._memory_mb() > WORKER_MEMORY_MB * 2 // 3:
            log.info("CAD worker holds %d MiB; starting a fresh one", self._memory_mb())
            self._kill()
            self._start()

    def _where(self, source: str, ask: bool) -> dict:
        """The caller's line the worker was on, from the stack it writes."""
        fd = self._trace.fileno()
        if ask:
            try:
                self._proc.send_signal(signal.SIGUSR1)
            except ProcessLookupError:
                pass
            size = 0
            for _ in range(10):  # until it has stopped growing, at most 0.5 s
                time.sleep(0.05)
                before, size = size, os.fstat(fd).st_size
                if size and size == before:
                    break
        text = os.pread(fd, 1 << 20, 0).decode(errors="replace").lstrip("\0")
        frames = re.findall(r'File "(.*?)", line (\d+) in (\S+)', text)  # innermost first
        for i, (filename, line, function) in enumerate(frames):
            if filename == "<string>":  # how execute_code compiles the caller's code
                lines = source.splitlines()
                n = int(line)
                return {
                    "line": n,
                    "source": lines[n - 1].strip() if 0 < n <= len(lines) else "",
                    "operation": frames[i - 1][2] if i else function,
                }
        return {}


# ── shape operations ────────────────────────────────────────
# Same names and arguments as the functions they run in the worker.


def _shape_op(op: str) -> Callable:
    def run(*shapes: ShapeRef, **kwargs) -> Any:
        return shapes[0].host._submit(op, [s.name for s in shapes], **kwargs)

    run.__name__ = op
    return run


render_2d = _shape_op("render_2d")
render_3d = _shape_op("render_3d")
render_drawing = _shape_op("render_drawing")
render_multiview = _shape_op("render_multiview")
render_section = _shape_op("render_section")
analyze_printability = _shape_op("printability")
review = _shape_op("review")
check_fit = _shape_op("check_fit")
