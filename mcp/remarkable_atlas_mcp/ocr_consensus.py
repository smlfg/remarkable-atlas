"""Multi-Engine-OCR mit Ähnlichkeits-Konsens für ein Ziel (Zeile/Region/Rechteck)."""

from __future__ import annotations

import io
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.append(str(_REPO_ROOT))

TEXT_CHAIN = ["glm_ocr", "qwen2_5vl", "apple_vision", "gemma4_26b"]
MATH_CHAIN = ["texteller_formula", "glm_ocr", "qwen2_5vl", "qwen3_6_35b"]
ALL_KNOWN_ENGINES = [
    "apple_vision",
    "tesseract",
    "texteller_formula",
    "glm_ocr",
    "qwen2_5vl",
    "lfm3_vl",
    "inkling_2_mini",
    "gemma4_26b",
    "qwen3_6_35b",
    "qwen4_35b",
]

_MATH_HINT = re.compile(
    r"(\^\s*\{|\^\d|\(\s*[^)]*[xX]\s*[^)]*\)|\\frac\b|[=+\-*/]\s*\d|\b\d+\s*[xX]\b)",
)

_canonical: Any | None = None


def _load_canonical() -> Any:
    global _canonical
    if _canonical is not None:
        return _canonical
    import canonical_model as mod  # noqa: WPS433

    _canonical = mod
    return mod


def _similarity(a: str, b: str) -> float:
    def _norm(s: str) -> str:
        return " ".join(s.split())

    return SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _parse_target(cm: Any, raw: dict[str, Any]) -> Any:
    kind = raw.get("kind")
    if kind == "element_id":
        return cm.ElementRef(element_id=raw["element_id"])
    if kind == "rect":
        bbox = raw.get("bbox") or raw
        if isinstance(bbox, dict):
            return cm.FreeRect(bbox=cm.BBox(**bbox))
        return cm.FreeRect(bbox=cm.BBox(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3]))
    if kind == "point":
        pt = raw.get("point") or raw
        return cm.FreePoint(point=cm.Point2D(**pt))
    raise ValueError(f"Unbekanntes target.kind: {kind!r}")


