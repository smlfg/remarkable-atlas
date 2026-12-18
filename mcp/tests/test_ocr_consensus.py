"""Tests für remarkable_atlas_mcp.ocr_consensus."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CORPUS = _REPO / "corpus"
_MANIFEST = _CORPUS / "manifest.json"
_CANONICAL_HASH = "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"

if str(_REPO) not in sys.path:
    sys.path.append(str(_REPO))

_MCP = _REPO / "mcp"
if str(_MCP) not in sys.path:
    sys.path.insert(0, str(_MCP))

from remarkable_atlas_mcp import ocr_consensus as oc  # noqa: E402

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


def _line_target(entry_id: str) -> dict:
    entry = next(e for e in _manifest_pages() if e["id"] == entry_id)
    from remarkable_atlas_mcp.read_adapter import ensure_page_lines

    page = ensure_page_lines(_load_page(entry))
    line = page.all_lines()[0]
    return {
        "kind": "element_id",
        "element_id": line.id,
        "rm": _CORPUS / entry["file"],
        "page_uuid": entry["id"],
    }


def _tracking_backends(sequence: list[tuple[str, str, float]]):
    calls: list[str] = []

    def _factory(engine: str, text: str, conf: float):
        def _fn(_png: Path, _timeout: float) -> tuple[str, float]:
            calls.append(engine)
            return text, conf

        return _fn

    overrides = {
        eng: _factory(eng, text, conf) for eng, text, conf in sequence
    }
    return overrides, calls


def test_canonical_model_hash_frozen():
    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == _CANONICAL_HASH


def test_early_stop_on_consensus_between_first_two_engines():
    meta = _line_target("01_marketing_bullets")
    overrides, calls = _tracking_backends(
        [
            ("e1", "hello world", 0.9),
            ("e2", "hello  world", 0.91),
            ("e3", "never", 0.99),
            ("e4", "nope", 0.99),
        ]
    )
    out = oc.ocr_consensus_impl(
        meta["rm"],
        {"kind": "element_id", "element_id": meta["element_id"]},
        engines=["e1", "e2", "e3", "e4"],
        page_uuid=meta["page_uuid"],
        backend_overrides=overrides,
        min_agreement=0.8,
        max_engines=4,
    )
    er = out["ergebnis"]
    assert er["agreed"] is True
    assert er["winning_engine"] in ("e1", "e2")
    assert calls == ["e1", "e2"]
    assert all(e in er["attempts"][0]["agreed_with"] or e in er["attempts"][1]["agreed_with"] for e in ("e1", "e2"))


def test_no_consensus_tries_all_max_engines_and_suggests_rest():
    meta = _line_target("01_marketing_bullets")
    overrides, calls = _tracking_backends(
        [
            ("a", "alpha", 0.7),
            ("b", "beta", 0.75),
            ("c", "gamma", 0.8),
            ("d", "delta", 0.9),
        ]
    )
    out = oc.ocr_consensus_impl(
        meta["rm"],
        {"kind": "element_id", "element_id": meta["element_id"]},
        engines=["a", "b", "c", "d"],
        page_uuid=meta["page_uuid"],
        backend_overrides=overrides,
        min_agreement=0.95,
        max_engines=4,
    )
    er = out["ergebnis"]
    assert er["agreed"] is False
    assert calls == ["a", "b", "c", "d"]
    assert er["winning_engine"] == "d"
    assert set(er["suggested_next_engines"]) == set(oc.ALL_KNOWN_ENGINES) - {"a", "b", "c", "d"}


def test_engine_one_failure_failover_to_consensus():
    meta = _line_target("01_marketing_bullets")

    def _boom(_png: Path, _timeout: float):
        raise RuntimeError("kaputt")

    def _ok(_png: Path, _timeout: float) -> tuple[str, float]:
        return "same line", 0.88

    overrides = {"bad": _boom, "b2": _ok, "b3": _ok}
    out = oc.ocr_consensus_impl(
        meta["rm"],
        {"kind": "element_id", "element_id": meta["element_id"]},
        engines=["bad", "b2", "b3"],
        page_uuid=meta["page_uuid"],
        backend_overrides=overrides,
        min_agreement=0.8,
        max_engines=4,
    )
    er = out["ergebnis"]
    assert er["agreed"] is True
    assert er["best_text"] == "same line"
    assert out["fehlgeschlagen"] == [{"methode": "bad", "grund": "kaputt"}]
    assert er["attempts"][0]["error"] == "kaputt"


def test_auto_chain_math_vs_text_on_corpus_pages():
    math_meta = _line_target("05_pur_typed_math")
    text_meta = _line_target("01_marketing_bullets")
    math_calls: list[str] = []
    text_calls: list[str] = []

    cases = (
        ("math", math_meta, math_calls),
        ("text", text_meta, text_calls),
    )
    for page_key, meta, bucket in cases:
        overrides = {}
        for eng in oc.ALL_KNOWN_ENGINES:

            def _mk(name: str, capture: list[str] = bucket):
                def _fn(_png: Path, _timeout: float) -> tuple[str, float]:
                    capture.append(name)
                    return "x", 0.5

                return _fn

            overrides[eng] = _mk(eng)

        out = oc.ocr_consensus_impl(
            meta["rm"],
            {"kind": "element_id", "element_id": meta["element_id"]},
            page_uuid=meta["page_uuid"],
            mode="auto",
            max_engines=1,
            backend_overrides=overrides,
        )
        if page_key == "math":
            assert out["ergebnis"]["mode"] == "math"
            assert math_calls[0] == "texteller_formula"
        else:
            assert out["ergebnis"]["mode"] == "text"
            assert text_calls[0] == "glm_ocr"