# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
FastAPI server.

REST endpoint surface intentionally matches the shape expected by
existing build123d-MCP clients (notably the cad-agent-shim pattern),
so wiring is drop-in compatible.

This server does NO authentication. See SECURITY.md.

v0.1 hardening:
- Pydantic `Field` pattern validation on `name` blocks path traversal
- Custom middleware rejects request bodies over MAX_REQUEST_BYTES
- All model names path-validated again at engine.export() boundary

v0.1.3:
- All disk-write paths catch OSError and surface meaningful 500s
  (was: bare "Internal Server Error" on permission/write failure)

v0.2.0:
- Mounts FastMCP Streamable-HTTP transport at `/mcp` (tools prefixed
  `partsmith_*`). Shares the same `engine` instance as the REST layer
  so models created via either protocol are visible to the other.
- Adds `GET /workspace/{filename}` for the MCP large-file URL-pointer
  fallback (files > 8 MiB skip the base64 inline path).

v0.2.1:
- FastMCP lifespan integration (fixes Task group RuntimeError);
  streamable_http_path="/" override (clean /mcp/ URL);
  uvicorn --proxy-headers for behind-Caddy scheme handling.

v0.2.2:
- Disable FastMCP DNS rebinding protection (was rejecting non-localhost
  Host with 421).

