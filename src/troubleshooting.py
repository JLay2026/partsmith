# SPDX-FileCopyrightText: 2026 JLay2026
# SPDX-License-Identifier: MIT
"""
What to try next when CAD work fails.

The reader is usually an agent that has to decide its next call, so the
advice is ordered, and starts with whether sending the same thing again can
help. Causes are stated as likely: we know the operation, not the reason.
"""

from __future__ import annotations

import re
from typing import Optional

# (what the operation or the caller's line looks like, likely cause, steps)
_HINTS: list[tuple[str, str, tuple[str, ...]]] = [
    (
        r"fillet|chamfer",
        "The radius or length may be too large for a nearby face, or the edges may meet "
        "where smooth lofted surfaces join.",
        (
            "Use a smaller radius or length, for example half.",
            "Treat fewer edges, a group at a time, to find the one that fails.",
            "Use chamfer in place of fillet, or fillet before the loft or boolean.",
        ),
    ),
    (
        r"loft|sweep",
        "The sections or the path may twist, overlap, or have mismatched points.",
        (
            "Use fewer sections, each with the same number of points in the same order.",
            "Build the sections from polylines and use loft(sections, ruled=True).",
        ),
    ),
    (
        r"offset|thicken|shell|hollow",
        "The thickness may be larger than a curve or gap in the shape allows.",
        (
            "Use a smaller thickness.",
            "Offset before adding fillets and small details, or subtract a smaller copy.",
        ),
    ),
    (
        r"mesh|tessellate|export_|triangulat",
        "Turning the shape into triangles takes too much work. Smooth lofts through spline "
        "sections are the usual reason; a faulty solid is another.",
        (
            "Rebuild smooth lofts from polyline sections with loft(sections, ruled=True).",
            "Call partsmith_measure_model, which does not mesh, to check size and volume.",
            "Render or export the parts separately to find the heavy one.",
        ),
    ),
    (
        r"fuse|cut|intersect|split|__r?(?:add|sub|and)__|bool|check_fit",
        "Joining, cutting or comparing many or complex shapes, or shapes whose faces "
        "almost coincide.",
        (
            "Combine fewer shapes at a time.",
            "Make parts overlap clearly, by 0.1 mm or more, instead of just touching.",
            "Do the booleans before adding fillets and lofted detail.",
        ),
    ),
]
_GENERAL = (
    "Not known. The line named is where the work stopped.",
    (
        "Remove or simplify the line named, then add detail back in steps.",
        "Check loops for an exit, and reduce how many shapes they make.",
    ),
)

_SAME_AGAIN = "Do not send the same request again unchanged; it will probably stop again."
# Mistakes in the Python, whatever the line was trying to model.
_NOT_GEOMETRY = (
    "SyntaxError", "IndentationError", "NameError", "TypeError", "AttributeError",
    "ImportError", "ModuleNotFoundError", "KeyError", "IndexError", "Invalid model name",
)


def advise(
    kind: str,
    operation: Optional[str] = None,
    line: Optional[int] = None,
    source: str = "",
    ran_s: Optional[float] = None,
    waited_s: Optional[float] = None,
    limit: Optional[dict] = None,
    previous_model: Optional[str] = None,
) -> dict:
    """The ``troubleshooting`` block that goes beside an error.

    ``kind`` is timeout, memory, crashed, busy, or error for an ordinary
    exception in the caller's code.
    """
    cause, steps = _GENERAL
    # The operation says more than the line, which can name several. In the
    # line only calls count: "shell = a - b" is not a shell operation.
    for text, pattern in ((operation or "", "{}"), (source, r"(?:{})\w*\s*\(")):
        match = next((h for h in _HINTS if re.search(pattern.format(h[0]), text)), None)
        if match:
            _, cause, steps = match
            break
    if kind == "busy":
        cause = "Earlier CAD work was still running. This request did not start."
        steps = ("Send the same request again.", "Send CAD requests one at a time.")
    elif kind == "timeout" and waited_s and ran_s is not None and waited_s > ran_s:
        steps = (
            f"Send it once more on its own: it had only {ran_s:.0f} s to run, after "
            f"waiting {waited_s:.0f} s for earlier work.",
            *steps,
        )
    elif kind != "error":
        steps = (_SAME_AGAIN, *steps)
    elif cause is _GENERAL[0]:
        cause, steps = None, ("Correct what the error names, then send it again.",)

    block = {
        "kind": kind,
        "line": line,
        "source": source[:200] or None,
        "operation": operation,
        "ran_s": None if ran_s is None else round(ran_s, 1),
        "waited_s": round(waited_s, 1) if waited_s and waited_s >= 1 else None,
        **(limit or {}),
        "likely_cause": cause,
        "try": list(steps),
        "previous_model": previous_model,
    }
    return {k: v for k, v in block.items() if v is not None}


def advise_on_error(error: str, code: str) -> dict:
    """Advice for an exception raised by the caller's code."""
    # cad_engine._user_traceback lists the caller's frames, innermost last;
    # a SyntaxError has none and names its line itself.
    lines = re.findall(r"^  line (\d+), in ", error, re.M) or re.findall(
        r'File "<string>", line (\d+)', error
    )
    line = int(lines[-1]) if lines else None
    text = code.splitlines()
    source = text[line - 1].strip() if line and line <= len(text) else ""
    block = advise("error", line=line, source="" if error.startswith(_NOT_GEOMETRY) else source)
    return {**block, "source": source[:200]} if source else block
