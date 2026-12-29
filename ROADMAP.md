# partsmith roadmap

Strategic direction for [JLay2026/partsmith](https://github.com/JLay2026/partsmith).
For past releases see [`CHANGELOG.md`](CHANGELOG.md). For tactical work in
flight see [the issues tracker](https://github.com/JLay2026/partsmith/issues).

**Last updated:** 2026-12-28 (current to v0.7.1. From v0.4.1 to v0.4.5
every release was a security rebuild or release-process hardening:
0.4.1 Debian 13 base, 0.4.2 Debian updates at build, 0.4.3 Pillow 13,
base by digest and signed releases, 0.4.4 Python 3.12, 0.4.5 apt and
zlib fixes. v0.5.0 is the first since v0.4.0 to change server behavior:
a Host allow-list, on by default, and stricter name and path checks.
v0.6.0 took the number planned for the renderer: a hung build had stopped
the whole server, and #57 was ready. v0.7.0 is that renderer.
Real usage
Jun–Sep (rug_hanger, vise_hanger v2–v8, mms_mount v3–v6, sw2 rack
tray/wing/bar) showed what hurts: bed fit, the Bambu 3MF handoff, and
**multi-part designs that must mate**. Theme 3 stayed ahead of #14;
pre-slice time/material/overhang analysis stays in backlog.)

---

## Status at a glance

| Theme | State |
|---|---|
| Theme 1 — Author ergonomics | ✅ Complete (#1, #2, #3 shipped; #4 cookbook closed, not planned) |
| Theme 2 — Output fidelity      | 🟡 Core shipped (cross-section v0.2.6 + fill/deltas v0.3.3 + drawings v0.3.4 + renderer and review v0.7.0); the rest of #14 waits for real use |
| Theme 3 — Print workflow       | 🟡 Core shipped (bed-fit, assembly fit check, multi-part plate 3MF in v0.4.0); pre-slice analysis in backlog, Bambu Connect v0.8+ |
| Theme 4 — Validated quality | ✅ Complete (#5 integration suite v0.3.1+v0.3.2; #18 verifiable delivery v0.3.5; #20 opt-in preview v0.3.6; locked deps + REST parity tests v0.4.0; every render path in CI v0.4.3) |
| Theme 5 — Distribution | ✅ Signed, SBOM-attested image on every tag (v0.4.3); standalone desktop install under discussion (#38) |

---

## Design principles (preserved across the roadmap)

- **Small over capable.** Every feature has to justify its line count.
  The whole server is about 4,000 lines and we'd like to keep it small
  enough that a new contributor can read it in an afternoon.
- **Perimeter is the security boundary.** No in-app auth, no sandboxing
  theatre, no multi-tenant. See [`SECURITY.md`](SECURITY.md).
- **REST + MCP parity.** What works on one works on the other; both
  layers share the same in-process `CADEngine` instance so state is
  consistent across protocols.
- **Deployment is part of the product.** Bugs that only appear behind
  a real reverse proxy with a real client (see CHANGELOG v0.2.x) are
  bugs we own. The v0.3.1 integration suite now catches them in CI.
- **Audit the design store before planning.** The Sept 2026 re-sequence
  came from `partsmith_list_designs` on a live server, not from the
  issue tracker. It also revealed that every July iteration was saved
  as a new name (`vise_hanger_v2`…`_v8`) so `diff_designs` never ran —
  a tool-description problem, fixed in v0.4.0.
- **Builds are reproducible.** The image installs from a locked
  `constraints.txt`; dependency upgrades are a deliberate, tested
  change, never a side effect of rebuilding `:latest` (lesson from the
  Sept 2026 mcp 2.x break).
- **Releases are verifiable.** Every tag publishes an image signed by
  the release workflow, with an SBOM attestation; consumers pin a
  version and digest (v0.4.3).
- **Earn the feature with real demand.** New patterns (helpers,
  cookbook entries) get added when a real design has demanded them
  twice, not on speculation. See the cookbook (#4, closed 2026-10-04 as
  not planned) and the drawing feature-callout deferral (v0.3.4).

---

## Theme 1 — Author ergonomics (biggest impact on your time) ✅

You'll spend 80% of partsmith time writing build123d code. Anything
that compresses repeated patterns has outsized payoff. **This theme is
complete** — the three shipped items cover the core
blank-page + iteration pain. The cookbook (#4) was closed as not planned
on 2026-10-04.

| Issue | Item | Status |
|---|---|---|
| [#1](https://github.com/JLay2026/partsmith/issues/1) | `partsmith_helpers` library (through_hole, screw_hole, hex_hole, slot, chamfer_edges, fillet_top_edges, screw_pattern) | ✅ Shipped v0.2.5 |
| [#2](https://github.com/JLay2026/partsmith/issues/2) | Persistent design store — save/load build123d source to disk; survives container restart | ✅ Shipped v0.2.4 |
| [#3](https://github.com/JLay2026/partsmith/issues/3) | Versioned designs + `partsmith_diff_designs(name, v1, v2)` | ✅ Shipped v0.2.7 |
| [#4](https://github.com/JLay2026/partsmith/issues/4) | Cookbook — `examples/` dir with starter designs | ⛔ Closed 2026-10-04 — no longer planned |
| [#27](https://github.com/JLay2026/partsmith/issues/27) | `keystone_slot(...)` helper (keyhole/keystone hanging slot) | ❌ Dropped 2026-09-28 — one real use (vise_hanger v6–v8); mms_mount uses plain countersunk holes. Reopen on a second use |

---

## Theme 2 — Output fidelity (compresses review cycles) 🟡

Current iso-view renders are "good enough to confirm not garbage" but
you can't tell from them whether wall thickness, screw hole position,
or fillet radius is right. Better outputs → fewer print failures.
**Cross-sections (v0.2.6), section fill + topology diffs (v0.3.3), and
dimensioned drawings (v0.3.4) have all shipped.** The renderer (#14) was
replaced without a new dependency.

| Issue | Item | What it gives you | Effort | Status |
|---|---|---|---|---|
| [#8](https://github.com/JLay2026/partsmith/issues/8) | Cross-sections — `partsmith_render_section(name, plane, at)` | See internal cavities, wall thickness, snap-fit clearances | M | ✅ Shipped v0.2.6 |
| [#13](https://github.com/JLay2026/partsmith/issues/13) | Cross-section fill + topology-complexity deltas | Solid material reads at a glance; richer version diffs | S-M | ✅ Shipped v0.3.3 |
| [#12](https://github.com/JLay2026/partsmith/issues/12) | Dimensioned 2D engineering drawings — `partsmith_render_drawing(name, view)` | Visual confirmation the bracket is 50 mm wide BEFORE printing | M | ✅ Shipped v0.3.4 |
| [#14](https://github.com/JLay2026/partsmith/issues/14) | Review-grade renderer: depth-buffer 3D views, and `partsmith_review` (metrics, issues, contact sheet with cutaways) | Review a part inline without a slicer round-trip | M | 🟡 Core shipped v0.7.0; overhangs, local wall thickness and before/after wait for real use |
| — | Drawing feature callouts (hole Ø, c-to-c spacing) | Per-feature dims, not just overall W/H | M | ⬜ Deferred from v0.3.4 (needs reliable mesh circle detection; earn with real demand) |
| — | Multi-color preview — indicate AMS slot per face/body | Once you're using all 4 AMS slots for a part | L | ⬜ No issue yet |

**Target release:** Theme 2 substantially done at v0.3.4. File issues
when starting feature callouts.

---

## Theme 3 — Print workflow integration (closes the loop to the printer) 🟡

partsmith's job ends at the STL. Shrink the gap between "STL exists"
and "the printer is printing it." **Re-scoped 2026-09-07 from the July
prints:** the two things that actually cost iterations were bed size
(vise_hanger v4 → v4.1 existed only to shrink 260 → 250 mm) and the
Bambu Studio handoff. Time/material/overhang estimates did not.
**Added 2026-09-28:** three projects now have parts that must mate
(mms_mount_v6 + retainer, rug_hanger L/C/R, sw2 tray + wing + bar with
M3 holes that must land on heat-set bosses), so checking fit *between*
parts and exporting several bodies per plate are earned.

| Item | What it gives you | Effort | Status |
| --- | --- | --- | --- |
| Build-volume fit check (`PARTSMITH_BED_MM`, per-call `bed_mm`) | Catch "doesn't fit the bed" at v2, not at the slicer | S | ✅ Shipped v0.4.0 |
| [#25](https://github.com/JLay2026/partsmith/issues/25) Assembly clearance / interference check between two models | Catch "the M3 hole misses the boss" before printing both parts | M | ✅ Shipped v0.4.0 |
| [#26](https://github.com/JLay2026/partsmith/issues/26) 3MF with Bambu metadata — multiple bodies per plate, filament/AMS slot per body | One fewer click in Bambu Studio per part; whole assemblies on one plate | M | ✅ Shipped v0.4.0 — plain multi-part 3MF, arrange default + `as_modeled`; vendor settings and filament hints dropped |
| Pre-slicing analysis — print time, material, overhang map, COM tipping risk | Catch "needs supports" before you slice | L | ⬜ Backlog — no demand observed |
| Optional: Bambu Connect / MQTT integration | Skip Bambu Studio for repeat prints | XL (out-of-tree candidate) | ⬜ v0.8+ / out-of-tree |

**Target release:** v0.4.0 (bed-fit + clearance check + plate 3MF,
shipped); Bambu Connect deferred to v0.8+ or out-of-tree plugin.

---

## Theme 4 — Validated quality (prevents the next 5-hour debug) ✅

The four v0.2.x deploy bugs (see CHANGELOG) would have been caught by
integration tests against a containerized partsmith. **The full suite
now exists** (v0.3.1 framework + v0.3.2 completion) and runs on every PR.
**v0.3.5** added a verifiable file-delivery contract after a real
silent-truncation incident; **v0.3.6** made the create preview opt-in +
capped, killing the last unbounded inline payload.

| Issue | Item | Status |
|---|---|---|
| [#5](https://github.com/JLay2026/partsmith/issues/5) | pytest integration suite + GitHub Actions CI | ✅ Complete — framework v0.3.1, full suite v0.3.2 |
| [#18](https://github.com/JLay2026/partsmith/issues/18) | Robust artifact delivery — sha256 + size_bytes + url_path fallback on file responses | ✅ Shipped v0.3.5 |
| [#20](https://github.com/JLay2026/partsmith/issues/20) | Opt-in, capped create/modify/load preview (no more unbounded auto-PNG) | ✅ Shipped v0.3.6 |

**Shipped:**
- `ci.yml` lightweight pytest job (ruff + `tests/test_versioning.py` + `tests/test_bed_fit.py` on every PR, ~30s)
- `integration.yml` — builds the container, starts it, runs `tests/integration/` against `/health` + `/mcp/`
- Integration files: `test_health`, `test_mcp_handshake` (v0.3.1);
  `test_mcp_tools` (create→export→section→drawing round-trips + export
  integrity metadata + preview opt-in), `test_caddy_compat`
  (X-Forwarded-Proto scheme check) (v0.3.2+)
- v0.3.5: every MCP file response carries `sha256` + `size_bytes`
  (catches silent truncation on the client write) and exports advertise
  a fetchable `url_path` fallback
- v0.3.6: `create_model`/`modify_model`/`load_design` preview is opt-in
  (`include_preview`, default off), downscaled + capped when requested
- v0.4.0: image installs from locked `constraints.txt`;
  `test_rest_parity.py` guards REST behavior for the v0.4.0 additions
- v0.4.3: `test_renders.py` runs every render path through MCP; the
  integration workflow asserts the image reports the packaged version

**Open:** the CI test tooling is not yet hash-pinned, and the
pip-audit, zizmor and gitleaks jobs are not yet adopted.

---

## Theme 5 — Distribution (how people get and run it) ✅

A published, verifiable image and a deploy story anyone can follow.

| Item | Where it lives | Status |
|---|---|---|
| GHCR image publishing | `.github/workflows/release.yml` | ✅ Shipped; `ghcr.io/jlay2026/partsmith` public |
| Signed releases — cosign keyless signature + SPDX SBOM attestation; tags only, no `latest` | `.github/workflows/release.yml` | ✅ Shipped v0.4.3 |
| Compose deploy on Debian + Docker, behind a proxy or MCP gateway | [`README.md`](README.md) | ✅ Documented |
| Icon (SVG) | [`assets/icon.svg`](assets/icon.svg) | ✅ Shipped 2026-06-09 |
| [#38](https://github.com/JLay2026/partsmith/issues/38) Standalone Windows install for people new to Claude | — | ⬜ Under discussion — stdio bundle vs Docker-wrapping installer |

**Hard-won deploy lessons** (see CHANGELOG): pre-create the bind mounts
as uid 1000; some app-store style installers reject `${VAR:-default}`
substitution and `build:` in compose files, so the documented compose
file hardcodes values and uses the published `image:`.

---

## Suggested release sequence

```
v0.2.4  ✅ Theme 1 #2 — persistent design store
v0.2.5  ✅ Theme 1 #1 — partsmith_helpers library
v0.2.6  ✅ Theme 2 #8 — cross-section renderer
v0.2.7  ✅ Theme 1 #3 — versioned designs + diff
v0.3.1  ✅ Theme 4 #5 — pytest CI + integration framework
v0.3.2  ✅ Theme 4 #5 — integration suite completed (mcp_tools, caddy_compat)
v0.3.3  ✅ Theme 2 #13 — cross-section fill + topology deltas
v0.3.4  ✅ Theme 2 #12 — dimensioned drawings
v0.3.5  ✅ Theme 4 #18 — robust artifact delivery (sha256 + url_path on file responses)
v0.3.6  ✅ Theme 4 #20 — opt-in, capped create preview
v0.3.7  ⏭️ never tagged — folded into v0.4.0
v0.4.0  ✅ bed-fit check; versioned-name warning (REST + MCP);
          mcp<2 pin; locked constraints.txt; README/doc drift;
          #25 assembly fit check; partsmith_get_design (parity);
          #26 multi-part plate 3MF (+ 3MF-was-STL fix)
          (keystone helper #27 dropped)
v0.4.1  ✅ security rebuild — Debian 13 (trixie) base; pip/setuptools/
          wheel removed from the image (cookbook #4 closed, not planned)
v0.4.2  ✅ security rebuild — Debian security updates applied at build
          time (libpcre2 fix)
v0.4.3  ✅ security + release hardening — Pillow 13, certifi, base by
          digest, signed and SBOM-attested releases, actions pinned by
          commit, every render path in CI
v0.4.4  ✅ security — Python 3.12 base
v0.4.5  ✅ security rebuild — Debian apt and zlib fixes
v0.5.0  ✅ security — Host allow-list on by default (breaking for
          proxied deployments: set PARTSMITH_ALLOWED_HOSTS); model
          names validated for MCP as for REST; one contained path
          join; tracebacks trimmed to the caller's code
v0.6.0  ✅ reliability — CAD work in a worker process with a time and a
          memory limit; errors that say what to try; one mesh
          precision in mm; builds kept as versions, with where each
          came from (#57, first slice of #51)
v0.7.0  ✅ Theme 2 #14 — depth-buffer 3D renderer in NumPy (no PyVista
          needed); partsmith_review: metrics, issues, contact sheet
          with cutaways; W/H labels fixed (#62)
v0.7.1  ✅ fixes — round parts no longer read as not watertight;
          volume and area measured to 0.1% (#66)
---- you are here ----
v0.8+   — Bambu Connect or whatever real workloads surface
backlog — pre-slice time/material/overhang analysis; drawing feature
          callouts; hash-pinned CI tooling with pip-audit, zizmor and
          gitleaks; migrate to mcp 2.x SDK (FastMCP -> MCPServer,
          transport API changes; integration suite covers the surface);
          standalone desktop install (#38, undecided)
v1.0    — when partsmith has been used in earnest for 6 months and
          no longer surfaces sharp edges
```

---

## What's NOT on the roadmap (scope boundary)

- ❌ **Multi-tenant / user accounts** — single user per deployment.
  Add auth at the perimeter if needs change.
- ❌ **Cloud-hosted partsmith.com** — local-first. If others want it,
  they self-host.
- ❌ **Plugin / extension marketplace** — keep the core small.
- ❌ **Built-in slicer** — Bambu Studio exists; we hand off STL/3MF
  and stop.
- ❌ **AI-generated designs server-side** — the LLM lives in the
  client (Cowork, Claude Code, etc.). partsmith is a tool, not a
  model.
- ❌ **Real-time collaboration** — design sessions are single-user.

---

## How to contribute

partsmith is a small project with one maintainer. Contributions are
welcome within the design principles above:

- **Found a bug?** Open an issue with a reproducible test case (a
  curl command or build123d snippet that triggers it).
- **Want a feature on the roadmap?** Open an issue making the case;
  if it fits the design principles and a real use case is named, it'll
  go on the roadmap.
- **Want a feature NOT on the roadmap?** That's what "What's NOT on
  the roadmap" is for. If you really need it, fork — partsmith is MIT
  and the codebase is small enough to maintain a fork.
- **PRs welcome** for any open issue. The integration suite runs
  automatically on every PR; keep it green.

## Versioning

Semver-ish, lower-than-1.0 conventions:

- **MAJOR** bumps reserved for v1.0 (the "6 months without surprises"
  milestone).
- **MINOR** bumps for new themes / endpoints / breaking changes to
  REST or MCP contracts.
- **PATCH** bumps for bug fixes, security rebuilds, deploy-time
  discoveries, doc-only changes that affect users.

Version lives in:
- `src/__init__.py` (`__version__`)
- `pyproject.toml` (`[project] version`)
- Git tag on the commit that bumps both
- `CHANGELOG.md` entry with the date and the "why"
