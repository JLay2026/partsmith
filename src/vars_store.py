# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Variable tables (#51).

A design's named numbers, read by its code instead of hard-coded, so one
source can serve several printers, fits or sizes and a dimension can be
changed from a table (in the studio or over MCP) without editing code.
Variables belong to one design: they live beside its versions in
``{designs_dir}/{name}/vars.json``. Changing one and rebuilding makes the
next version.

Two kinds of set:

``values`` -- plain named values::

    {"kind": "values", "description": "FDM fits",
     "columns": [{"key": "clearance", "unit": "mm", "description": ""}],
     "rows": [{"key": "value", "values": {"clearance": 0.2}}]}

    code:  vars.fit.clearance

``table`` -- rows that share columns, e.g. one row per printer::

    {"kind": "table", "description": "Bambu printers",
     "columns": [{"key": "chute_w", "unit": "mm"}, ...],
     "rows": [{"key": "h2s", "label": "H2S", "values": {"chute_w": 62}},
              {"key": "x1c", "label": "X1C", "values": {"chute_w": 58}}]}

    code:  vars.printers.h2s.chute_w     (or vars.printers["h2s"].chute_w)

A design can be built once per row of a table (its ``variant_set``): the
build then also sees ``variant`` (the row key) and ``row`` (that row).

Every read during a build is recorded as ``{"set.row.col": value}``
(``{"set.col": value}`` for a values set) and
saved with the version, so an old version rebuilds with the values it was
made with, and the studio can tell when the latest version is out of date.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Optional

KEY_PATTERN = r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$"
_KEY_RE = re.compile(KEY_PATTERN)
_KINDS = ("values", "table")
VALUES_ROW = "value"

_lock = threading.RLock()


def var_key(set_name: str, row: str, col: str) -> str:
    """How a value is named in records: "printers.h2s.chute_w", or
    "fit.clearance" for a values set (as it is written in code)."""
    return f"{set_name}.{col}" if row == VALUES_ROW else f"{set_name}.{row}.{col}"


def _check_key(key: str, what: str) -> str:
    if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
        raise ValueError(f"Invalid {what} {key!r}: must match {KEY_PATTERN}")
    return key


def _check_value(value: Any, where: str) -> Any:
    """Values are numbers, strings or booleans: what a design needs."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and len(value) <= 200:
        return value
    raise ValueError(f"{where}: value must be a number, string (<=200) or bool")


def normalize_set(name: str, data: dict) -> dict:
    """Validate a set and return it in canonical form."""
    _check_key(name, "set name")
    kind = data.get("kind", "table")
    if kind not in _KINDS:
        raise ValueError(f"kind must be one of {_KINDS}")
    cols_in = data.get("columns") or []
    columns, seen = [], set()
    for c in cols_in:
        if isinstance(c, str):
            c = {"key": c}
        key = _check_key(c.get("key"), "column key")
        if key in seen:
            raise ValueError(f"Duplicate column {key!r}")
        seen.add(key)
        columns.append({
            "key": key,
            "unit": str(c.get("unit") or "")[:16],
            "description": str(c.get("description") or "")[:300],
        })
    rows_in = data.get("rows") or []
    if kind == "values":
        values = {}
        for r in rows_in:
            values.update(r.get("values") or {})
        rows_in = [{"key": VALUES_ROW, "values": values}]
    rows, seen_rows = [], set()
    for r in rows_in:
        rkey = _check_key(r.get("key"), "row key")
        if rkey in seen_rows:
            raise ValueError(f"Duplicate row {rkey!r}")
        seen_rows.add(rkey)
        vals = {}
        for k, v in (r.get("values") or {}).items():
            if k not in seen:
                raise ValueError(f"Row {rkey!r} sets unknown column {k!r}")
            vals[k] = _check_value(v, f"{name}.{rkey}.{k}")
        rows.append({"key": rkey, "label": str(r.get("label") or "")[:64], "values": vals})
    return {
        "name": name,
        "kind": kind,
        "description": str(data.get("description") or "")[:500],
        "columns": columns,
        "rows": rows,
    }


class VarsStore:
    """One design's variable sets, in one small JSON file."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8")).get("sets", {})

    def _write(self, sets: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"sets": sets}, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_sets(self) -> list[dict]:
        out = []
        for name, data in sorted(self._read().items()):
            try:
                out.append(normalize_set(name, data))
            except ValueError:
                continue
        return out

    def get(self, name: str) -> dict:
        _check_key(name, "set name")
        data = self._read().get(name)
        if data is None:
            raise FileNotFoundError(f"Variable set not found: {name}")
        return normalize_set(name, data)

    def put(self, name: str, data: dict) -> dict:
        """Replace a whole set (create or overwrite)."""
        clean = normalize_set(name, data)
        with _lock:
            sets = self._read()
            sets[name] = {k: v for k, v in clean.items() if k != "name"}
            self._write(sets)
        return clean

    def set_values(
        self,
        name: str,
        values: dict,
        kind: Optional[str] = None,
        description: Optional[str] = None,
        columns: Optional[list] = None,
        row_labels: Optional[dict] = None,
    ) -> tuple[dict, list[dict]]:
        """Merge values into a set, creating it, its rows and columns as needed.

        ``values`` is ``{row: {col: value}}`` for a table or ``{col: value}``
        for a values set. Returns (set, changes) where each change is
        ``{"key": "set.row.col", "old": ..., "new": ...}``.
        """
        # Read, merge and write as one step, or two calls at once drop one.
        with _lock:
            try:
                current = self.get(name)
            except FileNotFoundError:
                current = {"kind": kind or "table", "columns": [], "rows": []}
            if kind and kind != current["kind"]:
                raise ValueError(f"Set {name!r} is a {current['kind']} set, not {kind}")
            if description is not None:
                current["description"] = description
            kind = current["kind"]
            cols = {c["key"]: c for c in current["columns"]}
            for c in columns or []:
                c = {"key": c} if isinstance(c, str) else dict(c)
                key = _check_key(c.get("key"), "column key")
                cols[key] = {**cols.get(key, {"key": key}), **c}
            rows = {r["key"]: r for r in current["rows"]}
            if kind == "values":
                values = {VALUES_ROW: values}
            changes = []
            for rkey, rvals in values.items():
                if not isinstance(rvals, dict):
                    raise ValueError(f"values[{rkey!r}] must be an object of column: value")
                row = rows.setdefault(rkey, {"key": rkey, "label": "", "values": {}})
                for ckey, v in rvals.items():
                    _check_key(ckey, "column key")
                    cols.setdefault(ckey, {"key": ckey})
                    old = row["values"].get(ckey)
                    if old != v:
                        changes.append({"key": var_key(name, rkey, ckey), "old": old, "new": v})
                    row["values"][ckey] = v
            for rkey, label in (row_labels or {}).items():
                if rkey in rows:
                    rows[rkey]["label"] = label
            current["columns"] = list(cols.values())
            current["rows"] = list(rows.values())
            return self.put(name, current), changes

    def delete(self, name: str) -> bool:
        _check_key(name, "set name")
        with _lock:
            sets = self._read()
            if name not in sets:
                return False
            del sets[name]
            self._write(sets)
        return True

    def snapshot(self) -> dict[str, Any]:
        """Every current value as {"set.row.col": value}."""
        out = {}
        for s in self.list_sets():
            for r in s["rows"]:
                for k, v in r["values"].items():
                    out[var_key(s["name"], r["key"], k)] = v
        return out


