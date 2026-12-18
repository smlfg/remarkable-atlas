"""Lokale OCR/VLM-Engine-Registry für list_ocr_engines und ocr_target."""

from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from PIL import Image, ImageDraw

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OCR_ROOT = Path(
    "/Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline"
)
_VISION_BIN = _OCR_ROOT / "ocr" / "vision_ocr"
_TESSERACT_BIN = Path("/opt/homebrew/bin/tesseract")
_STRUCTURE_PY = _OCR_ROOT / ".venv_structure" / "bin" / "python"
_OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
_OLLAMA_GENERATE_URL = "http://localhost:11434/api/generate"

SpeedTier = Literal["fast", "medium", "heavy"]
OcrRunner = Callable[[Path, float, str], tuple[str, float]]

_THINKING_MODELS = frozenset(
    {
        "lfm3-vl:latest",
        "inkling-2-mini:latest",
        "gemma4:26b",
        "qwen3.6:35b-a3b",
        "qwen4:35b-a3b-nvfp4",
    }
)

_VLM_TEXT_PROMPT = (
    "Transcribe all handwritten text in this image exactly. Output only the text, no commentary."
)
_VLM_MATH_PROMPT = (
    "Transcribe the mathematical notation in this image. Output only the formula or equation."
)
_FORMULA_SIDECAR: dict[str, dict[str, Any]] = {}


@dataclass(frozen=True)
class EngineSpec:
    id: str
    source: Literal["ocr", "vlm", "hybrid"]
    speed_tier: SpeedTier
    best_for: str
    ollama_model: str | None = None
    binary_path: Path | None = None
    tesseract_args: tuple[str, ...] | None = None
    python_cwd: Path | None = None
    uses_thinking: bool = False


OCR_ENGINES: tuple[EngineSpec, ...] = (
    EngineSpec(
        id="apple_vision",
        source="ocr",
        speed_tier="fast",
        best_for="gedruckter/klarer Einzelzeilentext",
        binary_path=_VISION_BIN,
    ),
    EngineSpec(
        id="tesseract",
        source="ocr",
        speed_tier="fast",
        best_for="Block-/Druckschrift",
        binary_path=_TESSERACT_BIN,
        tesseract_args=("-l", "deu+eng", "--oem", "1", "--psm", "6"),
    ),
    EngineSpec(
        id="texteller_formula",
        source="hybrid",
        speed_tier="medium",
        best_for="handschriftliche Mathe-Formeln",
        binary_path=_STRUCTURE_PY,
        python_cwd=_OCR_ROOT,
    ),
    EngineSpec(
        id="glm_ocr",
        source="ocr",
        speed_tier="fast",
        best_for="Handschrift & Formeln lokal",
        ollama_model="glm-ocr:q8_0",
    ),
    EngineSpec(
        id="qwen2_5vl",
        source="vlm",
        speed_tier="medium",
        best_for="Handschrift-Transkription",
        ollama_model="qwen2.5vl:7b",
    ),
    EngineSpec(
        id="lfm3_vl",
        source="vlm",
        speed_tier="fast",
        best_for="schnelle Synthetik/Kontrolle",
        ollama_model="lfm3-vl:latest",
        uses_thinking=True,
    ),
    EngineSpec(
        id="inkling_2_mini",
        source="vlm",
        speed_tier="heavy",
        best_for="schwierige Notizen",
        ollama_model="inkling-2-mini:latest",
        uses_thinking=True,
    ),
    EngineSpec(
        id="gemma4_26b",
        source="vlm",
        speed_tier="heavy",
        best_for="komplexe gemischte Handschrift",
        ollama_model="gemma4:26b",
        uses_thinking=True,
    ),
    EngineSpec(
        id="qwen3_6_35b",
        source="vlm",
        speed_tier="heavy",
        best_for="schwere Handschrift & Kontext",
        ollama_model="qwen3.6:35b-a3b",
        uses_thinking=True,
    ),
    EngineSpec(
        id="qwen4_35b",
        source="vlm",
        speed_tier="heavy",
        best_for="höchste VLM-Qualität lokal",
        ollama_model="qwen4:35b-a3b-nvfp4",
        uses_thinking=True,
    ),
)

