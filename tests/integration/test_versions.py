# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Integration (#51): builds kept as versions, over REST and MCP against a
real container. It runs without PARTSMITH_AUTOSAVE, so builds pass save=True."""

import requests

from .test_mcp_tools import _initialize, _rpc, _tool_result_dict

NAME = "ci-versions-box"


def _tool(url, tool, **args):
    assert _initialize(url).status_code == 200
    r = _rpc(url, "tools/call", {"name": tool, "arguments": args}, req_id=2)
    assert r.status_code == 200, r.text[:300]
    return _tool_result_dict(r.json())


def test_builds_become_versions_over_rest_and_mcp(partsmith_url):
    url = partsmith_url
    requests.delete(f"{url}/design/{NAME}", timeout=30)
    try:
        r = requests.post(f"{url}/model/create", json={
            "name": NAME, "code": "result = Box(1, 2, 3)", "save": True, "message": "first",
        }, timeout=60).json()
        assert r["success"] and r["version"] == 1, r
        r = _tool(url, "partsmith_modify_model", name=NAME, code="result = Box(1, 2, 4)",
                  save=True, message="taller")
        assert r["version"] == 2, r
        r = _tool(url, "partsmith_save_design", name=NAME, code="result = Box(1, 2, 5)",
                  message="taller still")
        assert r["metadata"]["parent"] == 2
        # Not asked to save, autosave off: nothing kept.
        r = _tool(url, "partsmith_modify_model", name=NAME, code="result = Box(9, 9, 9)")
        assert "version" not in r

        plain = {"name": NAME, "versions": [1, 2, 3]}
        assert _tool(url, "partsmith_list_versions", name=NAME) == plain
        assert requests.get(f"{url}/design/{NAME}/versions", timeout=30).json() == plain

        mcp = _tool(url, "partsmith_list_versions", name=NAME, history=True)
        rest = requests.get(f"{url}/design/{NAME}/versions?history=true", timeout=30).json()
        assert mcp == rest and mcp["versions"] == [1, 2, 3]
        assert [(h["message"], h["via"], h["parent"]) for h in mcp["history"]] == [
            ("first", "rest", None), ("taller", "mcp", 1), ("taller still", "mcp", 2)]
    finally:
        requests.delete(f"{url}/design/{NAME}", timeout=30)
