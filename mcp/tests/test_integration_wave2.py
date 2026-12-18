"""Abnahme: neun MCP-Tools, kompakter Dump, Konsens-Versuche, Datei-Kette ohne Tablet-Schreibzugriff."""

from __future__ import annotations

import asyncio
import inspect
import json
import shutil
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
_CORPUS = _REPO / "corpus"
_OCR_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline")
_STRUCTURE_PY = _OCR_ROOT / ".venv_structure" / "bin" / "python"

for entry in (_REPO, _MCP):
    s = str(entry)
    if s not in sys.path:
        sys.path.insert(0, s)

from canonical_model import CanonicalPage, OcrAttempt, from_rm_file  # noqa: E402
from remarkable_atlas_mcp.ocr_consensus import ocr_consensus_impl  # noqa: E402
from remarkable_atlas_mcp.ocr_engines import list_ocr_engines_impl  # noqa: E402
from remarkable_atlas_mcp.read_adapter import ensure_page_lines  # noqa: E402
from remarkable_atlas_mcp.server import (  # noqa: E402
    append_text,
    list_ocr_engines,
    ocr_consensus,
    ocr_target,
    push_page_safe,
    read_page_impl,
    render_crop,
    server,
)

_EXPECTED_TOOLS = {
    "health",
    "read_page",
    "annotate_page",
    "list_ocr_engines",
    "ocr_target",
    "ocr_consensus",
    "render_crop",
    "append_text",
    "push_page_safe",
    "draw_live_evdev",
    "find_notebook_pages",
    "watch_pen_start",
    "watch_pen_read",
    "watch_pen_stop",
    "report_issue",
}


def _manifest_entry(page_id: str) -> dict:
    manifest = json.loads((_CORPUS / "manifest.json").read_text(encoding="utf-8"))
    return next(item for item in manifest["pages"] if item["id"] == page_id)


def _rm(page_id: str) -> Path:
    return _CORPUS / _manifest_entry(page_id)["file"]


def _line_target(page_id: str) -> dict:
    entry = _manifest_entry(page_id)
    page = ensure_page_lines(
        from_rm_file(_rm(page_id), page_uuid=entry["id"], default_content_type=entry["primary_content_type"])
    )
    line = page.all_lines()[0]
    return {"kind": "element_id", "element_id": line.id}


def _fake_attempt(engine: str, *, mode: str) -> OcrAttempt:
    source = "hybrid" if engine == "texteller_formula" or mode == "math" else "ocr"
    return OcrAttempt(
        engine=engine,
        source=source,
        text="konsens-zeile",
        confidence=0.91,
        duration_ms=1.0,
    )


def test_server_registers_exactly_fifteen_tools():
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert names == _EXPECTED_TOOLS
    schema = next(tool.input_schema for tool in tools if tool.name == "read_page")
    assert schema["properties"]["ocr_mode"]["default"] == "fast"
    assert schema["properties"]["summary"]["default"] is True
    signature = inspect.signature(read_page_impl)
    assert signature.parameters["include_strokes"].default is False
    assert signature.parameters["summary"].default is True
    assert signature.parameters["ocr_mode"].default == "fast"


def test_read_page_compact_dump_is_small_and_valid(monkeypatch: pytest.MonkeyPatch):
    import remarkable_atlas_mcp.read_adapter as ra

    def _ok(_png: Path, _timeout: float) -> tuple[str, float]:
        return "kompakt", 0.9

    for name in (
        "_default_minimal_ocr_vision",
        "_default_minimal_ocr_formula",
        "_default_glm_ocr",
        "_default_qwen_vlm",
    ):
        monkeypatch.setattr(ra, name, _ok)

    page_id = "17_underline_real_x"
    rm_path = _rm(page_id)
    expected_strokes = len(from_rm_file(rm_path, page_uuid=page_id).strokes)

    compact = read_page_impl(
        str(rm_path),
        page_uuid=page_id,
        ocr_mode="fast",
        include_strokes=False,
        summary=False,
    )
    compact_page = compact["ergebnis"]["page"]
    compact_bytes = len(json.dumps(compact_page).encode("utf-8"))
    assert compact_bytes < 30 * 1024
    assert compact_page["strokes"] == []
    assert compact_page["stroke_count"] == expected_strokes
    validated = CanonicalPage.model_validate(compact_page)
    assert validated.stroke_count == expected_strokes

    full = read_page_impl(
        str(rm_path),
        page_uuid=page_id,
        ocr_mode="fast",
        include_strokes=True,
        summary=False,
    )
    full_page = full["ergebnis"]["page"]
    assert len(full_page["strokes"]) == expected_strokes
    assert len(json.dumps(full_page).encode("utf-8")) > compact_bytes
    CanonicalPage.model_validate(full_page)


