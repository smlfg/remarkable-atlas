"""Read-only Live-Stiftstrom (ADR-010); schreibt nicht aufs Gerät."""

from __future__ import annotations

import atexit
import io
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from remarkable_atlas_mcp import transport as transport_mod

_CHERRY_SRC = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/CherryPicking/src")
_cherry_str = str(_CHERRY_SRC)
if _cherry_str not in sys.path:
    sys.path.append(_cherry_str)

from cherry.pen import (  # noqa: E402
    DIGITALIZER,
    PEN_DEVICE,
    ROTATE,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    LivePenStream,
    Renderer,
    StrokeBuilder,
    crop_ink,
    filter_ui_strokes,
)

HealthRunner = Callable[..., dict[str, Any]]
StreamFactory = Callable[[str, str], Any]

_SESSION_LOCK = threading.Lock()
_ACTIVE_SESSION: "_PenSession | None" = None

CAVEATS = (
    "Undo/Lasso im Stiftstrom unsichtbar; die .rm-Datei bleibt Bestätigung."
)


@dataclass
class _PenSession:
    watch_id: str
    host: str
    device: str
    stream: Any
    builder: StrokeBuilder = field(default_factory=StrokeBuilder)
    renderer: Renderer = field(
        default_factory=lambda: Renderer(SCREEN_WIDTH, SCREEN_HEIGHT, DIGITALIZER),
    )
    started_at: float = field(default_factory=time.time)
    last_stroke_count: int = 0
    total_events: int = 0
    total_dropped: int = 0


def _close_session(session: _PenSession | None) -> dict[str, Any] | None:
    if session is None:
        return None
    try:
        session.stream.close()
    except Exception:
        pass
    return {
        "watch_id": session.watch_id,
        "stroke_count": len(session.builder.strokes),
        "events": session.builder.events,
        "dropped": session.builder.dropped,
        "duration_s": round(time.time() - session.started_at, 3),
    }


def _cleanup_on_exit() -> None:
    global _ACTIVE_SESSION
    with _SESSION_LOCK:
        if _ACTIVE_SESSION is not None:
            _close_session(_ACTIVE_SESSION)
            _ACTIVE_SESSION = None


atexit.register(_cleanup_on_exit)


def _resolve_host(
    host: str | None,
    timeout_s: float,
    health_runner: HealthRunner | None,
) -> tuple[str | None, list[dict[str, str]]]:
    if host is not None:
        return host, []
    check = health_runner or transport_mod.check_health
    health = check(timeout_s=timeout_s)
    fehlgeschlagen = list(health.get("fehlgeschlagen") or [])
    ergebnis = health.get("ergebnis") or {}
    if not ergebnis.get("reachable"):
        return None, fehlgeschlagen
    selected = ergebnis.get("host")
    if not selected:
        fehlgeschlagen.append(
            {"methode": "transport.check_health", "grund": "kein host nach health-check"},
        )
        return None, fehlgeschlagen
    return str(selected), fehlgeschlagen


def watch_pen_start_impl(
    host: str | None = None,
    device: str = PEN_DEVICE,
    timeout_s: float = 5.0,
    health_runner: HealthRunner | None = None,
    stream_factory: StreamFactory | None = None,
) -> dict[str, Any]:
    global _ACTIVE_SESSION
    fehlgeschlagen: list[dict[str, str]] = []
    selected_host, health_failed = _resolve_host(host, timeout_s, health_runner)
    fehlgeschlagen.extend(health_failed)
    if selected_host is None:
        return {
            "ergebnis": {
                "watch_id": None,
                "active": False,
                "host": None,
                "device": device,
                "started_at": None,
                "hinweis": None,
            },
            "methode": "cherry.pen.LivePenStream",
            "fehlgeschlagen": fehlgeschlagen,
        }

    factory = stream_factory or (lambda h, d: LivePenStream(h, d))
    with _SESSION_LOCK:
        if _ACTIVE_SESSION is not None:
            _close_session(_ACTIVE_SESSION)
            _ACTIVE_SESSION = None
        watch_id = str(uuid.uuid4())
        try:
            stream = factory(selected_host, device)
        except Exception as exc:
            fehlgeschlagen.append({"methode": "LivePenStream", "grund": str(exc)})
            return {
                "ergebnis": {
                    "watch_id": None,
                    "active": False,
                    "host": selected_host,
                    "device": device,
                    "started_at": None,
                    "hinweis": None,
                },
                "methode": "cherry.pen.LivePenStream",
                "fehlgeschlagen": fehlgeschlagen,
            }
        _ACTIVE_SESSION = _PenSession(
            watch_id=watch_id,
            host=selected_host,
            device=device,
            stream=stream,
        )

    return {
        "ergebnis": {
            "watch_id": watch_id,
            "active": True,
            "host": selected_host,
            "device": device,
            "started_at": time.time(),
            "hinweis": "Read-only Stiftstrom aktiv (ADR-010). Schreibt nicht aufs Gerät.",
        },
        "methode": "cherry.pen.LivePenStream",
        "fehlgeschlagen": fehlgeschlagen,
    }


