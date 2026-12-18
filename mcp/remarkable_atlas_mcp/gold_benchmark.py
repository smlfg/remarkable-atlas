"""Gold-Metriken getrennt von Engine-Agreement.

`sympy_equal` kommt aus dem Bench-Parser, wenn er importierbar ist.
`must_not_claim` straft Treffer, vor denen im 30-Zeichen-Fenster eine Negation steht, nicht.
"""

from __future__ import annotations

import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

_BENCH_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/MathOCR-ModelBench")


def _norm(text: str) -> str:
    return " ".join(str(text or "").split())


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value)


def sympy_pair_metrics(gt_latex: str, pred_latex: str) -> dict[str, Any]:
    gt = _norm(gt_latex)
    pred = _norm(pred_latex)
    exact = bool(gt) and gt == pred
    edit = SequenceMatcher(None, gt, pred).ratio() if (gt or pred) else 1.0
    out: dict[str, Any] = {
        "exact": exact,
        "latex_edit_sim": edit,
        "tree_sim": None,
        "sympy_equal": True if exact else None,
        "parse_ok": None,
    }
    if exact:
        out["sympy_equal"] = True
        out["parse_ok"] = True
        return out
    root = str(_BENCH_ROOT)
    if _BENCH_ROOT.is_dir() and root not in sys.path:
        sys.path.append(root)
    try:
        from ocr.latex import equivalent_expr, parse
    except Exception:
        return out
    try:
        left = parse(gt_latex)
        right = parse(pred_latex)
    except Exception:
        out["parse_ok"] = False
        out["sympy_equal"] = None
        return out
    out["parse_ok"] = left is not None and right is not None
    if not out["parse_ok"]:
        out["sympy_equal"] = None
        return out
    try:
        out["sympy_equal"] = bool(equivalent_expr(left, right))
    except Exception:
        out["sympy_equal"] = None
    return out


def sympy_rate(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    return sum(_num(row.get("sympy_equal")) for row in rows) / len(rows)


_NEGATIONS = ("kein", "keine", "keinen", "nicht", "ohne")


def must_not_claim_hits(text: str, phrases: list[str]) -> list[str]:
    """Treffer nur ohne Negation im 30-Zeichen-Fenster davor."""
    hay = str(text or "")
    low = hay.casefold()
    hits: list[str] = []
    for phrase in phrases:
        needle = phrase.casefold()
        start = 0
        found = False
        while True:
            idx = low.find(needle, start)
            if idx < 0:
                break
            window = low[max(0, idx - 30) : idx]
            if not any(neg in window for neg in _NEGATIONS):
                found = True
                break
            start = idx + len(needle)
        if found:
            hits.append(phrase)
    return hits


def idea_penalty(hits: list[str], *, per_hit: float = 5.0, cap: float = 15.0) -> float:
    return min(cap, per_hit * len(hits))
