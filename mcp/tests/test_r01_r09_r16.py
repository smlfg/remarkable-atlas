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