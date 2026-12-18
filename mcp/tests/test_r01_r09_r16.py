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


def test_underline_relaxes_clearance_instead_of_blocking():
    # Dicht gepackte Hindernisse direkt unter der Zeile — früher no_free_space, jetzt weiche Präferenz.
    obstacles = [
        {"points": [[200.0, y], [1000.0, y]], "width": 8.0, "color": "black"}
        for y in range(485, 560, 6)
    ]
    page = {"width": 1620.0, "height": 2160.0, "strokes": obstacles}
    box = [200.0, 440.0, 1000.0, 480.0]
    stroke, metrics = uf.place_underline_full_first(
        page,
        box,
        index=0,
        width=underline_width(box),
        gap=12.0,
        limit_y=495.0,
    )
    assert stroke is not None
    assert metrics["clearance_relaxed"] is True
    assert metrics["fraction"] == 1.0
    assert len(stroke["points"]) >= 2


def test_circle_relaxes_clearance_instead_of_blocking():
    from remarkable_atlas_mcp import circle_adapter as ca

    box = [400.0, 500.0, 700.0, 560.0]
    # Hindernis-Ring direkt rund um das Ziel — früher 0 Striche / no_free_space.
    obstacles = [
        {"points": [[250.0, y], [850.0, y]], "width": 6.0}
        for y in (450.0, 470.0, 485.0, 575.0, 595.0, 620.0)
    ]
    page_dict = {"width": 1620.0, "height": 2160.0, "strokes": obstacles}
    plan = ca.plan_circle(page_dict, box, color="red", gap=20.0)
    assert plan["strokes"], plan
    assert plan["reason"] is None
    assert plan["metrics"]["clearance_relaxed"] is True


def test_checkbox_tick_detects_box_inside_line_and_draws_inside(tmp_path: Path):
    from remarkable_atlas_mcp import server as srv

    # Synthetische Zeile: Text links, handgezeichnetes Quadrat [ ] bei x=1150..1240, y=1110..1200, Wort rechts.
    square_stroke = {
        "points": [
            [1150.0, 1110.0],
            [1240.0, 1110.0],
            [1240.0, 1200.0],
            [1150.0, 1200.0],
            [1150.0, 1110.0],
        ],
        "author": "user",
        "width": 3.0,
    }
    text_left = {"points": [[280.0, 1120.0], [980.0, 1190.0]], "author": "user", "width": 3.0}
    text_right = {"points": [[1280.0, 1130.0], [1500.0, 1190.0]], "author": "user", "width": 3.0}
    page_dict = {
        "width": 1620.0,
        "height": 2160.0,
        "strokes": [text_left, square_stroke, text_right],
    }

    found = uf.find_checkbox_bbox(page_dict, [260.0, 1100.0, 1510.0, 1210.0])
    assert found is not None
    assert found == pytest.approx([1150.0, 1110.0, 1240.0, 1200.0], abs=1.0)

    # Auch direktes quadratisches Rechteck über annotate_page_impl(gesture="checkbox_tick") prüfen.
    corpus_rm = _REPO / "corpus/pages/17_underline_real_x.rm"
    box_target = {"kind": "rect", "bbox": {"x0": 1150.0, "y0": 1110.0, "x1": 1240.0, "y1": 1200.0}}
    dry = srv.annotate_page_impl(
        str(corpus_rm),
        "checkbox_tick",
        box_target,
        dry_run=True,
        preview_png_path=str(tmp_path / "cb_preview.png"),
    )
    assert dry["fehlgeschlagen"] == []
    assert dry["ergebnis"]["metrics"]["detection"] == "direct_box"
    st = dry["ergebnis"]["strokes"][0]
    assert st["color"] == "green"
    xs = [p[0] for p in st["points"]]
    ys = [p[1] for p in st["points"]]
    assert min(xs) >= 1150.0 and max(xs) <= 1240.0
    assert min(ys) >= 1110.0 and max(ys) <= 1200.0


def test_draw_live_evdev_dry_run_and_mocked_live_stream(tmp_path: Path):
    from remarkable_atlas_mcp import server as srv

    corpus_rm = _REPO / "corpus/pages/17_underline_real_x.rm"
    target = {"kind": "rect", "bbox": {"x0": 1150.0, "y0": 1110.0, "x1": 1240.0, "y1": 1200.0}}

    dry = srv.draw_live_evdev_impl(
        str(corpus_rm),
        "checkbox_tick",
        target,
        dry_run=True,
        preview_png_path=str(tmp_path / "evdev_preview.png"),
    )
    json.dumps(dry)
    assert dry["methode"] == "evdev.dry_run"
    assert dry["fehlgeschlagen"] == []
    erg = dry["ergebnis"]
    assert erg["dry_run"] is True
    assert erg["injected"] is False
    assert erg["xochitl_restarted"] is False
    assert isinstance(erg["payload_bytes"], int) and erg["payload_bytes"] > 0
    assert erg["syn_frames"] > 0
    assert Path(erg["preview_png_path"]).is_file()

    captured: dict[str, object] = {}

    def fake_health(_timeout: float) -> dict:
        return {"ergebnis": {"reachable": True, "host": "remarkable-usb"}, "fehlgeschlagen": []}

    def fake_stream(host, reports, device, pace_s, timeout_s, connect_timeout_s):
        captured["host"] = host
        captured["report_count"] = len(reports)
        captured["device"] = device
        return True, 12.3, ""

    live = srv.draw_live_evdev_impl(
        str(corpus_rm),
        "checkbox_tick",
        target,
        dry_run=False,
        health_runner=fake_health,
        stream_runner=fake_stream,
    )
    json.dumps(live)
    assert live["methode"] == "evdev.live_inject"
    assert live["fehlgeschlagen"] == []
    assert live["ergebnis"]["injected"] is True
    assert live["ergebnis"]["xochitl_restarted"] is False
    assert live["ergebnis"]["host"] == "remarkable-usb"
    assert captured["host"] == "remarkable-usb"
    assert captured["device"] == "/dev/input/event2"
    assert int(captured["report_count"]) > 0
