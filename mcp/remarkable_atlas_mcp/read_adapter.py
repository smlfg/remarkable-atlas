"""Lese-Adapter: CanonicalPage aus .rm, Zeilen-PNG, OCR/VLM-Kette, Text-Anreicherung."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Callable, Literal

from PIL import Image, ImageDraw, ImageOps

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OCR_ROOT = Path(
    "/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline"
)
_VISION_BIN = _OCR_ROOT / "ocr" / "vision_ocr"
_FORMULA_TT_PY = _OCR_ROOT / ".venv_structure" / "bin" / "python"
_OLLAMA_URL = "http://localhost:11434/api/generate"
_GLM_MODEL = "glm-ocr:q8_0"
_QWEN_MODEL = "qwen2.5vl:7b"

_DEFAULT_STRATEGIES = (
    "minimal_ocr_vision",
    "minimal_ocr_formula",
    "glm_ocr",
    "qwen2_5vl",
)

SUMMARY_MAX_BYTES = 15 * 1024
SUMMARY_HARD_BYTES = 30 * 1024
_FORMULA_PREPROCESS_ENGINES = frozenset(
    {"glm_ocr", "texteller_formula", "minimal_ocr_formula"},
)
_FORMULA_SIDECAR: dict[str, dict[str, Any]] = {}
_BUDGET_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/budget")

_RGB = {
    "black": (0, 0, 0),
    "gray": (128, 128, 128),
    "red": (215, 30, 30),
    "green": (20, 150, 50),
    "blue": (30, 70, 200),
    "yellow": (220, 180, 0),
    "cyan": (0, 160, 180),
    "magenta": (180, 0, 120),
    "pink": (230, 120, 180),
}

OcrFn = Callable[[Path, float], tuple[str, float | None]]
BackendOverrides = dict[str, Any]

_canonical: Any | None = None


def _load_canonical() -> Any:
    """Repo-Root ans sys.path; dieselbe canonical_model-Instanz wie Tests/Caller."""
    global _canonical
    if _canonical is not None:
        return _canonical
    root = str(_REPO_ROOT)
    if root not in sys.path:
        sys.path.append(root)
    import canonical_model as mod  # noqa: WPS433 — bewusst nach path-Append

    _canonical = mod
    return mod


def _page_key(page: Any) -> str:
    return str(page.page_uuid or page.source_path or page.id)


def _strokes_by_id(page: Any) -> dict[str, Any]:
    return {s.id: s for s in page.strokes}


def _user_stroke_ids(page: Any) -> list[str]:
    return [s.id for s in page.strokes if s.author == "user"]


def _union_user_bbox(page: Any, stroke_ids: list[str]) -> Any:
    cm = _load_canonical()
    boxes = []
    by_id = _strokes_by_id(page)
    for sid in stroke_ids:
        s = by_id.get(sid)
        if s is None or not s.points:
            continue
        xs = [p[0] for p in s.points]
        ys = [p[1] for p in s.points]
        boxes.append(cm.BBox(x0=min(xs), y0=min(ys), x1=max(xs), y1=max(ys)))
    if boxes:
        return cm.BBox(
            x0=min(b.x0 for b in boxes),
            y0=min(b.y0 for b in boxes),
            x1=max(b.x1 for b in boxes),
            y1=max(b.y1 for b in boxes),
        )
    return page.bbox


def ensure_page_lines(page: Any) -> Any:
    """Sorgt generisch dafür, dass jede Seite mindestens eine Line im Baum hat."""
    cm = _load_canonical()
    page_key = _page_key(page)
    strokes_by_id = _strokes_by_id(page)
    line_offset = max((ln.index for ln in page.all_lines()), default=-1) + 1
    claimed_region: set[str] = set(r.id for r in page.regions)

    for reg in page.regions:
        if reg.content_type != "math":
            continue
        payload = reg.payload
        if payload is None or not hasattr(payload, "blocks"):
            continue
        if payload.blocks:
            continue
        user_sids = [
            sid
            for sid in reg.stroke_ids
            if sid in strokes_by_id and strokes_by_id[sid].author == "user"
        ]
        if not user_sids:
            continue
        aux = cm.build_text_region(
            page_key,
            f"{reg.id}__hw",
            reg.bbox,
            user_sids,
            strokes_by_id,
            origin=reg.origin,
            metadata_ref=reg.metadata_ref,
            label=reg.label,
            line_index_offset=line_offset,
        )
        hw_blocks = [b for b in aux.blocks() if b.kind == "handwriting"]
        if hw_blocks:
            payload.blocks = hw_blocks
            line_offset = max((ln.index for ln in page.all_lines()), default=line_offset - 1) + 1

    if page.all_lines():
        return page

    user_ids = _user_stroke_ids(page)
    if not user_ids:
        return page

    reg_box = _union_user_bbox(page, user_ids)
    rid = cm.stable_region_id(
        page_key,
        "text",
        user_ids,
        reg_box,
        prev_regions=page.regions,
        claimed_ids=claimed_region,
    )
    companion = cm.build_text_region(
        page_key,
        rid,
        reg_box,
        user_ids,
        strokes_by_id,
        origin="detected",
        label="detected handwriting companion",
        line_index_offset=line_offset,
    )
    page.regions.append(companion)
    return page


def _draw_strokes(
    draw: ImageDraw.ImageDraw,
    strokes: list[Any],
    *,
    dx: float = 0.0,
    dy: float = 0.0,
    scale: float = 1.0,
    mono: bool = False,
) -> None:
    for s in strokes:
        col = (0, 0, 0) if mono else _RGB.get(getattr(s, "color", "black"), (0, 0, 0))
        w = max(1, int(round(float(getattr(s, "width_px", 3.0)) * scale)))
        pts = [
            ((float(p[0]) - dx) * scale, (float(p[1]) - dy) * scale)
            for p in getattr(s, "points", ())
        ]
        if len(pts) == 1:
            x, y = pts[0]
            draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=col)
        elif len(pts) >= 2:
            draw.line(pts, fill=col, width=w, joint="curve")
            for x, y in (pts[0], pts[-1]):
                draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=col)


def _strokes_for_line(page: Any, line: Any, pad: float) -> list[Any]:
    by_id = _strokes_by_id(page)
    if line.stroke_ids:
        return [by_id[sid] for sid in line.stroke_ids if sid in by_id]
    x0, y0, x1, y1 = line.bbox.x0, line.bbox.y0, line.bbox.x1, line.bbox.y1
    out: list[Any] = []
    for s in page.strokes:
        if s.author != "user":
            continue
        if any(
            x0 - pad <= float(p[0]) <= x1 + pad and y0 - pad <= float(p[1]) <= y1 + pad
            for p in s.points
        ):
            out.append(s)
    return out


def stroke_union_bbox(strokes: list[Any]) -> tuple[float, float, float, float] | None:
    """Vereinigung aller Strichpunkte inklusive halber Strichbreite."""
    x0 = math.inf
    y0 = math.inf
    x1 = -math.inf
    y1 = -math.inf
    seen = False
    for stroke in strokes:
        half = max(1.0, float(getattr(stroke, "width_px", 3.0) or 3.0) / 2.0)
        for point in getattr(stroke, "points", ()) or ():
            seen = True
            x = float(point[0])
            y = float(point[1])
            x0 = min(x0, x - half)
            y0 = min(y0, y - half)
            x1 = max(x1, x + half)
            y1 = max(y1, y + half)
    if not seen:
        return None
    return (x0, y0, x1, y1)


def content_frame(
    strokes: list[Any],
    fallback: tuple[float, float, float, float] | list[float],
    pad: float,
) -> tuple[float, float, float, float]:
    """Zeichenfenster: Vereinigung aus Fallback-Box und Strich-Union, plus pad.

    Die Fallback-Box (Zeile/Ziel) bleibt die Untergrenze. Ragt Tinte darüber hinaus,
    wächst das Fenster, damit kein Strich am Rand abgeschnitten wird.
    """
    fx0, fy0, fx1, fy1 = (float(v) for v in fallback)
    union = stroke_union_bbox(strokes)
    if union is not None:
        fx0 = min(fx0, union[0])
        fy0 = min(fy0, union[1])
        fx1 = max(fx1, union[2])
        fy1 = max(fy1, union[3])
    return (fx0 - pad, fy0 - pad, fx1 + pad, fy1 + pad)


def render_strokes_png(
    strokes: list[Any],
    *,
    fallback: tuple[float, float, float, float] | list[float],
    scale: float = 2.0,
    pad: float = 25.0,
    mono: bool = True,
) -> bytes:
    """PNG, dessen Canvas die Vereinigung der Striche plus pad vollständig enthält."""
    if not strokes:
        return b""
    x0, y0, x1, y1 = content_frame(strokes, fallback, pad)
    width = max(1, int(round((x1 - x0) * scale)))
    height = max(1, int(round((y1 - y0) * scale)))
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    drawn = strokes
    if mono:
        drawn = []
        for stroke in strokes:
            drawn.append(
                type(stroke)(
                    id=stroke.id,
                    points=stroke.points,
                    color=stroke.color,
                    width_px=max(1.5, float(getattr(stroke, "width_px", 3.0))),
                    layer=stroke.layer,
                    author=stroke.author,
                )
            )
    _draw_strokes(draw, drawn, dx=x0, dy=y0, scale=scale, mono=mono)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render_line_crop(
    page: Any,
    line: Any,
    *,
    scale: float = 2.0,
    pad: float = 25.0,
) -> bytes:
    """Schwarz-auf-weiß-PNG für eine Zeile (Union der Zielstriche plus pad)."""
    strokes = _strokes_for_line(page, line, pad)
    if not strokes:
        return b""
    fallback = (line.bbox.x0, line.bbox.y0, line.bbox.x1, line.bbox.y1)
    return render_strokes_png(strokes, fallback=fallback, scale=scale, pad=pad, mono=True)


def preprocess_ocr_png(
    png_bytes: bytes,
    *,
    ink_crop: bool = True,
    ink_threshold: int = 55,
    raster_pad: int = 40,
    formula_height: int | None = None,
) -> bytes:
    """Tight-Ink-Crop, weißer Rand, optional Höhe-128 wie `formula.to_height`."""
    if not png_bytes:
        return b""
    gray = Image.open(io.BytesIO(png_bytes)).convert("L")
    if ink_crop:
        mask = ImageOps.invert(gray).point(lambda p: 255 if p > ink_threshold else 0)
        bbox = mask.getbbox()
        if bbox:
            crop = gray.crop(bbox)
            canvas = Image.new("L", (crop.width + 2 * raster_pad, crop.height + 2 * raster_pad), 255)
            canvas.paste(crop, (raster_pad, raster_pad))
            gray = canvas
    if formula_height:
        height = int(formula_height)
        w0, h0 = gray.size
        resized_w = max(1, min(2000, round(w0 * height / max(h0, 1))))
        gray = gray.resize((resized_w, height), Image.Resampling.LANCZOS)
        gray = ImageOps.expand(gray, border=height // 8, fill=255)
    buf = io.BytesIO()
    gray.save(buf, "PNG")
    return buf.getvalue()


def png_cost_metrics(png_bytes: bytes) -> dict[str, Any]:
    """Token-Schätzung aus dem PNG-IHDR (budget.png.png_size, Fläche / 750)."""
    if not png_bytes:
        return {"width_px": 0, "height_px": 0, "png_bytes": 0, "token_estimate": 0}
    root = str(_BUDGET_ROOT)
    if root not in sys.path:
        sys.path.append(root)
    from budget.meter import image_tokens
    from budget.png import png_size

    width, height = png_size(png_bytes)
    return {
        "width_px": width,
        "height_px": height,
        "png_bytes": len(png_bytes),
        "token_estimate": image_tokens(width, height),
    }


def _render_bounds(page: Any) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = page.bbox.x0, page.bbox.y0, page.bbox.x1, page.bbox.y1
    for s in page.strokes:
        for p in s.points:
            x0 = min(x0, float(p[0]))
            y0 = min(y0, float(p[1]))
            x1 = max(x1, float(p[0]))
            y1 = max(y1, float(p[1]))
    return x0, y0, x1, y1


def render_page_image(page: Any, *, scale: float = 0.5) -> tuple[Image.Image, tuple[float, float]]:
    """Page raster and its paper_px origin, shared by file and MCP output."""
    rx0, ry0, rx1, ry1 = _render_bounds(page)
    width = max(1, int((rx1 - rx0) * scale))
    height = max(1, int((ry1 - ry0) * scale))
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    _draw_strokes(draw, page.strokes, dx=rx0, dy=ry0, scale=scale, mono=False)
    return img, (rx0, ry0)


def render_page_png(
    page: Any,
    out_path: str | Path,
    *,
    scale: float = 0.5,
) -> str:
    """Rendert die ganze Seite (alle Striche, inkl. Overscan) nach out_path."""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img, _ = render_page_image(page, scale=scale)
    img.save(path)
    page.png_path = str(path)
    return str(path)


def _vision_cfg() -> dict[str, Any]:
    return {
        "vision_level": "accurate",
        "vision_lang": "de-DE,en-US",
        "vision_correct": True,
    }


def _vision_cmd(target: str, cfg: dict[str, Any]) -> list[str]:
    cmd = [
        str(_VISION_BIN),
        target,
        "--level",
        str(cfg.get("vision_level", "accurate")),
        "--lang",
        str(cfg.get("vision_lang", "de-DE,en-US")),
        "--correct",
        "1" if cfg.get("vision_correct", True) else "0",
    ]
    if (mh := cfg.get("vision_min_height")) is not None:
        cmd += ["--min-height", str(mh)]
    return cmd


def _run_with_timeout(fn: Callable[[], tuple[str, float | None]], timeout_s: float) -> tuple[str, float | None]:
    if timeout_s <= 0:
        return fn()
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(fn)
        try:
            return fut.result(timeout=timeout_s)
        except FuturesTimeoutError as exc:
            raise TimeoutError(f"Timeout nach {timeout_s}s") from exc


def _default_minimal_ocr_vision(png_path: Path, timeout_s: float) -> tuple[str, float | None]:
    if not _VISION_BIN.is_file():
        raise FileNotFoundError(f"vision_ocr fehlt: {_VISION_BIN}")
    cfg = _vision_cfg()

    def _call() -> tuple[str, float | None]:
        proc = subprocess.run(
            _vision_cmd(str(png_path), cfg),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(err or f"vision_ocr exit {proc.returncode}")
        text = (proc.stdout or "").strip()
        return text, None

    return _run_with_timeout(_call, timeout_s)


def _vision_batch(page: Any, lines: list[Any], timeout_s: float) -> dict[str, Any]:
    """Match JSONL by crop path so a missing response cannot shift later lines."""
    cm = _load_canonical()
    attempts = {
        line.id: cm.OcrAttempt(engine="apple_vision", source="ocr", error="missing result")
        for line in lines
    }
    paths = {}
    try:
        with tempfile.TemporaryDirectory() as directory:
            for index, line in enumerate(lines):
                crop = render_line_crop(page, line)
                if not crop:
                    attempts[line.id].error = "empty crop"
                    continue
                path = Path(directory) / f"{index}.png"
                path.write_bytes(crop)
                paths[str(path)] = line.id
            if not paths:
                return attempts
            proc = subprocess.run(
                _vision_cmd("--batch", _vision_cfg()),
                input="".join(path + "\n" for path in paths),
                capture_output=True, text=True, check=True,
                timeout=timeout_s if timeout_s > 0 else None,
            )
            for raw in proc.stdout.splitlines():
                try:
                    row = json.loads(raw)
                    key = paths[row["path"]]
                except (ValueError, KeyError, TypeError):
                    continue
                # The CLI reports elapsed ms, never calibrated confidence.
                if row.get("error") or not isinstance(row.get("text"), str):
                    attempts[key].error = "vision_ocr failed"
                else:
                    attempts[key] = cm.OcrAttempt(
                        engine="apple_vision", source="ocr", text=row["text"].strip(),
                    )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        for attempt in attempts.values():
            attempt.error = type(exc).__name__
    return attempts


def _default_minimal_ocr_formula(png_path: Path, timeout_s: float) -> tuple[str, float | None]:
    if not _FORMULA_TT_PY.is_file():
        raise FileNotFoundError(f"TexTeller-Python fehlt: {_FORMULA_TT_PY}")

    script = (
        "import json,sys; from pathlib import Path; "
        "from ocr.formula import TexTeller, recognize; "
        "tt=TexTeller(); "
        "r=recognize(Path(sys.argv[1]), tt); "
        "print(json.dumps(r))"
    )

    def _call() -> tuple[str, float]:
        proc = subprocess.run(
            [str(_FORMULA_TT_PY), "-c", script, str(png_path)],
            cwd=str(_OCR_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(err or f"formula exit {proc.returncode}")
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        latex = str(data.get("latex") or "").strip()
        _FORMULA_SIDECAR[str(png_path)] = {
            "uncertain": bool(data.get("uncertain")),
            "alt": data.get("alt"),
            "repair": data.get("repair"),
        }
        return latex, None

    text, conf = _run_with_timeout(_call, timeout_s)
    return text, conf


def _ollama_generate(model: str, prompt: str, png_path: Path, timeout_s: float) -> tuple[str, float]:
    def _call() -> tuple[str, float]:
        raw = png_path.read_bytes()
        body = {
            "model": model,
            "prompt": prompt,
            "images": [base64.b64encode(raw).decode("ascii")],
            "stream": False,
            "options": {"temperature": 0, "num_predict": 512},
        }
        req = urllib.request.Request(
            _OLLAMA_URL,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=max(5.0, timeout_s)) as resp:
                payload = json.load(resp)
        except urllib.error.URLError as exc:
            raise RuntimeError(str(exc)) from exc
        text = str(payload.get("response") or "").strip()
        return text, None

    return _run_with_timeout(_call, timeout_s)


def _default_glm_ocr(png_path: Path, timeout_s: float) -> tuple[str, float]:
    return _ollama_generate(_GLM_MODEL, "OCR:", png_path, timeout_s)


def _default_qwen_vlm(png_path: Path, timeout_s: float) -> tuple[str, float]:
    prompt = "Transcribe all handwritten text in this image exactly. Output only the text."
    return _ollama_generate(_QWEN_MODEL, prompt, png_path, timeout_s)


def _resolve_backend(
  name: str,
  overrides: BackendOverrides | None,
) -> OcrFn:
    if overrides and name in overrides:
        hook = overrides[name]
        if callable(hook):

            def _wrapped(p: Path, t: float) -> tuple[str, float | None]:
                out = hook(p, t)
                if isinstance(out, tuple):
                    txt = str(out[0] or "").strip()
                    conf = float(out[1]) if len(out) > 1 and out[1] is not None else None
                    return txt, conf
                return str(out or "").strip(), None

            return _wrapped
    defaults: dict[str, OcrFn] = {
        "minimal_ocr_vision": _default_minimal_ocr_vision,
        "minimal_ocr_formula": _default_minimal_ocr_formula,
        "glm_ocr": _default_glm_ocr,
        "qwen2_5vl": _default_qwen_vlm,
    }
    if name not in defaults:
        raise KeyError(f"Unbekannte Strategie: {name}")
    return defaults[name]


def _line_in_math_region(page: Any, line: Any) -> bool:
    stroke_set = set(line.stroke_ids)
    for reg in page.regions:
        if reg.content_type != "math":
            continue
        if stroke_set & set(reg.stroke_ids):
            return True
        if reg.bbox.intersects(line.bbox):
            return True
    return False


def _text_source_for(method: str) -> str:
    if method == "minimal_ocr_formula":
        return "hybrid"
    if method == "qwen2_5vl":
        return "vlm"
    return "ocr"


def _png_for_engine(png_path: Path, engine: str) -> Path:
    """Formel-Engines bekommen Tight-Crop, weißen Rand und Höhe 128."""
    if engine not in _FORMULA_PREPROCESS_ENGINES:
        return png_path
    prepared = preprocess_ocr_png(
        png_path.read_bytes(),
        ink_crop=True,
        formula_height=128,
    )
    handle = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    handle.write(prepared)
    handle.close()
    return Path(handle.name)


def _ocr_line(
    png_bytes: bytes,
    page: Any,
    line: Any,
    *,
    strategies: list[str],
    timeout_s: float,
    overrides: BackendOverrides | None,
) -> tuple[str, float | None, str, list[dict[str, str]]]:
    failed: list[dict[str, str]] = []
    if not png_bytes:
        return "", None, "", failed

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tf.write(png_bytes)
        png_path = Path(tf.name)

    prepared: list[Path] = []
    try:
        for method in strategies:
            if method == "minimal_ocr_formula" and not _line_in_math_region(page, line):
                continue
            engine_png = png_path
            try:
                engine_png = _png_for_engine(png_path, method)
                if engine_png != png_path:
                    prepared.append(engine_png)
                backend = _resolve_backend(method, overrides)
                text, conf = backend(engine_png, timeout_s)
                if text.strip():
                    return text.strip(), conf, method, failed
            except Exception as exc:  # noqa: BLE001 - Failover protokollieren
                failed.append({"methode": method, "grund": str(exc)})
        return "", None, "", failed
    finally:
        png_path.unlink(missing_ok=True)
        for extra in prepared:
            extra.unlink(missing_ok=True)


def _sync_region_text_fields(page: Any) -> None:
    """Block- und Regionstext setzen. Ein zweiter Aufruf hängt `plain_text` nicht doppelt an."""
    for reg in page.regions:
        blocks = reg.blocks()
        for blk in blocks:
            if blk.lines:
                blk.text = "\n".join(ln.text for ln in blk.lines if ln.text).strip()
        payload = reg.payload
        if payload is None or not hasattr(payload, "plain_text"):
            continue
        hw = "\n".join(
            ln.text
            for blk in blocks
            if blk.kind == "handwriting"
            for ln in blk.lines
            if ln.text
        ).strip()
        current = (getattr(payload, "plain_text", None) or "").strip()
        page_typed = (page.typed_text or "").strip()

        def _contains_hw(value: str) -> bool:
            if not hw or not value:
                return False
            return value == hw or value.endswith("\n" + hw)

        def _without_hw(value: str) -> str:
            if not hw or not value:
                return value
            if value == hw:
                return ""
            suffix = "\n" + hw
            if value.endswith(suffix):
                return value[: -len(suffix)].strip()
            return value

        if current and not _contains_hw(current):
            base = current
        elif page_typed and not _contains_hw(page_typed):
            base = page_typed
        else:
            base = _without_hw(current) or _without_hw(page_typed)
        if base == hw:
            payload.plain_text = hw
            continue
        parts = [part for part in (base, hw) if part]
        payload.plain_text = "\n".join(parts)


def _effective_ocr_mode(
    ocr_mode: str,
    strategies: list[str] | None,
    backend_overrides: BackendOverrides | None,
) -> str:
    """Konsens nur ohne Strategie- und Override-Vorgabe, damit bestehende Mocks auf der Fast-Kette bleiben."""
    if ocr_mode == "none":
        return "none"
    if ocr_mode == "fast":
        return "fast"
    if strategies is not None or backend_overrides is not None:
        return "fast"
    return "consensus"


def _ocr_line_consensus(
    png_bytes: bytes,
    page: Any,
    line: Any,
    *,
    min_agreement: float,
    timeout_s: float,
) -> tuple[list[Any], str, bool, float, str | None, str | None, list[dict[str, str]]]:
    """Eine Zeile über die Konsens-Kette lesen. Stoppt, sobald zwei Engines übereinstimmen."""
    from remarkable_atlas_mcp import ocr_consensus as oc
    from remarkable_atlas_mcp import ocr_engines as oe

    failed: list[dict[str, str]] = []
    attempts: list[Any] = []
    if not png_bytes:
        return _consensus_payload(
            attempts,
            text="",
            agreed=False,
            confidence=None,
            engine=None,
            source=None,
            failed=failed,
            agreement=None,
            bbox=[],
            mode="text",
        )

    mode = "math" if _line_in_math_region(page, line) else "text"
    chain = list(oc._default_chain(mode))
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        handle.write(png_bytes)
        png_path = Path(handle.name)
    try:
        for engine in chain:
            engine_png = _png_for_engine(png_path, engine)
            try:
                attempt = oe.run_single_ocr(
                    engine_png,
                    engine,
                    mode=mode,
                    timeout_s=timeout_s,
                )
            finally:
                if engine_png != png_path:
                    engine_png.unlink(missing_ok=True)
            attempts.append(attempt)
            if attempt.error:
                failed.append({"methode": engine, "grund": str(attempt.error)})
            pair = oc._find_consensus_pair(attempts, min_agreement=min_agreement)
            if pair is None:
                continue
            left, right, sim = pair
            oc._mutual_agree(left, right)
            winner = oc._pick_best_attempt([left, right])
            measured = [v for v in (left.confidence, right.confidence) if v is not None]
            confidence = max(measured) if measured else None
            return _consensus_payload(
                attempts,
                text=str(winner.text or ""),
                agreed=True,
                confidence=_measured_confidence(confidence),
                engine=str(winner.engine),
                source=str(winner.source),
                failed=failed,
                agreement=float(sim),
                bbox=[line.bbox.x0, line.bbox.y0, line.bbox.x1, line.bbox.y1],
                mode=mode,
            )
    finally:
        png_path.unlink(missing_ok=True)

    bbox = [line.bbox.x0, line.bbox.y0, line.bbox.x1, line.bbox.y1]
    viable = [item for item in attempts if str(item.text or "").strip() and not item.error]
    if not viable:
        return _consensus_payload(
            attempts,
            text="",
            agreed=False,
            confidence=None,
            engine=None,
            source=None,
            failed=failed,
            agreement=None,
            bbox=bbox,
            mode=mode,
        )
    winner = oc._pick_best_attempt(viable)
    alt = next((str(item.text) for item in viable if item is not winner and item.text), None)
    return _consensus_payload(
        attempts,
        text="",
        agreed=False,
        confidence=_measured_confidence(winner.confidence),
        engine=str(winner.engine),
        source=str(winner.source),
        failed=failed,
        agreement=oc._pairwise_max_similarity(attempts),
        bbox=bbox,
        mode=mode,
        alt=alt,
    )


def _candidate_list(attempts: list[Any], bbox: list[float]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for attempt in attempts:
        text = str(getattr(attempt, "text", "") or "").strip()
        if not text or getattr(attempt, "error", None):
            continue
        key = " ".join(text.split()).casefold()
        if key in seen:
            continue
        seen.add(key)
        found.append({"text": text, "bbox": list(bbox)})
        if len(found) == 3:
            break
    return found


def _consensus_payload(
    attempts: list[Any],
    *,
    text: str,
    agreed: bool,
    confidence: float | None,
    engine: str | None,
    source: str | None,
    failed: list[dict[str, str]],
    agreement: float | None,
    bbox: list[float],
    mode: str,
    alt: str | None = None,
) -> dict[str, Any]:
    repair = None
    uncertain = (not agreed) or confidence is None
    fixed = text
    if mode == "math" and (text or alt):
        from remarkable_atlas_mcp.ocr_coherence import apply_coherence

        primary = text or (attempts[0].text if attempts else "")
        outcome = apply_coherence(str(primary or ""), alt, mode="math")
        repair = outcome.get("repair")
        if repair:
            fixed = str(outcome.get("fixed_text") or fixed)
            uncertain = True
            agreed = False
        elif outcome.get("coherence_uncertain") and not agreed:
            uncertain = True
    status = "determined" if agreed and not uncertain else "undetermined"
    if not agreed:
        fixed = ""
    return {
        "attempts": attempts,
        "text": fixed,
        "agreed": agreed,
        "confidence": confidence,
        "engine": engine,
        "source": source,
        "failed": failed,
        "agreement": agreement,
        "uncertain": uncertain,
        "status": status,
        "alt": alt,
        "repair": repair,
        "candidates": _candidate_list(attempts, bbox),
    }


def _measured_confidence(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, number))


def _apply_text_provenance(
    cm: Any,
    line: Any,
    *,
    engine: str | None,
    text: str,
    confidence: float | None,
    text_source: str | None,
) -> None:
    text_confidence = _measured_confidence(confidence) if text else None
    line.provenance = cm.Provenance(
        source=line.provenance.source,
        engine=engine or line.provenance.engine,
        confidence=line.provenance.confidence,
        text_source=text_source if text else None,
        text_confidence=text_confidence,
    )


def enrich_page_text(
    page: Any,
    *,
    strategies: list[str] | None = None,
    timeout_s: float = 30.0,
    backend_overrides: BackendOverrides | None = None,
    include_strokes: bool = False,
    ocr_mode: Literal["consensus", "fast", "none"] = "consensus",
    min_agreement: float = 0.80,
) -> dict[str, Any]:
    """OCR/VLM über alle Zeilen; befüllt Line.text, provenance.text_* und im Konsens ocr_attempts.

    `include_strokes` bleibt hier wirkungslos auf dem lebenden Seitenobjekt (Striche
    werden für die Ausschnitte gebraucht). Der kompakte Dump liegt in `read_page_from_rm`.
    """
    del include_strokes  # Dump-Schalter; siehe read_page_from_rm.
    cm = _load_canonical()
    page = ensure_page_lines(page)
    effective = _effective_ocr_mode(ocr_mode, strategies, backend_overrides)
    all_failed: list[dict[str, str]] = []

    if effective == "none":
        _sync_region_text_fields(page)
        page_text = "\n".join(ln.text for ln in page.all_lines() if ln.text).strip()
        return {
            "page": page,
            "text": page_text,
            "methode": "rmscene",
            "fehlgeschlagen": all_failed,
            "metrics": {"requests": 0},
        }

    if effective == "consensus":
        used_methods: list[str] = []
        per_line: dict[str, Any] = {}
        requests = 0
        for line in page.all_lines():
            png_bytes = render_line_crop(page, line)
            outcome = _ocr_line_consensus(
                png_bytes,
                page,
                line,
                min_agreement=min_agreement,
                timeout_s=timeout_s,
            )
            all_failed.extend(outcome["failed"])
            requests += len(outcome["attempts"])
            engine = outcome["engine"]
            if engine:
                used_methods.append(engine)
            line.ocr_attempts = outcome["attempts"]
            line.text = outcome["text"]
            line.tokens = []
            line.agreed = bool(outcome["agreed"])
            _apply_text_provenance(
                cm,
                line,
                engine=engine,
                text=outcome["text"],
                confidence=outcome["confidence"],
                text_source=outcome["source"],
            )
            per_line[line.id] = {
                "agreement": outcome["agreement"],
                "uncertain": outcome["uncertain"],
                "status": outcome["status"],
                "alt": outcome["alt"],
                "repair": outcome["repair"],
                "candidates": outcome["candidates"],
            }
        _sync_region_text_fields(page)
        page_text = "\n".join(ln.text for ln in page.all_lines() if ln.text).strip()
        methode = used_methods[0] if used_methods else "ocr_consensus"
        return {
            "page": page,
            "text": page_text,
            "methode": methode,
            "fehlgeschlagen": all_failed,
            "metrics": {"requests": requests, "per_line": per_line},
        }

    lines = page.all_lines()
    chain = list(strategies or _DEFAULT_STRATEGIES)
    batch = effective == "fast" and not strategies and not backend_overrides
    attempts_by_id = _vision_batch(page, lines, timeout_s) if batch else {}
    used_methods = []
    requests = 1 if (batch and attempts_by_id) else 0
    for line in lines:
        if batch:
            attempt = attempts_by_id[line.id]
            attempts = [attempt]
            text, conf, method, source = attempt.text, None, attempt.engine, attempt.source
            if attempt.error:
                all_failed.append({"methode": method, "grund": attempt.error, "id": line.id})
        else:
            png_bytes = render_line_crop(page, line)
            text, conf, method, failed = _ocr_line(
                png_bytes,
                page,
                line,
                strategies=chain,
                timeout_s=timeout_s,
                overrides=backend_overrides,
            )
            requests += 1
            all_failed.extend(failed)
            attempts = []
            source = _text_source_for(method) if method else None
        if method:
            used_methods.append(method)
        line.ocr_attempts = attempts
        line.text = text
        line.tokens = []
        line.agreed = False
        _apply_text_provenance(
            cm,
            line,
            engine=method or None,
            text=text,
            confidence=conf,
            text_source=source,
        )

    _sync_region_text_fields(page)
    page_text = "\n".join(ln.text for ln in lines if ln.text).strip()
    default_method = "apple_vision" if batch else (chain[0] if chain else "")
    methode = used_methods[0] if used_methods else default_method
    return {
        "page": page,
        "text": page_text,
        "methode": methode,
        "fehlgeschlagen": all_failed,
        "metrics": {"requests": requests, "batch": bool(batch)},
    }


def _element_kind(page: Any, line: Any) -> str:
    if _line_in_math_region(page, line):
        return "formula"
    return "line"


def _line_uncertain(line: Any, *, ocr_ran: bool) -> bool:
    if line.unreadable:
        return True
    if not ocr_ran:
        return False
    if not str(line.text or "").strip():
        return True
    if not line.agreed:
        return True
    return line.provenance.text_confidence is None


def _line_legible(line: Any, *, ocr_ran: bool) -> bool:
    if line.unreadable:
        return False
    if ocr_ran and not str(line.text or "").strip():
        return False
    return True


def build_summary_elements(page: Any, *, ocr_ran: bool) -> list[dict[str, Any]]:
    elements: list[dict[str, Any]] = []
    for line in page.all_lines():
        attempts = []
        for attempt in line.ocr_attempts:
            attempts.append(
                {
                    "engine": attempt.engine,
                    "text": attempt.text,
                    "confidence": attempt.confidence,
                    "error": attempt.error,
                },
            )
        elements.append(
            {
                "id": line.id,
                "index": line.index,
                "kind": _element_kind(page, line),
                "text": line.text,
                "text_confidence": line.provenance.text_confidence,
                "uncertain": _line_uncertain(line, ocr_ran=ocr_ran),
                "legible": _line_legible(line, ocr_ran=ocr_ran),
                "agreed": bool(line.agreed),
                "bbox": line.bbox.as_list(),
                "ocr_attempts": attempts,
            },
        )
    return elements


def page_read_summary(page: Any, *, ocr_ran: bool, png_path: str | None, token_estimate: int) -> dict[str, Any]:
    elements = build_summary_elements(page, ocr_ran=ocr_ran)
    summary = {
        "id": page.id,
        "page_uuid": page.page_uuid,
        "stroke_count": len(page.strokes),
        "strokes": [],
        "png_path": png_path,
        "token_estimate": token_estimate,
        "elements": elements,
        "text": "\n".join(item["text"] for item in elements if item["text"]).strip(),
    }
    encoded = json.dumps(summary, ensure_ascii=False).encode("utf-8")
    if len(encoded) > SUMMARY_MAX_BYTES:
        for item in summary["elements"]:
            item["ocr_attempts"] = item["ocr_attempts"][:1]
            if len(item["text"]) > 240:
                item["text"] = item["text"][:240]
        summary["truncated"] = True
    return summary


def render_page_png_bytes(page: Any, *, scale: float = 0.35) -> bytes:
    img, _ = render_page_image(page, scale=scale)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render_annotate_preview_png(
    page: Any,
    planned_strokes: list[dict[str, Any]],
    out_path: str | Path,
    *,
    scale: float = 0.5,
) -> str:
    """Bestandsstriche plus geplante Striche, ohne die `.rm`-Datei zu schreiben."""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rx0, ry0, rx1, ry1 = _render_bounds(page)
    extra_x1, extra_y1 = rx1, ry1
    for stroke in planned_strokes:
        for point in stroke.get("points") or []:
            extra_x1 = max(extra_x1, float(point[0]))
            extra_y1 = max(extra_y1, float(point[1]))
            rx0 = min(rx0, float(point[0]))
            ry0 = min(ry0, float(point[1]))
    width = max(1, int((extra_x1 - rx0) * scale))
    height = max(1, int((extra_y1 - ry0) * scale))
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    _draw_strokes(draw, page.strokes, dx=rx0, dy=ry0, scale=scale, mono=False)
    for stroke in planned_strokes:
        points = stroke.get("points") or []
        if len(points) < 2:
            continue
        color_name = str(stroke.get("color") or "red")
        color = _RGB.get(color_name, (215, 30, 30))
        width_px = max(1, int(round(float(stroke.get("width") or stroke.get("width_px") or 3) * scale)))
        flat = [((float(p[0]) - rx0) * scale, (float(p[1]) - ry0) * scale) for p in points]
        draw.line(flat, fill=color, width=width_px, joint="curve")
    img.save(path)
    return str(path)


def write_run_manifest(run_dir: str | Path, rm_path: str | Path) -> dict[str, Any]:
    run = Path(run_dir)
    run.mkdir(parents=True, exist_ok=True)
    data = Path(rm_path).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    manifest = {
        "version": 1,
        "steps": {
            "source": {
                "artifacts": {
                    "rm_path": str(rm_path),
                    "sha256": digest,
                    "size": len(data),
                },
            },
        },
    }
    path = run / "manifest.json"
    path.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
    return {"manifest_path": str(path), "source_sha256": digest}


def atomic_snapshot(path: str | Path, blob: bytes) -> Path:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    tmp.write_bytes(blob)
    if tmp.read_bytes() != blob:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("snapshot readback mismatch")
    tmp.replace(dest)
    return dest


def fetch_device_snapshot_to_cache(
    device_page_path: str,
    host: str,
    cache_dir: str | Path,
    *,
    fetcher: Callable[..., Any] | None = None,
    timeout_s: float = 3.0,
) -> dict[str, Any]:
    from remarkable_atlas_mcp.transport import fetch_device_page_snapshot

    result = fetch_device_page_snapshot(
        device_page_path,
        host=host,
        timeout_s=timeout_s,
        fetcher=fetcher,
    )
    digest = result.sha256
    local = Path(cache_dir) / f"{digest}.rm"
    atomic_snapshot(local, result.data)
    return {
        "local_rm_path": str(local),
        "sha256": digest,
        "bytes": len(result.data),
        "remote_size_bytes": result.remote_size_bytes,
        "remote_mtime_epoch_s": result.remote_mtime_epoch_s,
        "host": host,
        "device_page_path": device_page_path,
    }


def read_page_from_rm(
    rm_path: str | Path,
    *,
    region_specs: list[Any] | None = None,
    default_content_type: str = "text",
    page_uuid: str | None = None,
    cache_dir: str | Path | None = None,
    png_out_path: str | Path | None = None,
    strategies: list[str] | None = None,
    timeout_s: float = 30.0,
    backend_overrides: BackendOverrides | None = None,
    include_strokes: bool = False,
    ocr_mode: Literal["consensus", "fast", "none"] = "consensus",
    min_agreement: float = 0.80,
    summary: bool = True,
    run_dir: str | Path | None = None,
    image_scale: float = 0.5,
    tutor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Einlesen, Zeilen sicherstellen, Text anreichern, optional Seiten-PNG."""
    cm = _load_canonical()
    page = cm.from_rm_file(
        rm_path,
        region_specs=region_specs,
        default_content_type=default_content_type,  # type: ignore[arg-type]
        page_uuid=page_uuid,
        cache_dir=cache_dir,
    )
    page = ensure_page_lines(page)
    enriched = enrich_page_text(
        page,
        strategies=strategies,
        timeout_s=timeout_s,
        backend_overrides=backend_overrides,
        include_strokes=include_strokes,
        ocr_mode=ocr_mode,
        min_agreement=min_agreement,
    )
    page = enriched["page"]
    image_meta: dict[str, Any]
    preview_bytes = b""
    if png_out_path is not None:
        img, origin = render_page_image(page, scale=image_scale)
        out = Path(png_out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
        page.png_path = str(out)
        preview_bytes = out.read_bytes()
        image_meta = {
            "origin": [float(origin[0]), float(origin[1])],
            "scale": float(image_scale),
            "width": img.width,
            "height": img.height,
        }
    else:
        rx0, ry0, rx1, ry1 = _render_bounds(page)
        img_w = max(1, int((rx1 - rx0) * image_scale))
        img_h = max(1, int((ry1 - ry0) * image_scale))
        image_meta = {
            "origin": [float(rx0), float(ry0)],
            "scale": float(image_scale),
            "width": img_w,
            "height": img_h,
        }
        if page.png_path and Path(page.png_path).is_file():
            preview_bytes = Path(page.png_path).read_bytes()
        else:
            preview_bytes = render_page_png_bytes(page, scale=0.35)
    if include_strokes:
        summary = False
    ocr_ran = enriched.get("methode") not in {"rmscene", ""}
    cost = png_cost_metrics(preview_bytes)
    manifest_info: dict[str, Any] = {}
    if run_dir is not None:
        manifest_info = write_run_manifest(run_dir, rm_path)
    if summary:
        page_payload: Any = page_read_summary(
            page,
            ocr_ran=ocr_ran,
            png_path=page.png_path,
            token_estimate=int(cost["token_estimate"]),
        )
        elements = page_payload["elements"]
    else:
        page_payload = page.compact_dump(include_strokes=include_strokes)
        elements = build_summary_elements(page, ocr_ran=ocr_ran)
    page_conf: float | None = None
    page_uncertain = any(bool(el.get("uncertain")) for el in elements) if elements else bool(ocr_ran)
    if isinstance(page_payload, dict):
        page_payload["image"] = dict(image_meta)
    metrics = dict(enriched.get("metrics") or {})
    metrics.update(
        {
            "token_estimate": cost["token_estimate"],
            "png_bytes": cost["png_bytes"],
            "wire_bytes": cost["png_bytes"],
            "requests": int(metrics.get("requests") or 0),
            "summary": summary,
            "summary_bytes": len(json.dumps(page_payload, ensure_ascii=False).encode("utf-8")),
        },
    )
    if manifest_info:
        metrics["source_sha256"] = manifest_info["source_sha256"]
    ergebnis = {
        "page": page_payload,
        "text": enriched["text"],
        "png_path": page.png_path,
        "image": image_meta,
        "text_confidence": page_conf,
        "uncertain": page_uncertain,
        "stroke_count": len(page.strokes),
        "token_estimate": cost["token_estimate"],
        "elements": elements,
        "metrics": metrics,
    }
    if manifest_info:
        ergebnis["run_dir"] = str(run_dir)
        ergebnis["manifest_path"] = manifest_info["manifest_path"]
    result: dict[str, Any] = {
        "ergebnis": ergebnis,
        "page": page,
        "methode": enriched["methode"],
        "fehlgeschlagen": enriched["fehlgeschlagen"],
        "metrics": metrics,
    }
    if tutor is not None:
        from remarkable_atlas_mcp.tutor_adapter import tutor_dry_run

        result["tutor"] = tutor_dry_run(str(rm_path), tutor)
    return result