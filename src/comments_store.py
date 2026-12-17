# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Comments pinned to a design (v0.5.0).

A person leaves a thread on a point of the 3D model in the studio UI
("make this wall 1 mm thicker"); the agent reads the open threads over
MCP, changes the source, saves a new version and replies. One JSON file
per design, beside its versions: ``{designs_dir}/{name}/comments.json``.

A thread is pinned to the version it was left on, at a point (mm, model
coordinates) with the outward surface normal there and, when the click
landed on one, the B-rep face index (``shape.faces()[i]`` of that
version), so the agent can find the exact face in its own code. On a
design made of ``parts(...)`` the thread also names its part, and the
face index counts within that part.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .design_store import DesignStore

MAX_BODY = 4000
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _vec(v, what: str) -> Optional[list[float]]:
    if v is None:
        return None
    if not (isinstance(v, (list, tuple)) and len(v) == 3):
        raise ValueError(f"{what} must be [x, y, z]")
    try:
        return [round(float(x), 4) for x in v]
    except (TypeError, ValueError) as e:
        raise ValueError(f"{what} must be numbers") from e


class CommentsStore:
    def __init__(self, store: DesignStore):
        self.store = store

    def _path(self, name: str) -> Path:
        return self.store._design_dir(name) / "comments.json"

    def _read(self, name: str) -> dict:
        p = self._path(name)
        if not p.exists():
            return {"next_id": 1, "threads": []}
        return json.loads(p.read_text(encoding="utf-8"))

    def _write(self, name: str, data: dict) -> None:
        p = self._path(name)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(p)

    def list(self, name: str, status: str = "all") -> list[dict]:
        if not self.store.list_versions(name):
            raise FileNotFoundError(f"Design not found: {name}")
        threads = self._read(name)["threads"]
        if status != "all":
            threads = [t for t in threads if t["status"] == status]
        return threads

    def counts(self, name: str) -> dict:
        try:
            threads = self._read(name)["threads"]
        except (OSError, json.JSONDecodeError):
            return {"open": 0, "resolved": 0}
        open_ = sum(1 for t in threads if t["status"] == "open")
        return {"open": open_, "resolved": len(threads) - open_}

    def add_thread(
        self,
        name: str,
        body: str,
        version: int,
        point: list[float],
        normal: Optional[list[float]] = None,
        face: Optional[int] = None,
        variant: Optional[str] = None,
        author: str = "",
        via: str = "ui",
        part: Optional[str] = None,
    ) -> dict:
        body = (body or "").strip()
        if not body:
            raise ValueError("Comment body is empty")
        if len(body) > MAX_BODY:
            raise ValueError(f"Comment body over {MAX_BODY} characters")
        if version not in self.store.list_versions(name):
            raise FileNotFoundError(f"Design not found: {name} v{version}")
        _, meta = self.store.load(name, version=version)
        names = [p.get("name") for p in ((meta.geometry or {}).get("parts") or [])]
        if part is not None and part not in names:
            raise ValueError(
                f"No part '{part}' in {name} v{version}"
                + (f" (parts: {', '.join(names)})" if names else " (it is a single shape)")
            )
        if part is None and names and face is not None:
            raise ValueError(f"{name} v{version} is made of parts: say which part the face is on")
        with _lock:
            data = self._read(name)
            tid = data["next_id"]
            data["next_id"] += 1
            thread = {
                "id": tid,
                "version": version,
                "variant": variant,
                "anchor": {
                    "point": _vec(point, "point"),
                    "normal": _vec(normal, "normal"),
                    "face": int(face) if face is not None else None,
                    "part": part,
                },
                "status": "open",
                "created_at": _now(),
                "resolved_at": None,
                "resolved_in": None,
                "comments": [self._comment(1, body, author, via)],
            }
            data["threads"].append(thread)
            self._write(name, data)
        return thread

    @staticmethod
    def _comment(cid: int, body: str, author: str, via: str) -> dict:
        return {
            "id": cid,
            "author": (author or ("Claude" if via == "mcp" else "you"))[:64],
            "via": via,
            "body": body,
            "created_at": _now(),
        }

    def reply(
        self,
        name: str,
        thread_id: int,
        body: str = "",
        resolve: Optional[bool] = None,
        resolved_in: Optional[int] = None,
        author: str = "",
        via: str = "ui",
    ) -> dict:
        body = (body or "").strip()
        if len(body) > MAX_BODY:
            raise ValueError(f"Comment body over {MAX_BODY} characters")
        if not body and resolve is None:
            raise ValueError("Give a reply body, resolve, or both")
        with _lock:
            data = self._read(name)
            thread = next((t for t in data["threads"] if t["id"] == thread_id), None)
            if thread is None:
                raise FileNotFoundError(f"No thread {thread_id} on {name}")
            if body:
                cid = max((c["id"] for c in thread["comments"]), default=0) + 1
                thread["comments"].append(self._comment(cid, body, author, via))
            if resolve is True:
                thread["status"] = "resolved"
                thread["resolved_at"] = _now()
                thread["resolved_in"] = resolved_in
            elif resolve is False:
                thread["status"] = "open"
                thread["resolved_at"] = None
                thread["resolved_in"] = None
            self._write(name, data)
        return thread

    def delete_thread(self, name: str, thread_id: int) -> bool:
        with _lock:
            data = self._read(name)
            before = len(data["threads"])
            data["threads"] = [t for t in data["threads"] if t["id"] != thread_id]
            if len(data["threads"]) == before:
                return False
            self._write(name, data)
        return True
