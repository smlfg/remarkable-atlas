"""Tests für remarkable_atlas_mcp.text_adapter."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_CORPUS = _REPO / "corpus"
_MANIFEST = _CORPUS / "manifest.json"
_RM_17 = _CORPUS / "pages" / "17_underline_real_x.rm"
_RM_05 = _CORPUS / "pages" / "05_pur_typed_math.rm"
_CANONICAL_HASH = "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"

for path in (_REPO, _REPO / "mcp"):
    if str(path) not in sys.path:
        sys.path.append(str(path))

from canonical_model import from_rm_file  # noqa: E402
from remarkable_atlas_mcp import text_adapter as ta  # noqa: E402


def _manifest_entry(page_id: str) -> dict:
    pages = json.loads(_MANIFEST.read_text(encoding="utf-8"))["pages"]
    return next(e for e in pages if e["id"] == page_id)


def _load_page(page_id: str):
    entry = _manifest_entry(page_id)
    return from_rm_file(_CORPUS / entry["file"], page_uuid=page_id), entry


class TestDryRunTargets:
    def test_page_free_rect_point_and_line(self):
        page, _ = _load_page("17_underline_real_x")
        assert not page.has_text_block
        lines = page.all_lines()
        assert lines
        line = lines[0]
        box = line.bbox.as_list()
        cases = [
            (None, "page"),
            (
                {
                    "kind": "rect",
                    "bbox": {
                        "x0": box[0],
                        "y0": box[1],
                        "x1": box[2],
                        "y1": box[3],
                    },
                },
                "rect",
            ),
            (
                {
                    "kind": "point",
                    "point": {"x": (box[0] + box[2]) / 2, "y": (box[1] + box[3]) / 2},
                },
                "point",
            ),
            (
                {"kind": "element_id", "element_id": line.id},
                "line",
            ),
        ]
        for target, label in cases:
            out = ta.append_text_impl(
                _RM_17,
                f"dry-run {label}",
                target,
                dry_run=True,
                page_uuid="17_underline_real_x",
            )
            assert out["fehlgeschlagen"] == [], out
            assert out["methode"] == "pur.rmpage.append_text"
            assert out["ergebnis"]["dry_run"] is True
            params = out["ergebnis"]["params"]
            assert params is not None and params["text"] == f"dry-run {label}"
            if label == "page":
                assert params["pos_x"] is None and params["pos_y"] is None
            else:
                assert params["pos_x"] is not None and params["pos_y"] is not None


class TestWriteRoundtrip:
    def test_append_text_preserves_prefix_and_sets_text_block(self, tmp_path: Path):
        probe = "worker-2b-1-append-text probe"
        src = tmp_path / "src.rm"
        out = tmp_path / "out.rm"
        shutil.copy(_RM_17, src)
        original = src.read_bytes()

        result = ta.append_text_impl(
            src,
            probe,
            dry_run=False,
            output_rm_path=out,
            page_uuid="17_underline_real_x",
        )
        assert result["fehlgeschlagen"] == [], result
        assert out.is_file()
        written = out.read_bytes()
        assert written[: len(original)] == original

        page_after = from_rm_file(out)
        assert page_after.has_text_block is True
        assert probe in page_after.typed_text


class TestRejections:
    def test_rejects_second_text_block_on_05_pur_typed_math(self):
        page, _ = _load_page("05_pur_typed_math")
        assert page.has_text_block or page.typed_text.strip()
        result = ta.append_text_impl(
            _RM_05,
            "should not land",
            dry_run=True,
            page_uuid="05_pur_typed_math",
        )
        assert result["fehlgeschlagen"]
        assert any("RootTextBlock" in f["grund"] for f in result["fehlgeschlagen"])
        assert result["ergebnis"]["params"] is None

    def test_rejects_live_inject(self):
        page, _ = _load_page("17_underline_real_x")
        line = page.all_lines()[0]
        result = ta.append_text_impl(
            _RM_17,
            "nope",
            {"kind": "element_id", "element_id": line.id},
            delivery="live_inject",
            dry_run=True,
            page_uuid="17_underline_real_x",
        )
        assert result["methode"] == "rejected"
        assert any(f["methode"] == "delivery" for f in result["fehlgeschlagen"])

    def test_rejects_live_tablet_output_path(self, tmp_path: Path):
        page, _ = _load_page("17_underline_real_x")
        line = page.all_lines()[0]
        bad_out = tmp_path / "xochitl" / "page.rm"
        bad_out.parent.mkdir(parents=True, exist_ok=True)
        result = ta.append_text_impl(
            _RM_17,
            "file only",
            {"kind": "element_id", "element_id": line.id},
            dry_run=False,
            output_rm_path=bad_out,
            page_uuid="17_underline_real_x",
        )
        assert any(f["methode"] == "output_rm_path" for f in result["fehlgeschlagen"])
        assert not bad_out.is_file()


def test_canonical_model_hash_unchanged():
    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == _CANONICAL_HASH