def test_read_page_consensus_fills_line_attempts(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[str, str]] = []

    def _fake(png_path: Path, engine: str, *, mode: str = "text", timeout_s: float = 45.0, backend_overrides=None):
        del png_path, timeout_s, backend_overrides
        calls.append((engine, mode))
        return _fake_attempt(engine, mode=mode)

    monkeypatch.setattr("remarkable_atlas_mcp.ocr_engines.run_single_ocr", _fake)

    text_out = read_page_impl(
        str(_rm("01_marketing_bullets")),
        page_uuid="01_marketing_bullets",
        ocr_mode="consensus",
        include_strokes=False,
        summary=False,
        timeout_s=5.0,
    )
    text_page = CanonicalPage.model_validate(text_out["ergebnis"]["page"])
    text_lines = [line for line in text_page.all_lines() if line.ocr_attempts]
    assert text_lines
    assert text_lines[0].text == "konsens-zeile"
    assert text_lines[0].agreed is True
    assert text_lines[0].tokens == []
    assert text_lines[0].provenance.text_source == "ocr"
    assert text_lines[0].provenance.text_confidence is not None
    assert [attempt.engine for attempt in text_lines[0].ocr_attempts] == ["glm_ocr", "qwen2_5vl"]
    assert all(mode == "text" for _engine, mode in calls)

    calls.clear()
    math_out = read_page_impl(
        str(_rm("05_pur_typed_math")),
        page_uuid="05_pur_typed_math",
        default_content_type="math",
        ocr_mode="consensus",
        include_strokes=False,
        summary=False,
        timeout_s=5.0,
    )
    math_page = CanonicalPage.model_validate(math_out["ergebnis"]["page"])
    math_lines = [line for line in math_page.all_lines() if line.ocr_attempts]
    assert math_lines
    assert math_lines[0].ocr_attempts[0].engine == "texteller_formula"
    assert calls[0] == ("texteller_formula", "math")
    assert math_lines[0].tokens == []


def _glm_available() -> bool:
    engines = list_ocr_engines_impl().get("ergebnis", {}).get("engines", [])
    return any(item.get("id") == "glm_ocr" and item.get("available") for item in engines)


def test_real_glm_consensus_on_marketing_line():
    if not _glm_available():
        pytest.skip("glm_ocr nicht verfügbar")
    target = _line_target("01_marketing_bullets")
    out = ocr_consensus_impl(
        _rm("01_marketing_bullets"),
        target,
        engines=["glm_ocr"],
        max_engines=1,
        mode="text",
        page_uuid="01_marketing_bullets",
        timeout_s=90.0,
    )
    attempt = out["ergebnis"]["attempts"][0]
    assert attempt["engine"] == "glm_ocr"
    assert attempt["error"] is None
    assert isinstance(attempt["text"], str)


@pytest.mark.skipif(not _STRUCTURE_PY.is_file(), reason="texteller .venv_structure python missing")
def test_real_texteller_consensus_on_typed_math_line():
    target = _line_target("05_pur_typed_math")
    out = ocr_consensus_impl(
        _rm("05_pur_typed_math"),
        target,
        engines=["texteller_formula"],
        max_engines=1,
        mode="math",
        page_uuid="05_pur_typed_math",
        timeout_s=120.0,
    )
    attempt = out["ergebnis"]["attempts"][0]
    assert attempt["engine"] == "texteller_formula"
    assert attempt["error"] is None
    assert isinstance(attempt["text"], str)


def test_tool_chain_on_underline_copy_stays_dry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def _fake(png_path: Path, engine: str, *, mode: str = "text", timeout_s: float = 45.0, backend_overrides=None):
        del png_path, timeout_s, backend_overrides
        return _fake_attempt(engine, mode=mode)

    monkeypatch.setattr("remarkable_atlas_mcp.ocr_engines.run_single_ocr", _fake)

    page_id = "17_underline_real_x"
    src = tmp_path / "17_underline_real_x.rm"
    shutil.copy(_rm(page_id), src)
    target = _line_target(page_id)

    listed = list_ocr_engines()
    engines = listed["ergebnis"]["engines"]
    assert len(engines) == 10
    assert {item["id"] for item in engines} >= {"glm_ocr", "texteller_formula", "apple_vision"}

    crop = render_crop(str(src), target, page_uuid=page_id, out_path=str(tmp_path / "crop.png"))
    assert crop["fehlgeschlagen"] == []
    assert Path(crop["ergebnis"]["png_path"]).is_file()

    single = ocr_target(str(src), target, engine="glm_ocr", mode="text", page_uuid=page_id, timeout_s=5.0)
    assert single["ergebnis"]["attempt"]["text"] == "konsens-zeile"
    assert single["ergebnis"]["attempt"]["error"] is None

    agreed = ocr_consensus(
        str(src),
        target,
        engines=["glm_ocr", "qwen2_5vl"],
        max_engines=2,
        mode="text",
        page_uuid=page_id,
        timeout_s=5.0,
    )
    assert agreed["ergebnis"]["agreed"] is True
    assert agreed["ergebnis"]["best_text"] == "konsens-zeile"

    out_rm = tmp_path / "17_appended.rm"
    appended = append_text(
        str(src),
        "Atlas Kette",
        output_rm_path=str(out_rm),
        dry_run=False,
        delivery="file",
        page_uuid=page_id,
    )
    assert "ergebnis" in appended
    if appended["fehlgeschlagen"]:
        push_out = src
    else:
        push_out = Path(appended["ergebnis"]["output_rm_path"])
        assert push_out.is_file()

    pushed = push_page_safe(
        str(src),
        str(push_out),
        "/tmp/atlas-dry-run/17.rm",
        dry_run=True,
    )
    assert pushed["ergebnis"]["dry_run"] is True
    assert pushed["fehlgeschlagen"] == []
    assert pushed["methode"] == "budget.delta.dry_run"
