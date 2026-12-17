# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Name validation and contained path joins, shared by every module.

One place decides what a model or design name may be and how a filename
is joined onto a base directory. REST (Pydantic ``pattern``) and MCP
(no schema-level pattern) both end up here, so neither surface can hand
the engine or the design store a name the other would have refused.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

NAME_PATTERN = r"^[a-zA-Z0-9_-]{1,64}$"

# fullmatch, not match: with re.match, "$" also matches just before a
# trailing newline, so "bracket\n" used to pass.
_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def is_valid_name(name: object) -> bool:
    """True if ``name`` is a str that satisfies NAME_PATTERN exactly."""
    return isinstance(name, str) and _NAME_RE.fullmatch(name) is not None


def safe_join(base: Path, *parts: str) -> Path:
    """Join ``parts`` onto ``base`` and refuse any result outside ``base``.

    Both sides are normalized with ``os.path.realpath`` (symlinks and
    ``..`` resolved) before the prefix check, so the returned path is
    always strictly inside ``base``. Raises ValueError otherwise.
    """
    base_real = os.path.realpath(base)
    full = os.path.realpath(os.path.join(base_real, *parts))
    if not full.startswith(os.path.join(base_real, "")):
        raise ValueError(f"Path escapes {base_real}: {os.path.join(*parts)!r}")
    return Path(full)
