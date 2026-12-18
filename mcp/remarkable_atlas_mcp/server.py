"""MCP-Server: Lesen, OCR-Iteration, Annotieren, Text anhängen, sicherer Push."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import dataclasses
import io
import sys
from pathlib import Path
from typing import Any, Literal

from mcp import types
from mcp.server import MCPServer

from remarkable_atlas_mcp import transport

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SERVER_STARTED_AT = datetime.now(timezone.utc).isoformat()
_UNDERLINE_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/underline")

_LIVE_PATH_MARKERS = (
    "/home/root/",
    "xochitl",
    "remarkable:",
    "/usr/share/remarkable",
)

_INSTRUCTIONS = """# remarkable-atlas MCP

Seiten **lesen**, per **OCR/VLM iterieren** und **annotieren** (Unterstreichung, Haken, Kreis)
auf lokalen `.rm`-Dateien. Standardweg `delivery="file"` (Kopie schreiben, niemals Live-Injektion
aufs Tablet). `push_page_safe` bleibt standardmäßig `dry_run=True`.

## Datei-Upload & Bibliotheksverwaltung

**Nicht** dieser Server: Upload, Ordner anlegen, Umbenennen, Löschen und Tablet-Bibliothek
laufen über den installierten **SamMorrowDrums/remarkable-mcp** (`remarkable-mcp` CLI bzw.
`remarkable_browse`, `remarkable_read`, Upload-Tools dort).

## Tools hier

- `health` — SSH-Erreichbarkeit (usb → wlan → tailscale), nur Diagnose
- `read_page` — PNG der gesamten Seite und Struktur mit IDs. Lies zuerst das Bild.
  Standard fast: lokale Apple-Vision-Zeilen als unsichere Zusatzinformation.
  none deaktiviert OCR, consensus startet ausdrücklich die Engine-Kette.
  text_confidence=null bedeutet unbekannt. Rechtecke können mehrere Zeilen umfassen.
  Optional `tutor`: eine übergebene Teilkette (Aufgabe separat, Abschrift je Zeilen-ID)
  prüfen und den ersten mathematischen Befund per `element_id` nur im Dry-Run unterstreichen.
- `annotate_page` — Striche (`underline`, `tick`, `checkbox_tick`, `circle`, `strikethrough`) in Agentenebene „Underline Agent“ auf Ausgabekopie schreiben
- `list_ocr_engines` — die 10 OCR/VLM-Engines mit Verfügbarkeit, Quelle, Tempo und Einsatz
- `render_crop` — PNG-Ausschnitt eines Ziels (Zeile, Region oder Rechteck), bevor eine Engine läuft
- `ocr_target` — genau eine Engine auf ein Ziel (`mode="auto"` wählt text oder math)
- `ocr_consensus` — mehrere Engines bis zur Textähnlichkeit. Nicht nach dem ersten
  `apple_vision`-Treffer aufhören.
- `append_text` — typisierten Text an eine Dateikopie anhängen
- `push_page_safe` — Präfix-sicherer Delta-Push (Dateiweg, startet xochitl neu), Standard `dry_run=True`
- `draw_live_evdev` — optionales nahtloses Live-Zeichnen über `/dev/input/event2` ohne xochitl-Neustart, Standard `dry_run=True`
- `find_notebook_pages` — Notizbuchnamen per SSH in Seiten-UUIDs und `device_page_path` auflösen
- `watch_pen_start` / `watch_pen_read` / `watch_pen_stop` — rein lesender Live-Stiftstrom (BP-01/R17)

## OCR-Iteration über die 10 Engines

Reihenfolge, wenn eine Zeile gelesen werden soll:

1. `list_ocr_engines` — welche der 10 Engines lokal da sind
   (`apple_vision`, `tesseract`, `texteller_formula`, `glm_ocr`, `qwen2_5vl`, `lfm3_vl`,
   `inkling_2_mini`, `gemma4_26b`, `qwen3_6_35b`, `qwen4_35b`).
2. `render_crop` — denselben Ausschnitt einmal rendern und bei Bedarf ansehen.
3. `ocr_target` — eine Engine. Für Mathe zuerst `texteller_formula` (`.venv_structure`),
   für Handschrift zuerst `glm_ocr`.