def _text_looks_mathematical(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    return bool(_MATH_HINT.search(t))


def _resolved_mode(page: Any, resolved: Any, mode: str) -> str:
    if mode in ("math", "text"):
        return mode
    from remarkable_atlas_mcp import read_adapter as ra

    elem = resolved.element
    if resolved.level == "region" and elem is not None and getattr(elem, "content_type", None) == "math":
        return "math"
    if resolved.level == "line" and elem is not None and ra._line_in_math_region(page, elem):
        return "math"
    for reg in page.regions:
        if reg.content_type == "math" and reg.bbox.intersects(resolved.bbox):
            return "math"
    context = (page.typed_text or "") + " " + " ".join(
        ln.text for ln in page.all_lines() if ln.text
    )
    if _text_looks_mathematical(context):
        return "math"
    if elem is not None and _text_looks_mathematical(getattr(elem, "text", "") or ""):
        return "math"
    return "text"


def _default_chain(resolved_mode: str) -> list[str]:
    return list(MATH_CHAIN if resolved_mode == "math" else TEXT_CHAIN)


def _source_for_engine(engine: str) -> str:
    if engine in ("texteller_formula",):
        return "hybrid"
    if "vl" in engine or engine.startswith("qwen") or engine in ("lfm3_vl", "inkling_2_mini"):
        return "vlm"
    return "ocr"


def _run_with_timeout(fn: Callable[[], tuple[str, float]], timeout_s: float) -> tuple[str, float]:
    if timeout_s <= 0:
        return fn()
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(fn)
        try:
            return fut.result(timeout=timeout_s)
        except FuturesTimeoutError as exc:
            raise TimeoutError(f"Timeout nach {timeout_s}s") from exc


def _normalize_attempt(
    engine: str,
    raw: Any,
    cm: Any,
    *,
    started: float,
) -> Any:
    duration_ms = (time.perf_counter() - started) * 1000.0
    if isinstance(raw, cm.OcrAttempt):
        if raw.duration_ms is None:
            return raw.model_copy(update={"duration_ms": duration_ms})
        return raw
    if isinstance(raw, dict):
        data = dict(raw)
        data.setdefault("engine", engine)
        data.setdefault("source", _source_for_engine(engine))
        data.setdefault("duration_ms", duration_ms)
        return cm.OcrAttempt(**data)
    if isinstance(raw, tuple):
        text = str(raw[0] or "").strip()
        conf = float(raw[1]) if len(raw) > 1 and raw[1] is not None else (0.8 if text else 0.0)
        return cm.OcrAttempt(
            engine=engine,
            source=_source_for_engine(engine),
            text=text,
            confidence=conf if text else 0.0,
            duration_ms=duration_ms,
        )
    text = str(raw or "").strip()
    return cm.OcrAttempt(
        engine=engine,
        source=_source_for_engine(engine),
        text=text,
        confidence=0.8 if text else 0.0,
        duration_ms=duration_ms,
    )


def _run_engine_attempt(
    engine: str,
    png_path: Path,
    *,
    timeout_s: float,
    backend_overrides: dict[str, Any] | None,
    mode: str = "text",
) -> Any:
    cm = _load_canonical()
    started = time.perf_counter()
    source: str = _source_for_engine(engine)

    try:
        from remarkable_atlas_mcp import ocr_engines as oe  # noqa: WPS433
    except ImportError:
        oe = None

    has_override = bool(backend_overrides and engine in backend_overrides)
    known_engine = bool(oe is not None and engine in getattr(oe, "_ENGINE_BY_ID", {}))
    # Unbekannte Mock-Engines laufen über backend_overrides. Bekannte Engines
    # gehen durch run_single_ocr(png_path, engine) — nicht umgekehrt.
    if oe is not None and hasattr(oe, "run_single_ocr") and (known_engine or not has_override):
        try:
            raw = oe.run_single_ocr(
                png_path,
                engine,
                mode=mode,
                timeout_s=timeout_s,
                backend_overrides=backend_overrides,
            )
            return _normalize_attempt(engine, raw, cm, started=started)
        except Exception as exc:  # noqa: BLE001
            return cm.OcrAttempt(
                engine=engine,
                source=source,
                error=str(exc),
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )

    if not backend_overrides or engine not in backend_overrides:
        err = (
            f"Engine '{engine}' nicht verfügbar "
            f"(ocr_engines fehlt, kein backend_overrides[{engine!r}])"
        )
        return cm.OcrAttempt(
            engine=engine,
            source=source,
            error=err,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )

    hook = backend_overrides[engine]

    def _call() -> tuple[str, float]:
        if not callable(hook):
            raise TypeError(f"backend_overrides[{engine!r}] ist nicht aufrufbar")
        out = hook(png_path, timeout_s)
        if isinstance(out, cm.OcrAttempt):
            return out.text, out.confidence or 0.0
        if isinstance(out, tuple):
            txt = str(out[0] or "").strip()
            conf = float(out[1]) if len(out) > 1 else (0.8 if txt else 0.0)
            return txt, conf
        txt = str(out or "").strip()
        return txt, 0.8 if txt else 0.0

    try:
        text, conf = _run_with_timeout(_call, timeout_s)
        return cm.OcrAttempt(
            engine=engine,
            source=source,
            text=text,
            confidence=conf if text else 0.0,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
    except Exception as exc:  # noqa: BLE001
        return cm.OcrAttempt(
            engine=engine,
            source=source,
            error=str(exc),
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )


def _strokes_for_bbox(page: Any, bbox: Any, pad: float) -> list[Any]:
    by_id = {s.id: s for s in page.strokes}
    stroke_ids: set[str] = set()
    x0, y0, x1, y1 = bbox.x0, bbox.y0, bbox.x1, bbox.y1
    for s in page.strokes:
        if s.author != "user":
            continue
        if any(
            x0 - pad <= float(p[0]) <= x1 + pad and y0 - pad <= float(p[1]) <= y1 + pad
            for p in s.points
        ):
            stroke_ids.add(s.id)
    return [by_id[sid] for sid in stroke_ids if sid in by_id]


def _render_target_crop(
    page: Any,
    bbox: Any,
    *,
    scale: float = 2.0,
    pad: float = 25.0,
) -> bytes:
    from remarkable_atlas_mcp.read_adapter import _draw_strokes

    strokes = _strokes_for_bbox(page, bbox, pad)
    if not strokes:
        return b""
    x0, y0, x1, y1 = bbox.x0, bbox.y0, bbox.x1, bbox.y1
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


def _pick_best_attempt(candidates: list[Any]) -> Any:
    def _key(a: Any) -> tuple[float, float]:
        return (float(a.confidence or 0.0), len(a.text))

    return max(candidates, key=_key)


def _find_consensus_pair(
    attempts: list[Any],
    *,
    min_agreement: float,
) -> tuple[Any, Any, float] | None:
    viable = [a for a in attempts if a.text.strip() and not a.error]
    for i, left in enumerate(viable):
        for right in viable[i + 1 :]:
            sim = _similarity(left.text, right.text)
            if sim >= min_agreement:
                return left, right, sim
    return None


def _mutual_agree(left: Any, right: Any) -> None:
    if right.engine not in left.agreed_with:
        left.agreed_with.append(right.engine)
    if left.engine not in right.agreed_with:
        right.agreed_with.append(left.engine)


def ocr_consensus_impl(
    rm_path: str | Path,
    target: dict[str, Any],
    *,
    engines: list[str] | None = None,
    min_agreement: float = 0.80,
    max_engines: int = 4,
    mode: str = "auto",
    page_uuid: str | None = None,
    scale: float = 2.0,
    pad: float = 25.0,
    timeout_s: float = 45.0,
    backend_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Führt bis zu max_engines OCR-Engines aus und sucht Konsens per Textähnlichkeit."""
    from remarkable_atlas_mcp.read_adapter import ensure_page_lines

    cm = _load_canonical()
    page = cm.from_rm_file(rm_path, page_uuid=page_uuid)
    page = ensure_page_lines(page)
    resolved = page.resolve(_parse_target(cm, target))
    resolved_mode = _resolved_mode(page, resolved, mode)
    chain = list(engines) if engines else _default_chain(resolved_mode)
    chain = chain[: max(0, max_engines)]

    png_bytes = _render_target_crop(page, resolved.bbox, scale=scale, pad=pad)
    attempts: list[Any] = []
    failed: list[dict[str, str]] = []
    tried_engines: list[str] = []

    winning_engine: str | None = None
    best_text = ""
    agreed = False
    confidence = 0.0

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tf.write(png_bytes)
        png_path = Path(tf.name)

    try:
        for eng in chain:
            tried_engines.append(eng)
            attempt = _run_engine_attempt(
                eng,
                png_path,
                timeout_s=timeout_s,
                backend_overrides=backend_overrides,
                mode=resolved_mode,
            )
            attempts.append(attempt)
            if attempt.error:
                failed.append({"methode": eng, "grund": attempt.error})

            pair = _find_consensus_pair(attempts, min_agreement=min_agreement)
            if pair is not None:
                left, right, sim = pair
                _mutual_agree(left, right)
                winner = _pick_best_attempt([left, right])
                winning_engine = winner.engine
                best_text = winner.text
                agreed = True
                confidence = max(
                    float(left.confidence or 0.0),
                    float(right.confidence or 0.0),
                    sim,
                )
                break
    finally:
        png_path.unlink(missing_ok=True)

    if not agreed:
        viable = [a for a in attempts if a.text.strip() and not a.error]
        if viable:
            winner = _pick_best_attempt(viable)
            winning_engine = winner.engine
            best_text = winner.text
            confidence = float(winner.confidence or 0.0)

    suggested_next = [e for e in ALL_KNOWN_ENGINES if e not in tried_engines]

    ergebnis = {
        "best_text": best_text,
        "agreed": agreed,
        "confidence": confidence,
        "winning_engine": winning_engine,
        "mode": resolved_mode,
        "target_bbox": resolved.bbox.as_list(),
        "attempts": [a.model_dump() for a in attempts],
        "suggested_next_engines": suggested_next,
    }
    return {
        "ergebnis": ergebnis,
        "methode": winning_engine or "none",
        "fehlgeschlagen": failed,
    }