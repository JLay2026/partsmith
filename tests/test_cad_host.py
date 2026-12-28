# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""The CAD worker is stopped at its limits and the server carries on.

A stand-in build123d, so no CAD stack is needed; the worker process, the
kills and the stack traces are real. tests/integration/test_cad_limits.py
does the same with real CAD calls against a container.
"""

import threading
import time

import pytest

from src import cad_host
from src.cad_host import CADHost, CADStopped, budgeted, render_3d
from src.design_store import DesignStore
from src.versions import Versions

BUILD123D = '''
import ctypes

class _P:
    X = Y = Z = 0.0

class _Box:
    min = max = _P

class Shape:
    area = 1.0
    def __init__(self, volume=0.0):
        self.volume = volume
    def bounding_box(self):
        return _Box
    def faces(self):
        return [1]
    edges = vertices = faces

class Part(Shape): pass
class Solid(Shape): pass
class Compound(Shape): pass

def Box(x, y, z):
    return Part(float(x * y * z))

def fillet(shape, radius):
    """Native code that never returns and never lets go of the GIL."""
    while True:
        ctypes.PyDLL(None).sleep(60)

Shape.hang = lambda self: fillet(self, 1)

def crash():
    ctypes.string_at(0)

Shape.wrapped = property(lambda self: self)
'''
MESHER = '''
class BRepMesh_IncrementalMesh:
    def __init__(self, shape, *args):
        self.shape = shape
    def Perform(self):
        if self.shape.volume == 7:
            self.shape.hang()
'''
WRITER = '''
class StlAPI_Writer:
    def Write(self, shape, path):
        open(path, "w").write(f"solid {shape.volume}")
        return True
'''

HANG = "def make():\n    part = Box(1, 2, 3)\n    return fillet(part, 4)\n\nresult = make()\n"


@pytest.fixture
def host(tmp_path, monkeypatch):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "build123d.py").write_text(BUILD123D)
    (stubs / "numpy.py").write_text("")
    (stubs / "OCP").mkdir()
    (stubs / "OCP" / "BRepMesh.py").write_text(MESHER)
    (stubs / "OCP" / "StlAPI.py").write_text(WRITER)
    monkeypatch.setenv("PYTHONPATH", str(stubs))
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 20.0)
    h = CADHost(workspace=tmp_path / "ws")
    assert h.execute_code("result = Box(1, 2, 3)", "box")["geometry"]["volume_mm3"] == 6.0
    yield h
    h.stop()


def _stl(host, name="box"):
    return host.export(name, "stl").read_text()


def test_same_answers_as_the_engine(host):
    assert host.get().name == host.get("box").name == "box"
    assert [(m["name"], m["active"]) for m in host.list_all()] == [("box", True)]
    assert host.measure("box")["volume_mm3"] == 6.0
    assert host.measure("nope") == {"error": "No model 'nope' found"}
    assert _stl(host) == "solid 6.0"
    with pytest.raises(ValueError, match="No model 'nope' available"):
        host.export("nope")
    bad = host.execute_code("x = 1\nresult = Box(1, nope, 3)", "box")
    assert bad["error"].startswith("NameError") and "line 2" in bad["error"]
    assert bad["troubleshooting"]["kind"] == "error" and bad["troubleshooting"]["line"] == 2
    assert "troubleshooting" not in host.execute_code("result = Box(1, 2, 3)", "box")
    assert host.execute_code("result = Box(1, 1, 1)", "../x")["error"].startswith("Invalid")
    assert host.execute_code("print('hi')", "none")["stdout"].startswith("hi\n")
    assert host.execute_code("exit(3)", "quit")["error"] == "SystemExit: 3"
    assert host.measure("box")["volume_mm3"] == 6.0  # none of those replaced it


def test_a_hang_is_stopped_and_names_the_line(host, monkeypatch, caplog):
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 2.0)
    t = time.monotonic()
    r = host.execute_code(HANG, "box")
    assert time.monotonic() - t < 4
    assert r["success"] is False and r["geometry"] is None
    assert r["error"].startswith("BuildTimeout: stopped after 2 s at line 3, in fillet")
    help_ = r["troubleshooting"]
    assert (help_["kind"], help_["line"], help_["operation"]) == ("timeout", 3, "fillet")
    assert help_["source"] == "return fillet(part, 4)" and help_["limit_s"] == 2.0
    assert help_["previous_model"] == "kept" and "radius" in help_["likely_cause"]
    assert help_["try"][0].startswith("Do not send the same request")
    status = host.status()
    assert status["jobs_stopped"] == 1 and status["last_stop"]["operation"] == "fillet"
    assert "line=3 operation=fillet" in caplog.text
    assert "return fillet" not in caplog.text  # the log carries a hash, not the code

    # The good version of the same name is still there, rebuilt from source.
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 20.0)
    assert host._loaded == set()
    assert _stl(host) == "solid 6.0"


def test_a_stopped_build_is_not_kept_as_a_version(host, tmp_path, monkeypatch):
    versions = Versions(host, DesignStore(tmp_path / "ws"))
    assert versions.run("result = Box(1, 2, 3)", "box", save=True)["version"] == 1
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 2.0)
    r = versions.run(HANG, "box", save=True)
    assert r["troubleshooting"]["kind"] == "timeout" and "version" not in r
    assert "build failed" in r["version_note"]
    assert versions.store.list_versions("box") == [1]


def test_an_endless_python_loop_is_stopped(host, monkeypatch):
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 2.0)
    r = host.execute_code("x = 0\nwhile True:\n    x += 1", "loop")
    assert r["error"].startswith("BuildTimeout") and "at line " in r["error"]


def test_a_crash_is_reported_and_recovered(host):
    r = host.execute_code("a = 1\nresult = crash()", "box")
    assert r["error"].startswith("WorkerCrashed") and "at line 2" in r["error"]
    assert _stl(host) == "solid 6.0"


def test_the_memory_limit_stops_only_the_worker(host, monkeypatch):
    monkeypatch.setattr(cad_host, "WORKER_MEMORY_MB", 300)
    code = (
        "import time\nkept = []\n"
        "while True:\n    kept.append(b'x' * 2**24)\n    time.sleep(0.01)"
    )
    r = host.execute_code(code, "big")
    assert r["error"].startswith("BuildOutOfMemory") and "at line " in r["error"]
    assert _stl(host) == "solid 6.0"


def test_a_worker_left_large_is_replaced(host, monkeypatch):
    monkeypatch.setattr(cad_host, "WORKER_MEMORY_MB", 300)
    pid = host._proc.pid
    code = "import builtins\nbuiltins.kept = b'x' * (220 * 2**20)\nresult = Box(2, 2, 2)"
    assert host.execute_code(code, "leaky")["success"]
    assert host._proc.pid != pid
    assert _stl(host) == "solid 6.0"


def test_a_worker_that_died_while_idle_is_not_the_callers_problem(host):
    host._proc.kill()
    host._proc.wait()
    assert _stl(host) == "solid 6.0"


def test_models_the_worker_dropped_are_rebuilt(host, monkeypatch):
    # More models than the worker keeps: its LRU has evicted "box".
    monkeypatch.setattr(cad_host, "MAX_MODELS", 40)
    for i in range(33):
        host.execute_code(f"result = Box(1, 1, {i + 1})", f"m{i}")
    assert "box" in host._loaded and _stl(host) == "solid 6.0"


def test_the_registry_is_capped(host, monkeypatch):
    monkeypatch.setattr(cad_host, "MAX_MODELS", 2)
    for i in range(3):
        host.execute_code("result = Box(1, 1, 1)", f"m{i}")
    assert list(host.models) == ["m1", "m2"]


def test_waiting_counts_and_other_requests_are_not_blocked(host, monkeypatch):
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 3.0)
    first = {}
    hang = threading.Thread(target=lambda: first.update(host.execute_code(HANG, "hang")))
    hang.start()
    time.sleep(0.5)
    t = time.monotonic()
    assert host.list_all() and host.get("box")
    assert time.monotonic() - t < 0.2
    # Queued behind the hang with a shorter limit: refused, not killed for it.
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 1.0)
    with pytest.raises(CADStopped) as e:
        host.export("box")
    assert e.value.kind == "busy"
    assert e.value.troubleshooting["try"][0] == "Send the same request again."
    assert host.status()["state"] == "busy"
    hang.join()
    assert first["error"].startswith("BuildTimeout")


def test_one_limit_covers_everything_a_request_does(host, monkeypatch):
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 2.0)

    @budgeted
    def request():
        host.execute_code("import time\ntime.sleep(1.2)\nresult = Box(1, 1, 1)", "slow")
        return host.execute_code("import time\ntime.sleep(1.2)", "slower")

    assert "BuildTimeout" in request()["error"]


def test_errors_keep_their_type(host):
    with pytest.raises(RuntimeError, match="ModuleNotFoundError|ImportError|AttributeError"):
        render_3d(host.get("box").shape, view="iso")  # no matplotlib behind the stand-in
    with pytest.raises(ValueError, match="Unsupported format"):
        host.export("box", "obj")


def test_a_stopped_mesh_says_what_to_do_about_the_shape(host, monkeypatch):
    host.execute_code("result = Box(7, 1, 1)", "heavy")
    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 2.0)
    with pytest.raises(CADStopped) as e:
        host.export("heavy")
    help_ = e.value.troubleshooting
    assert help_["operation"] == "mesh" and "line" not in help_
    assert any("ruled=True" in step for step in help_["try"])


def test_worker_that_cannot_start_says_so(tmp_path, monkeypatch):
    (tmp_path / "build123d.py").write_text("raise SystemExit(7)")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    h = CADHost(workspace=tmp_path / "ws")
    r = h.execute_code("result = 1", "x")
    assert r["error"] == "WorkerCrashed: the CAD process failed to start (exit code 7)."


def test_mcp_tools_leave_the_event_loop_free(host, tmp_path, monkeypatch):
    pytest.importorskip("mcp.server.fastmcp", exc_type=ImportError)
    import anyio

    from src.mcp_transport import build_mcp

    monkeypatch.setattr(cad_host, "OP_TIMEOUT_S", 2.0)
    store = DesignStore(tmp_path)
    mcp = build_mcp(host, tmp_path, store, Versions(host, store))

    async def main():
        tools = {t.name: t for t in await mcp.list_tools()}
        assert len(tools) == 21
        create = tools["partsmith_create_model"]
        assert set(create.inputSchema["properties"]) == {
            "code", "name", "include_preview", "message", "save"}
        assert create.description.startswith("Execute build123d Python code")
        async with anyio.create_task_group() as tg:
            tg.start_soon(mcp.call_tool, "partsmith_create_model", {"code": HANG, "name": "h"})
            await anyio.sleep(0.5)
            t = time.monotonic()
            health = await mcp.call_tool("partsmith_health", {})
            assert '"busy"' in str(health)
            assert time.monotonic() - t < 0.3

    anyio.run(main)