4. `ocr_consensus` — bis zwei Engines übereinstimmen (`min_agreement`, Standard 0.80).
   Text-Kette: `glm_ocr`, `qwen2_5vl`, `apple_vision`, `gemma4_26b`.
   Mathe-Kette: `texteller_formula`, `glm_ocr`, `qwen2_5vl`, `qwen3_6_35b`.
   `suggested_next_engines` nennt die übrigen Engines der Zehn, falls noch kein Konsens da ist.
   Weiter iterieren, statt einen einzelnen `apple_vision`-Text als Ergebnis zu nehmen.
5. `read_page` mit `ocr_mode="consensus"` macht dieselbe Iteration für jede Zeile und
   schreibt `ocr_attempts`, `text`, `agreed` und `provenance.text_*`.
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
    if "canonical_model" in sys.modules:
        _canonical = sys.modules["canonical_model"]
        return _canonical
    import canonical_model as mod

    _canonical = mod
    return mod


def _ensure_underline_agent() -> None:
    root = str(_UNDERLINE_ROOT)
    if root not in sys.path:
        sys.path.append(root)


_AUTHOR_PART = 1


def _collect_crdt_ids(obj: Any, out: list[Any], seen: set[int] | None = None) -> None:
    """Alle CrdtId in einem rmscene-Objektbaum (inkl. Dataclass-Felder) sammeln."""
    from rmscene.tagged_block_common import CrdtId

    if obj is None or isinstance(obj, (str, bytes, int, float, bool)):
        return
    seen = seen if seen is not None else set()
    oid = id(obj)
    if oid in seen:
        return
    seen.add(oid)
    if isinstance(obj, CrdtId):
        out.append(obj)
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            _collect_crdt_ids(key, out, seen)
            _collect_crdt_ids(value, out, seen)
        return
    if isinstance(obj, (list, tuple, set)):
        for item in obj:
            _collect_crdt_ids(item, out, seen)
        return
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        for field in dataclasses.fields(obj):
            _collect_crdt_ids(getattr(obj, field.name), out, seen)
        return
    if hasattr(obj, "sequence_items"):
        for item in obj.sequence_items():
            _collect_crdt_ids(item, out, seen)
    raw_dict = getattr(obj, "__dict__", None)
    if isinstance(raw_dict, dict):
        for value in raw_dict.values():
            _collect_crdt_ids(value, out, seen)


