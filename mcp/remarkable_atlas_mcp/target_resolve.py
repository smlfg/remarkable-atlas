"""Gemeinsame Zielauflösung vor dem eingefrorenen Canonical-Target.

`line_index`, `text_query` und `normalized_box` werden hier auf
`ElementRef` / `FreeRect` / `FreePoint` abgebildet. `canonical_model.py`
bleibt unverändert.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.append(str(_REPO_ROOT))


def _load_canonical() -> Any:
    if "canonical_model" in sys.modules:
        return sys.modules["canonical_model"]
    import canonical_model as mod

    return mod


def normalize_query(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def page_frame(page: Any) -> list[float]:
    """Papierrahmen inklusive Overscan/Scroll (Punkt-Union mit Seiten-BBox)."""
    x0, y0, x1, y1 = page.bbox.x0, page.bbox.y0, page.bbox.x1, page.bbox.y1
    for stroke in page.strokes:
        for point in stroke.points:
            x = float(point[0])
            y = float(point[1])
            x0 = min(x0, x)
            y0 = min(y0, y)
            x1 = max(x1, x)
            y1 = max(y1, y)
    return [float(x0), float(y0), float(x1), float(y1)]


def normalized_box_to_paper_px(box: list[float], frame: list[float]) -> list[float]:
    """Bildbruchteile 0..1 auf paper_px des Frames (min/max-normalisiert)."""
    if len(box) < 4 or len(frame) < 4:
        raise ValueError("normalized_box und frame brauchen je 4 Werte")
    fx0, fy0, fx1, fy1 = (float(v) for v in frame[:4])
    x0 = fx0 + float(box[0]) * (fx1 - fx0)
    y0 = fy0 + float(box[1]) * (fy1 - fy0)
    x1 = fx0 + float(box[2]) * (fx1 - fx0)
    y1 = fy0 + float(box[3]) * (fy1 - fy0)
    return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]


def paper_px_to_normalized(paper: list[float], frame: list[float]) -> list[float]:
    fx0, fy0, fx1, fy1 = (float(v) for v in frame[:4])
    dw = fx1 - fx0 or 1.0
    dh = fy1 - fy0 or 1.0
    return [
        (float(paper[0]) - fx0) / dw,
        (float(paper[1]) - fy0) / dh,
        (float(paper[2]) - fx0) / dw,
        (float(paper[3]) - fy0) / dh,
    ]


def _line_by_index(page: Any, index: int) -> Any:
    matches = [line for line in page.all_lines() if int(line.index) == int(index)]
    if not matches:
        cm = _load_canonical()
        raise cm.TargetNotFoundError(f"line_index {index} nicht auf der Seite")
    return matches[0]


def _lines_for_query(page: Any, query: str) -> list[Any]:
    needle = normalize_query(query)
    if not needle:
        raise ValueError("text_query ohne query")
    exact = [
        line
        for line in page.all_lines()
        if normalize_query(line.text) == needle and str(line.text or "").strip()
    ]
    if exact:
        return exact
    return [
        line
        for line in page.all_lines()
        if needle in normalize_query(line.text) and str(line.text or "").strip()
    ]


def parse_and_resolve(page: Any, raw: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    """Liefert ein kanonisches Target und Auflösungs-Metriken."""
    cm = _load_canonical()
    kind = raw.get("kind")
    metrics: dict[str, Any] = {
        "target_kind": kind,
        "resolved_line_index": None,
        "resolved_element_id": None,
        "match_count": None,
    }

    if kind == "element_id":
        metrics["resolved_element_id"] = raw.get("element_id")
        return cm.ElementRef(element_id=str(raw["element_id"])), metrics

    if kind == "rect":
        bbox = raw.get("bbox") or raw
        return cm.FreeRect(bbox=cm.BBox(**bbox)), metrics

    if kind == "point":
        point = raw.get("point") or raw
        return cm.FreePoint(point=cm.Point2D(**point)), metrics

    if kind == "line_index":
        if "index" in raw:
            index = int(raw["index"])
        elif "line_index" in raw:
            index = int(raw["line_index"])
        else:
            raise ValueError("line_index ohne index")
        line = _line_by_index(page, index)
        metrics["resolved_line_index"] = int(line.index)
        metrics["resolved_element_id"] = line.id
        metrics["match_count"] = 1
        return cm.ElementRef(element_id=line.id), metrics

    if kind == "text_query":
        query = str(raw.get("query") or raw.get("text") or "")
        matches = _lines_for_query(page, query)
        metrics["match_count"] = len(matches)
        if len(matches) == 0:
            raise cm.TargetNotFoundError(f"text_query ohne Treffer: {query!r}")
        if len(matches) > 1:
            indices = [int(line.index) for line in matches]
            raise ValueError(f"ambiguous_text_query indices={indices}")
        line = matches[0]
        metrics["resolved_line_index"] = int(line.index)
        metrics["resolved_element_id"] = line.id
        return cm.ElementRef(element_id=line.id), metrics

    if kind == "normalized_box":
        box = list(raw.get("box") or raw.get("normalized_box") or [])
        frame = raw.get("frame")
        if frame is None and isinstance(raw.get("relative_to"), dict):
            nested, _nested_metrics = parse_and_resolve(page, raw["relative_to"])
            resolved = page.resolve(nested)
            bbox = resolved.bbox
            frame = [bbox.x0, bbox.y0, bbox.x1, bbox.y1]
        if frame is None:
            frame = page_frame(page)
        paper = normalized_box_to_paper_px(box, list(frame))
        metrics["crop_frame"] = [float(v) for v in list(frame)[:4]]
        metrics["paper_bbox"] = paper
        return cm.FreeRect(
            bbox=cm.BBox(x0=paper[0], y0=paper[1], x1=paper[2], y1=paper[3]),
        ), metrics

    raise ValueError(f"Unbekanntes target.kind: {kind!r}")
