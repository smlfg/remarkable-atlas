"""Tutor-Dry-Run über server.call_tool mit vorhandener Ketten-Seite."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
for _path in (_REPO, _MCP):
    if str(_path) not in sys.path:
        sys.path.append(str(_path))

from remarkable_atlas_mcp.server import server  # noqa: E402
from remarkable_atlas_mcp.tutor_adapter import file_sha256, load_page, match_line  # noqa: E402

_KETTEN = Path(
    "/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline"
    "/bench/formula_flywheel"
)
_PAGE_ID = json.loads(
    (_KETTEN / "own/ketten/8a5fc918-e5db-43e1-973f-4235c3ef3008.content").read_text()
)["pages"][0]
_RM = _KETTEN / "own/ketten" / f"{_PAGE_ID}.rm"
_SHA = file_sha256(_RM)
_LINES = list(load_page(str(_RM)).all_lines())
_EVIDENCE = _REPO / "bench/runs/2026-12-18/integration/tutor.json"
_CASES: list[dict] = []


def _rows(name: str) -> tuple[dict, dict]:
    gt = next(
        json.loads(line)
        for line in (_KETTEN / "kalib/ketten/ketten_gt.jsonl").read_text().splitlines()
        if json.loads(line)["id"] == name
    )
    real = next(
        json.loads(line)
        for line in (_KETTEN / "kalib/ketten/last_real.jsonl").read_text().splitlines()
        if json.loads(line)["id"] == name
    )
    return gt, real


def _request(name: str) -> dict:
    gt, real = _rows(name)
    reads = real["read"][1:]
    assert len(reads) == len(gt["slots"])
    steps = []
    for slot, text in zip(gt["slots"], reads):
        assert slot["page"] == 0
        line = match_line(_LINES, slot)
        assert line is not None
        steps.append(
            {
                "step": slot["step"],
                "id": line.id,
                "slot": {
                    "slot_y": slot["slot_y"],
                    "x_min": slot["x_min"],
                    "page": slot["page"],
                },
                "text": text,
            }
        )
    return {"page_sha256": _SHA, "task": gt["steps"][0], "steps": steps}


def _call(tutor: dict) -> dict:
    result = asyncio.run(
        server.call_tool(
            "read_page",
            {"rm_path": str(_RM), "ocr_mode": "none", "tutor": tutor},
        )
    )
    body = result.structured_content["tutor"]
    assert body["underline"] is None or body["underline"]["output_rm_path"] is None
    return body


def _note(name: str, body: dict) -> None:
    befund = body.get("befund") or {}
    _CASES.append(
        {
            "name": name,
            "cause": befund.get("cause"),
            "reason": befund.get("reason"),
            "marked": body.get("marked"),
            "checker": body.get("checker"),
            "write": body.get("write"),
            "strokes": (body.get("underline") or {}).get("strokes"),
        }
    )


@pytest.fixture(scope="session", autouse=True)
def _write_evidence():
    yield
    _EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    status = {}
    for label, path in (
        ("judge", _KETTEN.parents[1] / "bench/chain_bench.py"),
        ("stages", Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/node-red-algebra/stages.py")),
    ):
        try:
            spec = importlib.util.spec_from_file_location(label, path)
            module = importlib.util.module_from_spec(spec)
            assert spec and spec.loader
            spec.loader.exec_module(module)
            status[label] = True
        except Exception as exc:
            status[label] = type(exc).__name__
    _EVIDENCE.write_text(
        json.dumps({"n": len(_CASES), "cases": _CASES, "import": status}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_fifteen_tools_tutor_is_mode():
    tools = asyncio.run(server.list_tools())
    names = [tool.name for tool in tools]
    assert set(names) == {
        "health",
        "read_page",
        "list_ocr_engines",
        "ocr_target",
        "ocr_consensus",
        "render_crop",
        "append_text",
        "push_page_safe",
        "annotate_page",
        "draw_live_evdev",
        "find_notebook_pages",
        "watch_pen_start",
        "watch_pen_read",
        "watch_pen_stop",
        "report_issue",
    }
    read = next(tool for tool in tools if tool.name == "read_page")
    assert read.input_schema["properties"]["tutor"]["default"] is None
    assert read.input_schema["properties"]["ocr_mode"]["default"] == "fast"
    assert read.input_schema["properties"]["summary"]["default"] is True
    assert "device_page_path" in read.input_schema["properties"]


def test_math_hit_underlines_same_id():
    request = _request("K02")
    before = file_sha256(_RM)
    body = _call(request)
    _note("math", body)
    assert file_sha256(_RM) == before == _SHA
    assert body["befund"]["cause"] == "math"
    assert body["befund"]["handwriting_proven"] is False
    assert body["befund"]["line_id"] == request["steps"][0]["id"]
    assert body["marked"] is True
    assert body["underline"]["element_id"] == request["steps"][0]["id"]
    assert body["underline"]["dry_run"] is True
    assert body["underline"]["strokes"] >= 1
    assert body["checker"] in {"AlgebraAgentChecker", "chain_bench.judge"}


def test_correct_chain_is_unmarked():
    body = _call(_request("K03"))
    _note("correct", body)
    assert body["befund"] is None
    assert body["marked"] is False
    assert body["underline"] is None
    assert body["checker"] in {"AlgebraAgentChecker", "chain_bench.judge"}


def test_unknown_and_recognition_are_not_marked():
    unknown = _request("K02")
    unknown["steps"][0]["uncertain"] = True
    body = _call(unknown)
    _note("unknown", body)
    assert body["befund"]["cause"] == "unknown"
    assert body["befund"]["reason"] == "uncertain_input"
    assert body["marked"] is False
    assert body["checker"] is None

    mismatched = _request("K02")
    mismatched["page_sha256"] = "0" * 64
    hashed = _call(mismatched)
    _note("hash", hashed)
    assert hashed["befund"]["cause"] == "unknown"
    assert hashed["befund"]["reason"] == "hash_mismatch"
    assert hashed["marked"] is False

    recognition = _request("K03")
    recognition["steps"][0]["reading_deviation"] = True
    recognition["steps"][0]["evidence"] = "alt_disagrees"
    seen = _call(recognition)
    _note("recognition", seen)
    assert seen["befund"]["cause"] == "recognition"
    assert seen["befund"]["line_id"] == recognition["steps"][0]["id"]
    assert seen["befund"]["handwriting_proven"] is False
    assert seen["marked"] is False


def test_missing_and_twisted_ids_are_not_math():
    missing = _request("K02")
    missing["steps"][1].pop("id")
    missing["steps"][1].pop("slot")
    body = _call(missing)
    _note("missing", body)
    assert body["befund"]["cause"] == "unknown"
    assert body["befund"]["reason"] == "missing_id"
    assert body["marked"] is False

    twisted = _request("K02")
    twisted["steps"][0]["id"], twisted["steps"][1]["id"] = (
        twisted["steps"][1]["id"],
        twisted["steps"][0]["id"],
    )
    swapped = _call(twisted)
    _note("twisted", swapped)
    assert swapped["befund"]["cause"] == "unknown"
    assert swapped["befund"]["reason"] == "twisted_id"
    assert swapped["marked"] is False
    assert swapped["checker"] is None


def test_write_is_blocked(tmp_path: Path):
    request = _request("K02")
    target = tmp_path / "blocked.rm"
    request["dry_run"] = False
    request["delivery"] = "live_inject"
    request["output_rm_path"] = str(target)
    before = file_sha256(_RM)
    body = _call(request)
    _note("blocked", body)
    assert body["write"] == "blocked"
    assert body["marked"] is False
    assert body["underline"] is None
    assert body["befund"]["cause"] == "unknown"
    assert not target.exists()
    assert file_sha256(_RM) == before
