# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""SPIKE (#38), not for merge: serve the partsmith MCP tools over stdio.

Throwaway entry point for the WSL2 install spike. It answers one question:
can a desktop client start partsmith as a subprocess and use all its tools.
The real stdio transport is written after the mcp 2.x migration (#46).

stdout carries the MCP stream and nothing else. OpenCascade and other native
code can write to file descriptor 1 directly, which would corrupt that stream,
so descriptor 1 is pointed at stderr and MCP gets a private copy of the
original.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def main() -> None:
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = os.fdopen(protocol_fd, "w", buffering=1, encoding="utf-8")

    workspace = Path(os.environ.get("PARTSMITH_WORKSPACE", "/workspace"))
    renders = Path(os.environ.get("PARTSMITH_RENDERS", "/renders"))
    workspace.mkdir(parents=True, exist_ok=True)
    renders.mkdir(parents=True, exist_ok=True)

    from .cad_engine import CADEngine
    from .design_store import DesignStore
    from .mcp_transport import build_mcp

    server = build_mcp(CADEngine(workspace=workspace), workspace, DesignStore(workspace=workspace))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