def _append_strokes_safe(
    path_in: str,
    strokes: list[dict],
    path_out: str,
    *,
    page_width: int,
) -> dict[str, Any]:
    """Wie underline_agent.write.append_strokes, mit vollständiger CrdtId-Erkennung."""
    from rmscene import read_blocks, read_tree, scene_items as si, write_blocks
    from rmscene.crdt_sequence import CrdtSequenceItem
    from rmscene.scene_stream import (
        SceneGroupItemBlock,
        SceneLineItemBlock,
        SceneTreeBlock,
        TreeNodeBlock,
    )
    from rmscene.tagged_block_common import HEADER_V6, CrdtId, LwwValue
    from underline_agent.page import AGENT_LAYER
    from underline_agent.write import line_item

    with open(path_in, "rb") as handle:
        original = handle.read()
    blocks = list(read_blocks(io.BytesIO(original)))
    tree = read_tree(io.BytesIO(original))

    ids: list[CrdtId] = []
    _collect_crdt_ids(blocks, ids)
    _collect_crdt_ids(tree.root, ids)
    counter = max([i.part2 for i in ids if i.part1 == _AUTHOR_PART] + [0]) + 1

    def new_id() -> CrdtId:
        nonlocal counter
        counter += 1
        return CrdtId(_AUTHOR_PART, counter - 1)

    new_blocks: list[Any] = []
    item_ids: list[str] = []
    layer = None
    for child in tree.root.children.values():
        if isinstance(child, si.Group) and child.label and child.label.value == AGENT_LAYER:
            layer = child
    if layer is None:
        layer_id = new_id()
        root_keys = list(tree.root.children.keys())
        new_blocks.append(
            SceneTreeBlock(
                tree_id=layer_id,
                node_id=CrdtId(0, 0),
                is_update=True,
                parent_id=CrdtId(0, 1),
            ),
        )
        new_blocks.append(
            TreeNodeBlock(
                si.Group(
                    node_id=layer_id,
                    label=LwwValue(timestamp=new_id(), value=AGENT_LAYER),
                ),
            ),
        )
        new_blocks.append(
            SceneGroupItemBlock(
                parent_id=CrdtId(0, 1),
                item=CrdtSequenceItem(
                    item_id=new_id(),
                    left_id=root_keys[-1] if root_keys else CrdtId(0, 0),
                    right_id=CrdtId(0, 0),
                    deleted_length=0,
                    value=layer_id,
                ),
            ),
        )
        left: CrdtId = CrdtId(0, 0)
    else:
        layer_id = layer.node_id
        keys = list(layer.children.keys())
        left = keys[-1] if keys else CrdtId(0, 0)

    for stroke in strokes:
        iid = new_id()
        new_blocks.append(
            SceneLineItemBlock(
                parent_id=layer_id,
                item=CrdtSequenceItem(
                    item_id=iid,
                    left_id=left,
                    right_id=CrdtId(0, 0),
                    deleted_length=0,
                    value=line_item(stroke, page_width),
                ),
            ),
        )
        left = iid
        item_ids.append(f"{iid.part1}:{iid.part2}")

    buf = io.BytesIO()
    write_blocks(buf, new_blocks)
    tail = buf.getvalue()
    assert tail.startswith(HEADER_V6)
    with open(path_out, "wb") as handle:
        handle.write(original + tail[len(HEADER_V6) :])
    with open(path_out, "rb") as handle:
        written = handle.read()
    return {
        "original_bytes": len(original),
        "appended_bytes": len(tail) - len(HEADER_V6),
        "new_strokes": len(strokes),
        "item_ids": item_ids,
        "layer": AGENT_LAYER,
        "layer_created": layer is None,
        "prefix_identical": written[: len(original)] == original,
        "path_out": path_out,
    }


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
        gesture="free_strokes" if gesture in ("strikethrough", "checkbox_tick") else gesture,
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
    include_strokes: bool = False,
    ocr_mode: Literal["consensus", "fast", "none"] = "consensus",
    min_agreement: float = 0.80,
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
                "page": page.compact_dump(include_strokes=include_strokes),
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
        include_strokes=include_strokes,
        ocr_mode=ocr_mode,
        min_agreement=min_agreement,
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
    from remarkable_atlas_mcp.underline_fix import plan_underline_full_first

    return plan_underline_full_first(cm, page, request)


def _plan_tick(
    cm: Any,
    page: Any,
    request: Any,
    *,
    color_override: str | None = None,
) -> tuple[dict[str, Any], str]:
    from remarkable_atlas_mcp.underline_fix import plan_tick_smart

    return plan_tick_smart(cm, page, request, color_override=color_override)


