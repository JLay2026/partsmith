# partsmith architecture

**Status:** Current as of v0.4.5
**Date:** 2026-12-11
**Related:** [`README.md`](../README.md) (tool and endpoint tables),
[`SECURITY.md`](../SECURITY.md) (threat model), [`ROADMAP.md`](../ROADMAP.md)
(direction), [`CHANGELOG.md`](../CHANGELOG.md) (why each release changed what it did)

One process, one engine, two protocols. partsmith is a FastAPI application
that runs caller-supplied build123d Python, keeps the resulting shapes in
memory, and renders, measures, checks and exports them. REST and MCP are two
faces of the same in-process engine. The process does no authentication: the
network in front of it is the security boundary.

This document describes how the server is built and why. It does not repeat
the tool and endpoint tables; those are in the README.

## 1. The request path

```
 MCP client                     REST client
     |                               |
     v                               v
 +---------------------------------------------+
 |  the perimeter: reverse proxy or MCP gateway |   authenticates; partsmith does not
 +---------------------------------------------+
                      |
                      v            one uvicorn worker, port 8123
 +---------------------------------------------+
 |  FastAPI app (src/server.py)                 |
 |    BodySizeLimitMiddleware  (REST only)      |
 |    /mcp/  -> FastMCP, Streamable HTTP        |
 |    /model /render /export /analyze /design   |
 +----------------------+----------------------+
                        |   both call the same objects
          +-------------+-------------+
          v                           v
 +------------------+        +------------------+
 | CADEngine        |        | DesignStore      |
 | models in memory |        | versions on disk |
 | LRU, 32 entries  |        | /workspace/designs
 +--------+---------+        +------------------+
          |
          v
 renderer . printability . bed_fit . fit_check . plate_export
          |
          v
 /renders (PNG cache)        /workspace (STL, STEP, 3MF)
```

**The MCP endpoint is mounted inside the REST application**, at `/mcp`, as
FastMCP's Streamable HTTP app. There is no second process and no shim. A model
created over one protocol is visible to the other because both hold the same
`CADEngine` and `DesignStore` instances, created once at import in
`src/server.py`.

**The MCP transport runs stateless, with JSON responses.** Four settings on
the FastMCP server were each earned by a deploy failure in v0.2.x and are
guarded by the integration suite: the session manager runs inside FastAPI's
lifespan; `streamable_http_path` is `/` so the URL is `/mcp/` and not
`/mcp/mcp`; DNS-rebinding protection is off, because the server is reached by
a proxy's hostname and never by `localhost`; and `stateless_http` with
`json_response` replaces the stateful long-poll that hung strict clients.

## 2. Components

About 3,900 lines of Python in eleven modules under `src/`.

| Module | Holds | Depends on |
|---|---|---|
| `server.py` | The FastAPI app, request schemas, every REST route, the body-size middleware, the MCP mount | all of the below |
| `mcp_transport.py` | `build_mcp()`: the 21 `partsmith_*` tools, the file-response contract (section 5), the opt-in preview | engine, store, renderer, analysis modules |
| `cad_engine.py` | `CADEngine`: code execution, the model registry, measure, export | build123d |
| `design_store.py` | `DesignStore`: versioned source on disk, diff, the versioned-name warning | standard library only |
| `renderer.py` | 3D, 2D, multiview, section and drawing renders to PNG | matplotlib (Agg), trimesh, numpy |
| `printability.py` | Watertight, manifold and minimum-dimension checks | trimesh, `bed_fit` |
| `bed_fit.py` | Build-volume fit, including 90° reorientations | standard library only |
| `fit_check.py` | Interference and clearance between two models | the B-rep kernel already loaded |
| `plate_export.py` | Several models as one 3MF, with placement | build123d `Mesher`, `bed_fit` |
| `partsmith_helpers.py` | Seven helpers injected into the execution namespace | build123d |
| `__init__.py` | `__version__`, the single source the release guard checks | none |

`design_store.py` and `bed_fit.py` import nothing heavy on purpose: their
tests run in the lightweight CI job without build123d or OpenCascade
installed.

## 3. State

**Models are in memory; designs are on disk.** The two are deliberately
different things.

