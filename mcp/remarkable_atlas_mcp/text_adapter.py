"""Text-Anhängen-Adapter: typisierten Text per `pur.rmpage.append_text` in `.rm` schreiben."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PUR_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/pur")

if str(_REPO_ROOT) not in sys.path:
    sys.path.append(str(_REPO_ROOT))
if str(_PUR_ROOT) not in sys.path:
    sys.path.append(str(_PUR_ROOT))

from canonical_model import (  # noqa: E402
    TextBlockConflictError,
    WriteRequest,
    from_rm_file,
    map_to_pur_params,
)
from pur import rmpage  # noqa: E402

_LIVE_PATH_MARKERS = (
    "/home/root/",
    "xochitl",
    "remarkable:",
    "/usr/share/remarkable",
)


def _reject_live_output_path(path: str | Path) -> str | None:
    normalized = str(path).replace("\\", "/")
    lower = normalized.lower()
    for marker in _LIVE_PATH_MARKERS:
        if marker in lower:
            return f"Ausgabepfad darf kein Live-Tablet-Pfad sein (Marker: {marker!r})."
    return None


def _parse_target(raw: dict[str, Any]) -> Any:
    from canonical_model import BBox, ElementRef, FreePoint, FreeRect, Point2D

    kind = raw.get("kind")
    if kind == "element_id":
        return ElementRef(element_id=raw["element_id"])
    if kind == "rect":
        bbox = raw.get("bbox") or raw
        return FreeRect(bbox=BBox(**bbox))
    if kind == "point":
        pt = raw.get("point") or raw
        return FreePoint(point=Point2D(**pt))
    raise ValueError(f"Unbekanntes target.kind: {kind!r}")


def _empty_ergebnis(dry_run: bool) -> dict[str, Any]:
    return {
        "params": None,
        "write": None,
        "output_rm_path": None,
        "dry_run": dry_run,
    }


def append_text_impl(
    rm_path: str | Path,
    text: str,
    target: dict[str, Any] | None = None,
    *,
    output_rm_path: str | Path | None = None,
    dry_run: bool = False,
    delivery: Literal["file", "live_inject"] = "file",
    page_uuid: str | None = None,
    gap_px: float = 12.0,
) -> dict[str, Any]:
    """Typisierten Text an eine `.rm`-Kopie anhängen (`delivery='file'`)."""
    fehlgeschlagen: list[dict[str, str]] = []

    if delivery != "file":
        from remarkable_atlas_mcp.delivery_policy import reject_live_inject

        rejected = reject_live_inject(dry_run=dry_run, tool="append_text")
        ergebnis = _empty_ergebnis(dry_run)
        ergebnis["metrics"] = rejected["metrics"]
        return {
            "ergebnis": ergebnis,
            "methode": "rejected",
            "fehlgeschlagen": rejected["fehlgeschlagen"],
        }

    page = from_rm_file(rm_path, page_uuid=page_uuid)
    if not page.all_lines():
        from remarkable_atlas_mcp.read_adapter import ensure_page_lines

        page = ensure_page_lines(page)
    if target is None:
        target = {"kind": "element_id", "element_id": page.id}

    try:
        from remarkable_atlas_mcp.target_resolve import parse_and_resolve

        parsed, _metrics = parse_and_resolve(page, target)
        request = WriteRequest(
            gesture="append_text",
            target=parsed,
            delivery=delivery,
            text=text,
            gap_px=gap_px,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "ergebnis": _empty_ergebnis(dry_run),
            "methode": "validation_error",
            "fehlgeschlagen": [{"methode": "WriteRequest", "grund": str(exc)}],
        }

    try:
        params = map_to_pur_params(page, request)
    except TextBlockConflictError as exc:
        fehlgeschlagen.append({"methode": "append_text", "grund": str(exc)})
        return {
            "ergebnis": _empty_ergebnis(dry_run),
            "methode": "pur.rmpage.append_text",
            "fehlgeschlagen": fehlgeschlagen,
        }
    except Exception as exc:  # noqa: BLE001
        fehlgeschlagen.append({"methode": "append_text", "grund": str(exc)})
        return {
            "ergebnis": _empty_ergebnis(dry_run),
            "methode": "pur.rmpage.append_text",
            "fehlgeschlagen": fehlgeschlagen,
        }

    if dry_run:
        return {
            "ergebnis": {
                "params": params,
                "write": None,
                "output_rm_path": None,
                "dry_run": True,
            },
            "methode": "pur.rmpage.append_text",
            "fehlgeschlagen": fehlgeschlagen,
        }

    if not output_rm_path:
        fehlgeschlagen.append(
            {
                "methode": "output_rm_path",
                "grund": "output_rm_path ist bei dry_run=False erforderlich.",
            },
        )
        return {
            "ergebnis": {
                "params": params,
                "write": None,
                "output_rm_path": None,
                "dry_run": False,
            },
            "methode": "pur.rmpage.append_text",
            "fehlgeschlagen": fehlgeschlagen,
        }

    live_err = _reject_live_output_path(output_rm_path)
    if live_err:
        fehlgeschlagen.append({"methode": "output_rm_path", "grund": live_err})
        return {
            "ergebnis": {
                "params": params,
                "write": None,
                "output_rm_path": None,
                "dry_run": False,
            },
            "methode": "pur.rmpage.append_text",
            "fehlgeschlagen": fehlgeschlagen,
        }

    write_info = rmpage.append_text(
        str(rm_path),
        params["text"],
        str(output_rm_path),
        pos_x=params["pos_x"],
        pos_y=params["pos_y"],
        width=params["width"],
    )
    from remarkable_atlas_mcp.digest_gate import verify_rm_extension

    gate, gate_errors = verify_rm_extension(rm_path, output_rm_path)
    if gate_errors:
        return {
            "ergebnis": {
                "params": params,
                "write": None,
                "output_rm_path": None,
                "dry_run": False,
                "metrics": {"digest_gate": gate},
            },
            "methode": "digest_gate_rejected",
            "fehlgeschlagen": fehlgeschlagen + gate_errors,
        }

    return {
        "ergebnis": {
            "params": params,
            "write": write_info,
            "output_rm_path": str(output_rm_path),
            "dry_run": False,
            "metrics": {"digest_gate": gate},
        },
        "methode": "pur.rmpage.append_text",
        "fehlgeschlagen": fehlgeschlagen,
    }