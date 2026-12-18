"""Tests für remarkable_atlas_mcp.ocr_engines."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
_CORPUS = _REPO / "corpus"
_MANIFEST = _CORPUS / "manifest.json"
_STRUCTURE_PY = Path(
    "/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline"
) / ".venv_structure" / "bin" / "python"

if str(_REPO) not in sys.path:
    sys.path.append(str(_REPO))
if str(_MCP) not in sys.path:
    sys.path.insert(0, str(_MCP))

from remarkable_atlas_mcp import ocr_engines as oe  # noqa: E402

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


def _stub_backend(text: str = "stub", conf: float = 0.9):
    def _fn(_png: Path, _timeout: float, _mode: str = "text") -> tuple[str, float]:
        return text, conf

    return _fn


def test_canonical_model_hash_unchanged():
    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"


def test_list_ocr_engines_impl_lists_all_ten():
    fake_tags = {
        "glm-ocr:q8_0",
        "qwen2.5vl:7b",
        "lfm3-vl:latest",
        "inkling-2-mini:latest",
        "gemma4:26b",
        "qwen3.6:35b-a3b",
        "qwen4:35b-a3b-nvfp4",
    }
    out = oe.list_ocr_engines_impl(ollama_tags_override=fake_tags)
    assert out["methode"] == "registry"
    engines = out["ergebnis"]["engines"]
    assert len(engines) == 10
    assert [e["id"] for e in engines] == [s.id for s in oe.OCR_ENGINES]
    assert out["ergebnis"]["available_count"] >= 0
    assert isinstance(out["fehlgeschlagen"], list)


@pytest.mark.parametrize("engine_id", [s.id for s in oe.OCR_ENGINES])
def test_run_single_ocr_each_engine_with_override(tmp_path: Path, engine_id: str):
    png = tmp_path / "x.png"
    png.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
        b"\x01\x01\x01\x00\x18\xdd\x8d\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    overrides = {engine_id: _stub_backend(f"ok-{engine_id}", 0.88)}
    attempt = oe.run_single_ocr(
        png,
        engine_id,
        mode="text",
        timeout_s=2.0,
        backend_overrides=overrides,
    )
    assert attempt.error is None
    assert attempt.text == f"ok-{engine_id}"
    assert attempt.engine == engine_id
    assert attempt.confidence is not None and attempt.confidence > 0.5


def test_run_single_ocr_captures_errors(tmp_path: Path):
    png = tmp_path / "y.png"
    png.write_bytes(b"not-png")

    def boom(_p: Path, _t: float, _m: str = "text"):
        raise TimeoutError("kaputt")

    attempt = oe.run_single_ocr(
        png,
        "glm_ocr",
        backend_overrides={"glm_ocr": boom},
        timeout_s=1.0,
    )
    assert attempt.error is not None
    assert "kaputt" in attempt.error
    assert attempt.text == ""


def test_score_ocr_confidence_readable_vs_gibberish():
    good = oe.score_ocr_confidence("Marketing Stichpunkte heute", 0.9)
    bad = oe.score_ocr_confidence("§$%@#!~`^&*+++", 0.9)
    empty = oe.score_ocr_confidence("", 0.9)
    assert empty == 0.0
    assert good > bad
    assert good >= 0.5
    assert bad < 0.55


def test_extract_ollama_text_uses_thinking_fallback():
    payload = {
        "response": "",
        "thinking": "Step by step...\nTranscription:\nHallo Welt",
    }
    assert oe._extract_ollama_text(payload) == "Hallo Welt"


def test_ocr_target_impl_element_id(tmp_path: Path):
    entry = next(e for e in _manifest_pages() if e["id"] == "01_marketing_bullets")
    from remarkable_atlas_mcp.read_adapter import ensure_page_lines

    page = ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    overrides = {"glm_ocr": _stub_backend("Zieltext", 0.91)}
    res = oe.ocr_target_impl(
        _CORPUS / entry["file"],
        {"kind": "element_id", "element_id": line.id},
        engine="glm_ocr",
        mode="text",
        page_uuid=entry["id"],
        backend_overrides=overrides,
        timeout_s=2.0,
    )
    assert res["methode"] == "glm_ocr"
    assert res["ergebnis"]["attempt"]["text"] == "Zieltext"
    assert len(res["ergebnis"]["target_bbox"]) == 4
    assert res["fehlgeschlagen"] == []


def test_ocr_target_impl_rect(tmp_path: Path):
    entry = next(e for e in _manifest_pages() if e["id"] == "01_marketing_bullets")
    from remarkable_atlas_mcp.read_adapter import ensure_page_lines

    page = ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    bbox = line.bbox.as_list()
    overrides = {"tesseract": _stub_backend("RectText", 0.8)}
    res = oe.ocr_target_impl(
        _CORPUS / entry["file"],
        {"kind": "rect", "bbox": {"x0": bbox[0], "y0": bbox[1], "x1": bbox[2], "y1": bbox[3]}},
        engine="tesseract",
        mode="text",
        page_uuid=entry["id"],
        backend_overrides=overrides,
        timeout_s=2.0,
    )
    assert res["ergebnis"]["attempt"]["text"] == "RectText"
    assert res["methode"] == "tesseract"


def _glm_ocr_available() -> bool:
    tags = oe.list_ocr_engines_impl().get("ergebnis", {}).get("engines", [])
    for e in tags:
        if e.get("id") == "glm_ocr" and e.get("available"):
            return True
    return False


@pytest.mark.skipif(not _glm_ocr_available(), reason="glm_ocr nicht verfügbar")
def test_glm_ocr_smoke_marketing_line0():
    entry = next(e for e in _manifest_pages() if e["id"] == "01_marketing_bullets")
    from remarkable_atlas_mcp.read_adapter import ensure_page_lines

    page = ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    res = oe.ocr_target_impl(
        _CORPUS / entry["file"],
        {"kind": "element_id", "element_id": line.id},
        engine="glm_ocr",
        mode="text",
        page_uuid=entry["id"],
        timeout_s=90.0,
    )
    assert res["ergebnis"]["attempt"]["error"] is None
    assert isinstance(res["ergebnis"]["attempt"]["text"], str)


@pytest.mark.skipif(
    not _STRUCTURE_PY.is_file(),
    reason="texteller .venv_structure python missing",
)
def test_texteller_formula_smoke_typed_math_line0():
    entry = next(e for e in _manifest_pages() if e["id"] == "05_pur_typed_math")
    from remarkable_atlas_mcp.read_adapter import ensure_page_lines

    page = ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    res = oe.ocr_target_impl(
        _CORPUS / entry["file"],
        {"kind": "element_id", "element_id": line.id},
        engine="texteller_formula",
        mode="math",
        page_uuid=entry["id"],
        timeout_s=120.0,
    )
    err = res["ergebnis"]["attempt"].get("error") or ""
    assert "latex2sympy2_extended" not in err
    if err:
        pytest.fail(f"texteller_formula smoke failed: {err}")