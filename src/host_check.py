# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Host-header allow-list for the whole app (REST and /mcp).

partsmith executes the code it is sent and does no authentication, so a
port published on loopback is still reachable from a web page through
DNS rebinding: the page's own domain is re-pointed at 127.0.0.1 and the
browser then treats the server as same-origin. Such a request carries
the attacker's domain in its Host header. Refusing every Host that is
not on a short allow-list closes that path for both surfaces at once.

``PARTSMITH_ALLOWED_HOSTS`` is a comma-separated list of host names,
without ports. ``*.example.com`` matches any subdomain; a lone ``*``
turns the check off. Unset, only loopback names and the compose service
name are accepted, so a deployment reached through a proxy hostname
must list that hostname.

Pure ASGI and stdlib only, so it also covers the mounted MCP app.
"""

from __future__ import annotations

from typing import Optional

DEFAULT_ALLOWED_HOSTS = ("localhost", "127.0.0.1", "[::1]", "partsmith")

_REJECT_BODY = (
    b'{"detail":"Host not allowed. Add it to PARTSMITH_ALLOWED_HOSTS '
    b'(see SECURITY.md)."}'
)


def parse_allowed_hosts(raw: Optional[str]) -> tuple[str, ...]:
    """Parse the env value; empty or unset means the loopback defaults."""
    if raw is None:
        return DEFAULT_ALLOWED_HOSTS
    hosts = tuple(h.strip().lower() for h in raw.split(",") if h.strip())
    return hosts or DEFAULT_ALLOWED_HOSTS


def host_without_port(value: str) -> str:
    """``Example.com:8123`` -> ``example.com``; ``[::1]:8123`` -> ``[::1]``."""
    value = value.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[: end + 1] if end != -1 else value
    return value.partition(":")[0].rstrip(".")


def is_allowed_host(host_header: Optional[str], allowed: tuple[str, ...]) -> bool:
    """True if the request's Host header names an allowed host."""
    if "*" in allowed:
        return True
    if not host_header:
        return False
    host = host_without_port(host_header)
    if not host:
        return False
    for pattern in allowed:
        if host == pattern:
            return True
        if pattern.startswith("*.") and host.endswith(pattern[1:]):
            return True
    return False


class HostCheckMiddleware:
    """Answer 421 to any request whose Host is not on the allow-list."""

    def __init__(self, app, allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS):
        self.app = app
        self.allowed_hosts = tuple(allowed_hosts)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        host = None
        for key, value in scope.get("headers", []):
            if key == b"host":
                host = value.decode("latin-1")
                break

        if is_allowed_host(host, self.allowed_hosts):
            await self.app(scope, receive, send)
            return

        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return

        await send({
            "type": "http.response.start",
            "status": 421,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(_REJECT_BODY)).encode("ascii")),
            ],
        })
        await send({"type": "http.response.body", "body": _REJECT_BODY})
