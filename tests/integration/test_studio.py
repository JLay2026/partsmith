# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Integration (v0.5.0): versions with messages, variables, comments and
the browser mesh, over REST and MCP against a real container.

The CI container runs without PARTSMITH_AUTOSAVE, so builds pass
save=True; it runs with PARTSMITH_UI=1 for the page check.
"""

import base64

import requests

from .test_mcp_tools import _initialize, _rpc, _tool_result_dict

CHUTE = """
w, d, h = row.w, row.d, vars.ci_fit.wall * 20
result = Box(w, d, h) - Box(w - 2 * vars.ci_fit.wall, d - 2 * vars.ci_fit.wall, h + 2)
"""


def _req(url, method, path, body=None):
    r = requests.request(method, f"{url}{path}", json=body, timeout=60)
    assert r.status_code < 400, f"{method} {path}: {r.status_code} {r.text[:400]}"
    return r.json()


def _tool(url, tool, **args):
    assert _initialize(url).status_code == 200
    r = _rpc(url, "tools/call", {"name": tool, "arguments": args}, req_id=2)
    assert r.status_code == 200, r.text[:300]
    return _tool_result_dict(r.json())


def _cleanup(url):
    requests.delete(f"{url}/design/ci-studio-chute", timeout=30)


def test_versions_variables_comments_roundtrip(partsmith_url):
    url = partsmith_url
    _cleanup(url)
    try:
        # The design's variables, set before its first build: one set over
        # REST, one over MCP.
        _req(url, "PATCH", "/design/ci-studio-chute/vars/ci_printers", {
            "kind": "table",
            "values": {"h2s": {"w": 60, "d": 40}, "x1c": {"w": 50, "d": 30}},
        })
        out = _tool(url, "partsmith_set_vars", name="ci-studio-chute", set_name="ci_fit",
                    values={"wall": 2}, kind="values")
        assert out["changes"] == [{"key": "ci_fit.wall", "old": None, "new": 2}]
        sets = {s["name"] for s in _tool(
            url, "partsmith_list_vars", name="ci-studio-chute")["sets"]}
        assert sets == {"ci_printers", "ci_fit"}

        # v1 over REST, built per printer.
        r = _req(url, "POST", "/model/create", {
            "name": "ci-studio-chute", "code": CHUTE, "save": True,
            "message": "first", "variant_set": "ci_printers",
        })
        assert r["success"] and r["version"] == 1 and r["variant"] == "h2s", r
        assert r["vars_used"]["ci_printers.h2s.w"] == 60

        # v2 over MCP; the variant set carries over.
        r = _tool(url, "partsmith_modify_model", name="ci-studio-chute",
                  code=CHUTE + "\nresult = result + Box(5, 5, 5)", save=True,
                  message="add a nub")
        assert r["version"] == 2 and r["variant_set"] == "ci_printers", r

        hist = _tool(url, "partsmith_list_versions", name="ci-studio-chute")
        assert hist["versions"] == [1, 2]
        assert [h["message"] for h in hist["history"]] == ["first", "add a nub"]
        assert [h["via"] for h in hist["history"]] == ["rest", "mcp"]

        # Browser mesh: per-face ranges cover every triangle; other rows build.
        m = _req(url, "GET", "/design/ci-studio-chute/mesh?version=1")
        assert m["bbox"]["size"][:2] == [60.0, 40.0]
        assert sum(f["tri_count"] for f in m["faces"]) == m["triangle_count"]
        assert len(base64.b64decode(m["indices"])) == m["triangle_count"] * 12
        assert _req(url, "GET", "/design/ci-studio-chute/mesh?version=1&variant=x1c")[
            "bbox"]["size"][:2] == [50.0, 30.0]

        # Thumbnails: drawn by the studio in the browser, stored per version.
        thumb = f"{url}/design/ci-studio-chute/thumbnail.png?version=1"
        assert requests.get(thumb, timeout=30).status_code == 404
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
        assert requests.put(thumb, data=png, headers={"content-type": "image/png"},
                            timeout=30).status_code == 200
        assert requests.get(thumb, timeout=30).content == png
        assert requests.put(thumb, data=b"nope", timeout=30).status_code == 400

        # A comment from the UI, read and answered over MCP.
        face = max(range(len(m["faces"])), key=lambda i: m["faces"][i]["center"][2])
        t = _req(url, "POST", "/design/ci-studio-chute/comments", {
            "body": "Thicker rim here", "version": 1, "face": face,
            "point": m["faces"][face]["center"], "normal": m["faces"][face]["normal"],
        })
        fb = _tool(url, "partsmith_get_feedback", name="ci-studio-chute")
        thread = next(x for x in fb["threads"] if x["id"] == t["id"])
        assert thread["anchor"]["face_info"]["type"] == "plane"
        assert thread["on_latest"] is False
        out = _tool(url, "partsmith_reply_to_comments", name="ci-studio-chute", replies=[
            {"thread_id": t["id"], "body": "Done in v2", "resolve": True, "resolved_in": 2}])
        assert out["replied"] == [{"thread_id": t["id"], "status": "resolved"}]
        rest = _req(url, "GET", "/design/ci-studio-chute/comments?status=resolved")
        assert rest["threads"][0]["comments"][-1]["author"] == "Claude"

        # A changed value the latest version reads rebuilds it as v3...
        out = _req(url, "PATCH", "/design/ci-studio-chute/vars/ci_printers",
                   {"values": {"h2s": {"w": 64}}})
        assert out["affects_latest"] == ["ci_printers.h2s.w"]
        assert out["rebuilt"]["version"] == 3
        assert "60→64" in _req(
            url, "GET", "/design/ci-studio-chute/history")["history"][-1]["message"]
        # ...or, with rebuild=false, leaves it marked out of date.
        out = _tool(url, "partsmith_set_vars", name="ci-studio-chute",
                    set_name="ci_printers", values={"h2s": {"w": 66}}, rebuild=False)
        assert "rebuilt" not in out
        assert _req(url, "GET", "/design/ci-studio-chute/history")["history"][-1][
            "stale_vars"] == ["ci_printers.h2s.w"]
        assert _tool(url, "partsmith_rebuild_design", name="ci-studio-chute")["version"] == 4
    finally:
        _cleanup(url)


BOX_PARTS = """
body = Box(60, 40, 30, align=(Align.CENTER, Align.CENTER, Align.MIN)) - Pos(0, 0, 2) * Box(
    56, 36, 30, align=(Align.CENTER, Align.CENTER, Align.MIN))
