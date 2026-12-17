# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Host-header allow-list (DNS-rebinding defence for REST and /mcp).

Pure stdlib: the middleware is plain ASGI, so it is driven here with a
hand-built scope and no web framework.
"""

import asyncio

import pytest

from src.host_check import (
    DEFAULT_ALLOWED_HOSTS,
    HostCheckMiddleware,
    host_without_port,
    is_allowed_host,
    parse_allowed_hosts,
)


def _call(allowed, host, scope_type="http"):
    """Run one request through the middleware; return (reached_app, sent)."""
    reached = []
    sent = []

    async def app(scope, receive, send):
        reached.append(True)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    headers = [] if host is None else [(b"host", host.encode("latin-1"))]
    scope = {"type": scope_type, "headers": headers}
    asyncio.run(HostCheckMiddleware(app, allowed)(scope, receive, send))
    return bool(reached), sent


def test_parse_defaults_when_unset_or_blank():
    assert parse_allowed_hosts(None) == DEFAULT_ALLOWED_HOSTS
    assert parse_allowed_hosts("") == DEFAULT_ALLOWED_HOSTS
    assert parse_allowed_hosts(" , ") == DEFAULT_ALLOWED_HOSTS


def test_parse_list_is_trimmed_and_lowercased():
    assert parse_allowed_hosts(" CAD.Example.com , localhost ") == (
        "cad.example.com", "localhost",
    )


@pytest.mark.parametrize("value,expected", [
    ("localhost", "localhost"),
    ("LocalHost:8123", "localhost"),
    ("127.0.0.1:8123", "127.0.0.1"),
    ("[::1]:8123", "[::1]"),
    ("[::1]", "[::1]"),
    ("example.com.", "example.com"),
])
def test_host_without_port(value, expected):
    assert host_without_port(value) == expected


@pytest.mark.parametrize("host", [
    "localhost", "localhost:8123", "127.0.0.1:8123", "[::1]:8123", "partsmith:8123",
])
def test_defaults_allow_loopback_names(host):
    assert is_allowed_host(host, DEFAULT_ALLOWED_HOSTS)


@pytest.mark.parametrize("host", [
    "attacker.example", "attacker.example:8123", "localhost.attacker.example",
    "127.0.0.1.attacker.example", "notlocalhost", "", None, ":8123",
])
def test_defaults_refuse_everything_else(host):
    assert not is_allowed_host(host, DEFAULT_ALLOWED_HOSTS)


def test_wildcard_subdomain_pattern():
    allowed = ("*.example.com",)
    assert is_allowed_host("cad.example.com", allowed)
    assert is_allowed_host("a.b.example.com:443", allowed)
    assert not is_allowed_host("example.com", allowed)
    assert not is_allowed_host("evilexample.com", allowed)


def test_star_turns_the_check_off():
    assert is_allowed_host("attacker.example", ("*",))
    assert is_allowed_host(None, ("*",))


def test_middleware_passes_allowed_host():
    reached, sent = _call(DEFAULT_ALLOWED_HOSTS, "127.0.0.1:8123")
    assert reached is True
    assert sent == []


def test_middleware_answers_421_and_never_reaches_the_app():
    reached, sent = _call(DEFAULT_ALLOWED_HOSTS, "attacker.example:8123")
    assert reached is False
    assert sent[0]["type"] == "http.response.start"
    assert sent[0]["status"] == 421
    assert b"PARTSMITH_ALLOWED_HOSTS" in sent[1]["body"]
    # The refused value is not echoed back.
    assert b"attacker" not in sent[1]["body"]


def test_middleware_refuses_missing_host():
    reached, sent = _call(DEFAULT_ALLOWED_HOSTS, None)
    assert reached is False
    assert sent[0]["status"] == 421


def test_middleware_closes_refused_websocket():
    reached, sent = _call(DEFAULT_ALLOWED_HOSTS, "attacker.example", "websocket")
    assert reached is False
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_middleware_ignores_lifespan_scope():
    reached, sent = _call(DEFAULT_ALLOWED_HOSTS, None, "lifespan")
    assert reached is True
