# AGENTS.md

Briefing for coding agents working in this repo. Upstream is
[JLay2026/partsmith](https://github.com/JLay2026/partsmith); read
`CONTRIBUTING.md` (an issue before a PR) and the design principles in
`ROADMAP.md` (small over capable, REST + MCP parity) before proposing
changes there.

## Layout

- `src/server.py`: FastAPI REST routes; `src/mcp_transport.py`: the MCP
  tools (keep both in step: every MCP addition gets a REST route).
- `src/cad_engine.py`: runs build123d code (`build`, `execute_code`),
  one build at a time; `write_shape` writes STL/STEP/3MF.
- `src/assembly.py`: multi-part designs (`parts`, `as_part`, print
  orientation, motions, fit between parts, all parts side by side).
  Studio features don't check bed size; `export_plate` and `bed_fit` are
  upstream's and stay as they are.
  `ModelState.parts` is None for a single shape. Motion kinds are
  mirrored in `src/web/viewer.js` (`motionMatrix`): change both together.
- Studio (opt-in): `src/studio.py` (versions, meshes, exports of saved
  versions, feedback), `src/design_store.py`, `src/vars_store.py`,
  `src/comments_store.py`, `src/mesh.py` (browser mesh; bump
  `MESH_FORMAT` in studio.py when its payload changes).
- `src/web/`: the studio UI, no build step (Preact + three.js vendored
  in `src/web/vendor/vendor.js` by `scripts/vendor-web.sh`, licence texts
  in `THIRD_PARTY_LICENSES.txt`; `html.js` is our own template tag, so no
  Apache-licensed htm). Syntax-check JS as an ES module: copy to `.mjs`,
  then `node --check` (plain `node --check x.js` misses some errors).

## Tests

- Stdlib-only (what the lightweight CI job runs):
  `pytest tests/test_versioning.py tests/test_bed_fit.py tests/test_safe_paths.py tests/test_host_check.py tests/test_vars_store.py tests/test_comments_store.py tests/test_studio.py`
  (needs `pytest fastapi pydantic`).
- build123d tests (`test_assembly.py`, `test_helpers.py`, `test_section.py`,
  ...) need the CAD stack: run them in the image. The image has no pip;
  copy pure-Python pytest wheels in and use `PYTHONPATH`.
- Integration: `PARTSMITH_URL=http://127.0.0.1:8123 pytest tests/integration`
  against a running container.
- Lint: `ruff check src/ tests/ docs/`. `python3 docs/architecture.py`
  must leave `docs/*.svg` unchanged.

## Local dev server

Run the image with `src/` bind-mounted read-only, so Python changes need
only a container restart:

```sh
docker run -d --name partsmith-dev -p 127.0.0.1:8123:8123 \
  -e PARTSMITH_AUTOSAVE=1 -e PARTSMITH_UI=1 \
  -v "$PWD/src:/app/src:ro" -v "$PWD/.dev/workspace:/workspace" \
  -v "$PWD/.dev/renders:/renders" partsmith serve
```

The server answers only to the Host names in `PARTSMITH_ALLOWED_HOSTS`
(loopback names by default): reaching it by any other name gets 421, so
add that name with `-e PARTSMITH_ALLOWED_HOSTS=...`.

New paths go through `safe_paths.safe_join` and new name checks use
`fullmatch` (see 0.5.0 in CHANGELOG).

Keep `.dev/` out of git. UI changes need only a browser reload (a
hash-only navigation does not reload the page).
