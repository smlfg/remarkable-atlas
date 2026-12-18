"""Tests für remarkable-atlas MCP-Server (transport, tools, Adapter-Fallbacks)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from types import ModuleType
import pytest

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
_CORPUS = _REPO / "corpus"
_CORPUS_RM = _CORPUS / "pages" / "17_underline_real_x.rm"
_UNDERLINE = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/underline")

for path in (_REPO, _MCP, _UNDERLINE):
    s = str(path)
    if s not in sys.path:
        sys.path.append(s)

from remarkable_atlas_mcp import transport  # noqa: E402
from remarkable_atlas_mcp.server import (  # noqa: E402
    annotate_page_impl,
    read_page_impl,
    server,
)
from underline_agent import page as page_mod  # noqa: E402


def _manifest_entry(page_id: str) -> dict:
    manifest = json.loads((_CORPUS / "manifest.json").read_text(encoding="utf-8"))
    return next(e for e in manifest["pages"] if e["id"] == page_id)


def _probe_sequence(outcomes: list[tuple[bool, str]]):
    calls: list[str] = []
    idx = {"i": 0}

    def runner(host: str, _timeout: float) -> tuple[bool, str]:
        calls.append(host)
        i = idx["i"]
        idx["i"] += 1
        ok, grund = outcomes[min(i, len(outcomes) - 1)]
        return ok, grund

    return runner, calls


class TestTransportHealth:
    def test_usb_fail_wlan_wins(self):
        runner, calls = _probe_sequence(
            [(False, "usb down"), (True, ""), (True, "")],
        )
        result = transport.check_health(probe_runner=runner)
        assert result["ergebnis"]["transport"] == "wlan"
        assert result["ergebnis"]["reachable"] is True
        assert len(result["fehlgeschlagen"]) == 1
        assert calls[0] == "remarkable-usb"
        assert calls[1] == "remarkable-wlan"

    def test_usb_and_wlan_fail_tailscale_wins(self):
        runner, _calls = _probe_sequence(
            [(False, "a"), (False, "b"), (True, "")],
        )
        result = transport.check_health(probe_runner=runner)
        assert result["ergebnis"]["transport"] == "tailscale"
        assert result["methode"] == "tailscale"
        assert len(result["fehlgeschlagen"]) == 2

    def test_all_fail(self):
        runner, _calls = _probe_sequence(
            [(False, "e1"), (False, "e2"), (False, "e3")],
        )
        result = transport.check_health(probe_runner=runner)
        assert result["ergebnis"]["reachable"] is False
        assert len(result["fehlgeschlagen"]) == 3


class TestReadPage:
    def test_corpus_17_direct(self):
        entry = _manifest_entry("17_underline_real_x")
        out = read_page_impl(
            str(_CORPUS_RM),
            page_uuid=entry["id"],
            ocr_mode="none",
        )
        assert "page" in out["ergebnis"]
        assert out["ergebnis"]["page"]["id"]
        assert out["methode"]
        if not (_MCP / "remarkable_atlas_mcp" / "read_adapter.py").exists():
            assert any(
                f["methode"] == "read_adapter_unavailable"
                for f in out["fehlgeschlagen"]
            )

    def test_list_tools_registers_core_tools(self):
        tools = asyncio.run(server.list_tools())
        names = {t.name for t in tools}
        assert names >= {"health", "read_page", "annotate_page"}


def _corpus_page(page_uuid: str | None = None):
    from canonical_model import from_rm_file

    return from_rm_file(str(_CORPUS_RM), page_uuid=page_uuid)


def _pick_line(preferred_index: int = 3, *, page_uuid: str | None = None):
    page = _corpus_page(page_uuid=page_uuid)
    lines = page.all_lines()
    assert lines, "corpus page must expose handwriting lines"
    for ln in lines:
        if ln.index == preferred_index:
            return ln
    return lines[min(preferred_index, len(lines) - 1)]


def _line_target(
    _read_result: dict,
    line_index: int = 3,
    *,
    page_uuid: str | None = None,
) -> dict:
    line = _pick_line(line_index, page_uuid=page_uuid)
    return {"kind": "element_id", "element_id": line.id}


def _rect_for_line(
    _read_result: dict,
    line_index: int = 3,
    *,
    page_uuid: str | None = None,
) -> dict:
    line = _pick_line(line_index, page_uuid=page_uuid)
    b = line.bbox
    return {
        "kind": "rect",
        "bbox": {"x0": b.x0, "y0": b.y0, "x1": b.x1, "y1": b.y1},
    }


class TestAnnotatePage:
    def test_underline_writes_agent_layer(self, tmp_path: Path):
        page_uuid = "17_underline_real_x"
        read_out = read_page_impl(str(_CORPUS_RM), ocr_mode="none", page_uuid=page_uuid)
        src = tmp_path / "src.rm"
        shutil.copy(_CORPUS_RM, src)
        out = tmp_path / "underlined.rm"
        target = None
        for line_index in (3, 2, 1, 0):
            candidate = _line_target(read_out, line_index, page_uuid=page_uuid)
            probe = annotate_page_impl(
                str(src),
                "underline",
                candidate,
                dry_run=True,
                page_uuid=page_uuid,
            )
            if probe["ergebnis"]["strokes"]:
                target = candidate
                break
        assert target is not None, "keine unterstreichbare Zeile auf Corpus-Seite"
        result = annotate_page_impl(
            str(src),
            "underline",
            target,
            output_rm_path=str(out),
            dry_run=False,
            page_uuid=page_uuid,
        )
        assert result["ergebnis"]["strokes"], result
        assert out.is_file()
        after = page_mod.read_page(str(out))
        agent = [s for s in after["strokes"] if s.get("layer") == "Underline Agent"]
        assert agent
        assert any(s.get("color") == "red" for s in agent)

    def test_tick_writes_green_mark(self, tmp_path: Path):
        read_out = read_page_impl(str(_CORPUS_RM), ocr_mode="none", page_uuid="17_underline_real_x")
        target = _rect_for_line(read_out, 3)
        src = tmp_path / "src.rm"
        shutil.copy(_CORPUS_RM, src)
        out = tmp_path / "tick.rm"
        result = annotate_page_impl(
            str(src),
            "tick",
            target,
            output_rm_path=str(out),
            dry_run=False,
        )
        assert result["ergebnis"]["strokes"], result
        after = page_mod.read_page(str(out))
        agent = [s for s in after["strokes"] if s.get("layer") == "Underline Agent"]
        assert agent
        assert any(s.get("color") == "green" for s in agent)

    def test_rejects_live_inject(self):
        read_out = read_page_impl(str(_CORPUS_RM), ocr_mode="none")
        target = _line_target(read_out, 3)
        result = annotate_page_impl(
            str(_CORPUS_RM),
            "underline",
            target,
            delivery="live_inject",
        )
        assert result["methode"] == "rejected"
        assert any(f["methode"] == "delivery" for f in result["fehlgeschlagen"])

    def test_tick_rejects_page_target(self):
        from canonical_model import from_rm_file

        page = from_rm_file(str(_CORPUS_RM))
        target = {"kind": "element_id", "element_id": page.id}
        result = annotate_page_impl(str(_CORPUS_RM), "tick", target, dry_run=True)
        assert any(f["methode"] == "tick" for f in result["fehlgeschlagen"])


def _write_annotate(
    rm_in: Path,
    rm_out: Path,
    gesture: str,
    target: dict,
    page_uuid: str,
) -> dict:
    result = annotate_page_impl(
        str(rm_in),
        gesture,
        target,
        output_rm_path=str(rm_out),
        dry_run=False,
        page_uuid=page_uuid,
    )
    assert result["ergebnis"]["strokes"], result
    return result


def test_sequential_three_writes_no_crdt_collision(tmp_path: Path):
    """Regression: zwei+ Writes dürfen keine CrdtId(1,1)-Kollision erzeugen."""
    from rmscene import read_tree

    page_uuid = "17_underline_real_x"
    read_out = read_page_impl(str(_CORPUS_RM), ocr_mode="none", page_uuid=page_uuid)
    step0 = tmp_path / "step0.rm"
    shutil.copy(_CORPUS_RM, step0)
    step0_bytes = step0.read_bytes()

    line_u = _pick_line(2, page_uuid=page_uuid)
    line_t = _pick_line(1, page_uuid=page_uuid)
    line_r = _pick_line(0, page_uuid=page_uuid)

    step1 = tmp_path / "step1.rm"
    _write_annotate(
        step0,
        step1,
        "underline",
        {"kind": "element_id", "element_id": line_u.id},
        page_uuid,
    )

    step2 = tmp_path / "step2.rm"
    _write_annotate(
        step1,
        step2,
        "tick",
        _rect_for_line(read_out, line_t.index, page_uuid=page_uuid),
        page_uuid,
    )

    step3 = tmp_path / "step3.rm"
    _write_annotate(
        step2,
        step3,
        "underline",
        _rect_for_line(read_out, line_r.index, page_uuid=page_uuid),
        page_uuid,
    )

    read_tree(open(step3, "rb"))
    parsed = page_mod.read_page(str(step3))
    agent = [s for s in parsed["strokes"] if s.get("layer") == "Underline Agent"]
    assert len(agent) >= 3
    assert all(s.get("layer") == "Underline Agent" for s in agent)
    assert step3.read_bytes().startswith(step0_bytes)


class TestCircleAdapter:
    def test_circle_with_mocked_adapter(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        mock = ModuleType("remarkable_atlas_mcp.circle_adapter")

        def _plan(page, request):
            return {
                "strokes": [
                    {
                        "points": [[10.0, 10.0], [20.0, 20.0], [30.0, 10.0]],
                        "color": "red",
                        "width": 4.0,
                        "kind": "mark",
                        "line": 0,
                    },
                ],
                "reason": None,
                "metrics": {},
            }

        mock.plan_circle_request = _plan
        monkeypatch.setitem(sys.modules, "remarkable_atlas_mcp.circle_adapter", mock)

        read_out = read_page_impl(str(_CORPUS_RM), ocr_mode="none")
        target = _line_target(read_out, 3)
        src = tmp_path / "src.rm"
        shutil.copy(_CORPUS_RM, src)
        out = tmp_path / "circle.rm"
        result = annotate_page_impl(
            str(src),
            "circle",
            target,
            output_rm_path=str(out),
            dry_run=False,
        )
        assert result["ergebnis"]["strokes"]
        assert result["methode"] == "remarkable_atlas_mcp.circle_adapter.plan_circle_request"

    def test_circle_missing_adapter_report(self, monkeypatch: pytest.MonkeyPatch):
        read_out = read_page_impl(str(_CORPUS_RM), ocr_mode="none")
        target = _line_target(read_out, 3)
        monkeypatch.setitem(sys.modules, "remarkable_atlas_mcp.circle_adapter", None)
        result = annotate_page_impl(
            str(_CORPUS_RM),
            "circle",
            target,
            dry_run=True,
        )
        assert result["methode"] == "circle_adapter_unavailable"
        assert any(
            f["methode"] == "circle_adapter_unavailable" for f in result["fehlgeschlagen"]
        )


class TestAdapterFallbacks:
    def test_read_page_reports_missing_read_adapter(self, monkeypatch: pytest.MonkeyPatch):
        import builtins

        real_import = builtins.__import__

        def blocked(name, *args, **kwargs):
            if name == "remarkable_atlas_mcp.read_adapter":
                raise ImportError("blocked for test")
            return real_import(name, *args, **kwargs)

        monkeypatch.setitem(sys.modules, "remarkable_atlas_mcp.read_adapter", None)
        monkeypatch.setattr(builtins, "__import__", blocked)
        out = read_page_impl(str(_CORPUS_RM), ocr_mode="none")
        assert out["methode"] == "canonical_model.from_rm_file"
        assert any(f["methode"] == "read_adapter_unavailable" for f in out["fehlgeschlagen"])


def test_canonical_model_hash_unchanged():
    digest = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest == "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"


def test_preimported_canonical_model_shares_module_with_server():
    """Frischer Prozess: canonical_model zuerst, dann server — keine doppelte BBox-Klasse."""
    script = textwrap.dedent(
        f"""
        import sys
        from pathlib import Path
        repo = Path({str(_REPO)!r})
        mcp = repo / "mcp"
        underline = Path({str(_UNDERLINE)!r})
        for entry in (repo, mcp, underline):
            s = str(entry)
            if s not in sys.path:
                sys.path.append(s)
        import canonical_model as cm
        from canonical_model import ElementRef, WriteRequest
        from remarkable_atlas_mcp.server import _load_canonical, annotate_page_impl, read_page_impl
        assert _load_canonical() is cm
        rm = repo / "corpus/pages/17_underline_real_x.rm"
        page = cm.from_rm_file(rm, page_uuid="17_underline_real_x")
        line = page.all_lines()[0]
        WriteRequest(gesture="underline", target=ElementRef(element_id=line.id))
        read_page_impl(str(rm), page_uuid="17_underline_real_x", ocr_mode="none")
        probe = annotate_page_impl(
            str(rm),
            "underline",
            {{"kind": "element_id", "element_id": line.id}},
            dry_run=True,
            page_uuid="17_underline_real_x",
        )
        assert "fehlgeschlagen" in probe
        print("ok")
        """
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    assert completed.stdout.strip() == "ok"

def test_read_page_mcp_image_and_ids(tmp_path, monkeypatch):
    import base64
    from remarkable_atlas_mcp import read_adapter as ra

    rm = next((_CORPUS / "pages").glob("04_*.rm"))
    args = {"rm_path": str(rm), "ocr_mode": "none", "summary": False}
    result = asyncio.run(server.call_tool("read_page", args))
    assert [c.type for c in result.content] == ["image", "text"]
    image, summary = result.content
    assert image.mime_type == "image/png"
    assert len(summary.text.encode()) <= 30000
    assert json.loads(summary.text) == result.structured_content
    data = result.structured_content["ergebnis"]
    assert data["png_path"] is None and data["text_confidence"] is None
    assert data["image"]["origin"][0] < 0 and data["image"]["height"] > 1080
    assert "stroke_ids" not in summary.text
    assert data["page"]["regions"][0]["id"]
    lines = data["page"]["regions"][0]["payload"]["blocks"][0]["lines"]
    assert len(lines) == 5 and all(l["id"] and l["bbox"] for l in lines)

    monkeypatch.setattr(ra, "_default_minimal_ocr_vision", lambda *_: ("guess", 0.85))
    out = tmp_path / "page.png"
    args.update(ocr_mode="fast", strategies=["minimal_ocr_vision"], png_out_path=str(out))
    fast = asyncio.run(server.call_tool("read_page", args))
    assert out.read_bytes() == base64.b64decode(image.data) == base64.b64decode(fast.content[0].data)
    first = fast.structured_content["ergebnis"]["page"]["regions"][0]["payload"]["blocks"][0]["lines"][0]
    assert first["text"] == "guess" and first["text_confidence"] is None and first["uncertain"]
    assert "0.85" not in fast.content[1].text


@pytest.mark.parametrize("failure", [None, "timeout", "partial"])
def test_read_page_default_batch(monkeypatch, failure):
    from remarkable_atlas_mcp import read_adapter as ra

    calls = []

    def batch(cmd, *, input, timeout, **kwargs):
        calls.append(cmd)
        if failure == "timeout":
            raise TimeoutError()
        paths = input.splitlines()
        assert len(paths) == 5 and timeout == 4
        rows = [json.dumps(dict(path=p, text=str(i), ms=0.93, confidence=0.99))
                for i, p in enumerate(paths)]
        if failure == "partial":
            rows[1] = "invalid JSON"
        return ra.subprocess.CompletedProcess(cmd, 0, "\n".join(reversed(rows)))

    monkeypatch.setattr(ra.subprocess, "run", batch)
    monkeypatch.setattr(ra, "_resolve_backend", lambda *_: pytest.fail("fallback"))
    args = {"rm_path": str(next((_CORPUS / "pages").glob("04_*.rm"))), "timeout_s": 4, "summary": False}
    off = asyncio.run(server.call_tool("read_page", dict(args, ocr_mode="none")))
    assert not calls
    result = asyncio.run(server.call_tool("read_page", args))
    assert len(calls) == 1 and calls[0][:2] == [str(ra._VISION_BIN), "--batch"]
    assert result.content[0].data == off.content[0].data
    assert bool(result.structured_content["fehlgeschlagen"]) == bool(failure)

    def lines(response):
        return response.structured_content["ergebnis"]["page"]["regions"][0]["payload"]["blocks"][0]["lines"]

    for i, (line, original) in enumerate(zip(lines(result), lines(off), strict=True)):
        assert line["id"] == original["id"] and line["bbox"] == original["bbox"]
        missing = failure == "timeout" or (failure == "partial" and i == 1)
        assert line["text"] == ("" if missing else str(i))
        assert not line["agreed"] and line["uncertain"]
        assert line["text_confidence"] is line["provenance"]["text_confidence"] is None
        attempt, = line["ocr_attempts"]
        assert attempt["engine"] == "apple_vision" and attempt["confidence"] is None
        assert bool(attempt["error"]) == missing


def test_read_page_summary_default_and_cache_handoff(tmp_path: Path, monkeypatch):
    from remarkable_atlas_mcp import read_adapter as ra
    from remarkable_atlas_mcp import server as srv

    src = tmp_path / "copied.rm"
    shutil.copy(_CORPUS_RM, src)

    def _fake_batch(page, lines, _timeout_s):
        from canonical_model import OcrAttempt

        return {
            ln.id: OcrAttempt(
                engine="apple_vision",
                source="ocr",
                text="3+4=6" if ln.index == 0 else f"line-{ln.index}",
                confidence=None,
                duration_ms=1.0,
            )
            for ln in lines
        }

    monkeypatch.setattr(ra, "_vision_batch", _fake_batch)

    res = asyncio.run(server.call_tool("read_page", {"rm_path": str(src), "ocr_mode": "fast"}))
    data = res.structured_content["ergebnis"]
    assert "elements" in data["page"] and "regions" not in data["page"]
    assert data["text_confidence"] is None and data["uncertain"] is True
    assert data["image"]["width"] > 0 and isinstance(data["token_estimate"], int)

    # text_query resolves against cached read_page state
    preview = tmp_path / "u_preview.png"
    ann = srv.annotate_page_impl(
        str(src),
        "underline",
        {"kind": "text_query", "query": "3+4=6"},
        dry_run=True,
        preview_png_path=str(preview),
    )
    assert ann["fehlgeschlagen"] == []
    assert ann["ergebnis"]["metrics"]["resolved_line_index"] == 0
    assert preview.is_file()

    # cached uncertain line blocks gesture="tick" when allow_uncertain=False and still writes preview
    tick_preview = tmp_path / "t_preview.png"
    blocked = srv.annotate_page_impl(
        str(src),
        "tick",
        {"kind": "line_index", "index": 0},
        dry_run=True,
        preview_png_path=str(tick_preview),
    )
    assert blocked["ergebnis"]["strokes"] == []
    assert blocked["ergebnis"]["metrics"]["decision_reason"] == "uncertain_line"
    assert tick_preview.is_file()

    # checkbox_tick stays allowed even when cached line is uncertain
    cb = srv.annotate_page_impl(
        str(src),
        "checkbox_tick",
        {"kind": "rect", "bbox": {"x0": 1150.0, "y0": 1110.0, "x1": 1240.0, "y1": 1200.0}},
        dry_run=True,
        preview_png_path=str(tmp_path / "cb_preview.png"),
    )
    assert cb["fehlgeschlagen"] == []
    assert cb["ergebnis"]["strokes"][0]["color"] == "green"

    # no_free_space / clearance refusal sets hint and preview_png_path
    monkeypatch.setattr(
        srv,
        "_plan_underline",
        lambda *_a, **_k: (
            {"strokes": [], "lines": [], "skipped": [{"index": 0, "reason": "no_free_space"}], "reason": "no_free_space", "metrics": {}},
            "mock",
        ),
    )
    refusal_preview = tmp_path / "refusal.png"
    refused = srv.annotate_page_impl(
        str(src),
        "underline",
        {"kind": "line_index", "index": 0},
        dry_run=True,
        preview_png_path=str(refusal_preview),
    )
    assert refused["ergebnis"]["preview_png_path"] == str(refusal_preview.resolve())
    assert refusal_preview.is_file()
    assert refused["ergebnis"]["metrics"]["decision_reason"] == "no_free_space"
    assert refused["ergebnis"]["metrics"]["hint"] == "Zeilenabstand durch vorhandene Tinte belegt (kein Speicherplatzproblem)"

    # Cache is keyed by content SHA-256: modifying file invalidates cached text_query
    src.write_bytes(src.read_bytes() + b"\x00")
    assert srv._get_cached_read_state(src) is None
