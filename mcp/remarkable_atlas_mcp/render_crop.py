"""PNG-Ausschnitte aus `.rm`-Seiten für MCP-Tool `render_crop`."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.append(str(_REPO_ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from canonical_model import (  # noqa: E402
    ElementRef,
    FreeRect,
    TargetNotFoundError,
    from_rm_file,
)
from remarkable_atlas_mcp import read_adapter as ra  # noqa: E402


def _parse_target(cm: Any, raw: dict[str, Any]) -> Any:
    kind = raw.get("kind")
    if kind == "element_id":
        return ElementRef(element_id=str(raw["element_id"]))
    if kind == "rect":
        bbox = raw.get("bbox") or raw
        return FreeRect(bbox=cm.BBox(**bbox))
    if kind == "point":
        pt = raw.get("point") or raw
        return cm.FreePoint(point=cm.Point2D(**pt))
    raise ValueError(f"Unbekanntes target.kind: {kind!r}")


def _stroke_ids_for_resolved(resolved: Any) -> list[str] | None:
    el = resolved.element
    level = resolved.level
    if level == "line" or level == "token":
        if el is not None:
            ids = list(getattr(el, "stroke_ids", ()) or ())
            return ids if ids else None
        return None
    if level == "region" and el is not None:
        ids = list(el.stroke_ids or [])
        return ids if ids else None
    if level == "block" and el is not None:
        ids: list[str] = []
        for ln in el.lines:
            ids.extend(ln.stroke_ids or [])
        return ids if ids else None
    return None


def _strokes_intersecting(
    page: Any,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    pad: float,
) -> list[Any]:
    out: list[Any] = []
    for s in page.strokes:
        if any(
            x0 - pad <= float(p[0]) <= x1 + pad and y0 - pad <= float(p[1]) <= y1 + pad
            for p in s.points
        ):
            out.append(s)
    return out


def _default_out_path(page: Any, resolved: Any, target: dict[str, Any]) -> Path:
    payload = json.dumps(target, sort_keys=True, default=str)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    crops = Path(tempfile.gettempdir()) / "remarkable_atlas_crops"
    crops.mkdir(parents=True, exist_ok=True)
    return crops / f"{page.id}_{resolved.level}_{digest}.png"


def _empty_ergebnis() -> dict[str, Any]:
    return {
        "png_path": None,
        "width_px": 0,
        "height_px": 0,
        "target_bbox": [],
        "stroke_count": 0,
        "base64_png": None,
    }


def _render_crop_image(
    page: Any,
    resolved: Any,
    *,
    scale: float,
    pad: float,
    mono: bool,
) -> tuple[bytes, dict[str, Any]]:
    level = resolved.level
    bbox = resolved.bbox

    if level == "page":
        rx0, ry0, rx1, ry1 = ra._render_bounds(page)
        strokes = list(page.strokes)
        width = max(1, int((rx1 - rx0) * scale))
        height = max(1, int((ry1 - ry0) * scale))
        dx, dy = rx0, ry0
        target_bbox = [rx0, ry0, rx1, ry1]
    else:
        x0, y0, x1, y1 = bbox.x0, bbox.y0, bbox.x1, bbox.y1
        stroke_ids = _stroke_ids_for_resolved(resolved)
        by_id = {s.id: s for s in page.strokes}
        if stroke_ids:
            strokes = [by_id[sid] for sid in stroke_ids if sid in by_id]
        else:
            strokes = _strokes_intersecting(page, x0, y0, x1, y1, pad)
        width = max(1, int((x1 - x0 + 2 * pad) * scale))
        height = max(1, int((y1 - y0 + 2 * pad) * scale))
        dx, dy = x0 - pad, y0 - pad
        target_bbox = [x0, y0, x1, y1]

    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    ra._draw_strokes(draw, strokes, dx=dx, dy=dy, scale=scale, mono=mono)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    meta = {
        "width_px": width,
        "height_px": height,
        "target_bbox": target_bbox,
        "stroke_count": len(strokes),
    }
    return buf.getvalue(), meta


def render_crop_impl(
    rm_path: str | Path,
    target: dict[str, Any],
    *,
    out_path: str | Path | None = None,
    scale: float = 2.0,
    pad: float = 25.0,
    mono: bool = True,
    page_uuid: str | None = None,
    include_base64: bool = False,
) -> dict[str, Any]:
    fehlgeschlagen: list[dict[str, str]] = []
    import canonical_model as cm

    try:
        page = from_rm_file(str(rm_path), page_uuid=page_uuid)
    except Exception as exc:
        fehlgeschlagen.append({"methode": "from_rm_file", "grund": str(exc)})
        return {
            "ergebnis": _empty_ergebnis(),
            "methode": "render_crop",
            "fehlgeschlagen": fehlgeschlagen,
        }

    page = ra.ensure_page_lines(page)

    try:
        parsed = _parse_target(cm, target)
    except Exception as exc:
        fehlgeschlagen.append({"methode": "target", "grund": str(exc)})
        return {
            "ergebnis": _empty_ergebnis(),
            "methode": "render_crop",
            "fehlgeschlagen": fehlgeschlagen,
        }

    try:
        resolved = page.resolve(parsed)
    except TargetNotFoundError as exc:
        fehlgeschlagen.append({"methode": "resolve", "grund": str(exc)})
        return {
            "ergebnis": _empty_ergebnis(),
            "methode": "render_crop",
            "fehlgeschlagen": fehlgeschlagen,
        }
    except Exception as exc:
        fehlgeschlagen.append({"methode": "resolve", "grund": str(exc)})
        return {
            "ergebnis": _empty_ergebnis(),
            "methode": "render_crop",
            "fehlgeschlagen": fehlgeschlagen,
        }

    try:
        png_bytes, meta = _render_crop_image(
            page, resolved, scale=scale, pad=pad, mono=mono
        )
    except Exception as exc:
        fehlgeschlagen.append({"methode": "render", "grund": str(exc)})
        return {
            "ergebnis": _empty_ergebnis(),
            "methode": "render_crop",
            "fehlgeschlagen": fehlgeschlagen,
        }

    dest = Path(out_path) if out_path is not None else _default_out_path(page, resolved, target)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(png_bytes)

    b64: str | None = None
    if include_base64:
        b64 = base64.b64encode(png_bytes).decode("ascii")

    return {
        "ergebnis": {
            "png_path": str(dest),
            "width_px": meta["width_px"],
            "height_px": meta["height_px"],
            "target_bbox": meta["target_bbox"],
            "stroke_count": meta["stroke_count"],
            "base64_png": b64,
        },
        "methode": "render_crop",
        "fehlgeschlagen": fehlgeschlagen,
    }