# ── build-time view ─────────────────────────────────────────


class VarsError(AttributeError):
    """A design read a variable that doesn't exist."""


class _Row:
    def __init__(self, view: "VarsView", set_name: str, row: dict):
        self._view, self._set, self._row = view, set_name, row

    def __getattr__(self, col: str) -> Any:
        if col.startswith("_"):
            raise AttributeError(col)
        return self._view._read(self._set, self._row, col)

    __getitem__ = __getattr__

    def get(self, col: str, default: Any = None) -> Any:
        try:
            return self._view._read(self._set, self._row, col)
        except VarsError:
            return default

    @property
    def key(self) -> str:
        return self._row["key"]

    def __repr__(self) -> str:
        return f"<row {self._set}.{self._row['key']}>"


class _Set:
    def __init__(self, view: "VarsView", data: dict):
        self._view, self._data = view, data

    def _row(self, key: str) -> dict:
        for r in self._data["rows"]:
            if r["key"] == key:
                return r
        raise VarsError(
            f"vars.{self._data['name']} has no row {key!r} "
            f"(rows: {[r['key'] for r in self._data['rows']]})"
        )

    def __getattr__(self, key: str) -> Any:
        if key.startswith("_"):
            raise AttributeError(key)
        if self._data["kind"] == "values":
            return self._view._read(self._data["name"], self._row(VALUES_ROW), key)
        return _Row(self._view, self._data["name"], self._row(key))

    __getitem__ = __getattr__

    def keys(self) -> list[str]:
        if self._data["kind"] == "values":
            return [c["key"] for c in self._data["columns"]]
        return [r["key"] for r in self._data["rows"]]

    def rows(self) -> list[_Row]:
        return [_Row(self._view, self._data["name"], r) for r in self._data["rows"]]

    def __iter__(self):
        return iter(self.rows())

    def __repr__(self) -> str:
        return f"<vars.{self._data['name']} {self.keys()}>"


class VarsView:
    """``vars`` inside a build. Reads current values, or a version's
    recorded values when ``pinned`` is given, and records every read."""

    def __init__(self, sets: list[dict], pinned: Optional[dict] = None):
        self._sets = {s["name"]: s for s in sets}
        self._pinned = pinned or {}
        self.used: dict[str, Any] = {}

    def _read(self, set_name: str, row: dict, col: str) -> Any:
        key = var_key(set_name, row["key"], col)
        if key in self._pinned:
            value = self._pinned[key]
        elif col in row["values"]:
            value = row["values"][col]
        else:
            raise VarsError(f"vars: {key} is not set")
        self.used[key] = value
        return value

    def __getattr__(self, name: str) -> _Set:
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._sets:
            raise VarsError(f"No variable set {name!r} (sets: {sorted(self._sets)})")
        return _Set(self, self._sets[name])

    __getitem__ = __getattr__

    def __repr__(self) -> str:
        return f"<vars {sorted(self._sets)}>"


def stale_keys(vars_used: Optional[dict], current: dict) -> list[str]:
    """Keys a version read whose value has since changed or vanished."""
    if not vars_used:
        return []
    return sorted(k for k, v in vars_used.items() if current.get(k, object()) != v)
