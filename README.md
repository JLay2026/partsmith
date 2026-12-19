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
- **Iterate in a studio** (unreleased, opt-in): every build kept as a
  version, a design's own variable tables (one row per printer), and a
  web UI with a version timeline and comments pinned on the 3D model
  that the agent reads and answers. See [Studio](#studio-versions-comments-and-variables-v050-optional).

Everything works identically over REST and MCP — both share the same
in-process engine, so a model authored via one protocol is visible to
the other.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <img alt="Request path: MCP and REST clients reach partsmith only through a perimeter, a reverse proxy or MCP gateway, which authenticates; inside one container and one process, the /mcp/ endpoint and the REST routes call the same CADEngine, which holds models in memory, and the same DesignStore, which keeps versioned source on disk; the engine hands shapes to the renderer, printability, bed_fit, fit_check and plate_export modules; renders are cached in /renders, and exports and designs live in /workspace." src="docs/architecture.svg">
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
  ghcr.io/jlay2026/partsmith:0.5.0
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
    image: ghcr.io/jlay2026/partsmith:0.5.0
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
# {"status":"ok","version":"0.5.0"}
```

Then put an authenticating reverse proxy in front of it (see
[Deploy](#deploy)).

### Option B — `docker run`

```bash
docker run -d --name partsmith \
  -p 127.0.0.1:8123:8123 \
  -v /srv/partsmith/workspace:/workspace \
  -v /srv/partsmith/renders:/renders \
  ghcr.io/jlay2026/partsmith:0.5.0

curl http://127.0.0.1:8123/health
# {"status":"ok","version":"0.5.0"}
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

## Studio: versions, comments and variables (unreleased, optional)

Three opt-in additions for iterating on a part with an agent, plus a
small web UI to look at the results. Nothing changes until you set the
env vars below.

- **Every build is a version** (`PARTSMITH_AUTOSAVE=1`, or `save=true`
  per call). `create_model` / `modify_model` keep each successful build
  as the next version of the design with the same name, with a one-line
  `message` ("indent the +X face 2 mm"), who made it (`via`: mcp / rest
  / ui), its parent and the variable values it read. A build identical to
  the latest saves nothing; the scratch name `default` is never saved.
- **Variables belong to a design.** A design's code reads named numbers
  from `vars` instead of hard-coding them, kept beside its versions in
  `designs/{name}/vars.json`:

  ```python
  # values set "fit": vars.fit.wall    table "printers", one row per printer
  w = vars.printers.h2s.chute_w + 2 * vars.fit.wall
  ```

  Build a design once per row of a table with `variant_set="printers"`:
  the code then also sees `variant` (the row key) and `row`
  (`row.chute_w`). Changing a value the latest version read rebuilds it
  as the next version ("printers.h2s.chute_w 62→64"); every version
  rebuilds with the values it was made with.
- **Comments on the model.** In the studio, click the model to pin a
  comment to a point and B-rep face of a version. The agent reads open
  threads with `partsmith_get_feedback` (point, normal, face index and
  the face's type/area/center), changes the source, saves a new version
  and answers with `partsmith_reply_to_comments`. The `work_on_comments`
  MCP prompt walks through it. Comments live in
  `designs/{name}/comments.json`.
- **Several parts in one design.** Parts that go together (a box and
  its lid, a clip and its socket) live in one design: model each where
  it sits when assembled and end with

  ```python
  result = parts(body=body, lid=as_part(lid, color="#5aa9e6", print_rotation=(180, 0, 0)))
  ```

  Shared sizes stay in one place and a version is one consistent set.
  Each part keeps its own export (`part=` on export, laid flat for
  printing: its `print_rotation`, else its largest flat face that can
  touch the bed; `as_modeled=true` keeps the assembly position), measure,
  3D render, printability and comments (a thread names its part and the
  face counts within it). Everything else sees the whole assembly as one
  Compound; a script that ends with one shape is unchanged.
- **How the parts go together.** `as_part(..., motion=...)` says how a
  part reaches its place, and `step=` when (parts with the same step move
  together; default: listed order):

  ```python
  lid=as_part(lid, motion=snap_in((0, 0, -1), travel=25)),          # slides down, clicks
  latch=as_part(latch, motion=slide_in((-1, 0, 0), travel=30)),
  flap=as_part(flap, motion=hinge(point=(-32, 0, 0), axis=(0, 1, 0), angle=-100)),
  knob=as_part(knob, motion=screw_in(point=(0, -22, 12), axis=(0, 1, 0), turns=4, pitch=2)),
  cap=as_part(cap, motion=twist_lock(point=(15, 0, 33), axis=(0, 0, -1), travel=10, angle=45)),
  ```

  `direction` / `axis` point the way the part travels going in. Motions
  are plain data, so the studio plays them without a rebuild: ▶ Assemble
  (or `A`) runs the steps in order, the scrubber stops anywhere, Explode
  backs every moving part out at once; comment pins ride with their part.
- **Do the parts fit?** `partsmith_check_assembly` (REST `POST
  /analyze/assembly`, or `GET /design/{name}/fit` for a saved version)
  checks every pair of parts that come close, where they're modeled:
  `interferes`, `tight` (under `min_clearance_mm`), `touching` (seated,
  usually intended) or `clear`, with where and how much. The studio's Fit
  tab runs it and shows each pair on its own with the overlap boxed.
  `all_parts=true` (3MF) on `partsmith_export` / `/export` /
  `/design/{name}/export` writes every part laid flat, side by side, one
  named object each, ready to lay out on plates in the slicer;
  it checks no bed size. The studio's parts list links it as
  "All parts · 3MF".
- **Studio UI** (`PARTSMITH_UI=1`, served at `/ui/`): every design with
  a thumbnail; a design page with a 3D viewer (faces + edges, Z up, mm),
  a version timeline (←/→ to step), a ghost overlay to compare two
  versions, the source and its diff per version, comment threads pinned
  on the model, and the design's variable tables to edit. Plain ES
  modules, no build step; three.js and Preact (both MIT) are vendored
  in `src/web/vendor/vendor.js` with their licence texts in
  `THIRD_PARTY_LICENSES.txt` (rebuild both with `scripts/vendor-web.sh`);
  templates use the small `src/web/html.js`. Like
  the rest of partsmith it has no login: put it behind the same
  authenticating perimeter. Press `C` and click the model, or Alt-click
  it, to comment: the box opens beside the pin, ready to type (Enter
  posts). A multi-part design shows each part in its own colour with a
  parts list to hide, solo (click a name) and download each part.

## REST tool surface

| Endpoint | Method | Purpose | Since |
|---|---|---|---|
| `/health` | GET | `{"status":"ok","version":"X"}` | v0.1 |
| `/model/create` | POST | Execute build123d code, store as named model, return geometry + base64 preview | v0.1 |
| `/model/modify` | POST | Re-execute for an existing name | v0.1 |
| `/model/list` | GET | List loaded models | v0.1 |
| `/model/{name}/measure` | GET | Bounding box, volume, area, topology counts | v0.1 |
| `/render/3d` | POST | 3D shaded view (Lambertian), base64 PNG | v0.1 |
| `/render/2d` | POST | 2D orthographic view + optional dimensions | v0.1 |
| `/render/multiview` | POST | Composite: front + right + top + iso | v0.1 |
| `/render/section` | POST | **2D cross-section** on XY/XZ/YZ at an offset | v0.2.6 |
| `/render/drawing` | POST | Dimensioned engineering drawing (overall W/H + title block) | v0.3.4 |
| `/render/all` | POST | Render every standard view to disk | v0.1 |
| `/export` | POST | Export STL / STEP / 3MF as binary | v0.1 |
| `/export/plate` | POST | Several models on one plate as one 3MF (`names`, `layout`=`arrange`\|`as_modeled`, `gap_mm`, `bed_mm`); placements in `X-Partsmith-Plate` header | v0.4.0 |
| `/analyze/printability` | POST | Watertight / manifold / min-dimension + bed-fit check (`bed_mm` override) | v0.1 (bed-fit v0.4.0) |
| `/analyze/fit` | POST | Interference + clearance between two models (`name_a`, `name_b`, `min_clearance_mm`, `offset_b`) | v0.4.0 |
| `/analyze/assembly` | POST | Fit between the parts of one multi-part model, as assembled (`name`, `min_clearance_mm`, `part_a`, `part_b`) | Unreleased |
| `/workspace/{filename}` | GET | Stream a previously-exported file (MCP large-file fallback) | v0.2 |
| `/design/save` | POST | Save a design version (also executes as a model) | v0.2.4 |
| `/design/list` | GET | List saved designs (latest of each) | v0.2.4 |
| `/design/{name}` | GET | Load source + metadata (`?version=N`) | v0.2.4 |
| `/design/{name}` | DELETE | Delete a version, or all (`?version=N`) | v0.2.4 |
| `/design/{name}/load` | POST | Load + execute a design as a model (`?version=N`) | v0.2.4 |
| `/design/{name}/versions` | GET | List version numbers | v0.2.7 |
| `/design/{name}/diff` | GET | Diff two versions (`?v1=&v2=`) | v0.2.7 |
| `/model/create`, `/model/modify` | POST | + `message`, `save`, `variant_set`, `variant` (see Studio) | Unreleased |
| `/studio/designs` | GET | Every design, newest first, with comment counts and out-of-date variables | Unreleased |
| `/design/{name}/history` | GET | Every version with message, via, parent, variables read, `stale_vars` | Unreleased |
| `/design/{name}/mesh` | GET | Browser mesh of a version (`?version=&variant=`): per-face triangles + edges, cached | Unreleased |
| `/design/{name}/thumbnail.png` | GET / PUT | A version's thumbnail: drawn once by the studio from the mesh (with its 3D viewer) and stored; 404 until then | Unreleased |
| `/design/{name}/rebuild` | POST | Latest source + current variables → next version | Unreleased |
| `/design/{name}/comments` | GET / POST | Threads (`?status=open\|resolved\|all`) / pin a new one | Unreleased |
| `/design/{name}/comments/{id}` | POST / DELETE | Reply, resolve or reopen / delete a thread | Unreleased |
| `/design/{name}/vars` | GET | The design's variable sets | Unreleased |
| `/design/{name}/vars/{set}` | PATCH / PUT / DELETE | Merge values / replace a set / delete it; rebuilds the latest version when it read a changed value (`rebuild=false` to skip) | Unreleased |
| `/design/{name}/export` | GET | A saved version (`?version=&variant=`) or one `part` of it as STL / STEP / 3MF (`format`); a part is laid flat for printing unless `as_modeled=true`; `all_parts=true` (3MF) gives every part laid flat side by side | Unreleased |
| `/design/{name}/fit` | GET | Fit between a saved version's parts (`?version=&variant=&min_clearance_mm=`), cached | Unreleased |
| `/export`, `/model/{name}/measure`, `/render/3d`, `/analyze/printability` | | + `part` for one part of a multi-part design (`/export` also `as_modeled`) | Unreleased |
| `/ui/` | GET | Studio web UI (only with `PARTSMITH_UI=1`) | Unreleased |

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
| `partsmith_export` | Export STL / STEP / 3MF | v0.2 |
| `partsmith_export_plate` | Several models on one print plate as one 3MF (side-by-side by default) | v0.4.0 |
| `partsmith_analyze_printability` | Watertight / manifold / min-dimension + **bed-fit** check | v0.2 (bed-fit v0.4.0) |
| `partsmith_check_fit` | Interference + clearance between two models | v0.4.0 |
| `partsmith_check_assembly` | Fit between the parts of one multi-part model, pair by pair | Unreleased |
| `partsmith_save_design` | Save a design version | v0.2.4 |
| `partsmith_load_design` | Load + execute a saved design | v0.2.4 |
| `partsmith_get_design` | Read a saved design's source (no execution) | v0.4.0 |
| `partsmith_list_designs` | List saved designs | v0.2.4 |
| `partsmith_delete_design` | Delete a design / version | v0.2.4 |
| `partsmith_list_versions` | List a design's versions | v0.2.7 |
| `partsmith_diff_designs` | Diff two versions (source + geometry deltas) | v0.2.7 |
| `partsmith_create_model` / `_modify_model` | + `message`, `save`, `variant_set`, `variant`; result carries `version` | Unreleased |
| `partsmith_list_versions` | + `history`: message, via, parent, variables read per version | Unreleased |
| `partsmith_list_vars` | A design's variable sets | Unreleased |
| `partsmith_set_vars` | Create / update a design's variable set; rebuilds when the latest version read a changed value | Unreleased |
| `partsmith_rebuild_design` | Latest source + current variables → next version | Unreleased |
| `partsmith_get_feedback` | Comment threads pinned on the model, with the face each points at | Unreleased |
| `partsmith_reply_to_comments` | Reply to threads; resolve or reopen them | Unreleased |
| prompt `work_on_comments` | Walks the agent through acting on open comments | Unreleased |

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
| `PARTSMITH_DESIGNS_DIR` | `{workspace}/designs` | Where saved designs, their variables and comments live (#51). |
| `PARTSMITH_AUTOSAVE` | `0` | `1`: every successful named build is kept as the next version (#51). Per-call `save` overrides it. |
| `PARTSMITH_UI` | `0` | `1`: serve the studio web UI at `/ui/` (#51). |

## Operational notes

- **Models are in-memory; designs are on disk.** Container restart
  wipes the model registry (LRU-capped at 32) but never the design
  store. Use `save_design` to persist anything you want to keep.
- **Cross-protocol state is shared** — REST and MCP wrap the same
  `CADEngine`.
- **Single uvicorn worker** — concurrent renders serialize, and the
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
    ghcr.io/jlay2026/partsmith:0.5.0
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
