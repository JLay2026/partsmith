# Changelog

All notable changes to [JLay2026/partsmith](https://github.com/JLay2026/partsmith).
Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
this project follows semver-ish conventions (see [`ROADMAP.md`](ROADMAP.md)).

## [Unreleased]

## [0.7.1] — 2026-12-28

Two wrong answers corrected: round parts called "not watertight", and
volumes up to 4% off on trimmed spline faces. No settings or dependency
changes.

### Fixed
- **Spheres, cones to a point and rounded boxes are no longer called "not
  watertight"** (#66). Where corners a hair apart became one vertex, they
  left triangles that are only a line, and the check read their edges as
  holes. Those triangles are dropped; volume and shape do not change. It
  also made `partsmith_review` draw such parts as open, with no orange in
  the cutaways. Exports were not affected.
- **Volume, area and center of mass are measured to 0.1%** (#66). The
  kernel's default sets no error limit, and on trimmed spline faces it was
  up to 4% off (465 cm³ for a 447 cm³ part), with no warning. Ordinary
  shapes give the same numbers as before. **Versions saved earlier keep the
  numbers they were saved with**, so a diff against one can show a change in
  volume that is only the correction.
- "Not watertight" says which it is: open edges (holes), or edges shared by
  more than two triangles, usually bodies that only touch.

## [0.7.0] — 2026-12-28

A part can be reviewed in one call, with a picture that shows what is really
there: 3D views with hidden surfaces removed, and cutaways. No dependency
changes. **3D renders look different and take longer**, up to about a second
each; see Changed.

### Added
- **`partsmith_review` and `POST /review`: one look at a part before
  printing it** (#14). Returns the printability numbers, the count of
  separate bodies and sealed cavities, the center of mass, a list of
  `issues`, and a contact sheet: six faces, iso, and iso cut open at mid X,
  Y and Z with solid material in orange. A part in more pieces than
  `bodies` (default 1) is an issue. Why: a union that didn't join, or a wall
  that came out thin, was found in the slicer or after printing.
- Over MCP the contact sheet is image content, not base64 text, so a client
  can show it to the model. As text, an 87 KB sheet is about 116,000
  characters, more than some clients accept in one result.

### Changed
- **3D renders show only what can be seen** (#14). `render_3d`, all four
  panes of `render_multiview` and the create/load previews come from a new
  depth-buffer renderer, `src/raster.py`, in NumPy: solid shading, hidden
  surfaces and lines removed, and lines only at sharp edges and outlines,
  not around every mesh triangle. Why: matplotlib sorts whole triangles by
  depth, so it drew some over nearer ones, and the triangle outlines hid
  the shape. Images are about a quarter of the size (154 KB to 42 KB on a
  268 mm hood) and take up to about a second instead of 0.2 s. No new
  dependency.
- 3D renders have the overall size in the caption and an X/Y/Z marker, in
  place of the axis box. They are orthographic, and always the full
  800 x 600 (`render_3d`) or 1200 x 900 (`render_multiview`). The front,
  right and top panes share one scale.

### Fixed
- **The W/H label on `render_2d` and `render_section` gives the size of the
  part** (#62). It gave the width and height of the plot, margins included,
  so a 50 x 20 mm part read 55 x 22. Why it matters: the label is there to
  catch a wrong size before printing. `render_drawing`, `measure_model` and
  exports were never affected.

## [0.6.0] — 2026-12-28

A build that hangs or runs out of memory no longer takes the server down,
failures say what to try next, and builds can be kept as versions. No
dependency changes. **Check two things before upgrading:** the new time
and memory limits, and the slightly coarser curves, both under Changed.

### Added
- **Every build can be a version** (#51). With `PARTSMITH_AUTOSAVE=1`, or
  `save=true` on one call, `create_model` / `modify_model` keep each
  successful build of a named model as the next version of that design. A
  build identical to the latest version saves nothing; the scratch name
  `default` is never saved. Off by default. Why: saving is a separate
  `save_design` step, so iterations an agent didn't save can't be stepped
  back through or diffed, and `vise_hanger_v2`…`_v8` is what happened
  instead.
- **Versions say where they came from** (#51): `message` (one line on what
  changed), `via` (`mcp` / `rest`) and `parent`, in the sidecar. Pass
  `history=true` to `partsmith_list_versions` or
  `GET /design/{name}/versions` to get them for every version; without it
  the answer is as before. `save_design` takes `message` too. Older
  sidecars load unchanged.
- `PARTSMITH_DESIGNS_DIR` moves the design store off the workspace, e.g.
  onto a backed-up folder. Default unchanged.
- **Failures say what to try next.** A failed or stopped build returns a
  `troubleshooting` block beside `error`: the kind of failure, the line and
  its source, the operation, how long it ran, the likely cause, an ordered
  `try` list, and whether the earlier model of that name is still loaded.
  Stopped renders, exports and checks return it too, over REST and MCP.
  Why: the caller is usually an agent, and its natural next step after a
  bare timeout is to send the same code again.
- `/health` and `partsmith_health` report the CAD worker: its state, how
  many jobs were stopped since the server started, and the last one.

### Fixed
- **A build that never returns no longer takes the server down.** All CAD
  work (builds, measuring, renders, exports, printability and fit checks)
  now runs in a worker process with a time limit
  (`PARTSMITH_OP_TIMEOUT_S`, default 45 s) and a memory limit
  (`PARTSMITH_WORKER_MEMORY_MB`, default 1536 MiB). Past either, the
  worker is stopped and replaced, the caller gets an error naming the line
  and the operation it was on, and the server answers throughout. Models
  the worker held are rebuilt from source when next used. Why: on
  2026-12-28 a `fillet` that never returned blocked every request until
  the container was restarted, and meshing a smooth loft used up the
  container's memory and killed the server.
- `exit()` in submitted code fails that build, instead of raising past the
  engine into the server.
- A 3MF of a labelled shape (`shape.label = "lid"`) had two `name`
  attributes on its object: build123d writes one from the label and
  `write_3mf` added another. A repeated attribute is invalid XML, which
  slicers can reject. The writer now keeps one, the model's name.
- Two saves of one design at the same moment could pick the same version
  number, and the second overwrote the first. `DesignStore` now saves and
  deletes one at a time, whoever calls it.

### Changed
- **Meshes use a tolerance in mm, the same for renders, printability, STL
  and 3MF.** No triangle lies further than `PARTSMITH_MESH_TOLERANCE_MM`
  (default 0.1) from the true surface. build123d's default is relative to
  each edge's length, so a part with many short edges got an extremely fine
  mesh: a smooth loft of 56 faces took 91 s, 1.8 GB and 1.8 million
  triangles, and its printability check ran out of memory. **Printed curves
  are slightly coarser than before:** a flat side falls up to 0.011 mm
  inside a 9 mm radius (was 0.003) and 0.049 mm inside a 125 mm one (was
  0.039). Set a smaller tolerance for tight fits. STEP is exact and
  unaffected.
- REST answers 504 when CAD work passes the time limit, 503 when earlier
  work had used it up, and 500 when it ran out of memory or crashed.
  `POST /model/create`, `/model/modify` and `/design/save` still answer
  200 with the failure in the body, as for any failed build.
- A build that needs more than 45 s, or more than 1536 MiB, now fails
  where it used to finish. Raise the two settings if you have such parts
  and your client waits long enough.
- MCP tools run in threads rather than on the event loop, so
  `partsmith_health` and the listing tools answer during a long build.
  CAD jobs still run one at a time.

## [0.5.0] — 2026-12-17

Host allow-list (breaking for proxied deployments, see below), name and
path hardening, plus documentation, artwork and one render colour. No
dependency changes.

### Security
- **Breaking: the server now answers only to allowed Host names.** New
  `PARTSMITH_ALLOWED_HOSTS` (comma-separated, no ports; `*.example.com`
  for subdomains; `*` to disable). Unset, it is `localhost`,
  `127.0.0.1`, `[::1]` and `partsmith`. Any other Host gets 421 on REST
  and `/mcp` alike, before a route runs. **If clients reach partsmith
  through a proxy that forwards its public hostname as Host, set the
  variable to include that hostname before upgrading.** Reason: with no
  authentication and no Host check, a port published on loopback (the
  shipped `docker-compose.yml`) could be reached from a web page by DNS
  rebinding, and `POST /model/create` executes code. The 0.2.2 change
  that disabled the MCP library's own check stays; one app-wide list in
  `src/host_check.py` replaces it and also covers REST, which never had
  a check.
- Model names are now validated in `CADEngine.execute_code`, the one
  place both surfaces reach. REST already enforced `NAME_PATTERN` in its
  schemas; MCP did not, so a model created over MCP with a name such as
  `../x` could make a later REST render write its PNG outside the
  renders directory. An invalid name now returns `success: false` with
  an error and registers nothing.
- Name checks use `fullmatch`. With `re.match`, `$` also matches before
  a trailing newline, so `"bracket\n"` passed the design-store and
  path-parameter checks.
- Every render, preview, export and design path is built by one helper,
  `safe_paths.safe_join` (`os.path.realpath` plus a prefix check). This
  replaces the separate `resolve()`/`relative_to()` guards and is a form
  CodeQL's path-injection query recognises.
- Execution errors return a traceback trimmed to the caller's own code
  (`line N, in <name>` plus the exception line). Server and library
  frames, and the file paths in them, are no longer returned. Error
  strings still start with `ExceptionType: message`.

### Changed
- New logo: a lowercase "p" built from an isometric part, replacing the
  anvil-and-cube icon, whose detail was lost below 64 px and whose two
  files used different palettes. `assets/icon.svg` and
  `assets/icon-flat.svg` keep their paths; `icon-light.svg`,
  `icon-flat-dark.svg` and `icon-mono.svg` are new. The README header
  shows the light or dark mark to match the reader's theme.
- Cross-section fill `#c98f6b` → `#e0702f` (`DEFAULT_SECTION_FILL`), so
  the cut face in `render_section` matches the logo's ember. Section PNGs
  change colour; geometry, outlines and response fields do not.
- README, ROADMAP and this file describe a generic deployment (Debian
  and Docker behind an authenticating proxy or MCP gateway) in place of
  one specific home setup; links to repositories that are not public are
  gone. README examples use 0.5.0.
- ROADMAP is current to 0.5.0. This release takes the 0.5.0 number, so
  the review-grade renderer (#14) moves to 0.6.0 and Bambu Connect to
  0.7+.
- `docs/ARCHITECTURE.md` describes the Host allow-list and the two new
  modules, `safe_paths.py` and `host_check.py`.
- README and `docs/ARCHITECTURE.md` show the request path as a diagram,
  light or dark to match the reader's theme, in place of a text sketch.
  `docs/architecture.py` generates both SVG files.

## [0.4.5] — 2026-11-15

Security rebuild. No server behavior or dependency changes.

### Changed
- **Rebuilt so the Debian security updates applied at build time pick up
  apt and libapt-pkg 3.0.4** (CVE-2026-109518, DSA-6607-1) **and zlib1g
  1:1.3.dfsg+really1.3.1-1+deb13u1** (CVE-2026-76844, CVE-2026-85091,
  DSA-6613-1). The 0.4.4 image, built 2026-11-04, carries the older
  packages, which fail the image gate partsmith is deployed behind
  (weekly scan, 2026-11-09). The base image digest and `constraints.txt` are unchanged.

### Known
- libxml2 CVE-2026-6653 (critical) still has no Debian fix (trixie
  vulnerable, checked 2026-11-15).

## [0.4.4] — 2026-11-04

Security release. The image moves to Python 3.12; no server behavior or
dependency changes.

### Changed
- **Base image: `python:3.11-slim-trixie` (3.11.17) →
  `python:3.12-slim-trixie` (3.12.16)**, pinned by index digest
  (`b18b261e…`, built 2026-10-28). 3.11.17 carries CVE-2026-115557
  (critical, CPython), which fails the deploy-side image gate (weekly
  scan, 2026-11-02). Moving to 3.12 rather than 3.11.18 puts partsmith on
  the same base as the servers it is deployed beside, so one digest and
  one set of CPython advisories cover them all; 3.11's security support
  also ends a year earlier (October 2027).
- **`constraints.txt` resolved for CPython 3.12.** The documented
  regenerate command, run for 3.12 without `--upgrade`, keeps all 100
  pins unchanged: every one has a cp312 (or pure-Python) wheel for linux
  x86_64. Only the header changes.
- `apt-get upgrade` stays and picks up any Debian fixes since 0.4.3,
  including libxml2 CVE-2026-6653 if Debian has shipped it.

### Verification
The locked set installed on CPython 3.12: all 66 unit tests (including
the build123d-dependent ones CI skips) pass with `DeprecationWarning` as
an error, and the full integration suite (31 tests, every render path
through MCP) passes against a server running on it.

### Known
- The lightweight CI job and the integration runner still host their
  test tools on Python 3.11; the image under test is 3.12.

## [0.4.3] — 2026-10-24

Security release and release-process hardening. No server behavior
changes.

### Changed
- **Pillow 12.2.0 → 13.0.0** and **certifi 2026.7.22 → 2026.10.23.**
  Pillow 12.2.0 carried 4 critical and 23 high advisories (JPEG and
  TIFF decoder overflows among them; all fixed in 13.0.0); certifi
  2026.7.22 carried GHSA-6q48-6c7w-9gw2. Pillow is on a live path: every
  render is encoded through matplotlib's Agg backend into it. The
  `threejs-materials` cap that held Pillow at 12.2.0 (see 0.4.1) is gone
  in 1.2.5. Pillow 13's removals (`Image._show`, `fromarray` mode changes
  that alter dtype, I-mode PNG clipping, `get_child_images` on `Image`)
  touch nothing partsmith or its render stack uses; all five render paths
  were run against it with deprecation warnings promoted to errors.
- **The whole locked set is refreshed** (`constraints.txt`, 33 packages),
  rather than the two advisories alone: fastapi 0.162.0 / starlette
  1.9.0 / pydantic 2.14.1, trimesh 5.2.0, the OCP wheels 8.0.1.1.0,
  python-dateutil 3.0.0. build123d 0.13.0, matplotlib 3.11.2, numpy
  2.4.6 and mcp 1.30.0 are unchanged. The header's regenerate command
  now says `--upgrade`; without it uv keeps every existing pin.
- **Base image pinned by index digest**
  (`python:3.11-slim-trixie@sha256:b7a9e5f6…`, 3.11.17, 2026-10-21) per
  the JLay2026 base-image policy. The official image rather than a Docker
  Hardened Image: the OCP wheel and matplotlib need Debian libraries and
  the hardened runtime has no package manager. `apt-get upgrade` stays
  and now picks up libexpat1 2.9.0-1~deb13u1 (five advisories on
  2.8.3-1~deb13u1).
- **Releases are signed and attested.** `release.yml` runs only on
  `v*.*.*` tags, refuses a tag that isn't on `main` or doesn't match
  `src/__init__.py` and `pyproject.toml`, runs CI and the container
  integration suite first, builds with the runner's own Docker, pushes
  `ghcr.io/jlay2026/partsmith:X.Y.Z`, signs it keyless with cosign
  (GitHub OIDC), attaches a signed SPDX SBOM attestation (syft 1.54.1)
  and verifies both before printing the `name:version@digest` pin.
  No more `latest`, `main` or `sha-` tags and no push-to-main builds.
  Consumers pin `X.Y.Z@digest` and verify against
  `release.yml@refs/tags/v*`; the README shows the command.
- **Every GitHub Action is pinned by commit SHA** across the three
  workflows; ruff comes from the shared JLay2026/.github hash-pinned
  tools lock; checkouts don't persist credentials; buildx and the GHA
  layer cache are gone (the image builds in under the timeout without
  them, and a cache is one more input to a signed artifact).
- README: no `latest` references; the 0.4.3 health response.

### Added
- `tests/integration/test_renders.py`: `render_3d` (four views),
  `render_2d` (four views, with and without dimensions) and
  `render_multiview` through MCP, each PNG decoded (IHDR size checked)
  and verified against its `sha256` / `size_bytes`. With the existing
  section and drawing tests every render path now runs in CI.
- `integration.yml` asserts the container's `/health` reports the
  packaged `__version__`.

### Known
- libxml2 CVE-2026-6653 (critical) still has no Debian fix.
- The lightweight CI job and the integration runner still `pip install`
  their test tools unpinned; a hash-pinned dev lock and the template's
  pip-audit / zizmor / gitleaks jobs are 0.5.0 work (#14).

## [0.4.2] — 2026-10-05

Security rebuild. No server behavior changes.

### Changed
- **The image applies Debian security updates at build time**
  (`apt-get upgrade` in the Dockerfile). The 0.4.1 image carried
  libpcre2 `10.46-1~deb13u2` (CVE-2026-103111, high) because the upstream
  `python:3.11-slim-trixie` image hadn't been rebuilt with the
  `deb13u3` fix. Builds now pick up such fixes without waiting for
  upstream; the Python dependency set stays locked by `constraints.txt`.

### Known
- libxml2 CVE-2026-6653 (critical) has no Debian fix yet.
- Pillow stays at 12.2.0 (see 0.4.1).

## [0.4.1] — 2026-10-04

Security rebuild. No server behavior changes.

### Changed
- **Base image: `python:3.11-slim-bookworm` → `python:3.11-slim-trixie`**
  (Debian 13). The bookworm base carried ten critical CVEs with no
  Debian fix (perl, glibc, sqlite, glib, libxml2) that fail the grype
  gate partsmith is deployed behind (2026-10-04 scan).
  `libglib2.0-0` is `libglib2.0-0t64` on trixie.
- **The image no longer ships pip, setuptools or wheel.** They are only
  needed to install, and they carried the `wheel` and setuptools-vendored
  `jaraco-context` advisories.

### Known
- Pillow stays at 12.2.0: build123d's `threejs-materials` dependency pins
  `pillow<12.3.0`. Bumped when upstream allows it.

### Removed from plan
- The cookbook (#4) is closed as no longer planned.

## [0.4.0] — 2026-10-03

Folds in the never-tagged 0.3.7 work (merged in #24) plus release
hardening (#28), then Theme 3 features (#25, #26). The cookbook (#4)
moves to 0.4.1: it adds examples only and changes no server behavior,
so it doesn't hold the deploy. The keystone helper (#27) was dropped
for lack of a second real use.

### Added
- **Multi-part plate export** (#26) — `partsmith_export_plate` (MCP) +
  `POST /export/plate` (REST), in new `src/plate_export.py`. Writes
  1–16 loaded models as one standard 3MF, one named object per model;
  Bambu Studio, OrcaSlicer and PrusaSlicer import them as separate
  objects on one plate. Default `layout="arrange"` drops each part to
  the bed and lays them out side by side in the given order (`gap_mm`,
  default 5), wrapping rows and centering on the bed; parts are never
  rotated. `layout="as_modeled"` keeps modeled positions as one rigid
  group and is rejected if any two parts overlap (mating parts are
  usually modeled in assembly positions, where they can't print).
  Anything that doesn't fit the bed (`PARTSMITH_BED_MM` or `bed_mm`) is
  an error that says to split across plates or rotate the part.
  Deliberately no slicer-vendor project settings and no filament hints
  (decided on #26).
- **Assembly fit check** (#25) — `partsmith_check_fit` (MCP) +
  `POST /analyze/fit` (REST), in new `src/fit_check.py`. Reports
  whether two models overlap (volume + the region where they do),
  the minimum gap and the closest-point pair, and `ok` against a
  required `min_clearance_mm` (default 0.2). Parts are compared in
  their modeled coordinates (mating parts designed in a shared
  assembly frame need nothing else); `offset_b` translates a part
  modeled at the origin into place. Uses the B-rep kernel already in
  the image — no new dependency; ~0.06 s on a 131-face part.
- **`partsmith_get_design`** — read a saved design's source and
  metadata without executing it. Closes a REST/MCP parity gap:
  REST has had `GET /design/{name}` since v0.2.4.
- **Build-volume fit check** (`src/bed_fit.py`, wired into
  `printability.analyze`). `analyze_printability` (MCP + REST) now
  returns a `bed_fit` block: `bed_mm`, `fits_as_oriented`,
  `fits_any_orientation` (90° axis permutations), `best_orientation`,
  `overage_mm`. A part that fits in no orientation is an `issues` entry
  and `printable` is `False`; a part that only fits rotated gets an
  advisory `bed_fit.note` and stays printable. Bed comes from new env
  `PARTSMITH_BED_MM` (default `256,256,256`, Bambu X1C) or a per-call
  `bed_mm` override. Non-positive `bed_mm` values are rejected (MCP
  error, REST 422) instead of silently failing every part.
- **Versioned-name warning on design save — REST and MCP.** Saving a
  name like `bracket_v4` / `bracket-v4_1` still succeeds but returns a
  `warning` naming the base (`bracket`) and, if it exists, its versions.
  One shared helper (`design_store.versioned_name_warning`) feeds both
  `partsmith_save_design` and `POST /design/save`, so the surfaces
  can't drift.
- **`constraints.txt`** — locked, tested dependency set for the image
  (CPython 3.11, linux x86_64). The Dockerfile installs with
  `pip install -c constraints.txt .`, so builds are reproducible and
  dependency upgrades are deliberate. Regeneration command is in the
  file header.
- Tests: `tests/test_fit_check.py` (overlap, contact, gap, Ø4.8 peg in
  Ø5.2 socket = 0.2 mm, `offset_b`), fit-check and `get_design`
  integration tests (MCP + REST), `tests/test_bed_fit.py` (stdlib, in
  the lightweight CI job),
  `test_versioned_name_base` + `test_versioned_name_warning` in
  `test_versioning.py`, bed-fit and versioned-name integration tests in
  `test_mcp_tools.py`, and new `tests/integration/test_rest_parity.py`
  (REST warning + REST `bed_mm` validation).

### Fixed
- **`format="3mf"` exports were STL.** Since v0.1 the 3MF branch of
  export silently wrote STL bytes under a `.3mf` name. It now writes a
  real 3MF (build123d `Mesher`), with the model name on the object.
- **Fit check missed a part fully inside another** (#25). The distance
  solver reports the gap between the two boundaries in that case, so
  the overlap boolean never ran and `check_fit` said "no
  interference". The boolean now also runs whenever the bounding boxes
  overlap. Found while building the plate export's overlap check.
- **Fresh image builds failed on mcp 2.x.** `pyproject.toml` allowed
  `mcp>=1.0.0`; mcp 2.x renamed `FastMCP` to `MCPServer`, so any image
  built after its release crashed on import. Pinned `mcp>=1.0.0,<2`;
  a deliberate 2.x migration is on the ROADMAP backlog. Deployed
  images built before the 2.x release were unaffected.

### Changed
- `partsmith_create_model` / `partsmith_save_design` docstrings tell the
  calling agent to use one stable name per part and let
  `version="auto"` number iterations.
- README: tool count/version drift fixed (21 tools),
  `partsmith_render_drawing` + `POST /render/drawing` added to the
  tables, "wall-thickness check" reworded (the check compares the
  smallest *bounding-box* dimension, not local wall thickness),
  `PARTSMITH_BED_MM` and `constraints.txt` documented, Testing section
  matches the current CI jobs.
- ROADMAP re-sequenced from real usage (see file).

### Why
`vise_hanger_v4` was authored at 260 mm, exported, and rejected by the
slicer for the 256 mm bed; `v4_1` exists solely to fix that.

Every July iteration series was saved as a new design *name* at
version 1 (`vise_hanger_v2` … `vise_hanger_v8`), so versioning and
`diff_designs` never ran against a real loop. (The September sw2
project used same-name versioning correctly; the warning is cheap
insurance.) Warn-not-reject: same-name might occasionally be
intentional.

The mcp 2.x break showed that unbounded dependencies make `:latest`
unreproducible; the lock file closes that class of failure.

Three projects now have parts that must mate (sw2 tray + wing + bar,
mms_mount_v6 + retainer, rug_hanger L/C/R). Until now each part could
only be checked alone, so a hole that missed its boss was found after
printing both.

### Verification
Locked set installed on CPython 3.11: 66 unit tests (including the
build123d-dependent ones CI skips) and the full integration suite
against a live server pass.

---

## [0.3.6] — 2026-06-12

### Changed
- **`create_model` / `modify_model` / `load_design` preview is now
  opt-in** (`src/mcp_transport.py` `_do_create`). New `include_preview`
  parameter, **default `False`**. Previously every create/modify/load
  unconditionally embedded a full 800×600 iso PNG as inline base64
  (~75–150 KB → ~25 K+ tokens), which overflowed the calling client's
  response token budget on every call. Default responses are now just
  `success` + `geometry` + `stdout` (tiny).
- **When requested, the preview is downscaled + capped.** Rendered at
  384×288 and gated behind `PARTSMITH_PREVIEW_INLINE_MAX` (default
  48 KB); if it still exceeds the cap the bytes are dropped and a
  `preview_note` points the caller at `partsmith_render_3d`. Inline
  previews now carry `preview_size_bytes` + `preview_sha256` for parity
  with the v0.3.5 file-delivery contract.

### Added
- **`tests/integration/test_mcp_tools.py::test_create_model_preview_optional`**
  — asserts a default create carries no `preview_data_b64`, and that
  `include_preview=True` yields either a capped, sha-verifiable inline
  preview or a `preview_note` (never an unbounded raw embed). The
  existing round-trip test now asserts the default-no-preview contract.

### Migration note
This changes the default MCP create/modify/load response shape:
`preview_data_b64` no longer appears unless `include_preview=True`.
Callers that relied on the auto-preview should either pass
`include_preview=True` or call `partsmith_render_3d` explicitly. REST
`create_model` is unchanged (HTTP clients aren't subject to the chat
token cap).

### Why
The auto-preview was the last unbounded inline payload after #18 made
exports verifiable. It provided little value (most creates are followed
by `measure` or an explicit render) at the cost of overflowing every
create response. Default-off makes `create_model` lightweight and
predictable. Per ROADMAP Theme 4 (validated quality).

Resolves [#20](https://github.com/JLay2026/partsmith/issues/20).

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.3.5] — 2026-06-12

### Added
- **Integrity metadata on every MCP file response** (`src/mcp_transport.py`
  `_file_response`). Every export/render now returns `sha256` and
  `size_bytes`, so the calling client can verify the bytes it writes to
  disk (`len == size_bytes` and `sha256` match). This converts a silent
  truncation — e.g. a shell-heredoc write that got cut off mid-paste —
  into a caught, retryable error. stdlib `hashlib`, no new dependency.
- **`url_path` advertised for all workspace-servable exports** (stl/step/3mf),
  not just files over the 8 MiB inline cap. `engine.export()` already
  persists to the workspace and `GET /workspace/{filename}` already
  serves it; this just surfaces the transcription-free fetch path on
  every export. Render PNGs are not workspace-persisted, so they
  correctly **omit** `url_path` and stay inline.
- **`integrity_note` on inline payloads + a rewritten `partsmith_export`
  docstring** instructing the caller: decode → write bytes → verify;
  materialize with a real binary write (`base64 -d` / `open(p,'wb')`);
  **never** paste base64 through a shell heredoc/echo (truncates
  silently); on mismatch, re-call rather than keep a partial file.
- **`tests/integration/test_mcp_tools.py::test_export_integrity_metadata`**
  — asserts the returned `sha256`/`size_bytes` actually match the decoded
  bytes and that an stl export advertises the correct `url_path`. The
  section test now also asserts render PNGs carry **no** `url_path`.

### Design notes
- **Server makes corruption *detectable*; it can't make the client's
  write correct.** The fix is a verifiable contract (sha + size) plus a
  fetch fallback, not an attempt to control how the client materializes
  bytes. Highest-leverage, smallest change.
- **Scope held tight.** An `inline: bool` flag, a metadata-only export
  variant, and extending fetchable artifacts to renders (which would
  need the renders dir served + PNG added to the workspace allow-list,
  relevant to the heavy-inline-preview token-cap issue) are all
  deferred until the inline path proves insufficient — per "earn the
  feature with real demand."

### Why
Triggered by a real incident: a ~2.3 KB lid STL exported fine
server-side but the client wrote the inline base64 via a shell heredoc
that truncated, leaving a missing/corrupt file with no error surfaced.
partsmith now ships the metadata to catch exactly that. Per ROADMAP
Theme 4 (validated quality).

Resolves [#18](https://github.com/JLay2026/partsmith/issues/18).

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.3.4] — 2026-06-11

### Added
- **Dimensioned engineering drawings** (`src/renderer.py`
  `render_drawing()`). A new render that draws proper overall
  **width + height dimension lines** — extension lines, double-headed
  arrows, and the measured value centered on each — plus a **title
  block** (part name, view, units, scale, date). Answers "is this
  bracket actually 50 mm wide?" from the render, before slicing.
- **`POST /render/drawing`** REST endpoint + **`partsmith_render_drawing`**
  MCP tool (`name`, `view`, `part_name`). The existing `render_2d`
  plain W/H text overlay is unchanged — this is a separate, richer tool.
- **`tests/integration/test_mcp_tools.py::test_render_drawing_via_mcp`**
  — drives the new tool end-to-end against the real container and
  asserts a valid PNG. Tool-surface check in `test_mcp_handshake.py`
  extended to require `partsmith_render_drawing`.

### Design notes
- **New tool, not a mode flag.** Per the issue's lean, drawings are a
  dedicated `render_drawing` rather than a `with_dimensions="engineering"`
  mode on `render_2d`, so the simple overlay stays available and the
  two concerns don't entangle.
- **Overall dims only in v0.3.4.** Feature callouts (hole diameters,
  center-to-center spacing) are deferred: reliable circle detection
  from a *triangulated mesh* is the risky part, and per "earn the
  feature with real demand" it waits until a real design needs it.
  Overall W/H covers the 90% "did I get the size right" check.
- **Dimension drawing is pure 2D matplotlib** operating on the
  projected bbox extents (`_draw_overall_dimensions`), so it's
  view-agnostic and was unit-validated against synthetic geometry
  before wiring to the CAD stack. No new dependency.

### Why
Sprint A / Theme 2 (output fidelity). Cross-sections (v0.2.6/v0.3.3)
let you see *inside* a part; dimensioned drawings let you verify its
*size*. Together they close the "looks right but is it right" gap
before a print is committed.

Resolves [#12](https://github.com/JLay2026/partsmith/issues/12).

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.3.3] — 2026-06-11

### Added
- **Filled cross-sections** (`src/renderer.py`). `render_section()` now
  shades the cut material (translucent fill) under the section outline
  so solid vs. void reads at a glance — the whole point of looking at a
  section. Drawn from the slice's discrete closed loops, projected to
  the same 2D frame as the outline. Holes (e.g. a tube bore) are marked
  by their outline and read as lighter regions.
- **Topology-complexity deltas in `partsmith_diff_designs`** /
  `GET /design/{name}/diff` (`src/design_store.py`). The diff now
  reports `face_count_delta`, `edge_count_delta`, and
  `vertex_count_delta` alongside the existing volume / surface-area /
  bbox deltas. A positive `face_count_delta` means v2 is structurally
  more complex than v1 (added bosses, holes, fillets…).
- **Topology counts in the geometry snapshot** (`src/cad_engine.py`).
  `ModelState.to_summary()` now includes `face_count` / `edge_count` /
  `vertex_count`, so every saved design version persists them and the
  diff above has data to work with. Also enriches `/model/list` and
  create/modify responses.
- **`tests/test_versioning.py`** — 2 new pure-stdlib tests:
  `test_diff_topology_deltas` (counts subtract correctly) and
  `test_diff_topology_deltas_missing` (None-safe when a pre-v0.3.3
  version lacks counts). Existing missing-geometry test extended to
  assert the new fields are None-safe too.

### Design notes
- **B-rep counts, not mesh triangles.** Issue #13 framed this as a
  "triangle-count delta", but mesh triangle counts depend on
  tessellation tolerance — the same design would diff non-reproducibly.
  B-rep `shape.faces()/edges()/vertices()` counts are deterministic and
  a truer signal of "did the part get more complex", so that's what
  ships. They're also free (already computed by `measure()`).
- **Single source of truth for the snapshot.** The counts are added in
  `to_summary()` rather than duplicated across the REST and MCP save
  handlers, so both protocols inherit them with no per-handler code.
- **Fill is best-effort.** Any failure in the fill path is caught and
  the render degrades to the v0.2.6 outline-only behavior rather than
  erroring. The outline is always truth; the fill is a visual aid.

### Why
Sprint A / Theme 2 (output fidelity). A section you can't tell solid
from void in is only half a section; a diff that says "the source
changed" without "and it got 3 faces more complex" makes the reviewer
do the geometry math in their head. Both close that gap.

Resolves [#13](https://github.com/JLay2026/partsmith/issues/13).

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.3.2] — 2026-06-11

### Added
- **`tests/integration/test_mcp_tools.py`** — full MCP tool-call
  round-trip (the deferred half of #5):
  - `test_create_model_then_export_roundtrip` — initialize → call
    `partsmith_create_model` with a 20 mm cube → assert
    `success` + geometry (8000 mm³, 20×20×20 bbox) + a real PNG in
    `preview_data_b64` → call `partsmith_export` (STL) → assert the
    returned base64 decodes to valid STL bytes.
  - `test_render_section_via_mcp` — proves the v0.2.6 cross-section
    tool executes against the real trimesh stack in the container and
    returns an inline PNG.
  - `_tool_result_dict()` helper parses the FastMCP tools/call response
    defensively (`structuredContent` or `content[0].text` JSON) so the
    tests aren't coupled to one FastMCP wrapping.
- **`tests/integration/test_caddy_compat.py`** — reverse-proxy header
  compatibility (the other deferred half of #5):
  - `test_forwarded_headers_accepted` — `/health` with
    `X-Forwarded-Proto/-For/-Host` returns 200 (proves
    `--forwarded-allow-ips` parses rather than rejects the headers).
  - `test_redirect_preserves_https_scheme` — GET `/mcp` (no trailing
    slash) under `X-Forwarded-Proto: https` must redirect to an
    `https://` Location, directly guarding the v0.2.1 scheme-downgrade
    regression. Skips (rather than false-fails) if the build doesn't
    redirect that path or emits a relative Location — the regression
    only manifests as an absolute `http://` Location.

### Completes
Issue [#5](https://github.com/JLay2026/partsmith/issues/5) is now fully
delivered: all four originally-scoped integration test files exist
(`test_health`, `test_mcp_handshake` in v0.3.1; `test_mcp_tools`,
`test_caddy_compat` here). The integration workflow now exercises the
transport, the tool inventory, real tool execution, and proxy-header
handling on every PR.

### Why
v0.3.1 shipped the CI framework + transport/inventory tests but
deferred the two heavier tests to keep that ship tight. Completing the
suite now means real tool execution + proxy-header handling are both
under regression guard before Theme 2 (output fidelity) work begins.

Per ROADMAP Theme 4 ("Validated quality").

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.3.1] — 2026-06-10

### Added
- **`pytest` job in `.github/workflows/ci.yml`.** Runs lightweight
  tests (`tests/test_versioning.py`) on every PR + push to main.
  Installs only `pytest + fastapi + pydantic` (~10 sec); tests that
  need build123d / trimesh / matplotlib run against the real container
  via the integration workflow instead.
- **`.github/workflows/integration.yml`.** New separate workflow that
  builds the partsmith image, starts the container on 127.0.0.1:8123,
  waits for `/health`, and runs `tests/integration/` with
  `PARTSMITH_URL` set.
- **`tests/integration/`** suite (scaffold + 3 tests): `conftest.py`
  (`partsmith_url` fixture; skips if unset), `test_health.py`,
  `test_mcp_handshake.py` (initialize + tool inventory).
- **`requests>=2.28.0`** dev dependency for the integration HTTP client.

### Why
v0.2.x shipped four deploy bugs (lifespan, double-prefix path, scheme
downgrade, DNS rebinding) that a container-based integration test would
have caught in 5 minutes. This is the boring defensive layer that
protects every future feature ship. Per ROADMAP Theme 4.

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.2.7] — 2026-06-10

### Added
- **Versioned designs.** Each design is now a directory of versions
  (`{workspace}/designs/{name}/v1.py + v1.json`, `v2.py + v2.json`, ...)
  instead of a single overwrite-in-place pair.
- **`partsmith_list_versions(name)`** MCP tool + `GET /design/{name}/versions`
- **`partsmith_diff_designs(name, v1, v2)`** MCP tool + `GET /design/{name}/diff`
  — returns source diff + volume/surface-area/bbox deltas
- **`version` parameter** on existing save/load/delete tools/endpoints
- **`tests/test_versioning.py`** — 15 end-to-end tests
- Backward-compatible with v0.2.4-v0.2.6 flat layout (auto-migrates
  on first save)

Resolves [#3](https://github.com/JLay2026/partsmith/issues/3).

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.2.6] — 2026-06-10

### Added
- **`src/renderer.py:render_section()`** — 2D cross-section through a
  build123d Shape on the XY/XZ/YZ planes.
- **`POST /render/section`** REST endpoint + **`partsmith_render_section`**
  MCP tool.

Resolves [#8](https://github.com/JLay2026/partsmith/issues/8).

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.2.5] — 2026-06-10

### Added
- **`src/partsmith_helpers.py`** — 7 reusable build123d patterns
  (through_hole, screw_hole, hex_hole, slot, chamfer_edges,
  fillet_top_edges, screw_pattern) auto-injected into the build123d
  execution namespace.

Resolves [#1](https://github.com/JLay2026/partsmith/issues/1).

### Commit
See [`HEAD`](https://github.com/JLay2026/partsmith/commits/main).

---

## [0.2.4] — 2026-06-09

### Added
- **Persistent design store** (`src/design_store.py`). Flat layout:
  `{workspace}/designs/{name}.py + {name}.json`. Survives container
  restart.
- **4 new MCP tools:** `partsmith_save_design`, `partsmith_load_design`,
  `partsmith_list_designs`, `partsmith_delete_design`.
- **5 new REST endpoints** under `/design/...`.

Resolves [#2](https://github.com/JLay2026/partsmith/issues/2).

---

## [0.2.3] — 2026-06-09

### Changed
- **MCP transport switched to stateless + json_response mode.** Fixes
  the 2-17 min hang in Cowork's managed MCP UI caused by FastMCP's
  default stateful long-poll mode.

### Commit
[`0a2c238`](https://github.com/JLay2026/partsmith/commit/0a2c23813a94fa8e0caf8c0f8965305711429781)

---

## [0.2.2] — 2026-06-09

### Fixed
- **DNS rebinding protection disabled on the /mcp transport.**

### Commit
[`07883e7`](https://github.com/JLay2026/partsmith/commit/07883e7e3f94bde2f4e0eb316888782b9f1b9ad2)

---

## [0.2.1] — 2026-06-09

### Fixed
- **MCP lifespan integration** — FastMCP session manager wired into
  FastAPI lifespan; clean `/mcp/` URL via streamable_http_path="/";
  uvicorn `--proxy-headers` for behind-Caddy scheme handling.

### Commit
[`0f6a57f`](https://github.com/JLay2026/partsmith/commit/0f6a57f6e08ee99a3a94201d9c237bd6072c571d)

---

## [0.2.0] — 2026-06-09

### Added
- **FastMCP Streamable-HTTP transport at `/mcp`.** Ten tools prefixed
  `partsmith_*`. Shares the same in-process `CADEngine` as REST.
- **`GET /workspace/{filename}`** for MCP large-file URL pointer fallback.

### Removed
- **`cad-agent-shim`** — deprecated, archived 2026-06-09.

### Commit
[`6fad5db`](https://github.com/JLay2026/partsmith/commit/6fad5dbb181642175962d24295eec80c8eb7d12d)

---

## [0.1.3] — 2026-06-08

### Fixed
- **All disk-write paths catch `OSError` and surface meaningful 500s.**

### Commit
[`83a4a65`](https://github.com/JLay2026/partsmith/commit/83a4a65d11712d60de34b391031cb6c45cc2e6a3)

---

## [0.1.2] — 2026-06-08

### Fixed
- **Docker container port-publishing routing.** Removed `internal: true`
  from the compose network.

---

## [0.1.1] — 2026-06-08

### Added
- Per-face Lambertian shading in the 3D renderer.

---

## [0.1.0] — 2026-06-08

### Added
- Initial release. FastAPI server, build123d wrapper, matplotlib
  renderer, printability check, MIT license, perimeter security model.

### Why partsmith exists
Replaces the abandoned `Svetlana-DAO-LLC/cad-agent` which shipped a
literal `SyntaxError` in its main file four months prior and nobody
noticed. ~500 LOC clean-room rewrite.