def _plan_checkbox_tick(
    cm: Any,
    page: Any,
    request: Any,
    *,
    color_override: str | None = None,
) -> tuple[dict[str, Any], str]:
    from remarkable_atlas_mcp.underline_fix import plan_checkbox_tick

    return plan_checkbox_tick(cm, page, request, color_override=color_override)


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
    gesture: Literal["underline", "tick", "checkbox_tick", "circle", "strikethrough"],
    target: dict[str, Any],
    style: dict[str, Any] | None = None,
    delivery: Literal["file", "live_inject"] = "file",
    output_rm_path: str | None = None,
    dry_run: bool = False,
    page_uuid: str | None = None,
    cache_dir: str | None = None,
    gap_px: float = 12.0,
    preview_png_path: str | None = None,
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

    explicit_color = (style or {}).get("color")
    try:
        _ensure_underline_agent()
        if gesture == "underline":
            plan_result, methode = _plan_underline(cm, page, request)
        elif gesture == "tick":
            plan_result, methode = _plan_tick(cm, page, request, color_override=explicit_color)
        elif gesture == "checkbox_tick":
            plan_result, methode = _plan_checkbox_tick(
                cm, page, request, color_override=explicit_color
            )
        elif gesture == "strikethrough":
            from remarkable_atlas_mcp.underline_fix import plan_strikethrough

            plan_result, methode = plan_strikethrough(cm, page, request)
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
    raw_metrics = plan_result.get("metrics")
    if isinstance(raw_metrics, dict):
        metrics = dict(raw_metrics)
    elif isinstance(raw_metrics, list):
        metrics = {"decisions": raw_metrics}
    else:
        metrics = {}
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
        from remarkable_atlas_mcp.underline_fix import render_annotation_preview

        if preview_png_path:
            target_preview = Path(preview_png_path)
        elif output_rm_path:
            target_preview = Path(output_rm_path).with_suffix(".preview.png")
        elif cache_dir:
            target_preview = Path(cache_dir) / "annotate_preview.png"
        else:
            target_preview = Path("/tmp/remarkable_atlas_preview.png")
        saved_preview: str | None = None
        try:
            saved_preview = render_annotation_preview(page, strokes, target_preview)
        except Exception as exc:  # noqa: BLE001
            fehlgeschlagen.append({"methode": "preview_png", "grund": str(exc)})
        return {
            "ergebnis": {
                "strokes": strokes,
                "output_rm_path": None,
                "preview_png_path": saved_preview,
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

    write_metrics = _append_strokes_safe(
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
    """SSH-Erreichbarkeit des Tablets (usb, dann wlan, dann tailscale) inkl. Server-Metadaten."""
    return transport.check_health(
        timeout_s=timeout_s,
        started_at=_SERVER_STARTED_AT,
        repo_root=_REPO_ROOT,
    )


def _page_summary(page: dict, include_strokes: bool) -> None:
    """Only modify the detached wire copy. Atlas scores are not calibrated."""
    for region in page["regions"]:
        payload = region.get("payload") or {}
        if not include_strokes:
            region.pop("stroke_ids", None)
            payload.pop("plain_text", None)
        for block in payload.get("blocks", []):
            if not include_strokes:
                block.pop("text", None)
                block.pop("stroke_ids", None)
            for line in block["lines"]:
                if not include_strokes:
                    line.pop("stroke_ids", None)
                    line.pop("tokens", None)
                line["text_confidence"] = None
                line["uncertain"] = True
                line["provenance"]["text_confidence"] = None
                for attempt in line["ocr_attempts"]:
                    attempt["confidence"] = None


@server.tool()
def read_page(
    rm_path: str | None = None,
    page_uuid: str | None = None,
    default_content_type: str = "text",
    cache_dir: str | None = None,
    png_out_path: str | None = None,
    strategies: list[str] | None = None,
    timeout_s: float = 30.0,
    include_strokes: bool = False,
    ocr_mode: Literal["consensus", "fast", "none"] = "fast",
    tutor: dict | None = None,
    device_page_path: str | None = None,
    host: str | None = None,
    previous_sha256: str | None = None,
    wait_for_save_s: float = 0.0,
) -> types.CallToolResult:
    """Return a full PNG and structure. Optional device_page_path fetches from tablet with honest save_status (BP-01/R17)."""
    from remarkable_atlas_mcp.read_adapter import read_page_from_rm, render_page_image

    snapshot_info: dict[str, Any] | None = None
    if device_page_path and not rm_path:
        from remarkable_atlas_mcp.device_adapter import fetch_device_page_impl

        snap_res = fetch_device_page_impl(
            device_page_path,
            cache_dir or "/tmp/remarkable_atlas_snapshots",
            host=host,
            previous_sha256=previous_sha256,
            wait_for_save_s=wait_for_save_s,
            timeout_s=timeout_s,
        )
        snap_data = snap_res.get("ergebnis") or {}
        if not snap_data.get("local_rm_path"):
            err_json = json.dumps(snap_res, ensure_ascii=False, separators=(",", ":"))
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=err_json)],
                structured_content=snap_res,
                is_error=True,
            )
        rm_path = str(snap_data["local_rm_path"])
        snapshot_info = snap_data
    elif device_page_path and rm_path:
        err_payload = {
            "ergebnis": {},
            "methode": "read_page",
            "fehlgeschlagen": [
                {"methode": "args", "grund": "Genau eine Quelle angeben: rm_path oder device_page_path."}
            ],
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(err_payload, ensure_ascii=False))],
            structured_content=err_payload,
            is_error=True,
        )
    elif not rm_path:
        err_payload = {
            "ergebnis": {},
            "methode": "read_page",
            "fehlgeschlagen": [
                {"methode": "args", "grund": "rm_path oder device_page_path ist erforderlich."}
            ],
        }
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(err_payload, ensure_ascii=False))],
            structured_content=err_payload,
            is_error=True,
        )

    result = read_page_from_rm(
        rm_path, page_uuid=page_uuid, default_content_type=default_content_type,
        cache_dir=cache_dir, strategies=strategies, timeout_s=timeout_s,
        include_strokes=include_strokes, ocr_mode=ocr_mode,
    )
    if snapshot_info is not None:
        result.setdefault("metrics", {})["snapshot"] = snapshot_info
    scale = 0.5
    image, origin = render_page_image(result.pop("page"), scale=scale)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    png = buf.getvalue()
    data = result["ergebnis"]
    page = data["page"]
    if png_out_path is not None:
        path = Path(png_out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png)
        page["png_path"] = data["png_path"] = str(path)
    data["image"] = dict(origin=list(origin), scale=scale, width=image.width, height=image.height)
    data["text_confidence"] = None
    data["uncertain"] = True
    _page_summary(page, include_strokes)
    if tutor is not None:
        from remarkable_atlas_mcp.tutor_adapter import tutor_dry_run

        result["tutor"] = tutor_dry_run(rm_path, tutor)
    summary = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    return types.CallToolResult(
        content=[
            types.ImageContent(type="image", mime_type="image/png",
                               data=base64.b64encode(png).decode("ascii")),
            types.TextContent(type="text", text=summary),
        ],
        structured_content=result,
    )


