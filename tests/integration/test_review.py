# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Integration: one review call gives the numbers, the issues and a picture."""

import base64
import json

import requests

from .test_mcp_tools import _create, _initialize, _rpc
from .test_renders import _png_size

_TWO = "from build123d import *\nresult = Box(20, 20, 20) + Pos(40, 0, 0) * Box(10, 10, 10)"
_HOLLOW = "from build123d import *\nresult = Box(40, 40, 40) - Box(20, 20, 20)"


def _review(url, **args):
    r = _rpc(url, "tools/call", {"name": "partsmith_review", "arguments": args}, req_id=5)
    content = r.json()["result"]["content"]
    assert [c["type"] for c in content] == ["text", "image"], str(content)[:300]
    assert content[1]["mimeType"] == "image/png"
    png = base64.b64decode(content[1]["data"])
    assert _png_size(png) == (1550, 606)
    return json.loads(content[0]["text"]), png


def test_review_flags_bodies_that_did_not_join(partsmith_url):
    assert _initialize(partsmith_url).status_code == 200
    _create(partsmith_url, _TWO, "ci-review-two", 2)
    report, _ = _review(partsmith_url, name="ci-review-two")
    assert report["bodies"] == 2 and report["ok"] is False
    assert any("separate bodies" in i for i in report["issues"]), report
    report, _ = _review(partsmith_url, name="ci-review-two", bodies=2)
    assert report["ok"] is True, report


def test_review_counts_a_cavity_and_not_as_a_body(partsmith_url):
    assert _initialize(partsmith_url).status_code == 200
    _create(partsmith_url, _HOLLOW, "ci-review-hollow", 2)
    report, _ = _review(partsmith_url, name="ci-review-hollow")
    assert (report["bodies"], report["sealed_cavities"]) == (1, 1), report
    assert report["ok"] is True and report["notes"], report
    assert abs(report["volume_mm3"] - 56000) < 1


def test_review_over_rest_matches_mcp(partsmith_url):
    assert _initialize(partsmith_url).status_code == 200
    _create(partsmith_url, _HOLLOW, "ci-review-rest", 2)
    report, png = _review(partsmith_url, name="ci-review-rest")
    r = requests.post(f"{partsmith_url}/review", json={"name": "ci-review-rest"}, timeout=60)
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert base64.b64decode(body.pop("base64")) == png
    assert body.pop("path").endswith("ci-review-rest_review.png")
    assert body == report


def test_review_of_an_open_surface_is_an_answer(partsmith_url):
    """No volume and no bodies: say so, do not fail."""
    assert _initialize(partsmith_url).status_code == 200
    code = "from build123d import *\nresult = Plane.XY * Rectangle(50, 20)"
    _create(partsmith_url, code, "ci-review-sheet", 2)
    report, _ = _review(partsmith_url, name="ci-review-sheet")
    assert report["ok"] is False and report["is_watertight"] is False, report
