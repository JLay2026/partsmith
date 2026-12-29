# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""Generates docs/architecture.svg and docs/architecture-dark.svg.

The request path, as drawn in README.md and docs/ARCHITECTURE.md. Standard
library only. Edit the layout here and run

    python docs/architecture.py

from the repository root; never edit the SVG files by hand. The two files
differ only in palette: slate and ember from the logo, on a transparent
ground so each sits on GitHub's light or dark page.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

W, H = 960, 640
FONT = "ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

PALETTES = {
    "architecture.svg": {
        "ink": "#27323f", "muted": "#5d6d7f", "line": "#7b8c9f",
        "box": "#f4f7fa", "panel": "#e9eef4", "chip": "#ffffff",
        "ember": "#e0702f", "ember_fill": "#fdeee3", "ember_ink": "#9a4513",
    },
    "architecture-dark.svg": {
        "ink": "#dfe6ee", "muted": "#9fb0c3", "line": "#8596aa",
        "box": "#27323f", "panel": "#1c2530", "chip": "#313e4d",
        "ember": "#f5894a", "ember_fill": "#3d2a1f", "ember_ink": "#ffc9a3",
    },
}


def build(p: dict[str, str]) -> str:
    out: list[str] = []

    def rect(x, y, w, h, fill, stroke, *, r=8, dash=None, sw=1.5):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        out.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>'
        )

    def text(x, y, s, *, size=14, fill=None, weight=400, anchor="middle", family=FONT):
        fam = f' font-family="{MONO}"' if family is MONO else ""
        wt = f' font-weight="{weight}"' if weight != 400 else ""
        anc = f' text-anchor="{anchor}"' if anchor != "middle" else ""
        out.append(
            f'<text x="{x}" y="{y}"{fam} font-size="{size}"{wt} '
            f'fill="{fill or p["ink"]}"{anc}>{escape(s)}</text>'
        )

    def arrow(x1, y1, x2, y2, *, color=None):
        c = color or p["line"]
        mid = "a-ember" if c == p["ember"] else "a-line"
        out.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" '
            f'stroke-width="1.6" marker-end="url(#{mid})"/>'
        )

    def box(x, y, w, h, title, sub=None, *, accent=False, mono_sub=False):
        fill = p["ember_fill"] if accent else p["box"]
        stroke = p["ember"] if accent else p["line"]
        rect(x, y, w, h, fill, stroke)
        cy = y + h / 2 + (5 if sub is None else -4)
        text(x + w / 2, cy, title, size=15, weight=600,
             fill=p["ember_ink"] if accent else p["ink"])
        if sub:
            text(x + w / 2, cy + 20, sub, size=12.5, fill=p["muted"],
                 family=MONO if mono_sub else FONT)

    out.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
        f'width="{W}" height="{H}" role="img" aria-labelledby="t d" '
        f'font-family="{FONT}" text-anchor="middle">'
    )
    out.append('<title id="t">partsmith request path</title>')
    out.append(
        '<desc id="d">MCP and REST clients reach partsmith only through a perimeter, '
        "a reverse proxy or MCP gateway, which authenticates. Inside one container "
        "and one server process, the MCP endpoint and the REST routes call the same CAD "
        "engine, which holds models in memory, and the same design store, which "
        "keeps versioned source on disk. The engine feeds the renderer and the "
        "printability, bed fit, fit check and plate export modules. Renders are "
        "cached in /renders; exports and designs live in /workspace.</desc>"
    )
    out.append("<defs>")
    for mid, c in (("a-line", p["line"]), ("a-ember", p["ember"])):
        out.append(
            f'<marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
            f'markerHeight="7" orient="auto-start-reverse">'
            f'<path d="M0 0 L10 5 L0 10 z" fill="{c}"/></marker>'
        )
    out.append("</defs>")

    # clients
    box(170, 16, 250, 58, "MCP client", "Claude and other agents")
    box(540, 16, 250, 58, "REST client", "scripts, curl, other tools")
    arrow(295, 74, 295, 104)
    arrow(665, 74, 665, 104)

    # perimeter
    rect(110, 106, 740, 62, "none", p["ember"], dash="7 5", sw=1.8)
    text(480, 132, "Perimeter: reverse proxy or MCP gateway", size=15, weight=600,
         fill=p["ember_ink"])
    text(480, 153, "authenticates and terminates TLS; partsmith itself does neither",
         size=12.5, fill=p["muted"])

    # container
    rect(60, 190, 840, 330, p["panel"], p["line"], r=12)
    text(80, 214, "partsmith container: one server, one CAD worker, port 8123", size=13,
         weight=600, anchor="start", fill=p["muted"])

    arrow(295, 168, 295, 232, color=p["ember"])
    arrow(665, 168, 665, 232, color=p["ember"])
    box(150, 234, 290, 60, "/mcp/", "FastMCP, Streamable HTTP, 22 tools")
    box(520, 234, 290, 60, "REST routes",
        "/model /render /export /analyze /design", mono_sub=True)

    # both surfaces call the same engine and store
    arrow(255, 294, 255, 332)
    arrow(360, 294, 640, 332)
    arrow(600, 294, 320, 332)
    arrow(705, 294, 705, 332)

    box(150, 334, 290, 62, "CAD worker", "runs build123d code; models in memory", accent=True)
    box(520, 334, 290, 62, "DesignStore", "versioned source, diff")

    # modules
    names = ["renderer", "printability", "bed_fit", "fit_check", "plate_export"]
    cw, gap, x0, y0 = 132, 12, 126, 440
    for i, n in enumerate(names):
        x = x0 + i * (cw + gap)
        rect(x, y0, cw, 36, p["chip"], p["line"], r=18, sw=1.2)
        text(x + cw / 2, y0 + 23, n, size=13, family=MONO)
    # the engine hands shapes to every module
    out.append(
        f'<path d="M295 396 V418 M192 418 H768" fill="none" stroke="{p["line"]}" '
        f'stroke-width="1.6"/>'
    )
    for i in range(len(names)):
        cx = x0 + i * (cw + gap) + cw / 2
        arrow(cx, 418, cx, 438)
    text(306, 411, "shapes", size=12, fill=p["muted"], anchor="start")

    # volumes
    box(150, 560, 290, 60, "/renders", "PNG cache, disposable")
    box(520, 560, 290, 60, "/workspace", "exports and designs/, bind-mounted")
    arrow(192, 476, 192, 558)
    arrow(768, 476, 768, 558)
    text(203, 522 + 20, "renders", size=12, fill=p["muted"], anchor="start")
    text(757, 522 + 20, "exports", size=12, fill=p["muted"], anchor="end")
    # the store reads and writes its versions directly, around the modules
    out.append(
        f'<polyline points="810,365 868,365 868,590 812,590" fill="none" '
        f'stroke="{p["line"]}" stroke-width="1.6" marker-end="url(#a-line)"/>'
    )
    text(858, 541, "designs", size=12, fill=p["muted"], anchor="end")

    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> None:
    here = Path(__file__).resolve().parent
    for name, palette in PALETTES.items():
        (here / name).write_text(build(palette), encoding="utf-8")
        print(f"wrote docs/{name}")


if __name__ == "__main__":
    main()