@server.tool()
def list_ocr_engines() -> dict:
    """Listet die 10 lokalen OCR/VLM-Engines und ob sie gerade verfügbar sind."""
    from remarkable_atlas_mcp.ocr_engines import list_ocr_engines_impl

    return list_ocr_engines_impl()


@server.tool()
def ocr_target(
    rm_path: str,
    target: dict,
    engine: str = "glm_ocr",
    mode: str = "auto",
    page_uuid: str | None = None,
    scale: float = 2.0,
    pad: float = 25.0,
    timeout_s: float = 45.0,
) -> dict:
    """Eine OCR/VLM-Engine auf ein Ziel (Zeile, Region oder Rechteck)."""
    from remarkable_atlas_mcp.ocr_engines import ocr_target_impl

    return ocr_target_impl(
        rm_path,
        target,
        engine=engine,
        mode=mode,
        page_uuid=page_uuid,
        scale=scale,
        pad=pad,
        timeout_s=timeout_s,
    )


@server.tool()
def ocr_consensus(
    rm_path: str,
    target: dict,
    engines: list[str] | None = None,
    min_agreement: float = 0.80,
    max_engines: int = 4,
    mode: str = "auto",
    page_uuid: str | None = None,
    scale: float = 2.0,
    pad: float = 25.0,
    timeout_s: float = 45.0,
) -> dict:
    """Mehrere Engines auf dasselbe Ziel, bis der Text ausreichend übereinstimmt."""
    from remarkable_atlas_mcp.ocr_consensus import ocr_consensus_impl

    return ocr_consensus_impl(
        rm_path,
        target,
        engines=engines,
        min_agreement=min_agreement,
        max_engines=max_engines,
        mode=mode,
        page_uuid=page_uuid,
        scale=scale,
        pad=pad,
        timeout_s=timeout_s,
    )


@server.tool()
def render_crop(
    rm_path: str,
    target: dict,
    out_path: str | None = None,
    scale: float = 2.0,
    pad: float = 25.0,
    mono: bool = True,
    page_uuid: str | None = None,
    include_base64: bool = False,
) -> dict:
    """Rendert einen PNG-Ausschnitt eines Ziels, optional mit Base64."""
    from remarkable_atlas_mcp.render_crop import render_crop_impl

    return render_crop_impl(
        rm_path,
        target,
        out_path=out_path,
        scale=scale,
        pad=pad,
        mono=mono,
        page_uuid=page_uuid,
        include_base64=include_base64,
    )


