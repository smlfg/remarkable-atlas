"""Tests für remarkable_atlas_mcp.circle_adapter."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CORPUS = _REPO / "corpus"
_MANIFEST = _CORPUS / "manifest.json"
_UNDERLINE = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/underline")

for path in (_REPO, _REPO / "mcp", _UNDERLINE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from remarkable_atlas_mcp import circle_adapter as ca  # noqa: E402

from canonical_model import (  # noqa: E402
    BBox,
    ElementRef,
    FreeRect,
    FreePoint,
    Point2D,
    UnsupportedTargetLevelError,
    WriteRequest,
    from_underline_page,
)
from underline_agent import page as page_mod  # noqa: E402
from underline_agent import write  # noqa: E402
from underline_agent.geometry import CLEARANCE, min_clearance  # noqa: E402


def _manifest_pages() -> list[dict]:
    return json.loads(_MANIFEST.read_text(encoding="utf-8"))["pages"]


def _load_underline_corpus(page_id: str):
    entry = next(e for e in _manifest_pages() if e["id"] == page_id)
    raw = page_mod.read_page(_CORPUS / entry["file"])
    if raw.get("source") is not None:
        raw = {**raw, "source": str(raw["source"])}
    return from_underline_page(raw, page_uuid=entry["id"]), raw, entry


def _write_request(target, **kwargs) -> WriteRequest:
    return WriteRequest(gesture="circle", target=target, **kwargs)


def _ellipse_bbox(points: list[list[float]]) -> list[float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _assert_ellipse_surrounds_box(box: list[float], pad_x: float, pad_y: float, points: list[list[float]]):
    x0, y0, x1, y1 = box
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    eb = _ellipse_bbox(points)
    assert eb[0] < x0 and eb[2] > x1
    assert eb[1] < y0 and eb[3] > y1
    assert abs(cx - (eb[0] + eb[2]) / 2) < pad_x * 0.5 + 8
    assert abs(cy - (eb[1] + eb[3]) / 2) < pad_y * 0.5 + 8
    assert x0 - eb[0] >= pad_x * 0.65
    assert eb[2] - x1 >= pad_x * 0.65
    assert y0 - eb[1] >= pad_y * 0.65
    assert eb[3] - y1 >= pad_y * 0.65


class TestTargetValidation:
    def test_rejects_page_target(self):
        page, _, _ = _load_underline_corpus("17_underline_real_x")
        req = _write_request(ElementRef(element_id=page.id))
        with pytest.raises(UnsupportedTargetLevelError):
            ca.map_to_circle_params(page, req)

    def test_rejects_point_target(self):
        page, _, _ = _load_underline_corpus("17_underline_real_x")
        req = _write_request(FreePoint(point=Point2D(x=100.0, y=200.0)))
        with pytest.raises(UnsupportedTargetLevelError):
            ca.map_to_circle_params(page, req)

    def test_rejects_live_inject(self):
        page, _, _ = _load_underline_corpus("17_underline_real_x")
        line = page.all_lines()[0]
        req = _write_request(
            ElementRef(element_id=line.id),
            delivery="live_inject",
        )
        with pytest.raises(ValueError):
            ca.map_to_circle_params(page, req)

    def test_accepts_line_block_region_rect(self):
        page, _, _ = _load_underline_corpus("17_underline_real_x")
        line = page.all_lines()[0]
        block = page.all_blocks()[0]
        region = page.regions[0]
        box = line.bbox.as_list()
        rect = FreeRect(bbox=BBox(x0=box[0], y0=box[1], x1=box[2], y1=box[3]))
        cases = [
            (ElementRef(element_id=line.id), line.bbox.as_list()),
            (ElementRef(element_id=block.id), block.bbox.as_list()),
            (ElementRef(element_id=region.id), region.bbox.as_list()),
            (rect, box),
        ]
        for target, expected_box in cases:
            params = ca.map_to_circle_params(page, _write_request(target))
            assert params["box"] == pytest.approx(expected_box, abs=1.0)
            assert "page" in params and params["pad_x"] == ca.DEFAULT_PAD_X


class TestEllipseGeometry:
    def test_ellipse_points_surround_synthetic_box(self):
        box = [200.0, 300.0, 620.0, 360.0]
        pad_x, pad_y = 18.0, 14.0
        pts = ca.ellipse_points(box, pad_x=pad_x, pad_y=pad_y)
        _assert_ellipse_surrounds_box(box, pad_x, pad_y, pts)
        assert len(pts) >= 40

    def test_planned_circle_clearance_on_sparse_page(self, tmp_path: Path):
        underline_fixtures = _UNDERLINE / "tests"
        if str(underline_fixtures) not in sys.path:
            sys.path.insert(0, str(underline_fixtures))
        from fixtures import build_page, temp_path  # noqa: WPS433

        path = build_page(temp_path("circle.rm"), rows=(400.0,))
        raw = page_mod.read_page(path)
        page = from_underline_page(raw)
        line = page.all_lines()[0]
        req = _write_request(ElementRef(element_id=line.id))
        plan = ca.plan_circle_request(page, req)
        assert plan["strokes"], plan
        stroke = plan["strokes"][0]
        _assert_ellipse_surrounds_box(line.bbox.as_list(), ca.DEFAULT_PAD_X, ca.DEFAULT_PAD_Y, stroke["points"])
        page_dict = ca.map_to_circle_params(page, req)["page"]
        outside = ca._circle_obstacles(page_dict["strokes"], line.bbox.as_list())
        assert min_clearance([stroke], outside) >= CLEARANCE


class TestCorpusCircle:
    def test_line_three_on_17_underline_real_x(self):
        page, _, _ = _load_underline_corpus("17_underline_real_x")
        lines = page.all_lines()
        assert len(lines) >= 3
        line = next(ln for ln in lines if ln.index == 3)
        plan = ca.plan_circle_request(page, _write_request(ElementRef(element_id=line.id)))
        assert plan["reason"] is None, plan
        assert plan["strokes"]
        box = line.bbox.as_list()
        stroke = plan["strokes"][0]
        _assert_ellipse_surrounds_box(box, plan["metrics"]["pad_x"], plan["metrics"]["pad_y"], stroke["points"])
        page_dict = plan["params"]["page"]
        user_strokes = [s for s in page_dict["strokes"] if s.get("author") == "user"]
        outside = ca._circle_obstacles(user_strokes, box)
        assert min_clearance([stroke], outside) >= CLEARANCE

    def test_scrolled_page_04_bwl(self):
        page, raw, _entry = _load_underline_corpus("04_bwl_scrolled_overscan")
        assert page.geometry.canvas_height > page.geometry.paper_height
        lines = page.all_lines()
        assert lines
        line = lines[min(2, len(lines) - 1)]
        plan = ca.plan_circle_request(page, _write_request(ElementRef(element_id=line.id)))
        assert plan["strokes"], plan
        stroke = plan["strokes"][0]
        _assert_ellipse_surrounds_box(
            line.bbox.as_list(),
            plan["metrics"]["pad_x"],
            plan["metrics"]["pad_y"],
            stroke["points"],
        )

    def test_append_strokes_roundtrip(self, tmp_path: Path):
        page, raw, entry = _load_underline_corpus("17_underline_real_x")
        line = next(ln for ln in page.all_lines() if ln.index == 3)
        plan = ca.plan_circle_request(page, _write_request(ElementRef(element_id=line.id)))
        assert plan["strokes"]
        src = _CORPUS / entry["file"]
        out = tmp_path / "circled.rm"
        result = write.append_strokes(str(src), plan["strokes"], str(out))
        assert result["prefix_identical"]
        assert result["layer"] == "Underline Agent"
        assert result["layer_created"]
        original = src.read_bytes()
        written = out.read_bytes()
        assert written[: len(original)] == original
        after = page_mod.read_page(str(out))
        agent = [s for s in after["strokes"] if s["author"] == "agent"]
        assert len(agent) >= 1
        assert any(s.get("color") == "red" for s in agent)


def test_canonical_model_hash_unchanged():
    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == "4e8e8700a6ca6233ce76569b3881be2554e61a3ff11ecfda21581b534c303f14"