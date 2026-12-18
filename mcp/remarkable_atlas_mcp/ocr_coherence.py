"""Kohärenz-Reparatur nur mit Beweis (0/a, 9/q und übrige CONFUSE-Paare).

Dünner Adapter auf MathOCR-ModelBench `ocr/coherence.py`. Fehlt die Abhängigkeit,
bleibt der Text unverändert und `uncertain` wird erzwungen.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_BENCH_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/MathOCR-ModelBench")
_OCR_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline")


def _load_coherence() -> Any | None:
    for root in (_BENCH_ROOT, _OCR_ROOT):
        entry = str(root)
        if root.is_dir() and entry not in sys.path:
            sys.path.append(entry)
    try:
        from ocr.coherence import agree, closed_truth, coherent

        return coherent, closed_truth, agree
    except Exception:
        return None


def apply_coherence(primary: str, second: str | None, *, mode: str = "math") -> dict[str, Any]:
    """Repariert nur, wenn `coherent` einen Beweis liefert. Jede Reparatur ist unsicher."""
    text = str(primary or "")
    if mode != "math" or not text.strip():
        return {
            "fixed_text": text,
            "repair": None,
            "trusted": False,
            "coherence_uncertain": False,
            "decision_reason": "not_math" if mode != "math" else "empty",
        }
    loaded = _load_coherence()
    if loaded is None:
        return {
            "fixed_text": text,
            "repair": None,
            "trusted": False,
            "coherence_uncertain": True,
            "decision_reason": "coherence_unavailable",
        }
    coherent, closed_truth, _agree = loaded
    try:
        fixed, repair, trusted = coherent(text, second)
    except Exception:
        return {
            "fixed_text": text,
            "repair": None,
            "trusted": False,
            "coherence_uncertain": True,
            "decision_reason": "coherence_unavailable",
        }
    fixed_text = str(fixed or text)
    repair_s = str(repair) if repair else None
    truth = None
    try:
        truth = closed_truth(fixed_text)
    except Exception:
        truth = None
    uncertain = (not bool(trusted)) or truth is False or repair_s is not None
    if repair_s and trusted:
        reason = "agree"
    elif repair_s:
        reason = "truth_only"
    elif trusted:
        reason = "agree"
    else:
        reason = "no_swap"
    return {
        "fixed_text": fixed_text,
        "repair": repair_s,
        "trusted": bool(trusted),
        "coherence_uncertain": bool(uncertain),
        "decision_reason": reason,
    }
