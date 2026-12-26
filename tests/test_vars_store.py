# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""A design's variable tables (#51): storage, validation, build-time view.

Pure stdlib + tmp_path, so these run in the lightweight CI job.
"""

from pathlib import Path

import pytest


def _printers(store):
    return store.set_values(
        "printers",
        {"h2s": {"chute_w": 62, "chute_d": 38}, "x1c": {"chute_w": 54, "chute_d": 30}},
        kind="table",
        columns=[{"key": "chute_w", "unit": "mm"}],
        row_labels={"h2s": "H2S"},
    )


def test_set_values_creates_table_and_reports_changes(tmp_path: Path):
    from src.vars_store import VarsStore

    s = VarsStore(tmp_path / "bracket" / "vars.json")
    saved, changes = _printers(s)
    assert saved["kind"] == "table"
    assert [r["key"] for r in saved["rows"]] == ["h2s", "x1c"]
    assert saved["rows"][0]["label"] == "H2S"
    assert {c["key"] for c in saved["columns"]} == {"chute_w", "chute_d"}
    assert {"key": "printers.h2s.chute_w", "old": None, "new": 62} in changes

    _, changes = s.set_values("printers", {"h2s": {"chute_w": 64}})
    assert changes == [{"key": "printers.h2s.chute_w", "old": 62, "new": 64}]
    _, changes = s.set_values("printers", {"h2s": {"chute_w": 64}})
    assert changes == []
    assert (tmp_path / "bracket" / "vars.json").exists()
    assert s.delete("printers") and not s.delete("printers")
    assert s.list_sets() == []


def test_values_set_keys_read_like_code(tmp_path: Path):
    from src.vars_store import VarsStore

    s = VarsStore(tmp_path / "bracket" / "vars.json")
    s.set_values("fit", {"clearance": 0.2}, kind="values")
    assert s.snapshot() == {"fit.clearance": 0.2}
    with pytest.raises(ValueError):
        s.set_values("fit", {"x": {"y": 1}}, kind="table")


@pytest.mark.parametrize(
    "name,values",
    [
        ("../escape", {"a": {"b": 1}}),
        ("ok", {"bad-row": {"b": 1}}),
        ("ok", {"a": {"b": [1, 2]}}),
        ("ok", {"a": {"b": "x" * 201}}),
    ],
)
def test_rejects_bad_names_and_values(tmp_path: Path, name, values):
    from src.vars_store import VarsStore

    with pytest.raises(ValueError):
        VarsStore(tmp_path / "bracket" / "vars.json").set_values(name, values)


def test_view_records_reads_and_pins(tmp_path: Path):
    from src.vars_store import VarsError, VarsStore, VarsView

    s = VarsStore(tmp_path / "bracket" / "vars.json")
    _printers(s)
    s.set_values("fit", {"wall": 2.4}, kind="values")

    view = VarsView(s.list_sets())
    assert view.printers.h2s.chute_w == 62
    assert view["printers"]["x1c"].chute_d == 30
    assert view.fit.wall == 2.4
    assert view.used == {
        "printers.h2s.chute_w": 62, "printers.x1c.chute_d": 30, "fit.wall": 2.4,
    }
    assert view.printers.keys() == ["h2s", "x1c"]
    assert view.printers.h2s.get("missing", 7) == 7

    pinned = VarsView(s.list_sets(), pinned={"printers.h2s.chute_w": 50})
    assert pinned.printers.h2s.chute_w == 50

    with pytest.raises(VarsError):
        view.nope
    with pytest.raises(VarsError):
        view.printers.p1s
    with pytest.raises(VarsError):
        view.printers.h2s.missing


def test_stale_keys():
    from src.vars_store import stale_keys

    assert stale_keys(None, {"a": 1}) == []
    assert stale_keys({"a": 1, "b": 2}, {"a": 1, "b": 3}) == ["b"]
    assert stale_keys({"gone": 1}, {}) == ["gone"]


def test_updates_at_once_are_all_kept(tmp_path: Path, monkeypatch):
    import threading
    import time

    from src.vars_store import VarsStore

    s = VarsStore(tmp_path / "bracket" / "vars.json")
    read = VarsStore._read
    monkeypatch.setattr(VarsStore, "_read", lambda self: (read(self), time.sleep(0.01))[0])
    threads = [
        threading.Thread(target=s.set_values, args=("fit", {f"v{i}": i}, "values"))
        for i in range(10)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert s.snapshot() == {f"fit.v{i}": i for i in range(10)}