v0.2.3:
- Stateless + json_response MCP mode (compatible with strict-spec MCP
  clients including Cowork's managed UI).

v0.2.4:
- Persistent design store (`src/design_store.py`). Designs survive
  container restart; models don't. 5 new REST endpoints under
  `/design/...` and 4 new MCP tools.

v0.2.6 (issue #8):
- Cross-section renderer. `render_section()` + POST /render/section
  + partsmith_render_section MCP tool.

v0.2.7 (issue #3):
- Versioned designs + diff. Each design is now a versioned trail
  (v1.py + v1.json, v2.py + v2.json, ...). 2 new REST endpoints:
  GET /design/{name}/versions and GET /design/{name}/diff. Existing
  save/load/delete endpoints accept an optional version parameter.
  Backward-compatible with v0.2.4-v0.2.6 flat layout.

v0.3.4 (issue #12):
- Dimensioned engineering drawings. `render_drawing()` + POST
  /render/drawing + partsmith_render_drawing MCP tool. Overall W/H
  dimension lines + title block; the plain render_2d W/H overlay stays.

v0.4.0 (issue #25):
- Assembly fit check. `fit_check.check_fit()` + POST /analyze/fit +
  partsmith_check_fit MCP tool: interference + clearance between two
  models.

v0.4.0 (issue #26):
- Plate export. POST /export/plate + partsmith_export_plate: several
  models in one standard 3MF, laid out side by side (or as modeled).
  Also fixes `format="3mf"` exports, which silently wrote STL since v0.1.

Unreleased:
- Host allow-list for the whole app (`src/host_check.py`,
  `PARTSMITH_ALLOWED_HOSTS`): REST and `/mcp` refuse a Host header that
  is not listed, which closes DNS rebinding against a loopback port.
"""

from __future__ import annotations

import base64
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Optional, Union

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__
from .cad_engine import CADEngine
from .design_store import DesignStore, versioned_name_warning
from .fit_check import check_fit
from .host_check import HostCheckMiddleware, parse_allowed_hosts
from .mcp_transport import build_mcp
from .printability import analyze as analyze_printability
from .renderer import (
    render_2d,
    render_3d,
    render_drawing,
    render_multiview,
    render_section,
)
from .safe_paths import NAME_PATTERN, is_valid_name, safe_join
from .studio import Studio
from .vars_store import KEY_PATTERN, VarsError

WORKSPACE = Path(os.environ.get("PARTSMITH_WORKSPACE", "/workspace"))
RENDERS = Path(os.environ.get("PARTSMITH_RENDERS", "/renders"))
WORKSPACE.mkdir(parents=True, exist_ok=True)
RENDERS.mkdir(parents=True, exist_ok=True)
# v0.5.0: where saved designs (with their variables and comments) live.
# Defaults to the workspace, as before; point it at a backed-up folder.
DESIGNS_DIR = Path(os.environ.get("PARTSMITH_DESIGNS_DIR") or WORKSPACE / "designs")
# v0.5.0: serve the studio web UI at /ui/ (off unless asked for).
UI_ENABLED = os.environ.get("PARTSMITH_UI", "0").strip().lower() in ("1", "true", "yes", "on")
WEB_DIR = Path(__file__).parent / "web"

MAX_REQUEST_BYTES = int(os.environ.get("PARTSMITH_MAX_BODY_BYTES", str(1 * 1024 * 1024)))

# Host names (no ports) the server answers to. Unset: loopback names and
# the compose service name only. See src/host_check.py and SECURITY.md.
ALLOWED_HOSTS = parse_allowed_hosts(os.environ.get("PARTSMITH_ALLOWED_HOSTS"))

# A part of a multi-part design (src/assembly.py PART_NAME).
PART_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{0,31}$"

_ALLOWED_EXPORT_EXTS = frozenset(("stl", "step", "3mf"))


def _validate_name(name: str) -> str:
    if not is_valid_name(name):
        raise HTTPException(400, f"Invalid name: must match {NAME_PATTERN}")
    return name


def _render_path(filename: str) -> Path:
    """Path for ``filename`` inside RENDERS; 400 if it would land elsewhere."""
    try:
        return safe_join(RENDERS, filename)
    except ValueError as e:
        raise HTTPException(400, str(e))


def _safe_write(path: Path, data: bytes, context: str) -> None:
    try:
        path.write_bytes(data)
    except OSError as e:
        raise HTTPException(
            500,
            f"{context} write failed: {e}. "
            f"Check that {path.parent} is writable by uid 1000 "
            f"(the container user). See README 'First-time deploy'.",
        )


# ── Middleware ───────────────────────────────────────────

class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject requests whose Content-Length exceeds MAX_REQUEST_BYTES."""

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith("/mcp"):
            return await call_next(request)
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                size = int(content_length)
            except ValueError:
                size = 0
            if size > MAX_REQUEST_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={
                        "detail": (
                            f"Request body {size} bytes exceeds limit "
                            f"of {MAX_REQUEST_BYTES} bytes"
                        )
                    },
                )
        return await call_next(request)


# ── App initialization ──────────────────────────────────

engine = CADEngine(workspace=WORKSPACE)
store = DesignStore(workspace=WORKSPACE, designs_dir=DESIGNS_DIR)
studio = Studio(engine, store, RENDERS)
_mcp_server = build_mcp(engine, WORKSPACE, store, studio)

_mcp_server.settings.streamable_http_path = "/"
# The MCP library's own Host check stays off: HostCheckMiddleware below
# covers /mcp and REST with one list, so there is a single control.
_mcp_server.settings.transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=False,
)
_mcp_server.settings.stateless_http = True
_mcp_server.settings.json_response = True

_mcp_asgi_app = _mcp_server.streamable_http_app()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    async with _mcp_server.session_manager.run():
        yield


app = FastAPI(title="partsmith", version=__version__, lifespan=_lifespan)
app.add_middleware(BodySizeLimitMiddleware)
# Added last, so it is outermost: a refused Host never reaches a route,
# the body-size check, or the mounted MCP app.
app.add_middleware(HostCheckMiddleware, allowed_hosts=ALLOWED_HOSTS)


# ── Request schemas ─────────────────────────────────────

class CreateModelRequest(BaseModel):
    code: str = Field(..., max_length=MAX_REQUEST_BYTES)
    name: str = Field("default", pattern=NAME_PATTERN, max_length=64)
    # v0.5.0: versions + variables (see Studio.run).
    message: str = Field("", max_length=300)
    save: Optional[bool] = None  # None = PARTSMITH_AUTOSAVE
    variant_set: Optional[str] = Field(None, pattern=KEY_PATTERN)
    variant: Optional[str] = Field(None, pattern=KEY_PATTERN)


class RenderRequest(BaseModel):
    name: Optional[str] = Field(None, pattern=NAME_PATTERN, max_length=64)
    view: str = Field("iso", pattern=r"^[a-z_]{1,16}$")
    part: Optional[str] = Field(None, pattern=PART_PATTERN)  # /render/3d only
    with_dimensions: bool = True
    with_hidden: bool = True


class SectionRequest(BaseModel):
    name: Optional[str] = Field(None, pattern=NAME_PATTERN, max_length=64)
    plane: str = Field("YZ", pattern=r"^(XY|XZ|YZ)$")
    at: float = Field(0.0, ge=-10000.0, le=10000.0)
    with_dimensions: bool = True


class DrawingRequest(BaseModel):
    """v0.3.4: engineering drawing with overall dimension lines."""
    name: Optional[str] = Field(None, pattern=NAME_PATTERN, max_length=64)
    view: str = Field("front", pattern=r"^(front|back|left|right|top|bottom)$")
    part_name: Optional[str] = Field(None, max_length=64)


class ExportRequest(BaseModel):
    name: Optional[str] = Field(None, pattern=NAME_PATTERN, max_length=64)
    format: str = Field("stl", pattern=r"^(stl|step|3mf)$")
    # Multi-part designs: one part, in print orientation unless as_modeled.
    part: Optional[str] = Field(None, pattern=PART_PATTERN)
    as_modeled: bool = False


class PlateExportRequest(BaseModel):
    """v0.4.0 (#26): several models in one standard 3MF plate."""
    names: list[Annotated[str, Field(pattern=NAME_PATTERN, max_length=64)]] = Field(
        ..., min_length=1, max_length=16,
    )
    layout: str = Field("arrange", pattern=r"^(arrange|as_modeled)$")
    gap_mm: float = Field(5.0, ge=0.0, le=100.0)
    bed_mm: Optional[list[Annotated[float, Field(gt=0.0, le=10000.0)]]] = Field(
        None, min_length=3, max_length=3,
    )


class PrintabilityRequest(BaseModel):
    name: Optional[str] = Field(None, pattern=NAME_PATTERN, max_length=64)
    part: Optional[str] = Field(None, pattern=PART_PATTERN)
    min_wall_thickness: float = Field(0.8, ge=0.0, le=100.0)
    # v0.4.0: optional [x, y, z] build-volume override (mm), each > 0.
    bed_mm: Optional[list[Annotated[float, Field(gt=0.0, le=10000.0)]]] = Field(
        None, min_length=3, max_length=3,
    )


class AssemblyFitRequest(BaseModel):
    """Fit between the parts of one multi-part model, as assembled."""
    name: str = Field(..., pattern=NAME_PATTERN, max_length=64)
    min_clearance_mm: float = Field(0.2, ge=0.0, le=100.0)
    part_a: Optional[str] = Field(None, pattern=PART_PATTERN)
    part_b: Optional[str] = Field(None, pattern=PART_PATTERN)


class FitRequest(BaseModel):
    """v0.4.0 (#25): interference + clearance between two models."""
    name_a: str = Field(..., pattern=NAME_PATTERN, max_length=64)
    name_b: str = Field(..., pattern=NAME_PATTERN, max_length=64)
    min_clearance_mm: float = Field(0.2, ge=0.0, le=100.0)
    offset_b: Optional[list[Annotated[float, Field(ge=-10000.0, le=10000.0)]]] = Field(
        None, min_length=3, max_length=3,
    )


class SaveDesignRequest(BaseModel):
    """v0.2.4: save a design. v0.2.7: optional version param."""
    code: str = Field(..., max_length=MAX_REQUEST_BYTES)
    name: str = Field(..., pattern=NAME_PATTERN, max_length=64)
    description: str = Field("", max_length=500)
    # v0.2.7: "auto" appends next unused version; int targets that slot.
    version: Union[int, str] = Field(default="auto")
    # v0.5.0: one line on what changed, shown on the version timeline.
    message: str = Field("", max_length=300)


# ── Health ───────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok", "version": __version__}


# ── Model lifecycle ──────────────────────────────────

def _via(request: Optional[Request]) -> str:
    """Who is calling: the studio UI says so in a header."""
    if request is not None and request.headers.get("x-partsmith-client") == "ui":
        return "ui"
    return "rest"


@app.post("/model/create")
def create_model(req: CreateModelRequest, request: Request):
    result = studio.run(
        req.code, req.name, message=req.message, via=_via(request), save=req.save,
        variant_set=req.variant_set, variant=req.variant,
    )
    if result["success"] and result["geometry"]:
        state = engine.get(req.name)
        if state and state.shape:
            try:
                png = render_3d(state.shape, view="iso")
                result["preview_base64"] = base64.b64encode(png).decode("ascii")
                preview_path = _render_path(f"{req.name}_preview.png")
                preview_path.write_bytes(png)
                result["preview_path"] = str(preview_path)
            except OSError as e:
                result["render_error"] = (
                    f"preview write failed: {e}. "
                    f"Check that {RENDERS} is writable by uid 1000."
                )
            except Exception as e:
                result["render_error"] = str(e)
    return result


@app.post("/model/modify")
def modify_model(req: CreateModelRequest, request: Request):
    return create_model(req, request)


@app.get("/model/list")
def list_models():
    return {"models": engine.list_all()}


@app.get("/model/{name}/measure")
def measure_model(name: str = "default", part: Optional[str] = Query(None, pattern=PART_PATTERN)):
    _validate_name(name)
    return engine.measure(name, part=part)


# ── Rendering ──────────────────────────────────────────────

@app.post("/render/3d")
def render_3d_endpoint(req: RenderRequest):
    state = engine.get(req.name)
    if not state or not state.shape:
        raise HTTPException(404, f"No model '{req.name or 'active'}' found")
    try:
        shape = state.part_shape(req.part)
    except ValueError as e:
        raise HTTPException(400, str(e))
    png = render_3d(shape, view=req.view)
    path = _render_path(f"{state.name}{'_' + req.part if req.part else ''}_3d_{req.view}.png")
    _safe_write(path, png, "3D render")
    return {
        "path": str(path),
        "view": req.view,
        "base64": base64.b64encode(png).decode("ascii"),
    }


@app.post("/render/2d")
def render_2d_endpoint(req: RenderRequest):
    state = engine.get(req.name)
    if not state or not state.shape:
        raise HTTPException(404, f"No model '{req.name or 'active'}' found")
    png = render_2d(state.shape, view=req.view, with_dimensions=req.with_dimensions)
    path = _render_path(f"{state.name}_2d_{req.view}.png")
    _safe_write(path, png, "2D render")
    return {
        "path": str(path),
        "view": req.view,
        "base64": base64.b64encode(png).decode("ascii"),
    }


@app.post("/render/multiview")
def render_multiview_endpoint(req: RenderRequest):
    state = engine.get(req.name)
    if not state or not state.shape:
        raise HTTPException(404, f"No model '{req.name or 'active'}' found")
    png = render_multiview(state.shape)
    path = _render_path(f"{state.name}_multiview.png")
    _safe_write(path, png, "multiview render")
    return {
        "path": str(path),
        "base64": base64.b64encode(png).decode("ascii"),
    }


@app.post("/render/section")
def render_section_endpoint(req: SectionRequest):
    state = engine.get(req.name)
    if not state or not state.shape:
        raise HTTPException(404, f"No model '{req.name or 'active'}' found")
    try:
        png = render_section(
            state.shape,
            plane=req.plane,
            at=req.at,
            with_dimensions=req.with_dimensions,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    at_label = f"{req.at:.2f}".replace(".", "p").replace("-", "neg")
    fname = f"{state.name}_section_{req.plane}_{at_label}.png"
    path = _render_path(fname)
    _safe_write(path, png, "section render")
    return {
        "path": str(path),
        "plane": req.plane,
        "at": req.at,
        "base64": base64.b64encode(png).decode("ascii"),
    }


@app.post("/render/drawing")
def render_drawing_endpoint(req: DrawingRequest):
    """v0.3.4 (issue #12): engineering drawing with dimension lines."""
    state = engine.get(req.name)
    if not state or not state.shape:
        raise HTTPException(404, f"No model '{req.name or 'active'}' found")
    png = render_drawing(
        state.shape,
        view=req.view,
        part_name=req.part_name or state.name,
    )
    path = _render_path(f"{state.name}_drawing_{req.view}.png")
    _safe_write(path, png, "drawing render")
    return {
        "path": str(path),
        "view": req.view,
        "base64": base64.b64encode(png).decode("ascii"),
    }


@app.post("/render/all")
def render_all_endpoint(req: RenderRequest):
    state = engine.get(req.name)
    if not state or not state.shape:
        raise HTTPException(404, f"No model '{req.name or 'active'}' found")
    out: dict[str, str] = {}
    for view in ("front", "right", "top"):
        png = render_2d(state.shape, view=view)
        p = _render_path(f"{state.name}_2d_{view}.png")
        _safe_write(p, png, f"2D {view} render")
        out[f"2d_{view}"] = str(p)
    png = render_3d(state.shape, view="iso")
    p = _render_path(f"{state.name}_3d_iso.png")
    _safe_write(p, png, "3D iso render")
    out["3d_iso"] = str(p)
    png = render_multiview(state.shape)
    p = _render_path(f"{state.name}_multiview.png")
    _safe_write(p, png, "multiview render")
    out["multiview"] = str(p)
    return out


# ── Export ───────────────────────────────────────────────────

@app.post("/export")
def export_model(req: ExportRequest):
    try:
        path = engine.export(req.name, req.format, part=req.part, as_modeled=req.as_modeled)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(
            500,
            f"Export write failed: {e}. "
            f"Check that {engine.workspace} is writable by uid 1000.",
        )
    return FileResponse(
        path,
        filename=path.name,
        media_type="application/octet-stream",
    )


@app.post("/export/plate")
def export_plate_endpoint(req: PlateExportRequest):
    """v0.4.0 (#26): several models as one standard 3MF plate (binary).

    Placement details travel in the ``X-Partsmith-Plate`` header (JSON).
    """
    try:
        path, info = engine.export_plate(
            req.names, bed_mm=req.bed_mm, layout=req.layout, gap_mm=req.gap_mm,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(
            500,
            f"Export write failed: {e}. "
            f"Check that {engine.workspace} is writable by uid 1000.",
        )
    return FileResponse(
        path,
        filename=path.name,
        media_type="model/3mf",
        headers={"X-Partsmith-Plate": json.dumps(info, separators=(",", ":"))},
    )


# ── Printability ─────────────────────────────────────────────

@app.post("/analyze/printability")
def analyze_printability_endpoint(req: PrintabilityRequest):
    state = engine.get(req.name)
    if not state or not state.shape:
        raise HTTPException(404, f"No model '{req.name or 'active'}' found")
    try:
        shape = state.print_shape(req.part)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return analyze_printability(
        shape,
        min_wall_thickness_mm=req.min_wall_thickness,
        bed_mm=req.bed_mm,
    )


@app.post("/analyze/fit")
def analyze_fit_endpoint(req: FitRequest):
    """v0.4.0 (#25): do two loaded models collide, and how much room is there?"""
    shapes = []
    for n in (req.name_a, req.name_b):
        state = engine.get(n)
        if not state or not state.shape:
            raise HTTPException(404, f"No model '{n}' found")
        shapes.append(state.shape)
    out = check_fit(
        shapes[0], shapes[1],
        min_clearance_mm=req.min_clearance_mm, offset_b=req.offset_b,
    )
    return {"name_a": req.name_a, "name_b": req.name_b, **out}


@app.post("/analyze/assembly")
def analyze_assembly_endpoint(req: AssemblyFitRequest):
    """Do the parts of one loaded multi-part model fit together, as
    assembled? Parity with partsmith_check_assembly."""
    try:
        return engine.check_assembly(
            req.name, req.min_clearance_mm, part_a=req.part_a, part_b=req.part_b,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


# ── v0.2: workspace file serving ────

@app.get("/workspace/{filename}")
def serve_workspace_file(filename: str):
    safe = Path(filename).name
    if safe != filename or not safe:
        raise HTTPException(400, "Invalid filename")
    p = Path(safe)
    stem = p.stem
    ext = p.suffix.lstrip(".").lower()
    if not is_valid_name(stem) or ext not in _ALLOWED_EXPORT_EXTS:
        raise HTTPException(400, "Invalid filename")
    try:
        target = safe_join(WORKSPACE, safe)
    except ValueError:
        raise HTTPException(400, "Path escapes workspace")
    if not target.exists():
        raise HTTPException(404, "Not found")
    return FileResponse(
        target,
        filename=safe,
        media_type="application/octet-stream",
    )


# ── v0.2.4 + v0.2.7: persistent design store (REST) ──────────────

@app.post("/design/save")
def save_design(req: SaveDesignRequest, request: Request):
    """Save a design version. v0.2.7: optional version param."""
    geometry = None
    execution_result = studio.run(req.code, req.name, save=False)
    if execution_result.get("success") and execution_result.get("geometry"):
        geometry = execution_result["geometry"]

    try:
        metadata = store.save(
            req.name,
            req.code,
            description=req.description,
            geometry=geometry,
            version=req.version,
            **studio.provenance(req.name, execution_result, req.message, _via(request)),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(
            500,
            f"Save failed: {e}. Check that {store.designs_dir} is writable by uid 1000.",
        )

    out = {
        "saved": True,
        "execution": {
            "success": execution_result.get("success", False),
            "error": execution_result.get("error"),
            "geometry": execution_result.get("geometry"),
        },
        "metadata": metadata.to_dict(),
    }
    # v0.4.0: same versioned-name warning as the MCP tool (parity).
    warning = versioned_name_warning(store, req.name)
    if warning:
        out["warning"] = warning
    return out


@app.get("/design/list")
def list_designs():
    """List all saved designs (latest version of each)."""
    return {"designs": [m.to_dict() for m in store.list_all()]}


@app.get("/design/{name}/versions")
def list_design_versions(name: str):
    """v0.2.7: list all version numbers for a design."""
    _validate_name(name)
    try:
        versions = store.list_versions(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not versions:
        raise HTTPException(404, f"Design not found: {name}")
    return {"name": name, "versions": versions}


@app.get("/design/{name}/diff")
def diff_design(
    name: str,
    v1: int = Query(..., ge=1),
    v2: int = Query(..., ge=1),
):
    """v0.2.7: diff two versions of a design.

    Returns unified source diff + geometry deltas (volume, surface area,
    bbox size). Both versions must exist; use ``/design/{name}/versions``
    to list available ones first.
    """
    _validate_name(name)
    try:
        return store.diff(name, v1=v1, v2=v2)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/design/{name}")
def get_design(
    name: str,
    version: Optional[int] = Query(None, ge=1),
):
    """Load a design's source code + metadata. v0.2.7: optional version
    (default = latest)."""
    _validate_name(name)
    try:
        code, metadata = store.load(name, version=version)
    except FileNotFoundError:
        raise HTTPException(404, f"Design not found: {name}")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"code": code, "metadata": metadata.to_dict()}


@app.delete("/design/{name}")
def delete_design(
    name: str,
    version: Optional[int] = Query(None, ge=1),
):
    """Delete design version(s). v0.2.7: optional version (default =
    nuke all versions)."""
    _validate_name(name)
    try:
        deleted = store.delete(name, version=version)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"Delete failed: {e}")
    if not deleted:
        raise HTTPException(404, f"Design not found: {name}")
    studio.forget(name, version)
    return {"deleted": True, "name": name, "version": version}


@app.post("/design/{name}/load")
def load_and_execute_design(
    name: str,
    version: Optional[int] = Query(None, ge=1),
):
    """Load a design from disk + execute it (register as a model).
    v0.2.7: optional version (default = latest)."""
    _validate_name(name)
    try:
        code, metadata = store.load(name, version=version)
    except FileNotFoundError:
        raise HTTPException(404, f"Design not found: {name}")
    except ValueError as e:
        raise HTTPException(400, str(e))

    result = engine.execute_code(code, name)
    if result["success"] and result["geometry"]:
        state = engine.get(name)
        if state and state.shape:
            try:
                png = render_3d(state.shape, view="iso")
                result["preview_base64"] = base64.b64encode(png).decode("ascii")
                preview_path = _render_path(f"{name}_preview.png")
                preview_path.write_bytes(png)
                result["preview_path"] = str(preview_path)
            except OSError as e:
                result["render_error"] = (
                    f"preview write failed: {e}. "
                    f"Check that {RENDERS} is writable by uid 1000."
                )
            except Exception as e:
                result["render_error"] = str(e)
    result["loaded_from"] = "design_store"
    result["design_metadata"] = metadata.to_dict()
    return result


# ── v0.5.0: studio — history, meshes, comments, variables ──────

class ThreadRequest(BaseModel):
    body: str = Field(..., min_length=1, max_length=4000)
    version: int = Field(..., ge=1)
    point: list[float] = Field(..., min_length=3, max_length=3)
    normal: Optional[list[float]] = Field(None, min_length=3, max_length=3)
    face: Optional[int] = Field(None, ge=0)
    variant: Optional[str] = Field(None, pattern=KEY_PATTERN)
    author: str = Field("", max_length=64)
    part: Optional[str] = Field(None, pattern=PART_PATTERN)


class ReplyRequest(BaseModel):
    body: str = Field("", max_length=4000)
    resolve: Optional[bool] = None
    resolved_in: Optional[int] = Field(None, ge=1)
    author: str = Field("", max_length=64)


class RebuildRequest(BaseModel):
    message: str = Field("", max_length=300)


class VarSetRequest(BaseModel):
    """A whole variable set (PUT) — see vars_store for the shape."""
    kind: str = Field("table", pattern=r"^(table|values)$")
    description: str = Field("", max_length=500)
    columns: list = Field(default_factory=list, max_length=200)
    rows: list = Field(default_factory=list, max_length=200)
    rebuild: bool = True


class VarValuesRequest(BaseModel):
    """Merge values (PATCH): {row: {col: v}} for a table, {col: v} for values."""
    values: dict = Field(default_factory=dict)
    kind: Optional[str] = Field(None, pattern=r"^(table|values)$")
    description: Optional[str] = Field(None, max_length=500)
    columns: Optional[list] = Field(None, max_length=200)
    row_labels: Optional[dict] = None
    rebuild: bool = True


def _studio_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except (ValueError, VarsError) as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(422, str(e))
    except OSError as e:
        raise HTTPException(500, f"Write failed: {e}. Check the folder is writable by uid 1000.")


@app.get("/studio/designs")
def studio_designs():
    """Every design, newest first, with comment counts and stale variables."""
    return {"designs": studio.designs(), "ui": UI_ENABLED}


@app.get("/design/{name}/history")
def design_history(name: str):
    """Every version with its message, source of change, parent and the
    variable values it read (stale_vars: values that have changed since)."""
    _validate_name(name)
    return {"name": name, "history": _studio_call(studio.history, name)}


@app.get("/design/{name}/mesh")
def design_mesh(
    name: str,
    version: Optional[int] = Query(None, ge=1),
    variant: Optional[str] = Query(None, pattern=KEY_PATTERN),
):
    """Browser mesh of a version (default latest), built with the values
    it was saved with. Cached."""
    _validate_name(name)
    return _studio_call(studio.mesh, name, version, variant)


_MEDIA = {"stl": "model/stl", "step": "application/STEP", "3mf": "model/3mf"}


@app.get("/design/{name}/export")
def design_export(
    name: str,
    version: Optional[int] = Query(None, ge=1),
    variant: Optional[str] = Query(None, pattern=KEY_PATTERN),
    part: Optional[str] = Query(None, pattern=PART_PATTERN),
    format: str = Query("stl", pattern=r"^(stl|step|3mf)$"),
    as_modeled: bool = False,
):
    """A saved version (default latest), or one part of it, as a file.
    A part stands on the bed in its print orientation unless as_modeled."""
    _validate_name(name)
    path = _studio_call(
        studio.export_version, name, version, variant, part=part, format=format,
        as_modeled=as_modeled,
    )
    return FileResponse(path, filename=path.name, media_type=_MEDIA[format])


@app.get("/design/{name}/fit")
def design_fit(
    name: str,
    version: Optional[int] = Query(None, ge=1),
    variant: Optional[str] = Query(None, pattern=KEY_PATTERN),
    min_clearance_mm: float = Query(0.2, ge=0.0, le=100.0),
):
    """Fit between the parts of a saved version (default latest), as
    assembled. Slow the first time (booleans), then cached."""
    _validate_name(name)
    return _studio_call(studio.fit_version, name, version, variant, min_clearance_mm)


@app.get("/design/{name}/plate")
def design_plate(
    name: str,
    version: Optional[int] = Query(None, ge=1),
    variant: Optional[str] = Query(None, pattern=KEY_PATTERN),
    gap_mm: float = Query(5.0, ge=0.0, le=100.0),
):
    """Every part of a saved version on one 3MF plate, each in its print
    orientation. Placements in the X-Partsmith-Plate header."""
    _validate_name(name)
    path, info = _studio_call(studio.plate_version, name, version, variant, gap_mm=gap_mm)
    return FileResponse(
        path, filename=path.name, media_type="model/3mf",
        headers={"X-Partsmith-Plate": json.dumps(info, separators=(",", ":"))},
    )


@app.get("/design/{name}/thumbnail.png")
def design_thumbnail(name: str, version: Optional[int] = Query(None, ge=1)):
    """A version's thumbnail, once the studio has drawn one (else 404)."""
    _validate_name(name)
    png = _studio_call(studio.thumbnail, name, version)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.put("/design/{name}/thumbnail.png")
async def put_design_thumbnail(
    name: str, request: Request, version: Optional[int] = Query(None, ge=1),
):
    """Store a thumbnail the studio drew from the version's mesh."""
    _validate_name(name)
    png = await request.body()
    if len(png) > 2_000_000:
        raise HTTPException(413, "Thumbnail too large")
    await run_in_threadpool(_studio_call, studio.save_thumbnail, name, version, png)
    return {"saved": True}


@app.post("/design/{name}/rebuild")
def design_rebuild(name: str, req: RebuildRequest, request: Request):
    """Build the latest source with current variable values as a new version."""
    _validate_name(name)
    return _studio_call(studio.rebuild, name, message=req.message, via=_via(request))


@app.get("/design/{name}/comments")
def design_comments(
    name: str,
    status: str = Query("all", pattern=r"^(open|resolved|all)$"),
    faces: bool = True,
):
    """Comment threads (with the face each is pinned to, unless
    faces=false). Parity with partsmith_get_feedback."""
    _validate_name(name)
    return _studio_call(studio.feedback, name, status=status, faces=faces)


@app.post("/design/{name}/comments")
def design_add_thread(name: str, req: ThreadRequest, request: Request):
    _validate_name(name)
    return _studio_call(
        studio.comments.add_thread, name, req.body, req.version, req.point,
        normal=req.normal, face=req.face, variant=req.variant, author=req.author,
        via=_via(request), part=req.part,
    )


@app.post("/design/{name}/comments/{thread_id}")
def design_reply(name: str, thread_id: int, req: ReplyRequest, request: Request):
    """Reply to a thread and/or resolve (true) or reopen (false) it."""
    _validate_name(name)
    return _studio_call(
        studio.comments.reply, name, thread_id, req.body, resolve=req.resolve,
        resolved_in=req.resolved_in, author=req.author, via=_via(request),
    )


@app.delete("/design/{name}/comments/{thread_id}")
def design_delete_thread(name: str, thread_id: int):
    _validate_name(name)
    if not _studio_call(studio.comments.delete_thread, name, thread_id):
        raise HTTPException(404, f"No thread {thread_id} on {name}")
    return {"deleted": True}


@app.get("/design/{name}/vars")
def list_design_vars(name: str):
    """A design's variable sets. Parity with partsmith_list_vars."""
    _validate_name(name)
    return {"name": name, "sets": _studio_call(lambda: studio.vars_for(name).list_sets())}


@app.put("/design/{name}/vars/{set_name}")
def put_design_vars(name: str, set_name: str, req: VarSetRequest, request: Request):
    """Create or replace one of a design's variable sets. When the latest
    version read a value that changed, it is rebuilt as the next version
    (rebuild=false only marks it out of date)."""
    _validate_name(name)
    data = req.model_dump()
    rebuild = data.pop("rebuild")
    return _studio_call(studio.put_vars, name, set_name, data, rebuild=rebuild, via=_via(request))


@app.patch("/design/{name}/vars/{set_name}")
def patch_design_vars(name: str, set_name: str, req: VarValuesRequest, request: Request):
    """Merge values into a design's set (creating it, rows and columns as
    needed) and rebuild like PUT. Parity with partsmith_set_vars."""
    _validate_name(name)
    return _studio_call(
        studio.set_vars, name, set_name, req.values, rebuild=req.rebuild, via=_via(request),
        kind=req.kind, description=req.description, columns=req.columns,
        row_labels=req.row_labels,
    )


@app.delete("/design/{name}/vars/{set_name}")
def delete_design_vars(name: str, set_name: str):
    _validate_name(name)
    if not _studio_call(studio.delete_vars, name, set_name):
        raise HTTPException(404, f"Variable set not found: {set_name}")
    return {"deleted": True}


if UI_ENABLED:
    @app.get("/", include_in_schema=False)
    def _root_to_ui():
        return RedirectResponse("/ui/")

    class _UIFiles(StaticFiles):
        """The studio's files, revalidated on every load (cheap: ETag ->
        304), so a redeploy reaches open browsers on their next reload
        instead of whenever a heuristic cache expires."""

        def file_response(self, *args, **kwargs):
            response = super().file_response(*args, **kwargs)
            response.headers["Cache-Control"] = "no-cache"
            return response

    app.mount("/ui", _UIFiles(directory=WEB_DIR, html=True), name="ui")


# ── v0.2: MCP transport mount ───────────────────

app.mount("/mcp", _mcp_asgi_app)
