"""Umkreis-Adapter: rote Ellipse um ein Ziel, kompatibel zu `underline_agent.write.append_strokes`."""
from __future__ import annotations

import hashlib
import math
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.append(str(_REPO_ROOT))

_UNDERLINE_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/underline")
if str(_UNDERLINE_ROOT) not in sys.path:
    sys.path.append(str(_UNDERLINE_ROOT))

from canonical_model import (  # noqa: E402
    ADAPTER_CAPABILITIES,
    CanonicalPage,
    WriteRequest,
    to_underline_page_dict,
)
from underline_agent.geometry import CLEARANCE, min_clearance  # noqa: E402
from underline_agent.plan import KIND, underline_width  # noqa: E402

DEFAULT_PAD_X = 32.0
DEFAULT_PAD_Y = 22.0
PAD_SCALE_STAGES = (1.0, 1.15, 1.3, 1.5, 1.75, 2.0)
SUPERELLIPSE_EXP = 3.2
MARGIN = 8.0
JITTER_AMPLITUDE = 0.018


def map_to_circle_params(page: CanonicalPage, request: WriteRequest) -> dict[str, Any]:
    """Parameter für `plan_circle` aus `WriteRequest`."""
    resolved = page.resolve(request.target)
    ADAPTER_CAPABILITIES["circle"].validate_target(
        resolved, page.geometry, delivery=request.delivery
    )
    box = resolved.bbox.as_list()
    line_index = resolved.line_index if resolved.line_index is not None else -1
    return {
        "page": to_underline_page_dict(page),
        "box": box,
        "line_index": line_index,
        "color": request.style.color,
        "width": request.style.width_px,
        "pad_x": DEFAULT_PAD_X,
        "pad_y": DEFAULT_PAD_Y,
        "gap": float(request.gap_px),
    }


def _wobble_seed(box: list[float]) -> int:
    payload = ",".join(f"{float(v):.2f}" for v in box)
    return int.from_bytes(hashlib.sha256(payload.encode()).digest()[:8], "big")


def _radius_wobble(angle: float, seed: int) -> float:
    """Leichte, deterministische Unregelmäßigkeit – wirkt handgezeichnet."""
    s = math.sin(angle * 4.7 + seed % 997 * 0.001)
    c = math.cos(angle * 3.1 + seed % 503 * 0.002)
    return 1.0 + JITTER_AMPLITUDE * (0.65 * s + 0.35 * c)


def ellipse_points(
    box: list[float],
    *,
    pad_x: float = DEFAULT_PAD_X,
    pad_y: float = DEFAULT_PAD_Y,
    steps: int = 48,
    overshoot: float = 0.12,
    width_limit: float | None = None,
    height_limit: float | None = None,
) -> list[list[float]]:
    """Glatte Ellipse um `box` mit Padding und leichtem Start/End-Overlap."""
    x0, y0, x1, y1 = (float(v) for v in box)
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    rx = max((x1 - x0) / 2.0 + pad_x, pad_x)
    ry = max((y1 - y0) / 2.0 + pad_y, pad_y)
    seed = _wobble_seed(box)
    total = 2.0 * math.pi * (1.0 + float(overshoot))
    count = max(8, int(steps))
    exp = 2.0 / SUPERELLIPSE_EXP
    points: list[list[float]] = []
    for i in range(count + 1):
        t = i / count
        ang = t * total
        scale = _radius_wobble(ang, seed)
        cos_a = math.cos(ang)
        sin_a = math.sin(ang)
        x = cx + rx * scale * math.copysign(abs(cos_a) ** exp, cos_a)
        y = cy + ry * scale * math.copysign(abs(sin_a) ** exp, sin_a)
        points.append([round(x, 2), round(y, 2)])
    if width_limit is not None or height_limit is not None:
        points = _clip_ellipse_to_limits(points, width_limit, height_limit)
    return points