@server.tool()
def append_text(
    rm_path: str,
    text: str,
    target: dict | None = None,
    output_rm_path: str | None = None,
    dry_run: bool = False,
    delivery: Literal["file", "live_inject"] = "file",
    page_uuid: str | None = None,
    gap_px: float = 12.0,
) -> dict:
    """Hängt typisierten Text an eine `.rm`-Kopie. `live_inject` wird abgelehnt."""
    from remarkable_atlas_mcp.text_adapter import append_text_impl

    return append_text_impl(
        rm_path,
        text,
        target,
        output_rm_path=output_rm_path,
        dry_run=dry_run,
        delivery=delivery,
        page_uuid=page_uuid,
        gap_px=gap_px,
    )


@server.tool()
def push_page_safe(
    local_base_rm: str,
    local_out_rm: str,
    device_page_path: str,
    host: str | None = None,
    dry_run: bool = True,
    backup_path: str | None = None,
    timeout_s: float = 3.0,
) -> dict:
    """Präfix-sicherer Delta-Push. Standard ist `dry_run=True` (kein Schreiben aufs Tablet)."""
    from remarkable_atlas_mcp.push_adapter import push_page_safe_impl

    return push_page_safe_impl(
        local_base_rm,
        local_out_rm,
        device_page_path,
        host=host,
        dry_run=dry_run,
        backup_path=backup_path,
        timeout_s=timeout_s,
    )


@server.tool()
def annotate_page(
    rm_path: str,
    gesture: Literal["underline", "tick", "checkbox_tick", "circle", "strikethrough"],
    target: dict,
    style: dict | None = None,
    delivery: Literal["file", "live_inject"] = "file",
    output_rm_path: str | None = None,
    dry_run: bool = False,
    page_uuid: str | None = None,
    cache_dir: str | None = None,
    gap_px: float = 12.0,
    preview_png_path: str | None = None,
) -> dict:
    """Plant Annotierungsstriche (underline, tick, checkbox_tick, circle, strikethrough) und liefert im Dry-Run ein Vorschau-PNG."""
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
        preview_png_path=preview_png_path,
    )


def draw_live_evdev_impl(
    rm_path: str,
    gesture: Literal["underline", "tick", "checkbox_tick", "circle", "strikethrough"],
    target: dict[str, Any],
    *,
    style: dict[str, Any] | None = None,
    host: str | None = None,
    device: str = "/dev/input/event2",
    dry_run: bool = True,
    pace_s: float = 0.0018,
    timeout_s: float = 20.0,
    page_uuid: str | None = None,
    cache_dir: str | None = None,
    gap_px: float = 12.0,
    preview_png_path: str | None = None,
    health_runner: Any | None = None,
    stream_runner: Any | None = None,
) -> dict[str, Any]:
    """Plant Striche lokal wie `annotate_page(dry_run=True)` und streamt sie optional ohne xochitl-Neustart."""
    from remarkable_atlas_mcp.live_inject_adapter import inject_strokes_live_impl

    planned = annotate_page_impl(
        rm_path,
        gesture,
        target,
        style=style,
        delivery="file",
        dry_run=True,
        page_uuid=page_uuid,
        cache_dir=cache_dir,
        gap_px=gap_px,
        preview_png_path=preview_png_path,
    )
    plan_data = planned.get("ergebnis") or {}
    strokes = list(plan_data.get("strokes") or [])
    if not strokes:
        return {
            "ergebnis": {
                "dry_run": bool(dry_run),
                "injected": False,
                "xochitl_restarted": False,
                "stroke_count": 0,
                "preview_png_path": plan_data.get("preview_png_path"),
                "plan_metrics": plan_data.get("metrics") or {},
            },
            "methode": planned.get("methode", "plan_failed"),
            "fehlgeschlagen": list(planned.get("fehlgeschlagen") or []),
        }

    evdev_res = inject_strokes_live_impl(
        strokes,
        host=host,
        device=device,
        pace_s=pace_s,
        timeout_s=timeout_s,
        dry_run=dry_run,
        health_runner=health_runner,
        stream_runner=stream_runner,
    )
    merged_erg = dict(evdev_res.get("ergebnis") or {})
    merged_erg["preview_png_path"] = plan_data.get("preview_png_path")
    merged_erg["plan_metrics"] = plan_data.get("metrics") or {}
    merged_erg["strokes"] = strokes
    return {
        "ergebnis": merged_erg,
        "methode": evdev_res.get("methode", "evdev"),
        "fehlgeschlagen": list(planned.get("fehlgeschlagen") or [])
        + list(evdev_res.get("fehlgeschlagen") or []),
    }


