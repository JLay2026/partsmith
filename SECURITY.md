# Security Policy

## Supported versions

Only the latest release is supported. Security fixes ship as a new patch
release; older images are not rebuilt. Each release is published as
`ghcr.io/jlay2026/partsmith:X.Y.Z`, signed keyless with cosign and carrying a
signed SPDX SBOM attestation. Verify it before you deploy it; the command is
in the [README](README.md#install).

## Reporting a vulnerability

Report privately through a security advisory on this repository:
https://github.com/JLay2026/partsmith/security/advisories/new

Do not open a public issue. Include the version, how to reproduce the
problem, and what an attacker gains. This is a one-maintainer project; expect
an acknowledgement within about a week.

## What counts

partsmith executes Python supplied by the caller. That is its purpose, so
**code execution by someone who can reach the API is not a vulnerability**
(see the threat model below). These are:

- escaping the documented boundary from inside it: writing outside
  `/workspace` and `/renders` through a partsmith code path, path traversal in
  names or the workspace file route, or reading files through those routes;
- anything that weakens the container hardening the shipped Dockerfile and
  compose file promise;
- a way to make the server authenticate, trust or reach something it should
  not, including through forwarded headers;
- problems in the release process: a way to publish an image that is not
  built from a tagged commit on `main`, or to defeat the signature or SBOM
  attestation;
- a vulnerable dependency that is reachable through partsmith's own code.

## Threat model

`partsmith` exposes endpoints (`POST /model/create` over REST, and the
equivalent `partsmith_create_model` over the MCP transport at `/mcp`)
that **execute arbitrary Python code** provided by the caller. This is
intentional — the use case is "AI agents author parts via build123d
code." Without this, the service has no reason to exist.

The security model is **perimeter-based**, with the container as the
last line of defense:

1. **The container has no authentication.** Every endpoint accepts
   unauthenticated requests. There are no API tokens, no rate
   limiting, no source-IP allowlists at the application layer. This
   applies equally to the REST surface and the MCP transport at
   `/mcp`.
2. **Code execution is scoped to the container** by Linux primitives:
   - Non-root user (uid 1000) by default in the shipped Dockerfile
   - All Linux capabilities dropped (`cap_drop: ALL` in `docker-compose.yml`)
   - `security_opt: no-new-privileges:true` (no setuid escalation)
   - Memory and CPU bounded (`mem_limit: 4g`, `cpus: 2.0`)
   - Filesystem writes restricted to `/workspace` and `/renders`
     (typically bind-mounted from host)
   - No outbound network calls required for normal operation, so the
     container can run on a network with no route out
3. **The intended deployment** places an authenticating reverse proxy
   (e.g. Caddy with forward-auth to an identity provider) or an MCP
   gateway in front of the container, with the container's port
   reachable only through it (host-firewall rule or Docker network
   isolation). The proxy protects both `/` (REST) and `/mcp` (MCP)
   under the same auth flow.

## What partsmith does NOT do

- **No code sandboxing.** No substring blacklists, no restricted
  `__builtins__`, no AST filtering. These approaches are escapable in
  practice (the classic `().__class__.__bases__[0].__subclasses__()`
  walk works against any of them) and give false confidence. We do not
  ship security theatre.
- **No CORS allow-all.** The default FastAPI config does not enable
  CORS. If you need to call the API from a browser context, add CORS
  middleware explicitly and scope it.
- **No outbound LLM integration.** Unlike some adjacent projects,
  partsmith does not call external APIs (OpenAI, Anthropic, etc.).
  The caller IS the LLM.

## Transport and file-serving notes

- The MCP transport at `/mcp` inherits the same perimeter trust model
  as the REST layer — anything past your reverse proxy reaches both
  surfaces equally. Both wrap the same `CADEngine` instance so the
  blast radius is identical.
- **Host allow-list.** Every request, REST and `/mcp` alike, must carry
  a Host header named in `PARTSMITH_ALLOWED_HOSTS` or it is answered
  with 421 before any route runs. Unset, the list is `localhost`,
  `127.0.0.1`, `[::1]` and `partsmith` (the compose service name). This
  is what stops DNS rebinding: a web page that re-points its own domain
  at a loopback port still sends that domain as Host. If clients reach
  partsmith through a proxy that forwards the public hostname as Host
  (Caddy does by default), add that hostname:
  `PARTSMITH_ALLOWED_HOSTS=cad.example.com,localhost,127.0.0.1`.
  `*.example.com` matches subdomains. `*` turns the check off; use it
  only where the port is unreachable from any browser. The check is not
  authentication: a client that can reach the port and send an allowed
  Host still gets code execution.
- **Some GET routes run code** (#51). `GET /design/{name}/mesh`,
  `/export`, `/fit` and `/comments` (unless `faces=false`) rebuild a
  saved version, which executes its stored source. This is a decision,
  not a side effect: they run only code that a caller already past the
  perimeter saved, never code from the request. A proxy rule that treats
  GET as read-only must not be used to let less-trusted clients in.
- The MCP library's own DNS-rebinding setting stays disabled; the
  allow-list above covers `/mcp` and REST with one control.
- The entrypoint trusts `X-Forwarded-*` headers from any source, so
  that redirects keep the proxy's scheme. This too assumes the port is
  reachable only from the proxy.
- The MCP `partsmith_export` tool can return files inline as base64
  (≤ 8 MiB by default) or as a `url_path` the client fetches via
  `GET /workspace/{filename}`. That GET endpoint enforces a strict
  allowlist on filenames (`[a-zA-Z0-9_-]+\.(stl|step|3mf)` only) as
  defense in depth against path traversal; the WORKSPACE bind mount
  is the actual containment boundary.
- The `BodySizeLimitMiddleware` 1 MiB cap applies to REST requests
  only. MCP requests at `/mcp` are exempt because legitimate MCP
  responses (base64-inlined renders / exports) can exceed 1 MiB; MCP
  client-side framework limits bound the request side.

## Don't deploy partsmith without the perimeter

If you expose port 8123 directly to a network you do not control,
treat the container as conceptually equivalent to giving that network
shell access to a sandbox user on a small VM. Bound risk, but real.
