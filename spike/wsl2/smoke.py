# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""SPIKE (#38): drive a partsmith stdio server through a real part.

    python3 spike/wsl2/smoke.py -- <command that starts the server>

Standard library only. Speaks MCP's stdio framing (one JSON-RPC message per
line): initialize, list the tools, create a 20 mm cube, export it as STL.
Exits non-zero, with the reason, on the first thing that is not as expected.
"""

from __future__ import annotations

import base64
import json
import queue
import subprocess
import sys
import threading

TIMEOUT_S = 180


def main() -> int:
    if "--" not in sys.argv or not sys.argv[sys.argv.index("--") + 1:]:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = sys.argv[sys.argv.index("--") + 1:]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            encoding="utf-8")
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    next_id = 0

    def send(msg: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def call(method: str, params: dict) -> dict:
        nonlocal next_id
        next_id += 1
        send({"jsonrpc": "2.0", "id": next_id, "method": method, "params": params})
        while True:
            line = lines.get(timeout=TIMEOUT_S)
            if line is None:
                raise SystemExit(f"server closed stdout while waiting for {method}")
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                raise SystemExit(f"stdout is not clean MCP; got: {line[:200]!r}") from None
            if msg.get("id") == next_id:
                if "error" in msg:
                    raise SystemExit(f"{method} failed: {msg['error']}")
                return msg["result"]

    def tool(name: str, arguments: dict) -> dict:
        result = call("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise SystemExit(f"{name} returned an error: {result}")
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])

    try:
        info = call("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "partsmith-spike-smoke", "version": "0"},
        })
        print("server:", info.get("serverInfo"))
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        names = sorted(t["name"] for t in call("tools/list", {})["tools"])
        print(f"{len(names)} tools")
        if len(names) != 21 or not all(n.startswith("partsmith_") for n in names):
            raise SystemExit(f"expected the 21 partsmith_* tools, got: {names}")

        made = tool("partsmith_create_model", {"code": "result = Box(20, 20, 20)", "name": "cube"})
        volume = (made.get("geometry") or {}).get("volume_mm3")
        print("cube volume:", volume)
        if not made.get("success") or volume is None or abs(volume - 8000) > 0.01:
            raise SystemExit(f"create_model did not make an 8000 mm3 cube: {made}")

        stl = tool("partsmith_export", {"name": "cube", "format": "stl"})
        data = base64.b64decode(stl.get("data_b64", ""))
        print("stl bytes:", len(data), "declared:", stl.get("size_bytes"))
        if not data or len(data) != stl.get("size_bytes"):
            raise SystemExit(f"export did not return a verifiable STL: {list(stl)}")
    finally:
        if proc.stdin:
            proc.stdin.close()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
