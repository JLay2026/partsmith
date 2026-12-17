# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Name validation and path containment, shared by REST and MCP.

Pure stdlib + tmp_path: nothing here imports build123d, so these run in
the lightweight CI job. The engine tests stop at the name check, before
any build123d import would happen.
"""

from pathlib import Path

import pytest

BAD_NAMES = ["../x", "a/b", "..", "", "bracket\n", "a b", "x" * 65, "a.b"]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_is_valid_name_rejects(name: str):
    from src.safe_paths import is_valid_name

    assert not is_valid_name(name)


def test_is_valid_name_accepts():
    from src.safe_paths import is_valid_name

    assert is_valid_name("bracket")
    assert is_valid_name("Bracket_v2-final")
    assert is_valid_name("x" * 64)
    assert not is_valid_name(None)


def test_safe_join_stays_inside(tmp_path: Path):
    from src.safe_paths import safe_join

    assert safe_join(tmp_path, "a.png") == tmp_path.resolve() / "a.png"
    assert safe_join(tmp_path, "d", "v1.py") == tmp_path.resolve() / "d" / "v1.py"


@pytest.mark.parametrize("part", ["../x.png", "a/../../x.png", "/etc/passwd", ".", ""])
def test_safe_join_refuses_escape(tmp_path: Path, part: str):
    from src.safe_paths import safe_join

    with pytest.raises(ValueError):
        safe_join(tmp_path, part)


def test_safe_join_refuses_sibling_with_same_prefix(tmp_path: Path):
    """/base-evil must not pass as inside /base."""
    from src.safe_paths import safe_join

    base = tmp_path / "base"
    base.mkdir()
    with pytest.raises(ValueError):
        safe_join(base, "../base-evil/x.png")


def test_safe_join_refuses_symlink_out(tmp_path: Path):
    from src.safe_paths import safe_join

    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (base / "link").symlink_to(outside)
    with pytest.raises(ValueError):
        safe_join(base, "link", "x.png")


@pytest.mark.parametrize("name", BAD_NAMES)
def test_engine_refuses_bad_model_name(tmp_path: Path, name: str):
    """The MCP tools pass names straight through; the engine must refuse."""
    from src.cad_engine import CADEngine

    engine = CADEngine(workspace=tmp_path)
    result = engine.execute_code("result = None", name)

    assert result["success"] is False
    assert "Invalid model name" in result["error"]
    assert engine.models == {}
    assert engine.active is None


@pytest.mark.parametrize("name", ["../x", "bracket\n", "a/b"])
def test_store_refuses_bad_design_name(tmp_path: Path, name: str):
    from src.design_store import DesignStore

    store = DesignStore(workspace=tmp_path)
    with pytest.raises(ValueError):
        store.save(name, "code")
    with pytest.raises(ValueError):
        store.list_versions(name)
    assert list((tmp_path / "designs").iterdir()) == []


def test_user_traceback_keeps_only_caller_frames():
    from src.cad_engine import _user_traceback

    code = "def boom():\n    raise ValueError('nope')\n\nboom()\n"
    try:
        exec(code, {})
    except ValueError as e:
        text = _user_traceback(e)

    assert "line 2, in boom" in text
    assert "line 4, in <module>" in text
    assert text.rstrip().endswith("ValueError: nope")
    assert "test_safe_paths" not in text
    assert ".py" not in text


def test_user_traceback_syntax_error_keeps_line():
    from src.cad_engine import _user_traceback

    try:
        exec("x = (\n", {})
    except SyntaxError as e:
        text = _user_traceback(e)

    assert "SyntaxError" in text
    assert "line 1" in text
