"""Tests für remarkable_atlas_mcp.render_crop."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

_REPO = Path(__file__).resolve().parents[2]
_CORPUS = _REPO / "corpus"
_MANIFEST = _CORPUS / "manifest.json"
_CANONICAL_HASH = (
    "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"
)

if str(_REPO) not in sys.path:
    sys.path.append(str(_REPO))

_MCP = _REPO / "mcp"
if str(_MCP) not in sys.path:
    sys.path.insert(0, str(_MCP))

from remarkable_atlas_mcp import read_adapter as ra  # noqa: E402
from remarkable_atlas_mcp import render_crop as rc  # noqa: E402

from canonical_model import BBox, RegionMetadataSpec, from_rm_file  # noqa: E402


def _manifest_pages() -> list[dict]:
    return json.loads(_MANIFEST.read_text(encoding="utf-8"))["pages"]


def _load_page(entry: dict):
    specs = None
    if "region_specs" in entry:
        specs = [
            RegionMetadataSpec(
                metadata_ref=r["metadata_ref"],
                content_type=r["content_type"],
                bbox=BBox(**r["bbox"]),
                label=r.get("label"),
            )
            for r in entry["region_specs"]
        ]
    return from_rm_file(
        _CORPUS / entry["file"],
        region_specs=specs,
        default_content_type=entry["primary_content_type"],
        page_uuid=entry["id"],
    )


def _has_non_white_pixels(img: Image.Image) -> bool:
    ext = img.convert("RGB").getextrema()
    return any(lo < 250 for lo, _hi in ext)


def test_marketing_bullets_line_zero_png_has_ink(tmp_path: Path):
    entry = next(e for e in _manifest_pages() if e["id"] == "01_marketing_bullets")
    page = ra.ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    out = tmp_path / "line0.png"
    res = rc.render_crop_impl(
        _CORPUS / entry["file"],
        {"kind": "element_id", "element_id": line.id},
        out_path=out,
        page_uuid=entry["id"],
    )
    assert res["methode"] == "render_crop"
    assert not res["fehlgeschlagen"]
    assert res["ergebnis"]["png_path"] == str(out)
    assert out.is_file()
    img = Image.open(out)
    assert img.width == res["ergebnis"]["width_px"] > 0
    assert img.height == res["ergebnis"]["height_px"] > 0
    assert res["ergebnis"]["stroke_count"] > 0
    assert _has_non_white_pixels(img)


def test_bwl_scrolled_overscan_dimensions_and_ink(tmp_path: Path):
    entry = next(e for e in _manifest_pages() if e["id"] == "04_bwl_scrolled_overscan")
    rm = _CORPUS / entry["file"]
    page = ra.ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    scale = 2.0
    pad = 25.0

    line_out = tmp_path / "line.png"
    line_res = rc.render_crop_impl(
        rm,
        {"kind": "element_id", "element_id": line.id},
        out_path=line_out,
        scale=scale,
        pad=pad,
        page_uuid=entry["id"],
    )
    assert not line_res["fehlgeschlagen"]
    bx = line.bbox
    strokes = ra._strokes_for_line(page, line, pad)
    frame = ra.content_frame(strokes, (bx.x0, bx.y0, bx.x1, bx.y1), pad)
    expected_w = max(1, int(round((frame[2] - frame[0]) * scale)))
    expected_h = max(1, int(round((frame[3] - frame[1]) * scale)))
    assert line_res["ergebnis"]["width_px"] == expected_w
    assert line_res["ergebnis"]["height_px"] == expected_h
    assert _has_non_white_pixels(Image.open(line_out))

    page_out = tmp_path / "page.png"
    page_res = rc.render_crop_impl(
        rm,
        {"kind": "element_id", "element_id": page.id},
        out_path=page_out,
        scale=scale,
        page_uuid=entry["id"],
    )
    assert not page_res["fehlgeschlagen"]
    rx0, ry0, rx1, ry1 = ra._render_bounds(page)
    assert page_res["ergebnis"]["width_px"] == max(1, int((rx1 - rx0) * scale))
    assert page_res["ergebnis"]["height_px"] == max(1, int((ry1 - ry0) * scale))
    assert page_res["ergebnis"]["target_bbox"] == pytest.approx([rx0, ry0, rx1, ry1])
    assert rx0 < 0 or ry1 > 2160
    assert _has_non_white_pixels(Image.open(page_out))


def test_underline_free_rect_color_and_base64(tmp_path: Path):
    entry = next(e for e in _manifest_pages() if e["id"] == "17_underline_real_x")
    page = ra.ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    box = line.bbox.as_list()
    out = tmp_path / "rect.png"
    res = rc.render_crop_impl(
        _CORPUS / entry["file"],
        {
            "kind": "rect",
            "bbox": {"x0": box[0], "y0": box[1], "x1": box[2], "y1": box[3]},
        },
        out_path=out,
        mono=False,
        include_base64=True,
        page_uuid=entry["id"],
    )
    assert not res["fehlgeschlagen"]
    assert res["ergebnis"]["base64_png"] is not None
    raw = base64.b64decode(res["ergebnis"]["base64_png"])
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert out.read_bytes() == raw
    img = Image.open(out).convert("RGB")
    assert _has_non_white_pixels(img)
    colors = {img.getpixel((x, y)) for y in range(img.height) for x in range(img.width)}
    colors.discard((255, 255, 255))
    assert colors, "erwartete sichtbare Striche im Ausschnitt"
    assert any(sum(c) < 700 for c in colors), "erwartete dunkle Tinte, nicht nur Hintergrund"


def test_unknown_element_id_in_fehlgeschlagen(tmp_path: Path):
    entry = _manifest_pages()[0]
    res = rc.render_crop_impl(
        _CORPUS / entry["file"],
        {"kind": "element_id", "element_id": "unknown-element-xyz"},
        out_path=tmp_path / "x.png",
        page_uuid=entry["id"],
    )
    assert res["methode"] == "render_crop"
    assert len(res["fehlgeschlagen"]) == 1
    assert res["fehlgeschlagen"][0]["methode"] == "resolve"
    assert "unknown-element-xyz" in res["fehlgeschlagen"][0]["grund"]


def test_canonical_model_hash_unchanged():
    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == _CANONICAL_HASH