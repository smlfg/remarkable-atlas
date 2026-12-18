"""Lese-Adapter: CanonicalPage aus .rm, Zeilen-PNG, OCR/VLM-Kette, Text-Anreicherung."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Callable, Literal

from PIL import Image, ImageDraw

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


def render_line_crop(
    page: Any,
    line: Any,
    *,
    scale: float = 2.0,
    pad: float = 25.0,
) -> bytes:
    """Schwarz-auf-weiß-PNG für eine Zeile (inkl. Overscan/Scroll)."""
    strokes = _strokes_for_line(page, line, pad)
    if not strokes:
        return b""
    x0, y0, x1, y1 = line.bbox.x0, line.bbox.y0, line.bbox.x1, line.bbox.y1
    width = max(1, int((x1 - x0 + 2 * pad) * scale))
    height = max(1, int((y1 - y0 + 2 * pad) * scale))
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    mono_strokes = []
    for s in strokes:
        mono_strokes.append(
            type(s)(
                id=s.id,
                points=s.points,
                color=s.color,
                width_px=max(1.5, float(getattr(s, "width_px", 3.0))),
                layer=s.layer,
                author=s.author,
            )
        )
    _draw_strokes(draw, mono_strokes, dx=x0 - pad, dy=y0 - pad, scale=scale, mono=True)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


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

    def _call() -> tuple[str, float | None]:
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
        uncertain = bool(data.get("uncertain"))
        conf = 0.72 if latex and not uncertain else (0.55 if latex else 0.0)
        return latex, conf

    text, conf = _run_with_timeout(_call, timeout_s)
    return text, conf


def _ollama_generate(model: str, prompt: str, png_path: Path, timeout_s: float) -> tuple[str, float | None]:
    def _call() -> tuple[str, float | None]:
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
        conf = 0.78 if text else 0.0
        return text, conf

    return _run_with_timeout(_call, timeout_s)


def _default_glm_ocr(png_path: Path, timeout_s: float) -> tuple[str, float | None]:
    return _ollama_generate(_GLM_MODEL, "OCR:", png_path, timeout_s)


def _default_qwen_vlm(png_path: Path, timeout_s: float) -> tuple[str, float | None]:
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
        return "", 0.0, "", failed

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tf.write(png_bytes)
        png_path = Path(tf.name)

    try:
        for method in strategies:
            if method == "minimal_ocr_formula" and not _line_in_math_region(page, line):
                continue
            try:
                backend = _resolve_backend(method, overrides)
                text, conf = backend(png_path, timeout_s)
                if text.strip():
                    return text.strip(), conf, method, failed
            except Exception as exc:  # noqa: BLE001 - Failover protokollieren
                failed.append({"methode": method, "grund": str(exc)})
        return "", 0.0, "", failed
    finally:
        png_path.unlink(missing_ok=True)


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
        return attempts, "", False, 0.0, None, None, failed

    mode = "math" if _line_in_math_region(page, line) else "text"
    chain = list(oc._default_chain(mode))
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
        handle.write(png_bytes)
        png_path = Path(handle.name)
    try:
        for engine in chain:
            attempt = oe.run_single_ocr(
                png_path,
                engine,
                mode=mode,
                timeout_s=timeout_s,
            )
            attempts.append(attempt)
            if attempt.error:
                failed.append({"methode": engine, "grund": str(attempt.error)})
            pair = oc._find_consensus_pair(attempts, min_agreement=min_agreement)
            if pair is None:
                continue
            left, right, sim = pair
            oc._mutual_agree(left, right)
            winner = oc._pick_best_attempt([left, right])
            confidence = max(
                float(left.confidence or 0.0),
                float(right.confidence or 0.0),
                float(sim),
            )
            return (
                attempts,
                str(winner.text or ""),
                True,
                confidence,
                str(winner.engine),
                str(winner.source),
                failed,
            )
    finally:
        png_path.unlink(missing_ok=True)

    viable = [item for item in attempts if str(item.text or "").strip() and not item.error]
    if not viable:
        return attempts, "", False, 0.0, None, None, failed
    winner = oc._pick_best_attempt(viable)
    return (
        attempts,
        str(winner.text or ""),
        False,
        float(winner.confidence or 0.0),
        str(winner.engine),
        str(winner.source),
        failed,
    )


def _apply_text_provenance(
    cm: Any,
    line: Any,
    *,
    engine: str | None,
    text: str,
    confidence: float | None,
    text_source: str | None,
) -> None:
    if text and confidence is not None:
        confidence = max(0.0, min(1.0, float(confidence)))
    line.provenance = cm.Provenance(
        source=line.provenance.source,
        engine=engine or line.provenance.engine,
        confidence=line.provenance.confidence,
        text_source=text_source if text else None,
        text_confidence=confidence if text else None,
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

    lines = page.all_lines()
    chain = list(strategies or _DEFAULT_STRATEGIES)
    batch = effective == "fast" and not strategies and not backend_overrides
    attempts_by_id = _vision_batch(page, lines, timeout_s) if batch else {}
    method = {"none": "rmscene", "consensus": "ocr_consensus", "fast": chain[0]}[effective]
    if batch:
        method = "apple_vision"
    used_methods = []
    for line in lines:
        if effective == "none":
            break
        if batch:
            attempt = attempts_by_id[line.id]
            attempts = [attempt]
            text, conf, engine, source = attempt.text, None, attempt.engine, attempt.source
            agreed = False
            if attempt.error:
                all_failed.append({"methode": engine, "grund": attempt.error, "id": line.id})
        elif effective == "consensus":
            attempts, text, agreed, conf, engine, source, failed = _ocr_line_consensus(
                render_line_crop(page, line), page, line,
                min_agreement=min_agreement, timeout_s=timeout_s,
            )
            all_failed.extend(failed)
        else:
            text, conf, engine, failed = _ocr_line(
                render_line_crop(page, line), page, line,
                strategies=chain, timeout_s=timeout_s, overrides=backend_overrides,
            )
            all_failed.extend(failed)
            attempts = []
            agreed = bool(text)
            source = _text_source_for(engine) if engine else None
        if engine:
            used_methods.append(engine)
        line.ocr_attempts = attempts
        line.text = text
        line.tokens = []
        line.agreed = agreed
        _apply_text_provenance(
            cm, line, engine=engine or None, text=text, confidence=conf, text_source=source,
        )

    _sync_region_text_fields(page)
    return {
        "page": page,
        "text": "\n".join(ln.text for ln in lines if ln.text).strip(),
        "methode": used_methods[0] if used_methods else method,
        "fehlgeschlagen": all_failed,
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
    if png_out_path is not None:
        render_page_png(page, png_out_path)
    return {
        "ergebnis": {
            "page": page.compact_dump(include_strokes=include_strokes),
            "text": enriched["text"],
            "png_path": page.png_path,
        },
        "page": page,
        "methode": enriched["methode"],
        "fehlgeschlagen": enriched["fehlgeschlagen"],
    }