lid = Pos(0, 0, 30) * Box(60, 40, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))
result = parts(body=body, lid=as_part(lid, color="#5aa9e6", motion=snap_in((0, 0, -1), travel=20)))
"""


def test_multi_part_design_over_rest_and_mcp(partsmith_url):
    url = partsmith_url
    requests.delete(f"{url}/design/ci-studio-box", timeout=30)
    try:
        r = _req(url, "POST", "/model/create", {
            "name": "ci-studio-box", "code": BOX_PARTS, "save": True, "message": "box + lid",
        })
        assert [p["name"] for p in r["geometry"]["parts"]] == ["body", "lid"]

        mesh = _req(url, "GET", "/design/ci-studio-box/mesh")
        body, lid = mesh["parts"]
        assert (lid["name"], lid.get("color")) == ("lid", "#5aa9e6")
        assert lid["face_start"] == body["face_count"]

        # Comments pin to a part; the face counts within it.
        t = _req(url, "POST", "/design/ci-studio-box/comments", {
            "body": "Lid lip", "version": r["version"], "point": [0, 0, 33], "face": 0,
            "part": "lid",
        })
        assert t["anchor"]["part"] == "lid"
        bad = requests.post(f"{url}/design/ci-studio-box/comments", json={
            "body": "x", "version": r["version"], "point": [0, 0, 0], "face": 0}, timeout=30)
        assert bad.status_code == 400 and "which part" in bad.text
        fb = _tool(url, "partsmith_get_feedback", name="ci-studio-box")
        assert fb["threads"][0]["anchor"]["face_info"]["type"] == "plane"

        # One part as a file, laid flat for printing: REST (saved version)
        # and MCP (loaded model) agree.
        f = requests.get(f"{url}/design/ci-studio-box/export?part=lid&format=stl", timeout=60)
        assert f.status_code == 200 and "ci-studio-box_v" in f.headers["content-disposition"]
        out = _tool(url, "partsmith_export", name="ci-studio-box", format="stl", part="lid")
        assert out["filename"] == "ci-studio-box_lid.stl"
        assert _tool(url, "partsmith_measure_model", name="ci-studio-box",
                     part="lid")["bounding_box"]["height_mm"] == 3.0
        m = requests.get(f"{url}/model/ci-studio-box/measure?part=body", timeout=30).json()
        assert m["bounding_box"]["height_mm"] == 30.0
        assert "No part 'nope'" in _tool(url, "partsmith_render_3d", name="ci-studio-box",
                                         part="nope")["error"]

        # Motion rides along in the summary and the mesh.
        assert r["geometry"]["parts"][1]["motion"]["kind"] == "snap"
        mesh = requests.get(f"{url}/design/ci-studio-box/mesh", timeout=60).json()
        assert mesh["parts"][1]["motion"]["travel"] == 20.0

        # Fit between parts: saved version (REST, cached) and loaded model
        # (REST + MCP).
        fit = requests.get(f"{url}/design/ci-studio-box/fit", timeout=120).json()
        assert fit["ok"] and [(p["a"], p["b"], p["fit"]) for p in fit["pairs"]] == [
            ("body", "lid", "touching")]
        assert _req(url, "POST", "/analyze/assembly", {"name": "ci-studio-box"})["ok"]
        tool = _tool(url, "partsmith_check_assembly", name="ci-studio-box", part_a="lid")
        assert tool["pairs"][0]["fit"] == "touching"
        assert "different parts" in _tool(url, "partsmith_check_assembly", name="ci-studio-box",
                                          part_a="lid", part_b="lid")["error"]

        # Every part in one 3MF, laid flat side by side: REST (saved
        # version) and MCP (loaded model).
        f = requests.get(f"{url}/design/ci-studio-box/export?all_parts=true&format=3mf",
                         timeout=120)
        assert f.status_code == 200 and f.content[:2] == b"PK"
        assert "ci-studio-box_v1_parts.3mf" in f.headers["content-disposition"]
        out = _tool(url, "partsmith_export", name="ci-studio-box", format="3mf", all_parts=True)
        assert out["filename"] == "ci-studio-box_parts.3mf"
        assert "use format 3mf" in _tool(url, "partsmith_export", name="ci-studio-box",
                                         format="stl", all_parts=True)["error"]
    finally:
        requests.delete(f"{url}/design/ci-studio-box", timeout=30)


def test_studio_page_served(partsmith_url):
    r = requests.get(f"{partsmith_url}/ui/", timeout=30)
    assert r.status_code == 200 and "partsmith studio" in r.text
    js = requests.get(f"{partsmith_url}/ui/vendor/vendor.js", timeout=30)
    assert js.status_code == 200
    # Revalidated on every load, so a redeploy reaches open browsers.
    assert js.headers.get("cache-control") == "no-cache"
    # Our template tag, and the vendored code's licence texts, ship too.
    assert "export function bind" in requests.get(f"{partsmith_url}/ui/html.js", timeout=30).text
    notices = requests.get(f"{partsmith_url}/ui/vendor/THIRD_PARTY_LICENSES.txt", timeout=30)
    assert notices.status_code == 200 and notices.text.count("Permission is hereby granted") == 2
    assert "designs" in _req(partsmith_url, "GET", "/studio/designs")