def _clip_ellipse_to_limits(
    points: list[list[float]],
    width_limit: float | None,
    height_limit: float | None,
) -> list[list[float]]:
    """Seitenränder: Strich-Mitte leicht innerhalb der Canvas halten, ohne die Ellipse zu schrumpfen."""
    half = MARGIN
    lo_x = half if width_limit is not None else None
    hi_x = (float(width_limit) - half) if width_limit is not None else None
    lo_y = half if height_limit is not None else None
    hi_y = (float(height_limit) - half) if height_limit is not None else None
    out: list[list[float]] = []
    for p in points:
        x, y = float(p[0]), float(p[1])
        if lo_x is not None and hi_x is not None and lo_x < hi_x:
            x = min(max(x, lo_x), hi_x)
        if lo_y is not None and hi_y is not None and lo_y < hi_y:
            y = min(max(y, lo_y), hi_y)
        out.append([round(x, 2), round(y, 2)])
    return out


def _stroke_width(box: list[float], width: float | None) -> float:
    return underline_width(box, width)


def plan_circle(
    page_dict: dict[str, Any],
    box: list[float],
    *,
    line_index: int = -1,
    width: float | None = None,
    pad_x: float = DEFAULT_PAD_X,
    pad_y: float = DEFAULT_PAD_Y,
    color: str = "red",
    obstacles: tuple | list = (),
    gap: float | None = None,
) -> dict[str, Any]:
    """Ellipsen-Strich mit Freiraum-Prüfung wie `underline_agent.plan`."""
    clearance_need = CLEARANCE if gap is None else float(gap)
    width_px = _stroke_width(box, width)
    page_w = float(page_dict.get("width") or 0)
    page_h = float(page_dict.get("height") or 0)
    raw_existing = list(page_dict.get("strokes") or []) + list(obstacles or [])
    outside = _circle_obstacles(raw_existing, box)
    outside_ids = {id(s) for s in outside}
    inside = [s for s in raw_existing if id(s) not in outside_ids]
    inner_need = min(clearance_need, 8.0)
    best_metrics: dict[str, Any] = {
        "min_clearance": -math.inf,
        "inner_clearance": None,
        "pad_x": pad_x,
        "pad_y": pad_y,
    }
    fallback: dict[str, Any] | None = None
    best_relaxed: tuple[float, float, dict[str, Any]] | None = None
    stage0_candidate: dict[str, Any] | None = None
    cell = max(clearance_need, 32.0)

    clip_w, clip_h = _canvas_clip_limits(box, page_w, page_h)
    for scale in PAD_SCALE_STAGES:
        px = pad_x * scale
        py = pad_y * scale
        points = ellipse_points(
            box,
            pad_x=px,
            pad_y=py,
            width_limit=clip_w,
            height_limit=clip_h,
        )
        if not points:
            continue
        stroke = {
            "points": points,
            "color": color,
            "width": width_px,
            "kind": KIND,
            "line": line_index,
        }
        dist_out = min_clearance([stroke], outside, cell=cell)
        dist_in = min_clearance([stroke], inside, cell=cell) if inside else math.inf
        metrics = {
            "min_clearance": round(dist_out, 2) if not math.isinf(dist_out) else dist_out,
            "inner_clearance": None if math.isinf(dist_in) else round(dist_in, 2),
            "pad_x": px,
            "pad_y": py,
            "clearance_relaxed": False,
        }
        if stage0_candidate is None:
            stage0_candidate = {
                "strokes": [stroke],
                "box": list(box),
                "metrics": {
                    **metrics,
                    "clearance_relaxed": True,
                    "reason": "clearance_relaxed: bestmöglicher Kreis ohne Blockade gewählt",
                },
                "reason": None,
            }
        if not _fits_page_margins(stroke, page_w, page_h, width_px, box):
            continue
        best_metrics = metrics
        relaxed_candidate = {
            "strokes": [stroke],
            "box": list(box),
            "metrics": {
                **metrics,
                "clearance_relaxed": True,
                "reason": "clearance_relaxed: bestmöglicher Kreis ohne Blockade gewählt",
            },
            "reason": None,
        }
        score_in = dist_in if not math.isinf(dist_in) else 1e9
        if best_relaxed is None or (dist_out, score_in) > (best_relaxed[0], best_relaxed[1]):
            best_relaxed = (dist_out, score_in, relaxed_candidate)
        if dist_out >= clearance_need:
            if dist_in >= inner_need:
                return {
                    "strokes": [stroke],
                    "box": list(box),
                    "metrics": metrics,
                    "reason": None,
                }
            if fallback is None or (
                (metrics["inner_clearance"] or 0.0)
                > (fallback["metrics"]["inner_clearance"] or 0.0)
            ):
                fallback = {
                    "strokes": [stroke],
                    "box": list(box),
                    "metrics": metrics,
                    "reason": None,
                }

    if fallback is not None:
        return fallback
    if best_relaxed is not None:
        return best_relaxed[2]
    if stage0_candidate is not None:
        return stage0_candidate

    return {
        "strokes": [],
        "box": list(box),
        "metrics": best_metrics,
        "reason": "no_free_space",
    }