@server.tool()
def draw_live_evdev(
    rm_path: str,
    gesture: Literal["underline", "tick", "checkbox_tick", "circle", "strikethrough"],
    target: dict,
    style: dict | None = None,
    host: str | None = None,
    device: str = "/dev/input/event2",
    dry_run: bool = True,
    pace_s: float = 0.0018,
    timeout_s: float = 20.0,
    page_uuid: str | None = None,
    cache_dir: str | None = None,
    gap_px: float = 12.0,
    preview_png_path: str | None = None,
) -> dict:
    """Nahtloses Live-Zeichnen über `/dev/input/event2` ohne xochitl-Neustart (Standard `dry_run=True`)."""
    return draw_live_evdev_impl(
        rm_path,
        gesture,
        target,
        style=style,
        host=host,
        device=device,
        dry_run=dry_run,
        pace_s=pace_s,
        timeout_s=timeout_s,
        page_uuid=page_uuid,
        cache_dir=cache_dir,
        gap_px=gap_px,
        preview_png_path=preview_png_path,
    )


@server.tool()
def find_notebook_pages(
    name: str,
    host: str | None = None,
    timeout_s: float = 15.0,
) -> dict:
    """Löst einen Notizbuchnamen per SSH in Seiten-UUIDs und device_page_path auf (verweigert Mehrdeutigkeit)."""
    from remarkable_atlas_mcp.device_adapter import find_notebook_pages_impl

    return find_notebook_pages_impl(name, host=host, timeout_s=timeout_s)


@server.tool()
def watch_pen_start(
    host: str | None = None,
    device: str = "/dev/input/event2",
    timeout_s: float = 5.0,
) -> dict:
    """Startet den rein lesenden Live-Stiftstrom (ADR-010) gegen verzögertes xochitl-Speichern (BP-01/R17)."""
    from remarkable_atlas_mcp.pen_watch_adapter import watch_pen_start_impl

    return watch_pen_start_impl(host=host, device=device, timeout_s=timeout_s)


@server.tool()
def watch_pen_read(
    png_out_path: str | None = None,
    only_new: bool = True,
    filter_ui: bool = True,
    crop: bool = True,
    pad: int = 40,
) -> types.CallToolResult:
    """Liest Striche aus dem aktiven Live-Stiftstrom (Bild + Metadaten; keine rohen Bytes im JSON)."""
    from remarkable_atlas_mcp.pen_watch_adapter import watch_pen_read_impl

    bundle = watch_pen_read_impl(
        png_out_path=png_out_path,
        only_new=only_new,
        filter_ui=filter_ui,
        crop=crop,
        pad=pad,
    )
    payload = bundle["result"]
    png_bytes = bundle.get("png_bytes")
    content: list[Any] = []
    if png_bytes:
        content.append(
            types.ImageContent(
                type="image",
                mime_type="image/png",
                data=base64.b64encode(png_bytes).decode("ascii"),
            )
        )
    content.append(
        types.TextContent(
            type="text",
            text=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )
    )
    return types.CallToolResult(content=content, structured_content=payload)


@server.tool()
def watch_pen_stop() -> dict:
    """Beendet den aktiven Live-Stiftstrom sauber und liefert die Abschlussstatistik."""
    from remarkable_atlas_mcp.pen_watch_adapter import watch_pen_stop_impl

    return watch_pen_stop_impl()


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()