def watch_pen_read_impl(
    png_out_path: str | None = None,
    only_new: bool = True,
    filter_ui: bool = True,
    crop: bool = True,
    pad: int = 40,
    drain_timeout_s: float = 0.15,
) -> dict[str, Any]:
    empty_ergebnis = {
        "watch_id": None,
        "active": False,
        "stroke_count": 0,
        "new_stroke_count": 0,
        "filtered_out": 0,
        "events": 0,
        "dropped": 0,
        "png_path": None,
        "has_image": False,
        "caveats": CAVEATS,
    }
    with _SESSION_LOCK:
        session = _ACTIVE_SESSION
        if session is None:
            return {
                "result": {
                    "ergebnis": empty_ergebnis,
                    "methode": "cherry.pen.StrokeBuilder",
                    "fehlgeschlagen": [{"methode": "watch_pen", "grund": "keine aktive Session"}],
                },
                "png_bytes": None,
            }

        deadline = time.monotonic() + drain_timeout_s
        while True:
            chunk = session.stream.poll(timeout=min(0.05, drain_timeout_s))
            if chunk:
                session.builder.feed(chunk)
            if time.monotonic() >= deadline:
                break
            if chunk is None and drain_timeout_s <= 0:
                break

        all_strokes = list(session.builder.strokes)
        stroke_count = len(all_strokes)
        if only_new:
            strokes = all_strokes[session.last_stroke_count :]
        else:
            strokes = all_strokes
        new_stroke_count = len(strokes)
        session.last_stroke_count = stroke_count

        filtered_out = 0
        if filter_ui:
            strokes, filtered_out = filter_ui_strokes(strokes)

        session.renderer.reset()
        session.renderer.update(strokes, active=None)

        png_bytes: bytes | None = None
        has_image = False
        if strokes:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                tmp_path = tmp.name
            try:
                session.renderer.save(tmp_path, rotate=ROTATE)
                raw = Path(tmp_path).read_bytes()
                if crop:
                    png_bytes = crop_ink(raw, pad=pad) or raw
                else:
                    png_bytes = raw
                has_image = png_bytes is not None and len(png_bytes) > 0
            finally:
                Path(tmp_path).unlink(missing_ok=True)

        png_path_out: str | None = None
        if png_out_path and png_bytes:
            out = Path(png_out_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(png_bytes)
            png_path_out = str(out)

        ergebnis = {
            "watch_id": session.watch_id,
            "active": True,
            "stroke_count": stroke_count,
            "new_stroke_count": new_stroke_count,
            "filtered_out": filtered_out,
            "events": session.builder.events,
            "dropped": session.builder.dropped,
            "png_path": png_path_out,
            "has_image": has_image,
            "caveats": CAVEATS,
        }

    return {
        "result": {
            "ergebnis": ergebnis,
            "methode": "cherry.pen.StrokeBuilder",
            "fehlgeschlagen": [],
        },
        "png_bytes": png_bytes,
    }


def watch_pen_stop_impl() -> dict[str, Any]:
    global _ACTIVE_SESSION
    with _SESSION_LOCK:
        session = _ACTIVE_SESSION
        _ACTIVE_SESSION = None
    stats = _close_session(session)
    if stats is None:
        return {
            "ergebnis": {
                "active": False,
                "watch_id": None,
                "stroke_count": 0,
                "events": 0,
                "dropped": 0,
                "duration_s": 0.0,
            },
            "methode": "cherry.pen.LivePenStream",
            "fehlgeschlagen": [{"methode": "watch_pen", "grund": "keine aktive Session"}],
        }
    stats["active"] = False
    return {
        "ergebnis": stats,
        "methode": "cherry.pen.LivePenStream",
        "fehlgeschlagen": [],
    }