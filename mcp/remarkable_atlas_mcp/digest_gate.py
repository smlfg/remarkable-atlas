"""Einheitliches Vor-/Nach-SHA-Präfix-Gate für lokale `.rm`-Schreibwege."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

_BUDGET_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/budget")
if str(_BUDGET_ROOT) not in sys.path:
    sys.path.append(str(_BUDGET_ROOT))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_rm_extension(path_in: str | Path, path_out: str | Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Prüft, dass `path_out` mit den Bytes von `path_in` beginnt."""
    original = Path(path_in).read_bytes()
    written = Path(path_out).read_bytes()
    prefix_ok = written.startswith(original)
    tail_bytes = len(written) - len(original) if prefix_ok else 0
    try:
        from budget.delta import PrefixMismatch, split

        try:
            tail_bytes = len(split(original, written))
            prefix_ok = True
        except PrefixMismatch:
            prefix_ok = False
            tail_bytes = 0
    except Exception:
        pass
    gate = {
        "base_sha256": _sha256(original),
        "out_sha256": _sha256(written),
        "prefix_identical": bool(prefix_ok),
        "base_bytes": len(original),
        "out_bytes": len(written),
        "tail_bytes": tail_bytes if prefix_ok else 0,
    }
    if prefix_ok:
        return gate, []
    Path(path_out).unlink(missing_ok=True)
    return gate, [
        {
            "methode": "digest_gate",
            "grund": "Präfix der Ausgabedatei weicht von der Quelle ab",
        },
    ]
