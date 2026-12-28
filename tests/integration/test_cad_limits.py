# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Integration: CAD work that hangs, crashes or eats memory is stopped,
and the server answers throughout.

Against a real container at its default limits, so the first test takes the
whole 45 s and the second nearly as long.
"""

import threading
import time

import requests

from .test_mcp_tools import _MCP_HEADERS, _tool_result_dict

# Native code that holds the interpreter lock, never returns and needs no
# memory: only the time limit can stop it.
HANG = """import ctypes
def hang():
    while True:
        ctypes.PyDLL(None).sleep(60)
result = hang()
"""

# Minutes of OpenCascade work that also holds the lock. Its memory grows, so
# which limit stops it depends on the machine.
FUSE = """balls = [Pos((i * 37) % 60 * 0.7, (i * 53) % 60 * 0.7, (i * 17) % 40 * 0.5) * Sphere(6)
         for i in range(500)]
def join():
    return balls[0].fuse(*balls[1:])
result = join()
"""


def _call(url, tool, timeout=60, **args):
    r = requests.post(
        f"{url}/mcp/", headers=_MCP_HEADERS, timeout=timeout,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": tool, "arguments": args}},
    )
    assert r.status_code == 200, r.text[:300]
    return _tool_result_dict(r.json())


def _keep(url, name):
    r = _call(url, "partsmith_create_model", name=name, code="result = Box(20, 30, 10)")
    assert r["success"], r


def _still_there(url, name):
    r = _call(url, "partsmith_measure_model", name=name)
    assert r["volume_mm3"] == 6000.0, r


def _stopped_while_the_server_answers(url, code):
    """Send ``code`` as a new version of a good model; return the failure."""
    _keep(url, "ci-kept")
    out = {}

    def build():
        t = time.monotonic()
        out.update(_call(url, "partsmith_modify_model", timeout=90, name="ci-kept", code=code))
        out["took"] = time.monotonic() - t

    job = threading.Thread(target=build)
    job.start()
    checks = 0
    while job.is_alive():
        assert requests.get(f"{url}/health", timeout=2).status_code == 200
        assert _call(url, "partsmith_health", timeout=2)["status"] == "ok"
        checks += 1
        time.sleep(1)
    assert checks > 5
    assert out["success"] is False
    assert out["took"] < 55  # under the 60 s most gateways allow
    help_ = out["troubleshooting"]
    assert help_["line"] == 4 and help_["previous_model"] == "kept" and help_["try"], help_
    _still_there(url, "ci-kept")
    # REST and MCP health tell the same story.
    worker = requests.get(f"{url}/health", timeout=5).json()["worker"]
    assert worker["jobs_stopped"] >= 1 and worker["last_stop"]["line"] == 4, worker
    assert _call(url, "partsmith_health")["worker"] == worker
    return out["error"]


def test_the_time_limit_stops_a_hang(partsmith_url):
    error = _stopped_while_the_server_answers(partsmith_url, HANG)
    assert error.startswith("BuildTimeout") and "at line 4, in hang" in error, error


def test_a_real_cad_call_is_stopped_and_named(partsmith_url):
    error = _stopped_while_the_server_answers(partsmith_url, FUSE)
    assert error.startswith(("BuildTimeout", "BuildOutOfMemory")), error
    assert "at line 4, in fuse" in error, error


def test_a_crash_is_reported_and_recovered(partsmith_url):
    _keep(partsmith_url, "ci-kept")
    r = requests.post(f"{partsmith_url}/model/create", timeout=60, json={
        "name": "ci-crash", "code": "import ctypes\nctypes.string_at(0)",
    }).json()
    assert r["success"] is False and r["error"].startswith("WorkerCrashed"), r
    assert "at line 2" in r["error"]
    _still_there(partsmith_url, "ci-kept")


def test_the_memory_limit_is_reported_and_recovered(partsmith_url):
    _keep(partsmith_url, "ci-kept")
    r = _call(partsmith_url, "partsmith_create_model", name="ci-big", code=(
        "import time\nkept = []\n"
        "while True:\n    kept.append(b'x' * 2**24)\n    time.sleep(0.005)"
    ))
    assert r["success"] is False and r["error"].startswith("BuildOutOfMemory"), r
    _still_there(partsmith_url, "ci-kept")


def test_rest_reports_a_stopped_job_as_an_error_status(partsmith_url):
    # Builds once; when it is rebuilt after a crash, it crashes too.
    marker = f"/tmp/ci-{time.time_ns()}"
    r = requests.post(f"{partsmith_url}/model/create", timeout=60, json={
        "name": "ci-once", "code": (
            "import ctypes, os\n"
            f"if os.path.exists('{marker}'):\n    ctypes.string_at(0)\n"
            f"open('{marker}', 'w').close()\nresult = Box(1, 1, 1)"
        ),
    }).json()
    assert r["success"], r
    requests.post(f"{partsmith_url}/model/create", timeout=60, json={
        "name": "ci-crash", "code": "import ctypes\nctypes.string_at(0)",
    })
    r = requests.post(f"{partsmith_url}/render/3d", timeout=60, json={"name": "ci-once"})
    assert r.status_code == 500 and r.json()["detail"].startswith("WorkerCrashed"), r.text[:300]
    assert r.json()["troubleshooting"]["kind"] == "crashed"
    # The same failure over MCP.
    m = _call(partsmith_url, "partsmith_render_3d", name="ci-once")
    assert m["error"].startswith("WorkerCrashed"), m
    assert m["troubleshooting"]["kind"] == "crashed"


def test_a_failed_fillet_gets_advice(partsmith_url):
    r = _call(partsmith_url, "partsmith_create_model", name="ci-fillet", code=(
        "part = Box(10, 10, 10)\nresult = fillet(part.edges(), 9)"
    ))
    assert r["success"] is False and r["troubleshooting"]["line"] == 2, r
    assert "radius" in r["troubleshooting"]["likely_cause"]
