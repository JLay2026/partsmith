# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Comment threads pinned to design versions (v0.5.0). Stdlib only."""

from pathlib import Path

import pytest


def _store(tmp_path):
    from src.comments_store import CommentsStore
    from src.design_store import DesignStore

    designs = DesignStore(workspace=tmp_path)
    designs.save("bracket", "result = Box(1, 1, 1)")
    return designs, CommentsStore(designs)


def test_thread_reply_resolve_reopen(tmp_path: Path):
    _, c = _store(tmp_path)
    t = c.add_thread("bracket", "Thicker here", 1, [1, 2, 3], normal=[0, 0, 1], face=4,
                     author="Matthew")
    assert t["id"] == 1 and t["status"] == "open"
    assert t["anchor"] == {"point": [1.0, 2.0, 3.0], "normal": [0.0, 0.0, 1.0], "face": 4,
                           "part": None}

    t = c.reply("bracket", 1, "Done in v2", resolve=True, resolved_in=2, via="mcp")
    assert t["status"] == "resolved" and t["resolved_in"] == 2
    assert t["comments"][-1]["author"] == "Claude"
    assert c.counts("bracket") == {"open": 0, "resolved": 1}

    t = c.reply("bracket", 1, resolve=False)
    assert t["status"] == "open" and t["resolved_in"] is None
    assert [x["id"] for x in c.list("bracket", status="open")] == [1]

    assert c.delete_thread("bracket", 1) is True
    assert c.list("bracket") == []


def test_validation(tmp_path: Path):
    _, c = _store(tmp_path)
    with pytest.raises(ValueError):
        c.add_thread("bracket", "  ", 1, [0, 0, 0])
    with pytest.raises(ValueError):
        c.add_thread("bracket", "x", 1, [0, 0])
    with pytest.raises(FileNotFoundError):
        c.add_thread("bracket", "x", 9, [0, 0, 0])
    with pytest.raises(FileNotFoundError):
        c.list("nope")
    with pytest.raises(ValueError):
        c.reply("bracket", 1)


def test_comments_survive_new_versions_and_go_with_the_design(tmp_path: Path):
    designs, c = _store(tmp_path)
    c.add_thread("bracket", "x", 1, [0, 0, 0])
    designs.save("bracket", "result = Box(2, 2, 2)")
    assert designs.list_versions("bracket") == [1, 2]
    assert len(c.list("bracket")) == 1

    designs.delete("bracket", version=1)
    designs.delete("bracket", version=2)
    assert not (tmp_path / "designs" / "bracket").exists()


def test_threads_on_a_multi_part_design_name_their_part(tmp_path: Path):
    designs, c = _store(tmp_path)
    designs.save("box", "result = parts(body=b, lid=l)",
                 geometry={"parts": [{"name": "body"}, {"name": "lid"}]})
    t = c.add_thread("box", "Lip too tight", 1, [0, 0, 30], face=1, part="lid")
    assert t["anchor"]["part"] == "lid" and t["anchor"]["face"] == 1
    with pytest.raises(ValueError, match="No part 'nope'.*body, lid"):
        c.add_thread("box", "x", 1, [0, 0, 0], face=1, part="nope")
    with pytest.raises(ValueError, match="say which part"):
        c.add_thread("box", "x", 1, [0, 0, 0], face=1)
    # A point with no face needs no part (e.g. a pin left in mid-air).
    assert c.add_thread("box", "overall", 1, [0, 0, 0])["anchor"]["part"] is None
    # A single-shape design has no parts to name.
    with pytest.raises(ValueError, match="single shape"):
        c.add_thread("bracket", "x", 1, [0, 0, 0], face=0, part="lid")
