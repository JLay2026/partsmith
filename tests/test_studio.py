# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Studio (#51): autosaved versions with provenance, variables in
scope, rebuilds. Uses a stand-in engine, so no CAD stack is needed."""

from pathlib import Path

import pytest


class FakeEngine:
    """Runs code with the injected names; "shape" is whatever `result` is."""

    def __init__(self):
        self.models = {}

    def build(self, code, inject=None):
        ns = dict(inject or {})
        try:
            exec(code, ns)
        except Exception as e:
            return {"success": False, "stdout": "", "error": str(e), "shape": None}
        return {"success": True, "stdout": "", "error": None, "shape": ns.get("result")}

    def execute_code(self, code, name="default", inject=None):
        b = self.build(code, inject)
        geometry = {"volume_mm3": b["shape"]} if b["shape"] is not None else None
        if geometry:
            self.models[name] = b["shape"]
        return {"success": b["success"], "stdout": "", "error": b["error"], "geometry": geometry}


@pytest.fixture
def studio(tmp_path: Path):
    from src.design_store import DesignStore
    from src.studio import Studio

    st = Studio(FakeEngine(), DesignStore(tmp_path), tmp_path / "renders")
    for design in ("box", "chute"):
        v = st.vars_for(design)
        v.set_values("printers", {"h2s": {"w": 62}, "x1c": {"w": 54}}, kind="table")
        v.set_values("fit", {"wall": 2}, kind="values")
    return st


def test_autosave_off_by_default(studio, monkeypatch):
    monkeypatch.delenv("PARTSMITH_AUTOSAVE", raising=False)
    r = studio.run("result = 1", "box")
    assert r["success"] and "version" not in r
    assert studio.store.list_versions("box") == []


def test_every_build_is_a_version_with_provenance(studio, monkeypatch):
    monkeypatch.setenv("PARTSMITH_AUTOSAVE", "1")
    r1 = studio.run("result = vars.fit.wall", "box", message="first")
    r2 = studio.run("result = vars.fit.wall * 3", "box", message="taller", via="ui")
    assert (r1["version"], r2["version"]) == (1, 2)
    h = studio.history("box")
    assert [x["message"] for x in h] == ["first", "taller"]
    assert [x["via"] for x in h] == ["mcp", "ui"]
    assert [x["parent"] for x in h] == [None, 1]
    assert h[1]["vars_used"] == {"fit.wall": 2}

    same = studio.run("result = vars.fit.wall * 3", "box", message="again")
    assert same["version"] == 2 and "Unchanged" in same["version_note"]

    scratch = studio.run("result = 1", "default")
    assert "version" not in scratch and "scratch" in scratch["version_note"]

    failed = studio.run("raise ValueError('nope')", "box")
    assert not failed["success"] and "version" not in failed


def test_variants_build_per_row_and_stick(studio):
    r = studio.run("result = row.w", "chute", save=True, variant_set="printers")
    assert (r["variant"], r["geometry"]["volume_mm3"]) == ("h2s", 62)
    r = studio.run("result = row.w + 1", "chute", save=True, variant="x1c")
    assert r["variant_set"] == "printers" and r["geometry"]["volume_mm3"] == 55
    bad = studio.run("result = 1", "chute", variant_set="nope")
    assert not bad["success"] and "nope" in bad["error"]


def test_old_versions_rebuild_with_their_own_values(studio):
    studio.run("result = vars.printers.h2s.w", "chute", save=True)
    out = studio.set_vars("chute", "printers", {"h2s": {"w": 70}}, rebuild=False)
    assert out["affects_latest"] == ["printers.h2s.w"] and "rebuilt" not in out
    shape, meta, _, _ = studio.build_version("chute", 1)
    assert shape == 62  # pinned to what v1 was made with

    assert studio.designs()[0]["stale_vars"] == ["printers.h2s.w"]
    r = studio.rebuild("chute")
    assert r["version"] == 2 and r["geometry"]["volume_mm3"] == 70
    assert studio.history("chute")[-1]["message"] == "Variables changed: printers.h2s.w 62→70"
    assert studio.designs()[0]["stale_vars"] == []


def test_variables_belong_to_one_design(studio):
    studio.run("result = vars.printers.h2s.w", "chute", save=True)
    studio.run("result = vars.printers.h2s.w", "box", save=True)
    out = studio.set_vars("chute", "printers", {"h2s": {"w": 80}})
    assert out["rebuilt"]["version"] == 2 and out["rebuilt"]["geometry"]["volume_mm3"] == 80
    assert studio.vars_for("box").get("printers")["rows"][0]["values"]["w"] == 62
    assert studio.store.list_versions("box") == [1]

    # A value the latest version doesn't read changes nothing.
    out = studio.set_vars("chute", "printers", {"x1c": {"w": 1}})
    assert out["affects_latest"] == [] and "rebuilt" not in out

    # Variables can be set before the first build.
    studio.set_vars("fresh", "fit", {"wall": 3}, kind="values")
    assert studio.run("result = vars.fit.wall", "fresh", save=True)["version"] == 1


def test_a_delete_that_finds_nothing_keeps_the_variables(studio):
    assert studio.store.delete("box", version=1) is False
    assert len(studio.vars_for("box").list_sets()) == 2


def test_feedback_lists_threads(studio):
    studio.run("result = 1", "box", save=True)
    studio.comments.add_thread("box", "hello", 1, [0, 0, 0])
    fb = studio.feedback("box", faces=False)
    assert fb["latest_version"] == 1
    assert fb["threads"][0]["on_latest"] is True


def test_thumbnails_are_stored_per_version(studio):
    import pytest

    studio.run("result = 1", "box", save=True)
    with pytest.raises(FileNotFoundError):
        studio.thumbnail("box")
    with pytest.raises(ValueError):
        studio.save_thumbnail("box", 1, b"not a png")
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 10
    studio.save_thumbnail("box", 1, png)
    assert studio.thumbnail("box") == png and studio.thumbnail("box", 1) == png

    studio.run("result = 2", "box", save=True)  # v2 has no thumbnail yet
    with pytest.raises(FileNotFoundError):
        studio.thumbnail("box")

    # Deleting forgets them: a new "box" doesn't show the old picture.
    studio.forget("box", 2)
    assert studio.thumbnail("box", 1) == png
    studio.store.delete("box")
    studio.forget("box")
    assert not (studio.cache_dir / "box").exists()
    studio.run("result = 1", "box", save=True)
    with pytest.raises(FileNotFoundError):
        studio.thumbnail("box", 1)


def test_comment_faces_resolve_within_their_part():
    from src.studio import _face_of

    mesh = {
        "faces": [{"n": "body0"}, {"n": "body1"}, {"n": "lid0"}, {"n": "lid1"}],
        "parts": [
            {"name": "body", "face_start": 0, "face_count": 2},
            {"name": "lid", "face_start": 2, "face_count": 2},
        ],
    }
    assert _face_of(mesh, "lid", 1) == {"n": "lid1"}
    assert _face_of(mesh, "body", 0) == {"n": "body0"}
    assert _face_of(mesh, "lid", 2) is None  # past the part's own faces
    assert _face_of(mesh, "nope", 0) is None
    # A single shape (or a thread from before parts): the plain index.
    assert _face_of(mesh, None, 3) == {"n": "lid1"}
    assert _face_of({"faces": [{"n": 0}]}, None, 0) == {"n": 0}