| | Model | Design |
|---|---|---|
| What it is | A named build123d shape plus the code that made it | Versioned source code plus a metadata sidecar |
| Where it lives | `CADEngine.models`, an LRU `OrderedDict` capped at 32 | `{workspace}/designs/{name}/vN.py` and `vN.json` |
| Survives a restart | No | Yes |
| Created by | `create_model`, `modify_model`, `load_design`, `save_design` | `save_design` |

Source files are the truth. A sidecar records the description and a geometry
snapshot (bounding box, volume, surface area, face, edge and vertex counts),
which is what lets `diff_designs` report geometry deltas without re-executing
either version. A missing or corrupt sidecar is rebuilt from defaults. Designs
saved in the flat pre-0.2.7 layout are read as version 1 and migrated on their
next save.

Two more directories hold derived files, both disposable: `/renders` caches
PNGs, and `/workspace` holds exports, served back by `GET /workspace/{filename}`.

**One uvicorn worker.** The model registry is process memory, so a second
worker would hold a different set of models. Requests serialize; that is
correct for one user and is the reason the worker count is not a tuning knob.

## 4. Code execution

`CADEngine.execute_code()` runs the caller's Python with `exec` in a fresh
namespace that already holds `from build123d import *`, `numpy as np`, and the
seven helpers. The shape is taken from a variable named `result`, or failing
that the last `Part`, `Solid`, `Compound` or `Shape` defined. Standard output
and errors are captured and returned to the caller, so a failed build comes
back as a traceback in the tool result, not as a server error.

**There is no sandbox, and that is a decision** (section 9, decision 2).
Containment comes from the container and the network, set out in
[`SECURITY.md`](../SECURITY.md).

## 5. The file-response contract

Renders and exports are bytes, and an MCP client receives them inside a JSON
tool result. Three rules bound that, each added after a real failure:

1. **Every file response carries `sha256` and `size_bytes`** (v0.3.5), so a
   client can verify what it wrote. A truncated write becomes a detected,
   retryable error.
2. **Payloads above `PARTSMITH_INLINE_MAX_BYTES` (8 MiB) are not inlined.**
   The response carries a `url_path` instead, fetched from
   `GET /workspace/{filename}`. Exports advertise `url_path` at every size;
   renders are not workspace files and stay inline.
3. **No tool embeds an image the caller did not ask for** (v0.3.6). The
   create, modify and load preview is opt-in, rendered small, and dropped with
   a note if it exceeds `PARTSMITH_PREVIEW_INLINE_MAX` (48 KB).

The REST surface returns binary bodies directly and is not subject to these
limits, apart from the 1 MiB cap on request bodies. `/mcp` is exempt from that
cap, because legitimate MCP traffic exceeds it.

## 6. The boundary

| Layer | What it enforces |
|---|---|
| Perimeter (proxy or gateway) | Authentication, TLS, who may reach the port at all |
| Container | uid 1000, all capabilities dropped, `no-new-privileges`, memory and CPU limits, writes only to `/workspace` and `/renders`, no outbound calls needed |
| Application | Name pattern `^[a-zA-Z0-9_-]{1,64}$` on every model and design name; export paths resolved and checked against the workspace; the workspace file route serves only `.stl`, `.step` and `.3mf` with a valid stem |

The application-layer checks are defense in depth against path traversal.
They are not access control. Anyone who can reach port 8123 can run Python as
the container user.

## 7. Build and release

**The image is reproducible from the commit.** The base is the official
`python:3.12-slim-trixie`, pinned by index digest. Python dependencies install
from `constraints.txt`, a locked and tested set. `apt-get upgrade` runs at
build so Debian security fixes arrive without waiting for the upstream image,
which is why several patch releases are rebuilds with no source change. The
image ships without pip, setuptools or wheel.

**A release is a tag.** `release.yml` runs only on `vX.Y.Z` tags and:

1. refuses a tag that is not on `main` or does not equal both `__version__`
   and the `pyproject.toml` version;
2. runs `ci.yml` and `integration.yml` on the tagged commit;
3. builds with the runner's own Docker and pushes
   `ghcr.io/jlay2026/partsmith:X.Y.Z` (linux/amd64);
