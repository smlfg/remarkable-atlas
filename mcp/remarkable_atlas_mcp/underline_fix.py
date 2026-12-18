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
from underline_agent import tick as tick_mod  # noqa: E402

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

    cell = max(float(gap), 32.0)
    existing = list(page_dict.get("strokes") or []) + list(obstacles or [])

    if start_y <= ceiling:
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
                        "clearance_relaxed": False,
                        "limit_y": limit_y,
                        "reason": reason,
                    }
                    return stroke, metrics

    # Priorität 2 (weiche Präferenz): niemals an engem Abstand blockieren —
    # volle Breite beibehalten und die Position mit größtem Abstand wählen.
    candidate_ys: list[tuple[int, float]] = []
    if start_y <= ceiling:
        for step in range(MAX_DOWN + 1):
            y = start_y + step * STEP_DOWN
            if y > ceiling:
                break
            candidate_ys.append((step, y))
    else:
        page_bottom = max(y1 + half, height_px - MARGIN - half)
        if limit_y is not None and limit_y > y1:
            mid_y = (y1 + limit_y) / 2.0
            candidate_ys.append((0, min(mid_y, page_bottom)))
        candidate_ys.append((0, min(start_y, page_bottom)))

    best_stroke: dict | None = None
    best_dist = float("-inf")
    best_step = 0
    best_y = candidate_ys[0][1]
    for step, y in candidate_ys:
        stroke = {
            "points": _points(left, y, right),
            "color": COLOR,
            "width": width,
            "kind": KIND,
            "line": index,
        }
        distance = min_clearance([stroke], existing, cell=cell)
        if distance > best_dist:
            best_dist = distance
            best_stroke = stroke
            best_step = step
            best_y = y

    assert best_stroke is not None
    return best_stroke, {
        "fraction": 1.0,
        "step": best_step,
        "y": round(best_y, 2),
        "x0": left,
        "x1": round(right, 2),
        "coverage_pct": 100.0,
        "min_clearance": round(best_dist, 2),
        "clearance_relaxed": True,
        "limit_y": limit_y,
        "reason": "clearance_relaxed: bestmöglicher Abstand ohne Blockade gewählt",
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


def _stroke_bbox(stroke: dict[str, Any]) -> list[float] | None:
    pts = stroke.get("points") or []
    if not pts:
        return None
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def _boxes_overlap(a: list[float], b: list[float], slack: float = 0.0) -> bool:
    return (
        a[0] <= b[2] + slack
        and a[2] >= b[0] - slack
        and a[1] <= b[3] + slack
        and a[3] >= b[1] - slack
    )


def _is_checkbox_like_box(box: list[float], *, min_size: float = 25.0, max_size: float = 220.0) -> bool:
    bw = float(box[2]) - float(box[0])
    bh = float(box[3]) - float(box[1])
    if bw < min_size or bh < min_size or bw > max_size or bh > max_size:
        return False
    ratio = bw / bh
    return 0.55 <= ratio <= 1.8


def find_checkbox_bbox(
    page_dict: dict[str, Any],
    search_bbox: list[float],
) -> list[float] | None:
    """Sucht eine handgezeichnete Checkbox `[ ]` innerhalb eines Zeilen-/Regions-Rechtecks."""
    sx0, sy0, sx1, sy1 = (float(v) for v in search_bbox)
    search_pad = 24.0
    query = [sx0 - search_pad, sy0 - search_pad, sx1 + search_pad, sy1 + search_pad]

    candidates: list[tuple[list[float], dict[str, Any]]] = []
    for stroke in page_dict.get("strokes") or []:
        if stroke.get("author") == "agent":
            continue
        bb = _stroke_bbox(stroke)
        if bb is None:
            continue
        w = bb[2] - bb[0]
        h = bb[3] - bb[1]
        if w > 240.0 or h > 240.0:
            continue
        if _boxes_overlap(bb, query, slack=0.0):
            candidates.append((bb, stroke))

    if not candidates:
        return None

    # Union-Find über nahe Striche (z. B. 1–4 Striche einer Box).
    n = len(candidates)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    cluster_slack = 10.0
    for i in range(n):
        for j in range(i + 1, n):
            if _boxes_overlap(candidates[i][0], candidates[j][0], slack=cluster_slack):
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    # Sowohl ganze Cluster als auch große Einzelstriche (1-Strich-Kästchen) bewerten.
    boxes_to_score: list[tuple[list[float], list[dict[str, Any]]]] = []
    for idxs in groups.values():
        bbs = [candidates[i][0] for i in idxs]
        grp_box = [
            min(b[0] for b in bbs),
            min(b[1] for b in bbs),
            max(b[2] for b in bbs),
            max(b[3] for b in bbs),
        ]
        boxes_to_score.append((grp_box, [candidates[i][1] for i in idxs]))
        if len(idxs) > 1:
            for i in idxs:
                boxes_to_score.append((candidates[i][0], [candidates[i][1]]))

    best_box: list[float] | None = None
    best_score = float("-inf")
    for box, strokes_in in boxes_to_score:
        w = box[2] - box[0]
        h = box[3] - box[1]
        if not (36.0 <= w <= 190.0 and 36.0 <= h <= 190.0):
            continue
        ratio = w / h
        if not (0.55 <= ratio <= 1.75):
            continue
        # Innenraum prüfen: eine leere Checkbox hat fast alle Punkte am Rand, nicht im Zentrum.
        cx = (box[0] + box[2]) / 2.0
        cy = (box[1] + box[3]) / 2.0
        inner_rx = w * 0.22
        inner_ry = h * 0.22
        total_pts = 0
        inner_pts = 0
        for st in strokes_in:
            for pt in st.get("points") or []:
                total_pts += 1
                if abs(float(pt[0]) - cx) <= inner_rx and abs(float(pt[1]) - cy) <= inner_ry:
                    inner_pts += 1
        hollow_ratio = 1.0 - (inner_pts / total_pts) if total_pts > 0 else 0.0
        if hollow_ratio < 0.70:
            continue
        aspect_score = min(w, h) / max(w, h)
        area_score = min(1.0, (w * h) / 7000.0)
        score = hollow_ratio * 2.2 + aspect_score * 1.5 + area_score * 1.0
        if score > best_score:
            best_score = score
            best_box = [round(v, 2) for v in box]

    return best_box


def plan_checkbox_tick(
    cm: Any,
    page: Any,
    request: Any,
    *,
    default_color: str = "green",
    color_override: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Setzt einen Haken zentriert IN eine Checkbox (direkte Box oder erkannt in einer Zeile)."""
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
            "underline_fix.plan_checkbox_tick",
        )

    box = [float(v) for v in resolved.bbox.as_list()]
    page_dict = cm.to_underline_page_dict(page)
    line_index = resolved.line_index if resolved.line_index is not None else -1

    if _is_checkbox_like_box(box):
        checkbox_box = box
        detection = "direct_box"
    else:
        found = find_checkbox_bbox(page_dict, box)
        if found is not None:
            checkbox_box = found
            detection = "detected_checkbox"
        else:
            checkbox_box = box
            detection = "fallback_center"

    cx0, cy0, cx1, cy1 = checkbox_box
    cbw = max(1.0, cx1 - cx0)
    cbh = max(1.0, cy1 - cy0)
    cx = (cx0 + cx1) / 2.0
    cy = (cy0 + cy1) / 2.0
    size = max(24.0, min(cbw, cbh) * 0.68)
    width = (
        float(request.style.width_px)
        if request.style.width_px is not None
        else max(4.0, min(6.0, round(size * 0.12, 2)))
    )
    color = color_override or default_color
    stroke = {
        "points": tick_mod.tick_points(cx, cy, size),
        "color": color,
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
                "detection": detection,
                "checkbox_bbox": [round(v, 2) for v in checkbox_box],
                "center": [round(cx, 2), round(cy, 2)],
                "size": round(size, 2),
                "clearance_relaxed": True,
            },
        },
        "underline_fix.plan_checkbox_tick",
    )


def plan_tick_smart(
    cm: Any,
    page: Any,
    request: Any,
    *,
    color_override: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Haken: bei quadratischem Ziel-Rechteck IN die Box, sonst neben die Zeile ohne Blockade."""
    resolved = page.resolve(request.target)
    if resolved.level == "rect" and _is_checkbox_like_box(resolved.bbox.as_list()):
        return plan_checkbox_tick(
            cm,
            page,
            request,
            default_color=tick_mod.COLOR,
            color_override=color_override,
        )

    params = cm.map_to_tick_params(page, request)
    page_dict = params["page"]
    lines = params["lines"]
    selection = params.get("selection") or []

    agreed_plan = False
    if selection:
        by_index = {int(ln["index"]): ln for ln in lines}
        agreed_plan = all(
            by_index.get(int(i), {}).get("agreed")
            and not by_index.get(int(i), {}).get("unreadable")
            for i in selection
            if int(i) in by_index
        )

    if agreed_plan and selection:
        out = tick_mod.plan_ticks(page_dict, lines, selection)
        if color_override:
            for st in out.get("strokes") or []:
                st["color"] = color_override
        if out.get("strokes"):
            return out, "underline_agent.tick.plan_ticks"

    box = [float(v) for v in params["box"]]
    line_index = int(selection[0]) if selection else -1
    stroke = tick_mod.tick_stroke(page_dict, box, line_index)
    if stroke is not None:
        if color_override:
            stroke["color"] = color_override
        return (
            {
                "strokes": [stroke],
                "lines": [line_index] if line_index >= 0 else [],
                "skipped": [],
                "reason": None,
                "metrics": {"clearance_relaxed": False},
            },
            "underline_agent.tick.tick_stroke",
        )

    # Weiche Präferenz: wenn neben der Zeile kein strikter Abstand frei ist, trotzdem platzieren.
    x0, y0, x1, y1 = box
    page_w = float(page_dict.get("width") or 1620.0)
    page_h = float(page_dict.get("height") or 2160.0)
    size = tick_mod.SIZE
    half = 0.58 * size + tick_mod.WIDTH / 2.0
    cy = min(max((y0 + y1) / 2.0, tick_mod.MARGIN + half), page_h - tick_mod.MARGIN - half)
    right_cx = x1 + tick_mod.GAP + half
    if right_cx + half <= page_w - tick_mod.MARGIN:
        cx = right_cx
    else:
        left_cx = x0 - tick_mod.GAP - half
        cx = left_cx if left_cx - half >= tick_mod.MARGIN else min(right_cx, page_w - tick_mod.MARGIN - half)
    fallback_stroke = {
        "points": tick_mod.tick_points(cx, cy, size),
        "color": color_override or tick_mod.COLOR,
        "width": tick_mod.WIDTH,
        "kind": KIND,
        "line": line_index,
    }
    return (
        {
            "strokes": [fallback_stroke],
            "lines": [line_index] if line_index >= 0 else [],
            "skipped": [],
            "reason": None,
            "metrics": {
                "clearance_relaxed": True,
                "center": [round(cx, 2), round(cy, 2)],
                "reason": "clearance_relaxed: Haken trotz engem Abstand platziert",
            },
        },
        "underline_fix.plan_tick_smart",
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