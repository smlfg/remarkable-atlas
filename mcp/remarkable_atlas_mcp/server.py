"""MCP-Server: Lesen, OCR-Iteration, Annotieren, Text anhängen, sicherer Push."""

from __future__ import annotations

import base64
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
- `annotate_page` — Striche in Agentenebene „Underline Agent“ auf Ausgabekopie schreiben
- `list_ocr_engines` — die 10 OCR/VLM-Engines mit Verfügbarkeit, Quelle, Tempo und Einsatz
- `render_crop` — PNG-Ausschnitt eines Ziels (Zeile, Region oder Rechteck), bevor eine Engine läuft
- `ocr_target` — genau eine Engine auf ein Ziel (`mode="auto"` wählt text oder math)
- `ocr_consensus` — mehrere Engines bis zur Textähnlichkeit. Nicht nach dem ersten
  `apple_vision`-Treffer aufhören.
- `append_text` — typisierten Text an eine Dateikopie anhängen
- `push_page_safe` — Präfix-sicherer Delta-Push, Standard `dry_run=True`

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
    """SSH-Erreichbarkeit des Tablets (usb, dann wlan, dann tailscale)."""
    return transport.check_health(timeout_s=timeout_s)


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
    rm_path: str,
    page_uuid: str | None = None,
    default_content_type: str = "text",
    cache_dir: str | None = None,
    png_out_path: str | None = None,
    strategies: list[str] | None = None,
    timeout_s: float = 30.0,
    include_strokes: bool = False,
    ocr_mode: Literal["consensus", "fast", "none"] = "fast",
    tutor: dict | None = None,
) -> types.CallToolResult:
    """Return a full PNG and structure. Local Apple Vision adds unverified text by default. Use none to disable OCR. tutor prüft eine übergebene Abschrift und unterstreicht nur im Dry-Run."""
    from remarkable_atlas_mcp.read_adapter import read_page_from_rm, render_page_image

    result = read_page_from_rm(
        rm_path, page_uuid=page_uuid, default_content_type=default_content_type,
        cache_dir=cache_dir, strategies=strategies, timeout_s=timeout_s,
        include_strokes=include_strokes, ocr_mode=ocr_mode,
    )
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