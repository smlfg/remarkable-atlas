"""Tests für remarkable_atlas_mcp.read_adapter."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from PIL import Image

_REPO = Path(__file__).resolve().parents[2]
_CORPUS = _REPO / "corpus"
_MANIFEST = _CORPUS / "manifest.json"
_VISION_BIN = Path(
    "/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline/ocr/vision_ocr"
)

if str(_REPO) not in sys.path:
    sys.path.append(str(_REPO))

_MCP = _REPO / "mcp"
if str(_MCP) not in sys.path:
    sys.path.insert(0, str(_MCP))

from remarkable_atlas_mcp import read_adapter as ra  # noqa: E402

from canonical_model import (  # noqa: E402
    BBox,
    RegionMetadataSpec,
    from_rm_file,
)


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


def _stub_backend(text: str = "stub-line", conf: float = 0.9):
    def _fn(_png: Path, _timeout: float) -> tuple[str, float]:
        return text, conf

    return _fn


def test_render_line_crop_produces_png_bytes():
    entry = next(e for e in _manifest_pages() if e["id"] == "01_marketing_bullets")
    page = ra.ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    blob = ra.render_line_crop(page, line)
    assert blob[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(blob) > 200


def test_render_page_png_overscan_scroll(tmp_path: Path):
    for page_id in ("03_papiercode_python", "04_bwl_scrolled_overscan"):
        entry = next(e for e in _manifest_pages() if e["id"] == page_id)
        page = ra.ensure_page_lines(_load_page(entry))
        out = tmp_path / f"{page_id}.png"
        ra.render_page_png(page, out, scale=0.35)
        assert out.is_file()
        assert page.png_path == str(out)
        img = Image.open(out)
        assert img.width > 0 and img.height > 0


def test_ocr_failover_chain(tmp_path: Path):
    entry = next(e for e in _manifest_pages() if e["id"] == "02_architektur_ebenen")
    page = ra.ensure_page_lines(_load_page(entry))

    calls: list[str] = []

    def vision_fail(_p: Path, _t: float):
        raise TimeoutError("vision down")

    def glm_ok(_p: Path, _t: float):
        calls.append("glm")
        return "GlmText", 0.88

    overrides = {
        "minimal_ocr_vision": vision_fail,
        "glm_ocr": glm_ok,
        "qwen2_5vl": _stub_backend("qwen"),
    }
    result = ra.enrich_page_text(
        page,
        strategies=["minimal_ocr_vision", "glm_ocr", "qwen2_5vl"],
        timeout_s=5.0,
        backend_overrides=overrides,
    )
    assert calls == ["glm"] * len(page.all_lines())
    assert result["methode"] == "glm_ocr"
    assert any(f["methode"] == "minimal_ocr_vision" for f in result["fehlgeschlagen"])
    for ln in result["page"].all_lines():
        assert ln.text == "GlmText"
        assert ln.provenance.text_source == "ocr"
        assert ln.provenance.text_confidence == pytest.approx(0.88)
        assert ln.tokens == []
        assert ln.agreed is False


def test_required_text_fields_all_corpus_pages():
    overrides = {"minimal_ocr_vision": _stub_backend("korpus")}
    for entry in _manifest_pages():
        page = ra.ensure_page_lines(_load_page(entry))
        assert page.all_lines(), entry["id"]
        enriched = ra.enrich_page_text(page, backend_overrides=overrides, timeout_s=1.0)
        p = enriched["page"]
        lines = p.all_lines()
        assert len(lines) >= 1, entry["id"]
        for ln in lines:
            assert ln.text, entry["id"]
            assert ln.provenance.text_source == "ocr"
            assert ln.provenance.text_confidence is not None
            assert ln.tokens == []
        for blk in p.all_blocks():
            if blk.lines:
                assert blk.text, entry["id"]
        for reg in p.regions:
            if reg.content_type == "text" and hasattr(reg.payload, "plain_text"):
                assert reg.payload.plain_text, entry["id"]


def test_read_page_from_rm_structure(tmp_path: Path):
    entry = _manifest_pages()[0]
    out = tmp_path / "page.png"
    res = ra.read_page_from_rm(
        _CORPUS / entry["file"],
        default_content_type=entry["primary_content_type"],
        page_uuid=entry["id"],
        png_out_path=out,
        backend_overrides={"minimal_ocr_vision": _stub_backend("hello")},
        timeout_s=1.0,
    )
    assert "ergebnis" in res and "page" in res
    assert res["ergebnis"]["png_path"] == str(out)
    assert res["ergebnis"]["text"]


@pytest.mark.skipif(not _VISION_BIN.is_file(), reason="vision_ocr binary missing")
def test_vision_ocr_smoke_on_corpus_samples(tmp_path: Path):
    for page_id in ("01_marketing_bullets", "17_underline_real_x"):
        entry = next(e for e in _manifest_pages() if e["id"] == page_id)
        page = ra.ensure_page_lines(_load_page(entry))
        line = page.all_lines()[0]
        png = ra.render_line_crop(page, line)
        assert png
        p = tmp_path / f"{page_id}.png"
        p.write_bytes(png)
        text, conf = ra._default_minimal_ocr_vision(p, timeout_s=60.0)
        assert isinstance(text, str)
        assert conf is None


def test_formula_python_points_at_structure_venv():
    assert ".venv_structure/bin/python" in ra._FORMULA_TT_PY.as_posix()


def test_sync_region_text_fields_second_call_does_not_duplicate():
    entry = next(e for e in _manifest_pages() if e["id"] == "01_marketing_bullets")
    page = ra.ensure_page_lines(_load_page(entry))
    for line in page.all_lines():
        line.text = "Zeile"
    ra._sync_region_text_fields(page)
    first = {
        reg.id: reg.payload.plain_text
        for reg in page.regions
        if reg.payload is not None and hasattr(reg.payload, "plain_text")
    }
    assert first
    assert all("Zeile" in text for text in first.values())
    ra._sync_region_text_fields(page)
    second = {
        reg.id: reg.payload.plain_text
        for reg in page.regions
        if reg.payload is not None and hasattr(reg.payload, "plain_text")
    }
    assert second == first


def test_canonical_model_hash_unchanged():
    import hashlib

    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"

@pytest.mark.parametrize("output, expected", [("guess", None), (("guess", None), None),
                                              (("guess", 0.87), 0.87)])
def test_override_confidence(output, expected):
    backend = ra._resolve_backend("minimal_ocr_vision", {"minimal_ocr_vision": lambda *_: output})
    assert backend(Path("unused"), 1) == ("guess", expected)
