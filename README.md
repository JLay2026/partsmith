<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/icon-flat-dark.svg">
    <img src="assets/icon-flat.svg" alt="partsmith" width="112" height="112">
  </picture>
</p>

# partsmith

**A parametric-CAD server built for AI agents.** partsmith wraps
[build123d](https://github.com/gumyr/build123d) (OpenCascade) behind a
small REST API **and** a Model Context Protocol (MCP) endpoint, so an
LLM client like Claude can design real, printable 3D parts by writing
build123d Python — then render, measure, validate, version, and export
them, all over a single HTTP surface.

It's headless, small, and designed to live on a Linux host behind an
authenticating reverse proxy. The container does no authentication
itself — the perimeter is the security boundary (see
[`SECURITY.md`](SECURITY.md)).

## What it does

- **Author** parts in build123d Python (`result = Box(30, 20, 10)`),
  with a library of [helpers](#build123d-helpers) auto-injected for
  common 3D-printing patterns (screw holes, slots, fillets, mounting
  patterns).
- **See inside** designs: 3D shaded views, 2D orthographic projections
  with dimensions, multiview composites, and **cross-sections** through
  any plane — all returned as inline PNGs without leaving the chat.
- **Validate** printability: watertight / manifold / minimum-dimension
  checks, plus a **build-volume fit check** against your printer's bed
  (v0.4.0), before you ever open a slicer.
- **Check mating parts** (v0.4.0): interference and clearance between
  two models — does the hole land on the boss, does the peg fit the
  socket — before printing either one.
- **Persist + version** designs to disk: every save is a new version,
  with a `diff` that reports source changes + geometry deltas (volume,
  surface area, bounding box) between any two versions.
- **Export** to STL / STEP / 3MF, including several parts on one print plate as a single 3MF.

Everything works identically over REST and MCP — both share the same
in-process engine, so a model authored via one protocol is visible to
the other.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <img alt="Request path: MCP and REST clients reach partsmith only through a perimeter, a reverse proxy or MCP gateway, which authenticates; inside one container, the /mcp/ endpoint and the REST routes call the same CAD worker, which holds models in memory, and the same DesignStore, which keeps versioned source on disk; the engine hands shapes to the renderer, printability, bed_fit, fit_check and plate_export modules; renders are cached in /renders, and exports and designs live in /workspace." src="docs/architecture.svg">
</picture>

How it is built, and why: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Install

partsmith runs as a container on Linux (tested on Debian with Docker,
linux/amd64). Every `vX.Y.Z` tag publishes
`ghcr.io/jlay2026/partsmith:X.Y.Z`, signed keyless with cosign (GitHub
OIDC) and carrying a signed SPDX SBOM attestation. There is no `latest`
tag since 0.4.3: pin a version, or a version and digest. Verify a pull
with

```bash
cosign verify --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/JLay2026/partsmith/\.github/workflows/release\.yml@refs/tags/v' \
  ghcr.io/jlay2026/partsmith:0.7.0
```

Available tags: <https://github.com/JLay2026/partsmith/pkgs/container/partsmith>.

Whichever option you use, pre-create the two bind-mount directories as
uid 1000 (the container's user). Skipping this makes every export and
render return a permission-denied 500.

```bash
sudo mkdir -p /srv/partsmith/workspace /srv/partsmith/renders
sudo chown -R 1000:1000 /srv/partsmith/workspace /srv/partsmith/renders
```

### Option A — Docker Compose (recommended)

```yaml
services:
  partsmith:
    image: ghcr.io/jlay2026/partsmith:0.7.0
    container_name: partsmith
    restart: unless-stopped
    ports:
      - "127.0.0.1:8123:8123"   # loopback only: partsmith does no authentication
    volumes:
      - /srv/partsmith/workspace:/workspace
      - /srv/partsmith/renders:/renders
    mem_limit: 4g
    cpus: 2.0
    security_opt:
      - "no-new-privileges:true"
    cap_drop:
      - ALL
```

```bash
docker compose up -d
curl http://127.0.0.1:8123/health
# {"status":"ok","version":"0.7.0"}
```

Then put an authenticating reverse proxy in front of it (see
[Deploy](#deploy)).

### Option B — `docker run`

```bash
docker run -d --name partsmith \
  -p 127.0.0.1:8123:8123 \
  -v /srv/partsmith/workspace:/workspace \
  -v /srv/partsmith/renders:/renders \
  ghcr.io/jlay2026/partsmith:0.7.0

curl http://127.0.0.1:8123/health
# {"status":"ok","version":"0.7.0"}
```

### Option C — local dev (build from source)

```bash
git clone https://github.com/JLay2026/partsmith
cd partsmith
pip install -e .
python -m uvicorn src.server:app --host 0.0.0.0 --port 8123
curl http://localhost:8123/health
```

Or build the container locally: `docker compose up -d --build`
(pre-create + chown `workspace/` and `renders/` as uid 1000 first, as
above).

The image installs against [`constraints.txt`](constraints.txt), a
locked, tested dependency set (v0.4.0+), so builds are reproducible.
For local dev, `pip install -c constraints.txt -e .` gets the same set.

## Connect an MCP client

partsmith exposes a Streamable-HTTP MCP server at `/mcp/`. URL-based
MCP clients (Cowork's managed MCP UI, Claude Code, etc.) register it
directly — no shim process.

| Field | Value |
|---|---|
| URL | `<your-base-url>/mcp/` (trailing slash required) |
| Transport | `streamable-http` |
| Auth | Whatever your reverse proxy enforces (send headers via the client's Headers field) |

On connect, the client sees the full `partsmith_*` tool surface (21
tools as of v0.4.0).

**Naming tip for agents:** use one stable name per part and re-save it
as you iterate (`bracket` → `bracket` → `bracket`), not
`bracket_v1` → `bracket_v2`. The design store versions automatically,
and only same-name versions can be diffed. Since v0.4.0, saving a
version-suffixed name returns a `warning` pointing at the base name.

## build123d helpers

The execution namespace for every `create_model` / `save_design` call
has `from build123d import *` and `import numpy as np` pre-loaded, plus
seven helpers for patterns that recur in real designs:

| Helper | What it makes |
|---|---|
| `through_hole(diameter, depth)` | Plain cylindrical hole |
| `screw_hole(diameter, depth, countersink=True, ...)` | Machine-screw hole, M-series defaults |
| `hex_hole(across_flats, depth)` | Nut pocket (M3=5.5, M4=7, M5=8, M6=10 mm) |
| `slot(length, width, depth)` | Stadium-shaped slot for adjustable mounts |
| `chamfer_edges(part, radius, edges='all'\|'top'\|'bottom'\|'side')` | Chamfer with edge selection |
| `fillet_top_edges(part, radius)` | Round all top-face edges |
| `screw_pattern(positions, hole_func)` | Apply a hole at each (x, y) |

```python
# Wall bracket: 4 countersunk holes, top edges filleted
body = Box(100, 50, 10)
holes = screw_pattern(
    [(10, 10), (90, 10), (10, 40), (90, 40)],
    lambda: screw_hole(3.2, 10),
).moved(Location((0, 0, 10)))
result = fillet_top_edges(body - holes, radius=1.5)
```

## Design store + versioning

Models live in memory and are wiped on container restart. **Designs**
live on disk under `{workspace}/designs/{name}/` and survive restarts,
with one `vN.py` + `vN.json` pair per version:

```
designs/bracket/
  v1.py  v1.json
  v2.py  v2.json
  v3.py  v3.json
```

- `save_design(name, code)` appends the next version (or pass
  `version=N` to overwrite a slot).
- `load_design(name)` loads the latest (or a specific version) and
  registers it as a model.
- `diff_designs(name, v1, v2)` returns a unified source diff plus
  volume / surface-area / bounding-box deltas — "is v3 actually better
  than v2 in the ways I care about?" answered at a glance.
- **Keep every build** (v0.6.0+, opt-in): with `PARTSMITH_AUTOSAVE=1`,
  or `save=true` on one call, each successful `create_model` /
  `modify_model` of a named model becomes the next version of that design,
  with a one-line `message`. A build identical to the latest version saves
  nothing, and the scratch name `default` is never saved.
- **Where a version came from** (v0.6.0+): `history=true` on
  `partsmith_list_versions` or `GET /design/{name}/versions` gives each
  version's `message`, `via` (`mcp` / `rest`) and `parent`.

## REST tool surface

| Endpoint | Method | Purpose | Since |
|---|---|---|---|
| `/health` | GET | `{"status":"ok","version":"X","worker":{…}}`; `worker` is the CAD process: state, jobs stopped, last stop | v0.1 (`worker` v0.6.0) |
| `/model/create` | POST | Execute build123d code, store as named model, return geometry + base64 preview | v0.1 |
| `/model/modify` | POST | Re-execute for an existing name | v0.1 |
| `/model/list` | GET | List loaded models | v0.1 |
| `/model/{name}/measure` | GET | Bounding box, volume, area, topology counts | v0.1 |
| `/render/3d` | POST | 3D shaded view, hidden surfaces removed, base64 PNG | v0.1 |
| `/render/2d` | POST | 2D orthographic view + optional dimensions | v0.1 |
| `/render/multiview` | POST | Composite: front + right + top + iso | v0.1 |
| `/render/section` | POST | **2D cross-section** on XY/XZ/YZ at an offset | v0.2.6 |
| `/render/drawing` | POST | Dimensioned engineering drawing (overall W/H + title block) | v0.3.4 |
| `/render/all` | POST | Render every standard view to disk | v0.1 |
| `/export` | POST | Export STL / STEP / 3MF as binary | v0.1 |
| `/export/plate` | POST | Several models on one plate as one 3MF (`names`, `layout`=`arrange`\|`as_modeled`, `gap_mm`, `bed_mm`); placements in `X-Partsmith-Plate` header | v0.4.0 |
| `/analyze/printability` | POST | Watertight / manifold / min-dimension + bed-fit check (`bed_mm` override) | v0.1 (bed-fit v0.4.0) |
| `/review` | POST | **One look before printing**: metrics, issues (not watertight, separate bodies, bed fit) and a contact sheet of six faces, iso and three cutaways (`bodies`, `min_wall_thickness`, `bed_mm`) | v0.7.0 |
| `/analyze/fit` | POST | Interference + clearance between two models (`name_a`, `name_b`, `min_clearance_mm`, `offset_b`) | v0.4.0 |
| `/workspace/{filename}` | GET | Stream a previously-exported file (MCP large-file fallback) | v0.2 |
| `/design/save` | POST | Save a design version (also executes as a model) | v0.2.4 |
| `/design/list` | GET | List saved designs (latest of each) | v0.2.4 |
| `/design/{name}` | GET | Load source + metadata (`?version=N`) | v0.2.4 |
| `/design/{name}` | DELETE | Delete a version, or all (`?version=N`) | v0.2.4 |
| `/design/{name}/load` | POST | Load + execute a design as a model (`?version=N`) | v0.2.4 |
| `/design/{name}/versions` | GET | List version numbers; `?history=true` adds each version's `message`, `via`, `parent` and geometry | v0.2.7 (history v0.6.0) |
| `/design/{name}/diff` | GET | Diff two versions (`?v1=&v2=`) | v0.2.7 |

## MCP tools

All prefixed `partsmith_` to avoid collisions in multi-server setups.

| Tool | Purpose | Since |
|---|---|---|
| `partsmith_health` | Status + version + transport | v0.2 |
| `partsmith_create_model` | Execute build123d code, register as model, return geometry + preview | v0.2 |
| `partsmith_modify_model` | Re-execute against an existing name | v0.2 |
| `partsmith_list_models` | List loaded models | v0.2 |
| `partsmith_measure_model` | Bounding box, volume, area, counts | v0.2 |
| `partsmith_render_3d` | 3D shaded view | v0.2 |
| `partsmith_render_2d` | 2D orthographic projection | v0.2 |
| `partsmith_render_multiview` | 2×2 composite | v0.2 |
| `partsmith_render_section` | **Cross-section** through a plane | v0.2.6 |
| `partsmith_render_drawing` | Dimensioned engineering drawing + title block | v0.3.4 |
| `partsmith_review` | **One look before printing**: metrics, issues and a contact sheet with cutaways, sent as an image | v0.7.0 |
| `partsmith_export` | Export STL / STEP / 3MF | v0.2 |
| `partsmith_export_plate` | Several models on one print plate as one 3MF (side-by-side by default) | v0.4.0 |
| `partsmith_analyze_printability` | Watertight / manifold / min-dimension + **bed-fit** check | v0.2 (bed-fit v0.4.0) |
| `partsmith_check_fit` | Interference + clearance between two models | v0.4.0 |
| `partsmith_save_design` | Save a design version | v0.2.4 |
| `partsmith_load_design` | Load + execute a saved design | v0.2.4 |
| `partsmith_get_design` | Read a saved design's source (no execution) | v0.4.0 |
| `partsmith_list_designs` | List saved designs | v0.2.4 |
| `partsmith_delete_design` | Delete a design / version | v0.2.4 |
| `partsmith_list_versions` | List a design's versions; `history=true` adds where each came from | v0.2.7 (history v0.6.0) |
| `partsmith_diff_designs` | Diff two versions (source + geometry deltas) | v0.2.7 |

### File handoff: inline vs URL

Tools that return files (`partsmith_render_*`, `partsmith_export`)
inline the bytes as base64 when ≤ `PARTSMITH_INLINE_MAX_BYTES`
(default **8 MiB**). Larger payloads persist to the workspace and
return a `url_path` the client fetches via `GET /workspace/<filename>`
with the same auth headers.

| Response shape | When | Client action |
|---|---|---|
| `{"inline": true, "data_b64": "..."}` | ≤ 8 MiB | base64-decode and use |
| `{"inline": false, "url_path": "/workspace/foo.stl"}` | > 8 MiB | GET base_url + url_path |

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `PARTSMITH_WORKSPACE` | `/workspace` | Where exports + saved designs land |
| `PARTSMITH_RENDERS` | `/renders` | Where rendered PNGs are cached |
| `PARTSMITH_HOST` | `0.0.0.0` | Server bind address |
| `PARTSMITH_PORT` | `8123` | Server bind port |
| `PARTSMITH_ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1],partsmith` | Host names (no ports) the server answers to; any other Host gets 421. Add your proxy's public hostname. `*.example.com` matches subdomains; `*` disables the check. See [SECURITY.md](SECURITY.md). |
| `PARTSMITH_MAX_BODY_BYTES` | `1048576` (1 MiB) | Reject REST requests larger than this. `/mcp` is exempt. |
| `PARTSMITH_INLINE_MAX_BYTES` | `8388608` (8 MiB) | MCP file payloads above this return a `url_path` instead of inlining. |
| `PARTSMITH_BED_MM` | `256,256,256` (Bambu X1C) | Build volume `x,y,z` in mm for the printability bed-fit check. Per-call `bed_mm` overrides it. |
| `PARTSMITH_MESH_TOLERANCE_MM` | `0.1` | Furthest a triangle may lie from the true surface, in renders, checks, STL and 3MF (v0.6.0+). Smaller is finer, slower and larger. STEP exports are exact and unaffected. |
| `PARTSMITH_OP_TIMEOUT_S` | `45` | Seconds one request may spend on CAD work, waiting included (v0.6.0+). Keep it below your gateway's or client's own timeout, often 60 s. |
| `PARTSMITH_WORKER_MEMORY_MB` | `1536` | MiB the CAD worker may hold before its job is stopped (v0.6.0+). Keep it a few hundred below the container's memory limit; `0` turns the check off. |
| `PARTSMITH_DESIGNS_DIR` | `{workspace}/designs` | Where saved designs live (v0.6.0+). Mount it writable by uid 1000. |
| `PARTSMITH_AUTOSAVE` | `0` | `1`: keep every successful named build as the next version (v0.6.0+). Per-call `save` overrides it. |

## Operational notes

- **Models are in-memory; designs are on disk.** Container restart
  wipes the model registry (LRU-capped at 32) but never the design
  store. Use `save_design` to persist anything you want to keep.
- **CAD work is limited** (v0.6.0+) — it runs in a worker process.
  A build, render or export that passes the time or memory limit is
  stopped with an error naming the line it was on, and the server keeps
  answering. REST returns 504 for the time limit, 503 if earlier work
  used it up, and 500 for memory or a crash; a stopped build comes back
  as `success: false`, like any failed build. Your other models are
  rebuilt from source when next used. Failures carry a
  `troubleshooting` block with the likely cause and what to `try`, in
  order.
- **Cross-protocol state is shared** — REST and MCP use the same
  CAD worker.
- **Single uvicorn worker** — CAD work runs one job at a time, and the
  model registry is process memory, so a second worker would hold a
  different set of models. Fine for single-user.
- **Bind-mount perms** — the container runs as uid 1000; `workspace/`
  and `renders/` must be writable by that uid. v0.1.3+ surfaces perm
  failures as a 500 naming the exact path + expected uid.

## Testing

Two GitHub Actions workflows run on every PR + push to main:

- **`ci.yml`** — `ruff` lint + a lightweight `pytest` job
  (`tests/test_versioning.py` + `tests/test_bed_fit.py`, pure stdlib,
  ~15 s).
- **`integration.yml`** — builds the container, starts it, and runs
  `tests/integration/` against `/health`, `/mcp/`, and the REST
  surface (REST/MCP parity checks since v0.4.0). A single MCP
  handshake test guards against the v0.2.x deploy-bug classes
  (lifespan crash, double-prefixed URL, DNS-rebinding 421, stateful
  long-poll hang). Run locally with:

  ```bash
  docker run -d --rm -p 127.0.0.1:8123:8123 --name p-test \
    ghcr.io/jlay2026/partsmith:0.7.0
  PARTSMITH_URL=http://127.0.0.1:8123 pytest tests/integration/ -v
  docker stop p-test
  ```

## Deploy

Keep the container's port on loopback or a private Docker network, and
put something that authenticates in front of it. partsmith answers only
to the Host names in `PARTSMITH_ALLOWED_HOSTS` (loopback names and
`partsmith` by default); if your proxy forwards its public hostname as
the Host header, add that hostname or every request returns 421. Two
patterns work:

- **A reverse proxy** (Caddy, nginx, Traefik) that terminates TLS,
  authenticates, and forwards both `/` (REST) and `/mcp/` (MCP) to port
  8123. The entrypoint already trusts `X-Forwarded-*` headers, so
  redirects keep the `https` scheme. Restrict the proxy to the networks
  you trust.
- **An MCP gateway** that registers `http://partsmith:8123/mcp/` as an
  upstream server and issues its own client tokens. partsmith needs no
  outbound network access, so it can sit on an internal Docker network
  with no route out. A gateway that pins images by digest can verify
  each release with the `cosign verify` command above before deploying
  it.

Either way, never publish port 8123 to a network you do not control:
anyone who can reach it can run Python in the container. See
[`SECURITY.md`](SECURITY.md).

## Project docs

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — how the server is built, and the decisions behind it
- [`ROADMAP.md`](ROADMAP.md) — themes, status, release sequence
- [`CHANGELOG.md`](CHANGELOG.md) — every release with the "why"
- [`SECURITY.md`](SECURITY.md) — threat model ("perimeter is the boundary")
- [`NOTICE.md`](NOTICE.md) — credit to prior build123d-MCP work

## Why this exists

There were a few existing build123d-MCP wrappers when this started. We
shipped a new one because (a) the most prominent existing project had
a `SyntaxError` sitting in its main file for four months with nobody
noticing, and (b) the wrapped surface is small enough (about 4,000
lines) that owning it outright is cheaper than maintaining a patched
fork. The project follows a "small over capable" principle — every
feature has to justify its line count, and new patterns get added when
a real design has demanded them, not on speculation.

See [`NOTICE.md`](NOTICE.md) for credit to prior work.

## License

MIT — see [`LICENSE`](LICENSE).
