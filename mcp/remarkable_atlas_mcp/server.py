"""MCP-Server: health, read_page, annotate_page (Dateiweg; Upload über remarkable-mcp)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, Literal

from mcp.server import MCPServer

from remarkable_atlas_mcp import transport

_REPO_ROOT = Path(__file__).resolve().parents[2]
_UNDERLINE_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/underline")

_LIVE_PATH_MARKERS = (
    "/home/root/",
    "xochitl",
    "remarkable:",
    "/usr/share/remarkable",
)

_INSTRUCTIONS = """# remarkable-atlas MCP

Seiten **lesen** und **annotieren** (Unterstreichung, Haken, Kreis) auf lokalen `.rm`-Dateien —
Standardweg `delivery="file"` (Kopie schreiben, niemals Live-Injektion aufs Tablet).

## Datei-Upload & Bibliotheksverwaltung

**Nicht** dieser Server: Upload, Ordner anlegen, Umbenennen, Löschen und Tablet-Bibliothek
laufen über den installierten **SamMorrowDrums/remarkable-mcp** (`remarkable-mcp` CLI bzw.
`remarkable_browse`, `remarkable_read`, Upload-Tools dort).

## Tools hier

- `health` — SSH-Erreichbarkeit (usb → wlan → tailscale), nur Diagnose
- `read_page` — `.rm` ins kanonische Seitenmodell (+ optional OCR-Kette wenn read_adapter gemergt)
- `annotate_page` — Striche in Agentenebene „Underline Agent“ auf Ausgabekopie schreiben
"""

_canonical: Any | None = None


def _repo_on_path() -> None:
    root = str(_REPO_ROOT)
    if root not in sys.path:
        sys.path.append(root)


def _load_canonical() -> Any:
    global _canonical
    if _canonical is not None:
        return _canonical
    _repo_on_path()
    path = _REPO_ROOT / "canonical_model.py"
    spec = importlib.util.spec_from_file_location("canonical_model", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"canonical_model nicht ladbar: {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("canonical_model", mod)
    spec.loader.exec_module(mod)
    _canonical = mod
    return mod


def _ensure_underline_agent() -> None:
    root = str(_UNDERLINE_ROOT)
    if root not in sys.path:
        sys.path.append(root)


def _reject_live_output_path(path: str) -> str | None:
    normalized = path.replace("\\", "/")
    lower = normalized.lower()
    for marker in _LIVE_PATH_MARKERS:
        if marker in lower:
            return f"Ausgabepfad darf kein Live-Tablet-Pfad sein (Marker: {marker!r})."
    return None


def _parse_target(cm: Any, raw: dict[str, Any]) -> Any:
    kind = raw.get("kind")
    if kind == "element_id":
        return cm.ElementRef(element_id=raw["element_id"])
    if kind == "rect":
        bbox = raw.get("bbox") or raw
        return cm.FreeRect(bbox=cm.BBox(**bbox))
    if kind == "point":
        pt = raw.get("point") or raw
        return cm.FreePoint(point=cm.Point2D(**pt))
    raise ValueError(f"Unbekanntes target.kind: {kind!r}")


def _build_write_request(
    cm: Any,
    *,
    gesture: str,
    target: dict[str, Any],
    style: dict[str, Any] | None,
    delivery: str,
    gap_px: float,
) -> Any:
    return cm.WriteRequest(
        gesture=gesture,
        target=_parse_target(cm, target),
        style=cm.StrokeStyle(**(style or {})),
        delivery=delivery,
        gap_px=gap_px,
    )


def read_page_impl(
    rm_path: str,
    *,
    page_uuid: str | None = None,
    default_content_type: str = "text",
    cache_dir: str | None = None,
    png_out_path: str | None = None,
    strategies: list[str] | None = None,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    fehlgeschlagen: list[dict[str, str]] = []
    try:
        from remarkable_atlas_mcp.read_adapter import read_page_from_rm
    except ImportError as exc:
        fehlgeschlagen.append(
            {"methode": "read_adapter_unavailable", "grund": str(exc)},
        )
        cm = _load_canonical()
        page = cm.from_rm_file(
            rm_path,
            default_content_type=default_content_type,  # type: ignore[arg-type]
            page_uuid=page_uuid,
            cache_dir=cache_dir,
        )
        text = "\n".join(ln.text for ln in page.all_lines() if ln.text)
        return {
            "ergebnis": {
                "page": page.model_dump(),
                "text": text,
                "png_path": page.png_path,
            },
            "methode": "canonical_model.from_rm_file",
            "fehlgeschlagen": fehlgeschlagen,
        }

    result = read_page_from_rm(
        rm_path,
        page_uuid=page_uuid,
        default_content_type=default_content_type,
        cache_dir=cache_dir,
        png_out_path=png_out_path,
        strategies=strategies,
        timeout_s=timeout_s,
    )
    return {
        "ergebnis": {
            "page": result["ergebnis"]["page"],
            "text": result["ergebnis"]["text"],
            "png_path": result["ergebnis"]["png_path"],
        },
        "methode": result.get("methode", "read_adapter"),
        "fehlgeschlagen": list(result.get("fehlgeschlagen") or []) + fehlgeschlagen,
    }


def _plan_underline(cm: Any, page: Any, request: Any) -> tuple[dict[str, Any], str]:
    from underline_agent.plan import _place, plan, underline_width

    params = cm.map_to_underline_params(page, request)
    mode = params["mode"]
    if mode == "plan":
        out = plan(
            params["page"],
            params["selection"],
            width=params.get("width"),
            gap=params.get("gap"),
            color=params.get("color", "red"),
        )
        return out, "underline_agent.plan.plan"

    stroke = _place(
        params["page"],
        params["box"],
        int(params["line_index"]),
        underline_width(params["box"], params.get("width")),
        float(params["gap"]),
        limit_y=params.get("limit_y"),
    )
    if stroke is not None:
        stroke["color"] = params.get("color", "red")
    strokes = [stroke] if stroke else []
    skipped: list[dict[str, Any]] = []
    if not strokes:
        skipped.append({"index": params["line_index"], "reason": "no_free_space"})
    reason = None if strokes else "no_free_space"
    return {
        "strokes": strokes,
        "lines": [params["line_index"]] if strokes else [],
        "skipped": skipped,
        "reason": reason,
    }, "underline_agent.plan._place"


def _plan_tick(cm: Any, page: Any, request: Any) -> tuple[dict[str, Any], str]:
    from underline_agent import tick as tick_mod

    params = cm.map_to_tick_params(page, request)
    page_dict = params["page"]
    lines = params["lines"]
    selection = params.get("selection") or []

    agreed_plan = False
    if selection:
        by_index = {int(ln["index"]): ln for ln in lines}
        agreed_plan = all(
            by_index.get(int(i), {}).get("agreed")
            and not by_index.get(int(i), {}).get("unreadable")
            for i in selection
            if int(i) in by_index
        )

    if agreed_plan and selection:
        out = tick_mod.plan_ticks(page_dict, lines, selection)
        return out, "underline_agent.tick.plan_ticks"

    box = params["box"]
    line_index = int(selection[0]) if selection else -1
    stroke = tick_mod.tick_stroke(page_dict, box, line_index)
    if stroke is None:
        return {
            "strokes": [],
            "lines": [],
            "skipped": [{"index": line_index, "reason": "no_free_space"}],
            "reason": "no_free_space",
        }, "underline_agent.tick.tick_stroke"
    return {
        "strokes": [stroke],
        "lines": [line_index] if line_index >= 0 else [],
        "skipped": [],
        "reason": None,
    }, "underline_agent.tick.tick_stroke"


def _plan_circle(cm: Any, page: Any, request: Any) -> tuple[dict[str, Any] | None, str, list[dict[str, str]]]:
    fehlgeschlagen: list[dict[str, str]] = []
    try:
        from remarkable_atlas_mcp.circle_adapter import plan_circle_request
    except ImportError as exc:
        fehlgeschlagen.append(
            {"methode": "circle_adapter_unavailable", "grund": str(exc)},
        )
        return None, "circle_adapter_unavailable", fehlgeschlagen

    out = plan_circle_request(page, request)
    return out, "remarkable_atlas_mcp.circle_adapter.plan_circle_request", fehlgeschlagen


def annotate_page_impl(
    rm_path: str,
    gesture: Literal["underline", "tick", "circle"],
    target: dict[str, Any],
    style: dict[str, Any] | None = None,
    delivery: Literal["file", "live_inject"] = "file",
    output_rm_path: str | None = None,
    dry_run: bool = False,
    page_uuid: str | None = None,
    cache_dir: str | None = None,
    gap_px: float = 12.0,
) -> dict[str, Any]:
    cm = _load_canonical()
    fehlgeschlagen: list[dict[str, str]] = []

    if delivery != "file":
        return {
            "ergebnis": {
                "strokes": [],
                "output_rm_path": None,
                "dry_run": dry_run,
                "metrics": {},
            },
            "methode": "rejected",
            "fehlgeschlagen": [
                {
                    "methode": "delivery",
                    "grund": "live_inject wird nicht unterstützt (kein evdev, nur delivery=file).",
                },
            ],
        }

    try:
        request = _build_write_request(
            cm,
            gesture=gesture,
            target=target,
            style=style,
            delivery=delivery,
            gap_px=gap_px,
        )
    except Exception as exc:
        return {
            "ergebnis": {
                "strokes": [],
                "output_rm_path": None,
                "dry_run": dry_run,
                "metrics": {},
            },
            "methode": "validation_error",
            "fehlgeschlagen": [{"methode": "WriteRequest", "grund": str(exc)}],
        }

    page = cm.from_rm_file(
        rm_path,
        page_uuid=page_uuid,
        cache_dir=cache_dir,
    )
    if not page.all_lines():
        try:
            from remarkable_atlas_mcp.read_adapter import ensure_page_lines

            page = ensure_page_lines(page)
        except ImportError:
            pass

    plan_result: dict[str, Any] | None = None
    methode = "unknown"

    try:
        _ensure_underline_agent()
        if gesture == "underline":
            plan_result, methode = _plan_underline(cm, page, request)
        elif gesture == "tick":
            plan_result, methode = _plan_tick(cm, page, request)
        elif gesture == "circle":
            plan_result, methode, circle_failed = _plan_circle(cm, page, request)
            fehlgeschlagen.extend(circle_failed)
            if plan_result is None:
                return {
                    "ergebnis": {
                        "strokes": [],
                        "output_rm_path": None,
                        "dry_run": dry_run,
                        "metrics": {},
                    },
                    "methode": methode,
                    "fehlgeschlagen": fehlgeschlagen,
                }
    except Exception as exc:
        return {
            "ergebnis": {
                "strokes": [],
                "output_rm_path": None,
                "dry_run": dry_run,
                "metrics": {},
            },
            "methode": methode,
            "fehlgeschlagen": fehlgeschlagen
            + [{"methode": gesture, "grund": str(exc)}],
        }

    strokes = list(plan_result.get("strokes") or [])
    metrics = dict(plan_result.get("metrics") or {})
    metrics["reason"] = plan_result.get("reason")
    metrics["skipped"] = plan_result.get("skipped", [])

    if not strokes:
        return {
            "ergebnis": {
                "strokes": [],
                "output_rm_path": None,
                "dry_run": dry_run,
                "metrics": metrics,
            },
            "methode": methode,
            "fehlgeschlagen": fehlgeschlagen
            + [
                {
                    "methode": "plan",
                    "grund": str(plan_result.get("reason") or "no_strokes"),
                },
            ],
        }

    if dry_run:
        return {
            "ergebnis": {
                "strokes": strokes,
                "output_rm_path": None,
                "dry_run": True,
                "metrics": metrics,
            },
            "methode": methode,
            "fehlgeschlagen": fehlgeschlagen,
        }

    if not output_rm_path:
        return {
            "ergebnis": {
                "strokes": strokes,
                "output_rm_path": None,
                "dry_run": False,
                "metrics": metrics,
            },
            "methode": methode,
            "fehlgeschlagen": fehlgeschlagen
            + [
                {
                    "methode": "output_rm_path",
                    "grund": "output_rm_path ist bei dry_run=False erforderlich.",
                },
            ],
        }

    live_err = _reject_live_output_path(output_rm_path)
    if live_err:
        return {
            "ergebnis": {
                "strokes": strokes,
                "output_rm_path": None,
                "dry_run": False,
                "metrics": metrics,
            },
            "methode": methode,
            "fehlgeschlagen": fehlgeschlagen
            + [{"methode": "output_rm_path", "grund": live_err}],
        }

    from underline_agent.write import append_strokes

    write_metrics = append_strokes(
        rm_path,
        strokes,
        output_rm_path,
        page_width=int(page.geometry.paper_width),
    )
    metrics["write"] = write_metrics

    return {
        "ergebnis": {
            "strokes": strokes,
            "output_rm_path": output_rm_path,
            "dry_run": False,
            "metrics": metrics,
        },
        "methode": methode,
        "fehlgeschlagen": fehlgeschlagen,
    }


server = MCPServer("remarkable-atlas", instructions=_INSTRUCTIONS)


@server.tool()
def health(timeout_s: float = 3.0) -> dict:
    """SSH-Erreichbarkeit des Tablets (usb, dann wlan, dann tailscale)."""
    return transport.check_health(timeout_s=timeout_s)


@server.tool()
def read_page(
    rm_path: str,
    page_uuid: str | None = None,
    default_content_type: str = "text",
    cache_dir: str | None = None,
    png_out_path: str | None = None,
    strategies: list[str] | None = None,
    timeout_s: float = 30.0,
) -> dict:
    """Liest eine `.rm`-Seite ins kanonische Modell (optional mit read_adapter-OCR-Kette)."""
    return read_page_impl(
        rm_path,
        page_uuid=page_uuid,
        default_content_type=default_content_type,
        cache_dir=cache_dir,
        png_out_path=png_out_path,
        strategies=strategies,
        timeout_s=timeout_s,
    )


@server.tool()
def annotate_page(
    rm_path: str,
    gesture: Literal["underline", "tick", "circle"],
    target: dict,
    style: dict | None = None,
    delivery: Literal["file", "live_inject"] = "file",
    output_rm_path: str | None = None,
    dry_run: bool = False,
    page_uuid: str | None = None,
    cache_dir: str | None = None,
    gap_px: float = 12.0,
) -> dict:
    """Plant Annotierungsstriche und schreibt sie bei delivery=file auf eine Ausgabekopie."""
    return annotate_page_impl(
        rm_path,
        gesture,
        target,
        style=style,
        delivery=delivery,
        output_rm_path=output_rm_path,
        dry_run=dry_run,
        page_uuid=page_uuid,
        cache_dir=cache_dir,
        gap_px=gap_px,
    )


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()