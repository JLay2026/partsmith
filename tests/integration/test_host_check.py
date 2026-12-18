# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Integration: the Host allow-list guards REST and /mcp alike.

A DNS-rebinding request reaches the loopback port carrying the
attacker's domain in its Host header. With PARTSMITH_ALLOWED_HOSTS
unset the container accepts loopback names only, so such a request must
be refused with 421 before any route (code execution included) runs.
"""

import requests

REBOUND = {"Host": "attacker.example:8123"}


def test_default_host_is_accepted(partsmith_url):
    r = requests.get(f"{partsmith_url}/health", timeout=10)
    assert r.status_code == 200


def test_foreign_host_refused_on_health(partsmith_url):
    r = requests.get(f"{partsmith_url}/health", headers=REBOUND, timeout=10)
    assert r.status_code == 421, r.text[:200]


def test_foreign_host_cannot_execute_code(partsmith_url):
    r = requests.post(
        f"{partsmith_url}/model/create",
        json={"code": "result = Box(1, 1, 1)", "name": "rebound"},
        headers=REBOUND,
        timeout=10,
    )
    assert r.status_code == 421, r.text[:200]
    models = requests.get(f"{partsmith_url}/model/list", timeout=10).json()["models"]
    assert all(m["name"] != "rebound" for m in models)


def test_foreign_host_refused_on_mcp(partsmith_url):
    r = requests.post(
        f"{partsmith_url}/mcp/",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={**REBOUND, "Accept": "application/json, text/event-stream"},
        timeout=10,
    )
    assert r.status_code == 421, r.text[:200]
