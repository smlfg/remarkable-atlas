"""Zeilen-ID, reine Abschrift, vorhandener Prüfer, Unterstreichung nur im Dry-Run.

Leitbild ist node-red-algebra stages.numbers / first_error / simple_plan:
erster belastbarer Fehler, eine Markierung. Aufgerufen wird davon nichts.
Ketten hier sind Gleichungen; der importierbare Prüfer ist AlgebraAgentChecker
(chain_bench.judge nur, wenn dasselbe Modul importierbar ist). Schreiben läuft
ausschließlich über annotate_page_impl mit element_id, dry_run=True, delivery=file.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[2]
_OCR = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline")
_URGENT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/urgent-Math-help/src")
_ALGEBRA = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/algebra-agent/src")

_TOKEN = re.compile(r"\d+(?:[.,]\d+)?|[A-Za-z]|[+\-*/=()^·]")
_NORM = str.maketrans({"²": "^2", "³": "^3", "−": "-", "×": "*", "·": "*"})
_JUDGE: Any = None


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    digest.update(Path(path).read_bytes())
    return digest.hexdigest()


def _append(path: Path) -> None:
    text = str(path)
    if text not in sys.path:
        sys.path.append(text)


def load_page(rm_path: str):
    _append(_REPO)
    import canonical_model as cm
    from remarkable_atlas_mcp.read_adapter import ensure_page_lines

    page = cm.from_rm_file(rm_path, default_content_type="text")
    return ensure_page_lines(page)


def text_is_safe(text: str) -> bool:
    """Grenze vor jedem Prüfer: eine Gleichung aus Zahl, einem Buchstaben, Operatoren."""
    body = "".join(str(text).split())
    if not body or body.count("=") != 1 or re.search(r"[A-Za-z]{2}", body):
        return False
    index = 0
    while index < len(body):
        match = _TOKEN.match(body, index)
        if match is None:
            return False
        index = match.end()
    return True


def match_line(lines: list[Any], slot: dict[str, Any]) -> Any | None:
    """Eindeutige geometrische Zeile zu einem Slot. Kein Listenindex."""
    band = slot.get("slot_y")
    if not isinstance(band, (list, tuple)) or len(band) != 2:
        return None
    y0, y1 = float(band[0]), float(band[1])
    if y1 < y0:
        y0, y1 = y1, y0
    x_min = float(slot.get("x_min", 0))

    def center_x(line: Any) -> float:
        return (float(line.bbox.x0) + float(line.bbox.x1)) / 2

    def center_y(line: Any) -> float:
        return (float(line.bbox.y0) + float(line.bbox.y1)) / 2

    pool = [line for line in lines if center_x(line) >= x_min]
    inside = [line for line in pool if y0 <= center_y(line) <= y1]
    if len(inside) == 1:
        return inside[0]
    if len(inside) > 1:
        return None

    def overlap(line: Any) -> float:
        return max(0.0, min(float(line.bbox.y1), y1) - max(float(line.bbox.y0), y0))

    hits = [(overlap(line), line) for line in pool if overlap(line) > 0]
    if len(hits) == 1:
        return hits[0][1]
    if len(hits) < 2:
        return None
    hits.sort(key=lambda item: item[0], reverse=True)
    if hits[0][0] > hits[1][0]:
        return hits[0][1]
    return None


def _failure(methode: str, exc: BaseException) -> dict[str, str]:
    return {"methode": methode, "grund": type(exc).__name__}


def _import_judge() -> Any | None:
    global _JUDGE
    if _JUDGE is not None:
        return _JUDGE
    _append(_OCR)
    _append(_URGENT)
    spec = importlib.util.spec_from_file_location(
        "remarkable_chain_bench", _OCR / "bench" / "chain_bench.py"
    )
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _JUDGE = module.judge
    return _JUDGE


def _import_checker() -> tuple[Any, Any] | None:
    _append(_URGENT)
    _append(_ALGEBRA)
    from math_help.adapters.algebra_agent_checker import AlgebraAgentChecker
    from math_help.models import Problem

    return AlgebraAgentChecker, Problem


def _check(texts: list[str]) -> tuple[str, int | None, str | None, list[dict[str, str]]]:
    failed: list[dict[str, str]] = []
    judge = None
    try:
        judge = _import_judge()
    except Exception as exc:
        failed.append(_failure("chain_bench.judge", exc))
    if judge is not None:
        try:
            pred, statuses, _speak = judge(texts)
        except Exception as exc:
            failed.append(_failure("chain_bench.judge", exc))
            return "unknown", None, "chain_bench.judge", failed
        if pred == -1:
            return "ok", None, "chain_bench.judge", failed
        if pred == "ask":
            index = next(
                (i for i, status in enumerate(statuses) if status in ("uncertain", "empty")),
                None,
            )
            return "unknown", index, "chain_bench.judge", failed
        if isinstance(pred, int) and pred >= 0:
            return "math", pred, "chain_bench.judge", failed
        return "unknown", None, "chain_bench.judge", failed

    if judge is None and not any(item["methode"] == "chain_bench.judge" for item in failed):
        failed.append({"methode": "chain_bench.judge", "grund": "not_importable"})
    try:
        loaded = _import_checker()
    except Exception as exc:
        failed.append(_failure("AlgebraAgentChecker", exc))
        return "unknown", None, None, failed
    if loaded is None:
        failed.append({"methode": "AlgebraAgentChecker", "grund": "not_importable"})
        return "unknown", None, None, failed
    checker_cls, problem_cls = loaded
    try:
        verdicts = checker_cls().check(problem_cls(source=None, lines=tuple(texts)))
    except Exception as exc:
        failed.append(_failure("AlgebraAgentChecker", exc))
        return "unknown", None, "AlgebraAgentChecker", failed
    if len(verdicts) != len(texts):
        failed.append({"methode": "AlgebraAgentChecker", "grund": "status_count"})
        return "unknown", None, "AlgebraAgentChecker", failed
    for index, verdict in enumerate(verdicts):
        if verdict.status == "incorrect":
            return "math", index, "AlgebraAgentChecker", failed
        if verdict.status in ("uncertain", "empty"):
            return "unknown", index, "AlgebraAgentChecker", failed
    return "ok", None, "AlgebraAgentChecker", failed


def _finding(
    cause: str,
    *,
    line_id: str | None = None,
    step: int | None = None,
    reason: str,
) -> dict[str, Any]:
    return {
        "cause": cause,
        "line_id": line_id,
        "step": step,
        "reason": reason,
        "handwriting_proven": False,
    }


def _blocked_write(tutor: dict[str, Any]) -> bool:
    if tutor.get("dry_run") is False:
        return True
    delivery = tutor.get("delivery", "file")
    return delivery != "file"


def _resolve(lines: list[Any], steps: list[Any]) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    by_id = {}
    for line in lines:
        by_id.setdefault(line.id, []).append(line)
    resolved: list[dict[str, Any]] = []
    used: set[str] = set()
    for raw in steps:
        if not isinstance(raw, dict):
            return None, _finding("unknown", reason="step_shape")
        slot = raw.get("slot")
        given = raw.get("id")
        geometric = match_line(lines, slot) if isinstance(slot, dict) else None
        if isinstance(slot, dict) and geometric is None:
            reason = "ambiguous_slot" if slot.get("slot_y") else "missing_id"
            return None, _finding("unknown", reason=reason)
        chosen = None
        if given is not None:
            found = by_id.get(given) or []
            if len(found) != 1:
                return None, _finding("unknown", reason="missing_id", line_id=str(given))
            chosen = found[0]
            if geometric is not None and geometric.id != chosen.id:
                return None, _finding(
                    "unknown", reason="twisted_id", line_id=chosen.id, step=raw.get("step")
                )
        elif geometric is not None:
            chosen = geometric
        else:
            return None, _finding("unknown", reason="missing_id", step=raw.get("step"))
        if chosen.id in used:
            return None, _finding("unknown", reason="twisted_id", line_id=chosen.id)
        used.add(chosen.id)
        resolved.append({"line": chosen, "raw": raw})
    return resolved, None


def tutor_dry_run(rm_path: str, tutor: dict[str, Any]) -> dict[str, Any]:
    """Prüft eine übergebene Teilkette. Markiert nur cause=math im Datei-Dry-Run."""
    out: dict[str, Any] = {
        "befund": None,
        "marked": False,
        "checker": None,
        "write": "none",
        "underline": None,
        "fehlgeschlagen": [],
    }
    if not isinstance(tutor, dict):
        out["befund"] = _finding("unknown", reason="tutor_shape")
        return out
    path = Path(rm_path)
    if not path.is_file():
        out["befund"] = _finding("unknown", reason="missing_page")
        return out
    expected = tutor.get("page_sha256")
    actual = file_sha256(path)
    if not isinstance(expected, str) or expected != actual:
        out["befund"] = _finding("unknown", reason="hash_mismatch")
        return out

    task = tutor.get("task")
    steps = tutor.get("steps")
    if not isinstance(task, str) or not isinstance(steps, list) or not steps:
        out["befund"] = _finding("unknown", reason="incomplete")
        return out

    try:
        page = load_page(rm_path)
        lines = list(page.all_lines())
    except Exception as exc:
        out["befund"] = _finding("unknown", reason="page_unreadable")
        out["fehlgeschlagen"].append(_failure("load_page", exc))
        return out

    resolved, problem = _resolve(lines, steps)
    if problem is not None or resolved is None:
        out["befund"] = problem or _finding("unknown", reason="incomplete")
        return out

    for item in resolved:
        raw = item["raw"]
        line = item["line"]
        step = raw.get("step")
        evidence = raw.get("evidence")
        if raw.get("reading_deviation") is True and isinstance(evidence, str) and evidence.strip():
            out["befund"] = _finding(
                "recognition", line_id=line.id, step=step, reason="reading_deviation"
            )
            return out
        if raw.get("uncertain") is True:
            out["befund"] = _finding("unknown", line_id=line.id, step=step, reason="uncertain_input")
            return out
        if raw.get("repaired") is True:
            out["befund"] = _finding("unknown", line_id=line.id, step=step, reason="repaired_input")
            return out
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            out["befund"] = _finding("unknown", line_id=line.id, step=step, reason="missing_text")
            return out

    texts = [task.translate(_NORM)] + [item["raw"]["text"].translate(_NORM) for item in resolved]
    if any(not text_is_safe(text) for text in texts):
        out["befund"] = _finding("unknown", reason="unsafe_or_unparseable")
        return out

    if _blocked_write(tutor):
        out["write"] = "blocked"
        out["befund"] = _finding("unknown", reason="write_blocked")
        out["fehlgeschlagen"].append(
            {"methode": "annotate_page", "grund": "nur dry_run und delivery=file"}
        )
        return out

    try:
        kind, index, checker, failed = _check(texts)
    except Exception as exc:
        out["befund"] = _finding("unknown", reason="checker_error")
        out["fehlgeschlagen"].append(_failure("checker", exc))
        return out
    out["checker"] = checker
    out["fehlgeschlagen"].extend(failed)
    if checker is None:
        out["befund"] = _finding("unknown", reason="checker_unavailable")
        return out
    if kind == "ok":
        return out
    if index is None or index <= 0 or index > len(resolved):
        out["befund"] = _finding("unknown", reason="no_handwriting_id")
        return out
    line = resolved[index - 1]["line"]
    step = resolved[index - 1]["raw"].get("step")
    if kind != "math":
        out["befund"] = _finding("unknown", line_id=line.id, step=step, reason="checker_uncertain")
        return out

    from remarkable_atlas_mcp.server import annotate_page_impl

    planned = annotate_page_impl(
        rm_path,
        "underline",
        {"kind": "element_id", "element_id": line.id},
        delivery="file",
        dry_run=True,
    )
    strokes = list((planned.get("ergebnis") or {}).get("strokes") or [])
    wrote = (planned.get("ergebnis") or {}).get("output_rm_path")
    out["underline"] = {
        "element_id": line.id,
        "dry_run": True,
        "delivery": "file",
        "strokes": len(strokes),
        "output_rm_path": wrote,
    }
    out["write"] = "dry_run"
    out["befund"] = _finding("math", line_id=line.id, step=step, reason="checker_incorrect")
    out["marked"] = bool(strokes) and wrote is None and planned.get("ergebnis", {}).get("dry_run") is True
    if not out["marked"]:
        out["fehlgeschlagen"].append({"methode": "underline", "grund": "dry_run_ohne_strich"})
    return out
