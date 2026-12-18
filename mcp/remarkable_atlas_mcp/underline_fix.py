"""Unterstreichung: volle Breite zuerst, negativer linker Rand, Vorschau-PNG."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from PIL import ImageDraw

_REPO_ROOT = Path(__file__).resolve().parents[2]
_UNDERLINE_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/underline")

for entry in (_UNDERLINE_ROOT,):
    s = str(entry)
    if s not in sys.path:
        sys.path.append(s)

from underline_agent.geometry import CLEARANCE, min_clearance  # noqa: E402
from underline_agent.plan import (  # noqa: E402
    COLOR,
    FRACTIONS,
    KIND,
    MAX_DOWN,
    MIN_LENGTH,
    MARGIN,
    STEP_DOWN,
    _next_line_top,
    _points,
    underline_width,
)

from remarkable_atlas_mcp import read_adapter as read_adapter_mod  # noqa: E402


def place_underline_full_first(
    page_dict: dict,
    box,
    index: int,
    width: float,
    gap: float,
    obstacles: tuple | list = (),
    limit_y: float | None = None,
) -> tuple[dict | None, dict]:
    """Unterstreichung: zuerst 100 % Breite (tiefer suchen), dann kürzere Anteile."""
    x0, _y0, x1, y1 = (float(v) for v in box)
    width_px = float(page_dict["width"])
    height_px = float(page_dict["height"])
    half = width / 2.0
    left = float(x0)
    if float(x1) <= width_px:
        right = min(float(x1), width_px - MARGIN - half)
    else:
        right = float(x1)
    if right - left < MIN_LENGTH:
        return None, {"reason": "too_short", "x0": left, "x1": right}

    start_y = y1 + gap + half
    ceiling = height_px - MARGIN - half
    if limit_y is not None:
        ceiling = min(ceiling, limit_y - gap - half)
    if start_y > ceiling:
        return None, {
            "reason": "no_free_space",
            "x0": left,
            "x1": right,
            "limit_y": limit_y,
            "start_y": start_y,
            "ceiling": ceiling,
        }

    cell = max(float(gap), 32.0)
    existing = list(page_dict.get("strokes") or []) + list(obstacles or [])

    for fraction in FRACTIONS:
        for step in range(MAX_DOWN + 1):
            y = start_y + step * STEP_DOWN
            if y > ceiling:
                break
            end = left + (right - left) * fraction
            if end - left < MIN_LENGTH:
                continue
            stroke = {
                "points": _points(left, y, end),
                "color": COLOR,
                "width": width,
                "kind": KIND,
                "line": index,
            }
            distance = min_clearance([stroke], existing, cell=cell)
            if distance >= gap:
                reason = (
                    None
                    if fraction == 1.0
                    else (
                        f"verkürzt auf {int(fraction * 100)}%: "
                        "volle Breite durch Tinte oder limit_y blockiert"
                    )
                )
                metrics = {
                    "fraction": fraction,
                    "step": step,
                    "y": y,
                    "x0": left,
                    "x1": round(end, 2),
                    "coverage_pct": round(fraction * 100, 1),
                    "min_clearance": round(distance, 2),
                    "limit_y": limit_y,
                    "reason": reason,
                }
                return stroke, metrics

    return None, {
        "reason": "no_free_space",
        "x0": left,
        "x1": right,
        "limit_y": limit_y,
        "start_y": start_y,
        "ceiling": ceiling,
    }


def plan_underline_full_first(
    cm: Any,
    page: Any,
    request: Any,
) -> tuple[dict[str, Any], str]:
    """Plan mit `place_underline_full_first` statt fraction-inner/step-outer."""
    params = cm.map_to_underline_params(page, request)
    mode = params["mode"]
    page_dict = params["page"]
    color = params.get("color", "red")
    gap = float(params.get("gap") if params.get("gap") is not None else CLEARANCE)
    all_metrics: list[dict[str, Any]] = []

    if mode == "plan":
        lines = page_dict.get("lines") or []
        targets = list(dict.fromkeys(int(i) for i in (params.get("selection") or [])))
        if not targets:
            return (
                {
                    "strokes": [],
                    "lines": [],
                    "skipped": [],
                    "reason": "no_selection",
                    "metrics": [],
                },
                "underline_fix.plan_underline_full_first",
            )

        strokes: list[dict] = []
        drawn: list[int] = []
        skipped: list[dict] = []
        for index in targets:
            if not (0 <= index < len(lines)):
                skipped.append({"index": index, "reason": "unknown_line"})
                continue
            box = lines[index].get("bbox")
            if not box or len(box) != 4:
                skipped.append({"index": index, "reason": "unknown_line"})
                continue
            stroke, metrics = place_underline_full_first(
                page_dict,
                box,
                index,
                underline_width(box, params.get("width")),
                gap,
                limit_y=_next_line_top(lines, index),
            )
            if stroke is None:
                reason = metrics.get("reason", "no_free_space")
                if reason == "too_short":
                    skipped.append({"index": index, "reason": "too_short"})
                else:
                    skipped.append({"index": index, "reason": "no_free_space"})
                continue
            stroke["color"] = color
            strokes.append(stroke)
            drawn.append(index)
            all_metrics.append(metrics)

        reason = None if strokes else (skipped[0]["reason"] if skipped else "no_selection")
        return (
            {
                "strokes": strokes,
                "lines": drawn,
                "skipped": skipped,
                "reason": reason,
                "metrics": all_metrics,
            },
            "underline_fix.plan_underline_full_first",
        )

    if mode in ("place", "place_box"):
        box = params["box"]
        line_index = int(params["line_index"])
        stroke, metrics = place_underline_full_first(
            page_dict,
            box,
            line_index,
            underline_width(box, params.get("width")),
            gap,
            limit_y=params.get("limit_y"),
        )
        strokes = []
        skipped: list[dict[str, Any]] = []
        if stroke is not None:
            stroke["color"] = color
            strokes.append(stroke)
            all_metrics.append(metrics)
        else:
            reason_key = metrics.get("reason", "no_free_space")
            skipped.append({"index": line_index, "reason": reason_key})
        reason = None if strokes else (metrics.get("reason") or "no_free_space")
        return (
            {
                "strokes": strokes,
                "lines": [line_index] if strokes else [],
                "skipped": skipped,
                "reason": reason,
                "metrics": all_metrics[0] if len(all_metrics) == 1 else all_metrics,
            },
            "underline_fix.plan_underline_full_first",
        )

    return (
        {
            "strokes": [],
            "lines": [],
            "skipped": [],
            "reason": f"unsupported_mode:{mode}",
            "metrics": None,
        },
        "underline_fix.plan_underline_full_first",
    )


def plan_strikethrough(
    cm: Any,
    page: Any,
    request: Any,
) -> tuple[dict[str, Any], str]:
    """Durchstreichen: gerade Linie mittig durch das Zielrechteck."""
    resolved = page.resolve(request.target)
    if resolved.level in ("page", "point"):
        return (
            {
                "strokes": [],
                "lines": [],
                "skipped": [],
                "reason": "unsupported_target",
                "metrics": {"level": resolved.level, "reason": "unsupported_target"},
            },
            "underline_fix.plan_strikethrough",
        )

    x0, y0, x1, y1 = (float(v) for v in resolved.bbox.as_list())
    pad_x = 12.0
    left = x0 - pad_x
    right = x1 + pad_x
    y_mid = (y0 + y1) / 2.0
    line_index = resolved.line_index if resolved.line_index is not None else -1
    width = underline_width([x0, y0, x1, y1], request.style.width_px)
    stroke = {
        "points": _points(left, y_mid, right),
        "color": request.style.color,
        "width": width,
        "kind": KIND,
        "line": line_index,
    }
    return (
        {
            "strokes": [stroke],
            "lines": [line_index] if line_index >= 0 else [],
            "skipped": [],
            "reason": None,
            "metrics": {
                "y": round(y_mid, 2),
                "x0": round(left, 2),
                "x1": round(right, 2),
                "pad_x": pad_x,
            },
        },
        "underline_fix.plan_strikethrough",
    )


def render_annotation_preview(
    page: Any,
    strokes: list[dict],
    out_path: str | Path,
    scale: float = 0.5,
) -> str:
    """Seitenraster plus Annotation-Striche als PNG."""
    img, (ox, oy) = read_adapter_mod.render_page_image(page, scale=scale)
    draw = ImageDraw.Draw(img)
    rgb = read_adapter_mod._RGB  # noqa: SLF001 — gemeinsame Palette mit read_adapter

    for stroke in strokes:
        col = rgb.get(stroke.get("color", "black"), (0, 0, 0))
        w = max(1, int(round(float(stroke.get("width", 3.0)) * scale)))
        pts = [
            ((float(p[0]) - ox) * scale, (float(p[1]) - oy) * scale)
            for p in stroke.get("points") or []
        ]
        if len(pts) == 1:
            x, y = pts[0]
            draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=col)
        elif len(pts) >= 2:
            draw.line(pts, fill=col, width=w, joint="curve")
            for x, y in (pts[0], pts[-1]):
                draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=col)

    path = Path(out_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return str(path)