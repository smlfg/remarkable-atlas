"""Tests für MCP-R01, MCP-R09 und MCP-R16."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
_BUDGET = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/budget")

for entry in (_REPO, _MCP, _BUDGET):
    s = str(entry)
    if s not in sys.path:
        sys.path.append(s)

from budget.delta import digest  # noqa: E402

from remarkable_atlas_mcp import push_adapter as pa  # noqa: E402
from remarkable_atlas_mcp import transport as transport_mod  # noqa: E402
from remarkable_atlas_mcp import underline_fix as uf  # noqa: E402
from underline_agent.plan import underline_width  # noqa: E402


def test_r01_dry_run_utf8_tail_json_serializable(tmp_path: Path):
    base = b"prefix-only"
    tail = b"\x80\xff\xfe\x00"
    out = base + tail
    base_path = tmp_path / "base.rm"
    out_path = tmp_path / "out.rm"
    base_path.write_bytes(base)
    out_path.write_bytes(out)

    res = pa.push_page_safe_impl(
        base_path,
        out_path,
        "/fake/page.rm",
        dry_run=True,
    )
    json.dumps(res)
    er = res["ergebnis"]
    assert er["tail_bytes"] == 4
    assert isinstance(er["tail_bytes"], int)
    assert er["tail_sha"] == digest(tail)


def test_r01_push_lock_blocks_live_allows_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    base_path = tmp_path / "base.rm"
    out_path = tmp_path / "out.rm"
    base_path.write_bytes(b"base")
    out_path.write_bytes(b"base+tail")

    monkeypatch.setenv("REMARKABLE_ATLAS_DISABLE_PUSH", "1")

    dry = pa.push_page_safe_impl(
        base_path,
        out_path,
        "/fake/page.rm",
        dry_run=True,
    )
    assert dry["methode"] == "budget.delta.dry_run"

    live = pa.push_page_safe_impl(
        base_path,
        out_path,
        "/fake/page.rm",
        dry_run=False,
    )
    assert live["methode"] == "push_disabled"
    assert live["ergebnis"]["rejected"] is True
    assert live["ergebnis"]["dry_run"] is False
    assert any(f["methode"] == "schreibsperre" for f in live["fehlgeschlagen"])
    json.dumps(live)


def test_r16_check_health_includes_server_metadata():
    def failing_probe(_host: str, _timeout: float) -> tuple[bool, str]:
        return False, "nope"

    with patch.object(transport_mod, "server_metadata", wraps=transport_mod.server_metadata):
        res = transport_mod.check_health(timeout_s=0.1, probe_runner=failing_probe)
        srv = res["ergebnis"]["server"]
        assert "started_at" in srv
        assert isinstance(srv["pid"], int)
        assert "git_commit" in srv
        assert res["ergebnis"]["reachable"] is False


def test_r16_check_health_reachable_branch():
    res = transport_mod.check_health(
        timeout_s=0.1,
        probe_runner=lambda _h, _t: (True, ""),
    )
    srv = res["ergebnis"]["server"]
    assert srv["started_at"]
    assert res["ergebnis"]["reachable"] is True


def test_r09_full_width_preferred_after_step_down():
    page = {
        "width": 1404.0,
        "height": 1872.0,
        "strokes": [
            {
                "points": [[900.0, 492.0]],
                "width": 6.0,
                "color": "black",
            },
        ],
    }
    box = [316.0, 440.0, 1328.0, 480.0]
    gap = 12.0
    width = underline_width(box)
    stroke, metrics = uf.place_underline_full_first(
        page,
        box,
        index=0,
        width=width,
        gap=gap,
    )
    assert stroke is not None
    assert metrics["fraction"] == 1.0
    assert metrics["step"] > 0
    assert metrics["reason"] is None


def test_r09_negative_left_margin():
    page = {"width": 1404.0, "height": 1872.0, "strokes": []}
    box = [-52.0, 100.0, 268.0, 140.0]
    gap = 12.0
    width = underline_width(box)
    stroke, metrics = uf.place_underline_full_first(
        page,
        box,
        index=0,
        width=width,
        gap=gap,
    )
    assert stroke is not None
    assert metrics["x0"] == -52.0
    first_x = stroke["points"][0][0]
    assert first_x == pytest.approx(-52.0, abs=0.01)


def test_r09_render_annotation_preview_writes_png(tmp_path: Path):
    page = SimpleNamespace(
        bbox=SimpleNamespace(x0=0.0, y0=0.0, x1=400.0, y1=300.0),
        strokes=[],
    )
    strokes = [
        {
            "points": [[50.0, 200.0], [350.0, 200.0]],
            "color": "red",
            "width": 4.0,
        },
    ]
    out = tmp_path / "preview" / "ann.png"
    path = uf.render_annotation_preview(page, strokes, out, scale=0.5)
    assert Path(path).is_file()
    with Image.open(path) as img:
        assert img.format == "PNG"
        assert img.size[0] >= 1 and img.size[1] >= 1


def test_circle_clears_wide_box_corners_without_touching_inner_ink():
    from remarkable_atlas_mcp import circle_adapter as ca

    box = [359.1, 1351.0, 1080.9, 1437.1]
    left_k = {"points": [[360.0, 1352.0], [360.0, 1436.0]], "width": 3.0}
    right_n = {"points": [[1080.0, 1352.0], [1080.0, 1436.0]], "width": 3.0}
    page_dict = {
        "width": 1620.0,
        "height": 2160.0,
        "strokes": [left_k, right_n],
    }
    plan = ca.plan_circle(page_dict, box, color="red")
    assert plan["reason"] is None
    assert plan["strokes"]
    assert plan["metrics"]["inner_clearance"] is not None
    assert plan["metrics"]["inner_clearance"] >= 8.0


def test_strikethrough_dry_run_preview_and_file_write(tmp_path: Path):
    from remarkable_atlas_mcp import server as srv

    corpus_rm = _REPO / "corpus/pages/17_underline_real_x.rm"
    target = {"kind": "rect", "bbox": {"x0": 330.9, "y0": 1660.6, "x1": 1175.2, "y1": 1737.9}}
    preview = tmp_path / "strike_preview.png"
    out_rm = tmp_path / "strike_out.rm"

    dry = srv.annotate_page_impl(
        str(corpus_rm),
        "strikethrough",
        target,
        style={"color": "red"},
        dry_run=True,
        preview_png_path=str(preview),
    )
    assert dry["fehlgeschlagen"] == []
    assert dry["ergebnis"]["preview_png_path"]
    assert Path(dry["ergebnis"]["preview_png_path"]).is_file()
    expected_y = (1660.6 + 1737.9) / 2.0
    assert dry["ergebnis"]["metrics"]["y"] == pytest.approx(expected_y, abs=0.1)
    assert dry["ergebnis"]["metrics"]["x0"] == pytest.approx(330.9 - 12.0, abs=0.1)
    assert dry["ergebnis"]["metrics"]["x1"] == pytest.approx(1175.2 + 12.0, abs=0.1)

    wr = srv.annotate_page_impl(
        str(corpus_rm),
        "strikethrough",
        target,
        style={"color": "red"},
        dry_run=False,
        output_rm_path=str(out_rm),
    )
    assert wr["fehlgeschlagen"] == []
    assert wr["ergebnis"]["metrics"]["write"]["prefix_identical"] is True
    assert wr["ergebnis"]["metrics"]["write"]["layer"] == "Underline Agent"
    assert out_rm.read_bytes().startswith(corpus_rm.read_bytes())