_ENGINE_BY_ID: dict[str, EngineSpec] = {e.id: e for e in OCR_ENGINES}

_canonical: Any | None = None


def _load_canonical() -> Any:
    global _canonical
    if _canonical is not None:
        return _canonical
    root = str(_REPO_ROOT)
    if root not in sys.path:
        sys.path.append(root)
    import canonical_model as mod  # noqa: WPS433

    _canonical = mod
    return mod


def _fetch_ollama_tags(timeout_s: float = 2.0) -> set[str]:
    req = urllib.request.Request(_OLLAMA_TAGS_URL, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.load(resp)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return set()
    names: set[str] = set()
    for entry in payload.get("models") or []:
        name = str(entry.get("name") or "").strip()
        if name:
            names.add(name)
    return names


def _binary_available(spec: EngineSpec) -> tuple[bool, str | None]:
    if spec.binary_path is not None:
        if spec.binary_path.is_file():
            return True, None
        return False, f"Binary fehlt: {spec.binary_path}"
    if spec.ollama_model is not None:
        return True, None
    return False, "Keine Laufzeit konfiguriert"


def _ollama_available(spec: EngineSpec, tags: set[str]) -> tuple[bool, str | None]:
    model = spec.ollama_model
    if not model:
        return False, "Kein Ollama-Modell"
    if not tags:
        return False, "Ollama /api/tags nicht erreichbar"
    if model in tags:
        return True, None
    base = model.split(":")[0]
    for tag in tags:
        if tag == model or tag.startswith(f"{base}:"):
            return True, None
    return False, f"Modell nicht geladen: {model}"


def _engine_available(
    spec: EngineSpec,
    tags: set[str],
) -> tuple[bool, str | None]:
    ok_bin, reason_bin = _binary_available(spec)
    if not ok_bin:
        return False, reason_bin
    if spec.ollama_model is not None:
        return _ollama_available(spec, tags)
    return True, None


def list_ocr_engines_impl(ollama_tags_override: set[str] | None = None) -> dict[str, Any]:
    tags = ollama_tags_override if ollama_tags_override is not None else _fetch_ollama_tags(2.0)
    engines: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    available_count = 0
    for spec in OCR_ENGINES:
        ok, reason = _engine_available(spec, tags)
        if ok:
            available_count += 1
        else:
            failed.append({"methode": spec.id, "grund": reason or "unbekannt"})
        engines.append(
            {
                "id": spec.id,
                "source": spec.source,
                "speed_tier": spec.speed_tier,
                "best_for": spec.best_for,
                "available": ok,
                "ollama_model": spec.ollama_model,
            }
        )
    return {
        "ergebnis": {"engines": engines, "available_count": available_count},
        "methode": "registry",
        "fehlgeschlagen": failed,
    }


def score_ocr_confidence(text: str, raw_conf: float) -> float:
    if not text or not str(text).strip():
        return 0.0
    t = str(text).strip()
    total = len(t)
    alnum = sum(1 for c in t if c.isalnum())
    alnum_ratio = alnum / total if total else 0.0
    words = re.findall(r"[\wäöüÄÖÜß]{2,}", t, flags=re.UNICODE)
    word_ratio = len(words) / max(1, len(t.split()))
    weird = sum(
        1
        for c in t
        if not c.isalnum()
        and not c.isspace()
        and c not in "+-=()[]{}.,;:/\\^_$%*'\""  # noqa: RUF001
    )
    weird_ratio = weird / total
    letter_runs = re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", t)
    run_bonus = min(1.0, sum(len(r) for r in letter_runs) / max(1, total))
    quality = alnum_ratio * (1.0 - 0.55 * weird_ratio) * (0.35 + 0.65 * word_ratio) * (
        0.5 + 0.5 * run_bonus
    )
    raw = max(0.0, min(1.0, float(raw_conf)))
    if alnum_ratio < 0.25 and weird_ratio > 0.35:
        quality *= 0.35
    return max(0.0, min(1.0, 0.45 * quality + 0.55 * raw))


def _run_with_timeout(fn: Callable[[], tuple[str, float]], timeout_s: float) -> tuple[str, float]:
    if timeout_s <= 0:
        return fn()
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(fn)
        try:
            return fut.result(timeout=timeout_s)
        except FuturesTimeoutError as exc:
            raise TimeoutError(f"Timeout nach {timeout_s}s") from exc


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


def _run_apple_vision(png_path: Path, timeout_s: float, _mode: str) -> tuple[str, float]:
    def _call() -> tuple[str, float]:
        proc = subprocess.run(
            _vision_cmd(str(png_path), _vision_cfg()),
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


def _run_tesseract(png_path: Path, timeout_s: float, _mode: str) -> tuple[str, float]:
    args = list(_ENGINE_BY_ID["tesseract"].tesseract_args or ())
    cmd = [str(_TESSERACT_BIN), str(png_path), "stdout", *args]

    def _call() -> tuple[str, float]:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(err or f"tesseract exit {proc.returncode}")
        text = (proc.stdout or "").strip()
        return text, None

    return _run_with_timeout(_call, timeout_s)


def _run_texteller_formula(png_path: Path, timeout_s: float, _mode: str) -> tuple[str, float]:
    script = (
        "import json,sys; from pathlib import Path; "
        "from ocr.formula import TexTeller, recognize; "
        "tt=TexTeller(); "
        "r=recognize(Path(sys.argv[1]), tt); "
        "print(json.dumps(r))"
    )

    def _call() -> tuple[str, float]:
        proc = subprocess.run(
            [str(_STRUCTURE_PY), "-c", script, str(png_path)],
            cwd=str(_OCR_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(err or f"texteller_formula exit {proc.returncode}")
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        latex = str(data.get("latex") or "").strip()
        _FORMULA_SIDECAR[str(png_path)] = {
            "uncertain": bool(data.get("uncertain")),
            "alt": data.get("alt"),
            "repair": data.get("repair"),
        }
        return latex, None

    return _run_with_timeout(_call, timeout_s)


def _extract_ollama_text(payload: dict[str, Any]) -> str:
    text = str(payload.get("response") or "").strip()
    if text:
        return text
    thinking = str(payload.get("thinking") or "").strip()
    if not thinking:
        return ""
    for marker in (
        "Transcription:",
        "transcription:",
        "Output:",
        "output:",
        "Answer:",
        "Final:",
    ):
        if marker in thinking:
            part = thinking.split(marker)[-1].strip()
            if part:
                return part.split("\n")[0].strip() or part.strip()
    lines = [ln.strip() for ln in thinking.splitlines() if ln.strip()]
    if lines:
        return lines[-1]
    return thinking


def _ollama_prompt(spec: EngineSpec, mode: str) -> str:
    if spec.id == "glm_ocr":
        return "Formula Recognition:" if mode == "math" else "Text Recognition:"
    if mode == "math":
        return _VLM_MATH_PROMPT
    return _VLM_TEXT_PROMPT


def _run_ollama(
    spec: EngineSpec,
    png_path: Path,
    timeout_s: float,
    mode: str,
) -> tuple[str, float]:
    model = spec.ollama_model
    if not model:
        raise RuntimeError("Kein Ollama-Modell")

    def _call() -> tuple[str, float]:
        raw = png_path.read_bytes()
        body: dict[str, Any] = {
            "model": model,
            "prompt": _ollama_prompt(spec, mode),
            "images": [base64.b64encode(raw).decode("ascii")],
            "stream": False,
            "options": {"temperature": 0, "num_predict": 512},
        }
        if spec.uses_thinking or model in _THINKING_MODELS:
            body["think"] = False
        req = urllib.request.Request(
            _OLLAMA_GENERATE_URL,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=max(5.0, timeout_s)) as resp:
                payload = json.load(resp)
        except urllib.error.URLError as exc:
            raise RuntimeError(str(exc)) from exc
        if spec.id == "glm_ocr" and mode == "math":
            text = re.sub(r"^\s*\$\$|\$\$\s*$", "", _extract_ollama_text(payload)).strip()
        else:
            text = _extract_ollama_text(payload)
        return text, None

    return _run_with_timeout(_call, timeout_s)


def _default_runner(spec: EngineSpec) -> OcrRunner:
    if spec.id == "apple_vision":
        return _run_apple_vision
    if spec.id == "tesseract":
        return _run_tesseract
    if spec.id == "texteller_formula":
        return _run_texteller_formula
    if spec.ollama_model:
        return lambda p, t, m: _run_ollama(spec, p, t, m)
    raise KeyError(f"Keine Runner-Implementierung für {spec.id}")


def _resolve_runner(
    engine: str,
    backend_overrides: dict[str, Any] | None,
) -> tuple[EngineSpec, OcrRunner]:
    spec = _ENGINE_BY_ID.get(engine)
    if spec is None:
        raise KeyError(f"Unbekannte Engine: {engine}")
    if backend_overrides and engine in backend_overrides:
        hook = backend_overrides[engine]

        def _wrapped(p: Path, timeout_s: float, mode: str) -> tuple[str, float]:
            out = hook(p, timeout_s) if _hook_arity(hook) == 2 else hook(p, timeout_s, mode)
            if isinstance(out, tuple):
                txt = str(out[0] or "").strip()
                conf = float(out[1]) if len(out) > 1 and out[1] is not None else None
                return txt, conf
            txt = str(out or "").strip()
            return txt, None

        return spec, _wrapped
    return spec, _default_runner(spec)


def _hook_arity(hook: Any) -> int:
    try:
        code = hook.__code__
        return code.co_argcount
    except AttributeError:
        return 2


def run_single_ocr(
    png_path: str | Path,
    engine: str,
    *,
    mode: str = "text",
    timeout_s: float = 45.0,
    backend_overrides: dict[str, Any] | None = None,
) -> Any:
    cm = _load_canonical()
    path = Path(png_path)
    t0 = time.perf_counter()
    try:
        spec, runner = _resolve_runner(engine, backend_overrides)
        text, raw_conf = runner(path, timeout_s, mode)
        duration_ms = (time.perf_counter() - t0) * 1000.0
        conf = None if raw_conf is None else max(0.0, min(1.0, float(raw_conf)))
        return cm.OcrAttempt(
            engine=engine,
            source=spec.source,
            text=text,
            confidence=conf,
            duration_ms=duration_ms,
            error=None,
        )
    except Exception as exc:  # noqa: BLE001
        duration_ms = (time.perf_counter() - t0) * 1000.0
        spec = _ENGINE_BY_ID.get(engine)
        source = spec.source if spec else "ocr"
        return cm.OcrAttempt(
            engine=engine,
            source=source,
            text="",
            confidence=None,
            duration_ms=duration_ms,
            error=str(exc),
        )


def _draw_strokes(
    draw: ImageDraw.ImageDraw,
    strokes: list[Any],
    *,
    dx: float,
    dy: float,
    scale: float,
) -> None:
    for s in strokes:
        w = max(1, int(round(float(getattr(s, "width_px", 3.0)) * scale)))
        pts = [
            ((float(p[0]) - dx) * scale, (float(p[1]) - dy) * scale)
            for p in getattr(s, "points", ())
        ]
        if len(pts) == 1:
            x, y = pts[0]
            draw.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=(0, 0, 0))
        elif len(pts) >= 2:
            draw.line(pts, fill=(0, 0, 0), width=w, joint="curve")


def render_bbox_crop(
    page: Any,
    bbox: Any,
    *,
    scale: float = 2.0,
    pad: float = 25.0,
) -> bytes:
    """PNG-Ausschnitt: Vereinigung der getroffenen Striche plus pad."""
    from remarkable_atlas_mcp.read_adapter import render_strokes_png

    x0, y0, x1, y1 = bbox.x0, bbox.y0, bbox.x1, bbox.y1
    strokes: list[Any] = []
    for stroke in page.strokes:
        if stroke.author != "user":
            continue
        if any(
            x0 - pad <= float(point[0]) <= x1 + pad and y0 - pad <= float(point[1]) <= y1 + pad
            for point in stroke.points
        ):
            strokes.append(stroke)
    if not strokes:
        return b""
    return render_strokes_png(
        strokes,
        fallback=(x0, y0, x1, y1),
        scale=scale,
        pad=pad,
        mono=True,
    )


def _parse_target_dict(target: dict[str, Any]) -> Any:
    cm = _load_canonical()
    kind = target.get("kind")
    if kind == "element_id":
        return cm.ElementRef(element_id=str(target["element_id"]))
    if kind == "rect":
        bbox = target.get("bbox")
        if isinstance(bbox, dict):
            bbox = cm.BBox(**bbox)
        return cm.FreeRect(bbox=bbox)
    raise ValueError(f"Unbekanntes target.kind={kind!r}")


def _bbox_in_math_region(page: Any, bbox: Any) -> bool:
    for reg in page.regions:
        if reg.content_type != "math":
            continue
        if reg.bbox.intersects(bbox):
            return True
    return False


def _resolve_mode(page: Any, resolved: Any, mode: str) -> str:
    if mode in ("text", "math"):
        return mode
    if mode != "auto":
        return "text"
    if resolved.level == "line" and getattr(resolved, "element", None) is not None:
        line = resolved.element
        stroke_set = set(getattr(line, "stroke_ids", []) or [])
        for reg in page.regions:
            if reg.content_type != "math":
                continue
            if stroke_set & set(reg.stroke_ids):
                return "math"
            if reg.bbox.intersects(line.bbox):
                return "math"
    if _bbox_in_math_region(page, resolved.bbox):
        return "math"
    return "text"


def ocr_target_impl(
    rm_path: str | Path,
    target: dict[str, Any],
    *,
    engine: str = "glm_ocr",
    mode: str = "auto",
    page_uuid: str | None = None,
    scale: float = 2.0,
    pad: float = 25.0,
    timeout_s: float = 45.0,
    backend_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from remarkable_atlas_mcp.read_adapter import (
        ensure_page_lines,
        preprocess_ocr_png,
        render_line_crop,
    )
    from remarkable_atlas_mcp.target_resolve import parse_and_resolve

    cm = _load_canonical()
    try:
        page = cm.from_rm_file(str(rm_path), page_uuid=page_uuid)
        page = ensure_page_lines(page)
        tgt, _target_metrics = parse_and_resolve(page, target)
        resolved = page.resolve(tgt)
        resolved_mode = _resolve_mode(page, resolved, mode)
        if resolved.level == "line" and getattr(resolved, "element", None) is not None:
            png_bytes = render_line_crop(page, resolved.element, scale=scale, pad=pad)
        else:
            png_bytes = render_bbox_crop(page, resolved.bbox, scale=scale, pad=pad)
        if not png_bytes:
            attempt = cm.OcrAttempt(
                engine=engine,
                source=_ENGINE_BY_ID.get(engine, OCR_ENGINES[0]).source,
                text="",
                confidence=None,
                duration_ms=0.0,
                error="Leerer PNG-Ausschnitt (keine Striche im Ziel)",
            )
            return {
                "ergebnis": {
                    "attempt": attempt.model_dump(),
                    "target_bbox": resolved.bbox.as_list(),
                    "engine": engine,
                    "mode": resolved_mode,
                },
                "methode": "error",
                "fehlgeschlagen": [{"methode": engine, "grund": attempt.error or "leer"}],
            }
        if engine in {"glm_ocr", "texteller_formula"} or resolved_mode == "math":
            png_bytes = preprocess_ocr_png(
                png_bytes,
                ink_crop=True,
                formula_height=128,
            )
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(png_bytes)
            png_path = Path(tf.name)
        try:
            attempt = run_single_ocr(
                png_path,
                engine,
                mode=resolved_mode,
                timeout_s=timeout_s,
                backend_overrides=backend_overrides,
            )
        finally:
            png_path.unlink(missing_ok=True)
        return {
            "ergebnis": {
                "attempt": attempt.model_dump(),
                "target_bbox": resolved.bbox.as_list(),
                "engine": engine,
                "mode": resolved_mode,
            },
            "methode": engine if not attempt.error else "error",
            "fehlgeschlagen": (
                [{"methode": engine, "grund": attempt.error}] if attempt.error else []
            ),
        }
    except Exception as exc:  # noqa: BLE001
        spec = _ENGINE_BY_ID.get(engine)
        attempt = cm.OcrAttempt(
            engine=engine,
            source=spec.source if spec else "ocr",
            text="",
            confidence=None,
            duration_ms=0.0,
            error=str(exc),
        )
        return {
            "ergebnis": {
                "attempt": attempt.model_dump(),
                "target_bbox": [],
                "engine": engine,
                "mode": mode,
            },
            "methode": "error",
            "fehlgeschlagen": [{"methode": engine, "grund": str(exc)}],
        }