def _stroke_bbox(stroke: dict) -> list[float]:
    pts = stroke.get("points") or []
    if not pts:
        return [0.0, 0.0, 0.0, 0.0]
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def _contained_in(inner: list[float], box: list[float], slack: float = 4.0) -> bool:
    x0, y0, x1, y1 = (float(v) for v in box)
    return (
        inner[0] >= x0 - slack
        and inner[2] <= x1 + slack
        and inner[1] >= y0 - slack
        and inner[3] <= y1 + slack
    )


def _circle_obstacles(strokes: list[dict], box: list[float]) -> list[dict]:
    """Tinte innerhalb des Zielbereichs wird umkreist, nicht als Kollisionspartner gezählt."""
    out: list[dict] = []
    for s in strokes:
        bb = _stroke_bbox(s)
        if bb[2] <= bb[0] and bb[3] <= bb[1]:
            continue
        if _contained_in(bb, box):
            continue
        out.append(s)
    return out


def _canvas_clip_limits(
    box: list[float], page_w: float, page_h: float
) -> tuple[float | None, float | None]:
    """Overscan/Scroll: nicht an Papiergrenzen beschneiden, wenn das Ziel darüber hinausragt."""
    if page_w <= 0 or page_h <= 0:
        return None, None
    x0, y0, x1, y1 = (float(v) for v in box[:4])
    clip_w = None if x0 < 0.0 or x1 > page_w else page_w
    bottom_guard = DEFAULT_PAD_Y + MARGIN * 3
    clip_h = None if y1 > page_h - bottom_guard or y0 < bottom_guard else page_h
    return clip_w, clip_h


def _fits_page_margins(
    stroke: dict, page_w: float, page_h: float, width: float, box: list[float]
) -> bool:
    if page_w <= 0 or page_h <= 0:
        return True
    half = float(width) / 2.0 + MARGIN
    xs = [p[0] for p in stroke["points"]]
    ys = [p[1] for p in stroke["points"]]
    x0, y0, x1, y1 = (float(v) for v in box)
    edge_guard_x = DEFAULT_PAD_X + MARGIN * 3
    edge_guard_y = DEFAULT_PAD_Y + MARGIN * 3
    relax_x = x0 < 0.0 or x1 > page_w or x0 < edge_guard_x or x1 > page_w - edge_guard_x
    y_lo = half if y0 >= edge_guard_y else -MARGIN
    y_hi = page_h - half if y1 <= page_h - edge_guard_y else page_h + MARGIN
    ok_y = min(ys) >= y_lo and max(ys) <= y_hi
    if relax_x:
        slack = max(260.0, half * 8)
        return ok_y and min(xs) >= -slack and max(xs) <= page_w + slack
    return ok_y and min(xs) >= half and max(xs) <= page_w - half


def plan_circle_request(page: CanonicalPage, request: WriteRequest) -> dict[str, Any]:
    """`map_to_circle_params` + `plan_circle` in einem Schritt."""
    params = map_to_circle_params(page, request)
    plan = plan_circle(
        params["page"],
        params["box"],
        line_index=params["line_index"],
        width=params["width"],
        pad_x=params["pad_x"],
        pad_y=params["pad_y"],
        color=params["color"],
        gap=params.get("gap"),
    )
    return {**plan, "params": params}