4. signs the image keyless with cosign, attaches a signed SPDX SBOM
   attestation, and verifies both;
5. publishes the GitHub Release, with that version's `CHANGELOG.md` section
   as the body (`github-release.yml`, a separate job so the job that holds
   the signing identity keeps `contents: read`).

There is no `latest` tag. Consumers pin a version, or a version and digest.
Every action in the workflows is pinned by commit.

## 8. Deployment and tests

partsmith is deployed as a container behind something that authenticates. Two
shapes are in use: behind a reverse proxy on a private network, and as one
server behind an MCP gateway that pins the image by digest, verifies the
signature and scans it before each deploy. In both, the container's port is
never exposed directly. `docker-compose.yml` in this repository is for local
development and binds to loopback.

The server targets Linux. It has no stdio transport and no native Windows or
macOS packaging; a Windows user runs it under Docker Desktop.

| Suite | Where it runs | What it covers |
|---|---|---|
| Lightweight (`ci.yml`) | A plain runner, no CAD stack | ruff; versioning and bed-fit logic |
| Integration (`integration.yml`) | Against the image built from the commit | Health and packaged version, the MCP handshake and tool inventory, every render path, exports with integrity checks, REST and MCP parity, proxy-header handling |
| Full unit set | Locally, with the locked set installed | The build123d-dependent tests the lightweight job skips |

## 9. Decisions

Each names what it costs and what would reverse it.

1. **One process serves both protocols from one engine.** Parity is
   structural, not tested into existence: a feature added to the engine is one
   route and one tool away from both surfaces. Cost: REST and MCP share fate
   and one worker. Reversed if the two surfaces ever need different trust
   levels.
2. **No sandbox around `exec`.** Blacklists, restricted builtins and AST
   filters are escapable and give false confidence. The container and the
   perimeter are the controls. Cost: the server must never be reachable
   without the perimeter. Reversed only by real isolation per execution, such
   as a short-lived container or microVM per call, never by filtering.
3. **No authentication in the application.** One user, one private network;
   the proxy or gateway already authenticates. Cost: a deployment without a
   perimeter is unsafe by construction. Reversed if partsmith is ever
   distributed for use where no perimeter exists (a desktop install changes
   this question; see the open issue on Windows packaging).
4. **Models are ephemeral; designs persist.** Shapes are cheap to rebuild from
   source and expensive to serialize faithfully. Cost: a restart empties the
   registry, and a client must reload. Reversed if rebuild time for real
   designs becomes noticeable.
5. **Stateless Streamable HTTP is the only MCP transport.** It is what
   URL-based clients and gateways register directly, and it survived the four
   v0.2.x deploy failures. Cost: clients that speak only stdio need a bridge
   or a separate build. Reversed, or extended, if a standalone desktop install
   is taken on.
6. **Dependencies are locked; upgrades are deliberate.** An unbounded `mcp`
   requirement broke fresh builds when 2.x shipped. `mcp` is pinned below 2,
   and the whole set is pinned in `constraints.txt`. Cost: security releases
   are manual, and the 2.x migration is outstanding work. Reversed never; the
   pin on `mcp` itself lifts with a tested migration.
7. **Small over capable.** A feature is added when a real design has needed
   it, usually twice. Cost: obvious features wait (drawing feature callouts,
   pre-slice analysis). Reversed per feature, by demand.
8. **Linux, amd64, container-only.** The OpenCascade wheel and the render
   stack are tested on exactly one platform and the image is the unit of
   release. Cost: no native install on Windows or macOS and no arm64 image.
   Reversed if a second packaging target is accepted, which also means a
   second tested platform.

## 10. Known limits

- **Rendering is matplotlib on a triangulated mesh.** Good enough to confirm
  shape and overall size; not review-grade (#14).
- **"Minimum wall" is the smallest bounding-box dimension**, not local wall
  thickness.
- **The registry holds 32 models.** The least recently used is evicted without
  notice to the client that created it.
- **libxml2 CVE-2026-6653** has no Debian fix as of v0.4.5 and is carried as a
  dated exception on the deploy side.
- **CI test tooling is not yet hash-pinned**, and the pip-audit, zizmor and
  gitleaks jobs from the shared template are not yet adopted.
