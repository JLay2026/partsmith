# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Every build a version, with provenance (#51). A stand-in engine, so no
CAD stack is needed."""

import json
import threading
from pathlib import Path

import pytest


class FakeEngine:
    """Runs code; "shape" is whatever `result` is."""

    def execute_code(self, code, name="default"):
        ns = {}
        try:
            exec(code, ns)
        except Exception as e:
            return {"success": False, "stdout": "", "error": str(e), "geometry": None}
        shape = ns.get("result")
        geometry = {"volume_mm3": shape} if shape is not None else None
        return {"success": True, "stdout": "", "error": None, "geometry": geometry}


@pytest.fixture
def versions(tmp_path: Path, monkeypatch):
    from src.design_store import DesignStore
    from src.versions import Versions

    monkeypatch.delenv("PARTSMITH_AUTOSAVE", raising=False)
    return Versions(FakeEngine(), DesignStore(tmp_path))


def test_off_by_default_changes_nothing(versions):
    r = versions.run("result = 1", "box")
    assert r == versions.engine.execute_code("result = 1", "box")
    assert versions.store.list_versions("box") == []


def test_every_build_is_a_version_with_provenance(versions, monkeypatch):
    monkeypatch.setenv("PARTSMITH_AUTOSAVE", "1")
    r1 = versions.run("result = 1", "box", message=" first ", via="mcp")
    r2 = versions.run("result = 2", "box", message="taller", via="rest")
    assert (r1["version"], r2["version"]) == (1, 2)
    h = versions.history("box")
    assert [(x["message"], x["via"], x["parent"]) for x in h] == [
        ("first", "mcp", None), ("taller", "rest", 1)]
    assert h[1]["geometry"] == {"volume_mm3": 2}

    # save=False wins over the environment.
    assert "version" not in versions.run("result = 3", "box", save=False)
    assert versions.store.list_versions("box") == [1, 2]


def test_what_is_not_saved_says_why(versions):
    versions.run("result = 1", "box", save=True)
    same = versions.run("result = 1", "box", message="again", save=True)
    assert same["version"] == 1 and "Unchanged" in same["version_note"]
    scratch = versions.run("result = 1", "default", save=True)
    assert "version" not in scratch and "scratch" in scratch["version_note"]
    failed = versions.run("raise ValueError('nope')", "box", save=True)
    assert "version" not in failed and "build failed" in failed["version_note"]
    empty = versions.run("x = 1", "box", save=True)
    assert "version" not in empty and "no shape" in empty["version_note"]
    assert versions.store.list_versions("box") == [1]


def test_a_failed_write_keeps_the_build(versions, monkeypatch):
    def full(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(versions.store, "save", full)
    r = versions.run("result = 1", "box", save=True)
    assert r["success"] and "version" not in r and "disk full" in r["version_note"]


def test_a_version_in_the_name_is_flagged(versions):
    assert "bracket" in versions.run("result = 1", "bracket_v2", save=True)["warning"]


def test_parent_of_an_overwritten_slot_is_the_one_below(versions):
    for i in (1, 2, 3):
        versions.save("box", f"v{i}")
    assert versions.save("box", "v2 fixed", version=2).parent == 1
    assert versions.save("box", "v1 fixed", version=1).parent is None
    assert versions.save("box", "v4").parent == 3


def test_saves_at_once_get_their_own_numbers(versions):
    threads = [
        threading.Thread(target=versions.run, args=(f"result = {i}", "box"), kwargs={"save": True})
        for i in range(1, 13)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert versions.store.list_versions("box") == list(range(1, 13))
    codes = {versions.store.load("box", version=v)[0] for v in range(1, 13)}
    assert len(codes) == 12
    assert [h["parent"] for h in versions.history("box")] == [None, *range(1, 12)]


def test_the_store_itself_takes_turns(tmp_path: Path):
    """Not only through Versions: any caller of save gets its own number."""
    from src.design_store import DesignStore

    store = DesignStore(tmp_path)
    for n in range(20):
        start = threading.Barrier(4)
        got = []

        def save(i, name=f"box{n}", start=start, got=got):
            start.wait()
            got.append(store.save(name, f"# {i}").version)

        threads = [threading.Thread(target=save, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(got) == [1, 2, 3, 4]


def test_history_leaves_out_a_version_deleted_meanwhile(versions, monkeypatch):
    for i in (1, 2, 3):
        versions.save("box", f"v{i}")
    listed = versions.store.list_versions("box")
    versions.store.delete("box", version=2)
    monkeypatch.setattr(versions.store, "list_versions", lambda name: listed)
    assert [h["version"] for h in versions.history("box")] == [1, 3]


def test_old_sidecars_load_without_provenance(versions):
    versions.save("box", "v1")
    side = versions.store.designs_dir / "box" / "v1.json"
    old = {k: v for k, v in json.loads(side.read_text()).items()
           if k not in ("message", "via", "parent")}
    side.write_text(json.dumps(old))
    h = versions.history("box")[0]
    assert (h["message"], h["via"], h["parent"]) == ("", "", None)


def test_designs_dir_can_leave_the_workspace(tmp_path: Path):
    from src.design_store import DesignStore

    s = DesignStore(tmp_path / "ws", designs_dir=tmp_path / "kept")
    s.save("box", "v1")
    assert (tmp_path / "kept" / "box" / "v1.py").exists()
    assert not (tmp_path / "ws" / "designs").exists()
