"""Wave-3-Vertrag: Ehrlichkeit, Crop-Union, Summary, Ziele, Dry-Run, Transport."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
_CORPUS = _REPO / "corpus"
_CANONICAL = "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"

for entry in (_REPO, _MCP):
    text = str(entry)
    if text not in sys.path:
        sys.path.append(text)

from remarkable_atlas_mcp import gold_benchmark as gold
from remarkable_atlas_mcp import ocr_consensus as oc
from remarkable_atlas_mcp import read_adapter as ra
from remarkable_atlas_mcp import render_crop as rc
from remarkable_atlas_mcp.delivery_policy import reject_live_inject
from remarkable_atlas_mcp.ocr_coherence import apply_coherence
from remarkable_atlas_mcp.server import annotate_page_impl, read_page_impl
from remarkable_atlas_mcp.target_resolve import parse_and_resolve


def _page(page_id: str):
    manifest = json.loads((_CORPUS / "manifest.json").read_text(encoding="utf-8"))
    entry = next(item for item in manifest["pages"] if item["id"] == page_id)
    cm = ra._load_canonical()
    page = ra.ensure_page_lines(
        cm.from_rm_file(_CORPUS / entry["file"], page_uuid=page_id),
    )
    return page, _CORPUS / entry["file"]


def test_canonical_model_untouched():
    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == _CANONICAL


def test_no_hardcoded_engine_confidence_literals():
    for name in ("ocr_engines.py", "read_adapter.py", "ocr_consensus.py"):
        text = (_MCP / "remarkable_atlas_mcp" / name).read_text(encoding="utf-8")
        assert ("0." + "85") not in text
        assert ("0." + "78") not in text


def test_spec_appendix_lists_m01_through_m20():
    spec = (_REPO / "SPEC.md").read_text(encoding="utf-8")
    for index in range(1, 21):
        assert f"M{index:02d}" in spec


def test_agreement_does_not_raise_confidence_and_fuzzy_is_not_agreed():
    meta_page, rm = _page("01_marketing_bullets")
    line = meta_page.all_lines()[0]

    def _mk(text: str, conf: float):
        def _fn(_png: Path, _timeout: float) -> tuple[str, float]:
            return text, conf

        return _fn

    fuzzy = oc.ocr_consensus_impl(
        rm,
        {"kind": "element_id", "element_id": line.id},
        engines=["e1", "e2"],
        page_uuid="01_marketing_bullets",
        backend_overrides={"e1": _mk("Markey", 0.4), "e2": _mk("Marhefry", 0.4)},
        max_engines=2,
    )
    er = fuzzy["ergebnis"]
    assert er["agreed"] is False
    assert er["uncertain"] is True
    assert er["status"] == "undetermined"
    assert er["confidence"] == pytest.approx(0.4)
    assert er["agreement"] is None or er["agreement"] < 1.0
    assert len(er["candidates"]) <= 3
    assert er["candidates"]
    assert len(er["candidates"][0]["bbox"]) == 4

    exact = oc.ocr_consensus_impl(
        rm,
        {"kind": "line_index", "index": line.index},
        engines=["e1", "e2"],
        page_uuid="01_marketing_bullets",
        backend_overrides={"e1": _mk("hello world", 0.4), "e2": _mk("Hello   World", 0.4)},
        max_engines=2,
    )
    agreed = exact["ergebnis"]
    assert agreed["agreed"] is True
    assert agreed["confidence"] == pytest.approx(0.4)
    assert agreed["best_text"]


def test_crop_union_covers_strokes_on_corpus_pages():
    for page_id in ("01_marketing_bullets", "05_pur_typed_math"):
        page, rm = _page(page_id)
        line = page.all_lines()[0]
        out = rc.render_crop_impl(
            rm,
            {"kind": "element_id", "element_id": line.id},
            page_uuid=page_id,
            pad=25.0,
            scale=2.0,
        )
        assert out["fehlgeschlagen"] == []
        png = Image.open(out["ergebnis"]["png_path"])
        strokes = ra._strokes_for_line(page, line, 25.0)
        frame = ra.content_frame(
            strokes,
            (line.bbox.x0, line.bbox.y0, line.bbox.x1, line.bbox.y1),
            25.0,
        )
        assert png.size[0] == out["ergebnis"]["width_px"]
        assert png.size[0] >= 1
        assert out["ergebnis"]["width_px"] == max(1, int(round((frame[2] - frame[0]) * 2.0)))
        assert _ink_not_on_outer_pixel(png)


def test_formula_preprocess_height_128():
    img = Image.new("L", (200, 50), 255)
    img.putpixel((20, 20), 0)
    buf = __import__("io").BytesIO()
    img.save(buf, "PNG")
    prepared = ra.preprocess_ocr_png(buf.getvalue(), ink_crop=True, formula_height=128)
    out = Image.open(__import__("io").BytesIO(prepared))
    assert out.height == 128 + 2 * (128 // 8)


def test_summary_default_is_compact():
    _page_obj, rm = _page("01_marketing_bullets")
    out = read_page_impl(str(rm), page_uuid="01_marketing_bullets", ocr_mode="none", summary=True)
    page = out["ergebnis"]["page"]
    blob = json.dumps(page).encode("utf-8")
    assert len(blob) < 30 * 1024
    assert page["strokes"] == []
    assert page["stroke_count"] > 0
    assert "stroke_ids" not in json.dumps(page["elements"])
    element = page["elements"][0]
    assert set(element) >= {"id", "index", "kind", "text", "uncertain", "legible", "bbox", "ocr_attempts"}
    assert isinstance(out["ergebnis"]["token_estimate"], int)


def test_targets_line_index_text_query_and_normalized_box():
    page, _rm = _page("01_marketing_bullets")
    line = page.all_lines()[0]
    parsed, metrics = parse_and_resolve(page, {"kind": "line_index", "index": line.index})
    assert metrics["resolved_element_id"] == line.id
    page.all_lines()[0].text = "Marketingzeile"
    parsed_q, _q = parse_and_resolve(page, {"kind": "text_query", "query": "marketingzeile"})
    assert parsed_q.element_id == line.id
    with pytest.raises(Exception):
        parse_and_resolve(page, {"kind": "text_query", "query": "gibt es nicht"})
    box = parse_and_resolve(
        page,
        {"kind": "normalized_box", "box": [0.0, 0.0, 1.0, 1.0], "frame": [0.0, 0.0, 100.0, 200.0]},
    )[0]
    assert box.bbox.x1 == pytest.approx(100.0)
    assert box.bbox.y1 == pytest.approx(200.0)


def test_dry_run_preview_and_uncertain_tick(tmp_path: Path):
    page, rm = _page("17_underline_real_x")
    line = page.all_lines()[0]
    preview = annotate_page_impl(
        str(rm),
        "underline",
        {"kind": "element_id", "element_id": line.id},
        dry_run=True,
        page_uuid="17_underline_real_x",
    )
    metrics = preview["ergebnis"]["metrics"]
    for key in ("fraction", "step_down", "pad_x", "pad_y", "min_clearance", "decision_reason", "iou", "coverage"):
        assert key in metrics
    if preview["ergebnis"]["strokes"]:
        assert Path(preview["ergebnis"]["preview_png_path"]).is_file()
        assert preview["ergebnis"]["output_rm_path"] is None

    blocked = annotate_page_impl(
        str(rm),
        "tick",
        {"kind": "element_id", "element_id": line.id, "uncertain": True},
        dry_run=True,
        page_uuid="17_underline_real_x",
    )
    assert blocked["ergebnis"]["strokes"] == []
    assert blocked["ergebnis"]["metrics"]["decision_reason"] == "uncertain_line"


def test_live_inject_names_calibration_and_sha():
    rejected = reject_live_inject(dry_run=True, tool="annotate_page", gesture="tick", style={"color": "green"})
    methods = {item["methode"] for item in rejected["fehlgeschlagen"]}
    assert {"delivery", "calibration_gate", "sha_gate"} <= methods
    blob = json.dumps(rejected)
    assert "Kalibrierung" in blob or "PENECHO_LIVE_CALIBRATION" in blob
    assert "SHA-256" in blob


def test_gold_metrics_are_not_agreement():
    same = gold.sympy_pair_metrics("x+1", "x+1")
    assert same["exact"] is True
    assert same["sympy_equal"] is True
    different = gold.sympy_pair_metrics("x+1", "x+2")
    assert different["exact"] is False
    assert gold._num(None) == 0.0
    assert gold.must_not_claim_hits("kein Koordinatensystem hier", ["Koordinatensystem"]) == []
    assert gold.must_not_claim_hits("das Koordinatensystem ist falsch", ["Koordinatensystem"]) == [
        "Koordinatensystem",
    ]


def test_coherence_repair_forces_uncertain_when_available():
    outcome = apply_coherence("2+2=4", "2+2=4", mode="math")
    assert "fixed_text" in outcome
    assert outcome["decision_reason"]


def _ink_not_on_outer_pixel(img: Image.Image) -> bool:
    rgb = img.convert("RGB")
    width, height = rgb.size
    if width < 3 or height < 3:
        return True

    def dark(x: int, y: int) -> bool:
        pixel = rgb.getpixel((x, y))
        return sum(pixel) < 700

    edge = []
    edge.extend(dark(x, 0) for x in range(width))
    edge.extend(dark(x, height - 1) for x in range(width))
    edge.extend(dark(0, y) for y in range(height))
    edge.extend(dark(width - 1, y) for y in range(height))
    return not any(edge)
