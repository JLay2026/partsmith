# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
Every build a version (#51), shared by the REST routes and the MCP tools
so both behave the same (REST/MCP parity).

``run`` builds code and, when autosave is on (``PARTSMITH_AUTOSAVE=1``, or
``save=True`` for one call), keeps each successful build as the next
version of the design, with a one-line message, who made it and the
version it came from. Off by default: then ``run`` is ``execute_code``.
"""

from __future__ import annotations

import os
from typing import Optional, Union

from .cad_host import CADHost
from .design_store import DesignMetadata, DesignStore, versioned_name_warning

# execute_code's default name: a scratch pad, never kept as a design.
UNSAVED_NAMES = frozenset(("default",))


def autosave_default() -> bool:
    return os.environ.get("PARTSMITH_AUTOSAVE", "0").strip().lower() in ("1", "true", "yes", "on")


class Versions:
    def __init__(self, engine: CADHost, store: DesignStore):
        self.engine = engine
        self.store = store

    def _latest(self, name: str) -> tuple[Optional[str], Optional[DesignMetadata]]:
        try:
            return self.store.load(name)
        except (FileNotFoundError, ValueError):
            return None, None

    def run(
        self,
        code: str,
        name: str,
        message: str = "",
        via: str = "",
        save: Optional[bool] = None,
    ) -> dict:
        """Build code as model ``name``; with autosave, keep it as a version.

        The result is execute_code's, plus ``version`` when the build is on
        disk and ``version_note`` when a requested save kept nothing new.
        ``save=None`` follows PARTSMITH_AUTOSAVE.
        """
        result = self.engine.execute_code(code, name)
        if not (autosave_default() if save is None else save):
            return result
        if name in UNSAVED_NAMES:
            result["version_note"] = (
                f"Not saved as a version: '{name}' is a scratch name. Give the "
                "model a real name to keep its history."
            )
            return result
        if not (result["success"] and result["geometry"]):
            result["version_note"] = "Not saved: the build failed or made no shape."
            return result

        with self.store.lock:
            latest_code, latest = self._latest(name)
            if latest is not None and latest_code == code:
                result["version"] = latest.version
                result["version_note"] = "Unchanged from the latest version; nothing new saved."
                return result
            try:
                meta = self.save(
                    name, code, message=message, via=via, geometry=result["geometry"],
                    description=latest.description if latest else "",
                )
            except OSError as e:
                # The model is built and loaded; only keeping it failed.
                result["version_note"] = (
                    f"Not saved: {e}. Check that {self.store.designs_dir} is "
                    "writable by uid 1000."
                )
                return result
        result["version"] = meta.version
        warning = versioned_name_warning(self.store, name)
        if warning:
            result["warning"] = warning
        return result

    def save(
        self,
        name: str,
        code: str,
        message: str = "",
        via: str = "",
        version: Union[int, str] = "auto",
        **fields,
    ) -> DesignMetadata:
        """DesignStore.save with provenance. The parent is the version
        before this one: the latest, or for an explicit ``version`` slot
        the newest one below it. The lock spans both steps, so the parent
        is still the latest when the version is written."""
        with self.store.lock:
            below = [
                v for v in self.store.list_versions(name)
                if not isinstance(version, int) or v < version
            ]
            return self.store.save(
                name, code, version=version, message=(message or "").strip()[:300], via=via,
                parent=below[-1] if below else None, **fields,
            )

    def history(self, name: str) -> list[dict]:
        """Every version's metadata, oldest first, without its source."""
        return [m.to_dict() for m in self.store.history(name)]
