"""Optionales nahtloses Live-Zeichnen über `/dev/input/event2` ohne `xochitl`-Neustart.

Nutzt `SchlangebeißtinSchwanz/evdev_codec.py` (Owner-Freigabe 18.12.2026) für die
Umrechnung von Seiten-Pixeln in gepaced 24-Byte-`input_event`-Reports.
Standard ist immer `dry_run=True` (null SSH-Verbindung).
"""

from __future__ import annotations

import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from remarkable_atlas_mcp import transport

_SCHLANGE_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/SchlangebeißtinSchwanz")


def _load_evdev_codec() -> Any:
    root_str = str(_SCHLANGE_ROOT)
    if root_str not in sys.path:
        sys.path.append(root_str)
    import evdev_codec  # noqa: PLC0415

    return evdev_codec


DEFAULT_EVENT_DEVICE = "/dev/input/event2"
DEFAULT_PACE_S = 0.0018

StreamRunner = Callable[[str, list[bytes], str, float, float, float], tuple[bool, float, str]]
HealthRunner = Callable[[float], dict[str, Any]]


def _default_stream_evdev_paced(
    host: str,
    reports: list[bytes],
    device: str,
    pace_s: float,
    timeout_s: float,
    connect_timeout_s: float,
) -> tuple[bool, float, str]:
    """Streamt 24-Byte-Reports im Stift-Takt an `dd bs=24 iflag=fullblock of=<device>`."""
    t0 = time.perf_counter()
    remote_cmd = f"dd bs=24 iflag=fullblock of={shlex.quote(device)} 2>/dev/null"
    proc = subprocess.Popen(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={max(1, int(round(connect_timeout_s)))}",
            host,
            remote_cmd,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stderr_text = ""
    try:
        assert proc.stdin is not None
        for rep in reports:
            proc.stdin.write(rep)
            proc.stdin.flush()
            if pace_s > 0:
                time.sleep(pace_s)
        proc.stdin.close()
        _out, err = proc.communicate(timeout=timeout_s)
        stderr_text = (err or b"").decode("utf-8", errors="replace").strip()
        duration_ms = (time.perf_counter() - t0) * 1000.0
        if proc.returncode != 0:
            return False, duration_ms, stderr_text or f"ssh/dd exit {proc.returncode}"
        return True, duration_ms, ""
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=2.0)
        except Exception:
            pass
        return False, (time.perf_counter() - t0) * 1000.0, f"evdev-Stream Timeout nach {timeout_s:.1f}s"
    except OSError as exc:
        try:
            proc.kill()
        except Exception:
            pass
        return False, (time.perf_counter() - t0) * 1000.0, str(exc)
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None and not stream.closed:
                try:
                    stream.close()
                except OSError:
                    pass


def inject_strokes_live_impl(
    strokes: list[dict[str, Any]],
    *,
    host: str | None = None,
    device: str = DEFAULT_EVENT_DEVICE,
    pace_s: float = DEFAULT_PACE_S,
    timeout_s: float = 20.0,
    connect_timeout_s: float = 5.0,
    dry_run: bool = True,
    pressure: int = 1850,
    health_runner: HealthRunner | None = None,
    stream_runner: StreamRunner | None = None,
) -> dict[str, Any]:
    """Konvertiert geplante Striche in einen gepaced `evdev`-Stream (Default: `dry_run=True`)."""
    if not strokes:
        return {
            "ergebnis": {
                "dry_run": dry_run,
                "injected": False,
                "xochitl_restarted": False,
                "stroke_count": 0,
                "syn_frames": 0,
                "report_count": 0,
                "payload_bytes": 0,
                "device": device,
                "host": host,
            },
            "methode": "rejected",
            "fehlgeschlagen": [
                {"methode": "strokes", "grund": "Keine Striche zum Zeichnen vorhanden."}
            ],
        }

    try:
        codec = _load_evdev_codec()
    except Exception as exc:  # noqa: BLE001
        return {
            "ergebnis": {
                "dry_run": dry_run,
                "injected": False,
                "xochitl_restarted": False,
                "stroke_count": len(strokes),
                "syn_frames": 0,
                "report_count": 0,
                "payload_bytes": 0,
                "device": device,
                "host": host,
            },
            "methode": "evdev_codec_unavailable",
            "fehlgeschlagen": [{"methode": "evdev_codec", "grund": str(exc)}],
        }

    payload, syn_frames = codec.build_evdev_stream(strokes, pressure=int(pressure))
    reports = codec.split_evdev_reports(payload)
    if not payload or not reports:
        return {
            "ergebnis": {
                "dry_run": dry_run,
                "injected": False,
                "xochitl_restarted": False,
                "stroke_count": len(strokes),
                "syn_frames": 0,
                "report_count": 0,
                "payload_bytes": 0,
                "device": device,
                "host": host,
            },
            "methode": "rejected",
            "fehlgeschlagen": [
                {"methode": "evdev_codec", "grund": "Striche enthielten zu wenige Punkte (< 2)."}
            ],
        }

    pace_val = max(0.0, float(pace_s))
    estimated_ms = round(len(reports) * pace_val * 1000.0, 1)
    base_result: dict[str, Any] = {
        "dry_run": bool(dry_run),
        "injected": False,
        "xochitl_restarted": False,
        "stroke_count": len(strokes),
        "syn_frames": int(syn_frames),
        "report_count": len(reports),
        "payload_bytes": len(payload),
        "estimated_ms": estimated_ms,
        "pace_s": pace_val,
        "device": device,
        "host": host,
    }

    if dry_run:
        base_result["hinweis"] = (
            "Dry-Run: kein evdev-Stream gesendet. Mit dry_run=False werden die Striche "
            "direkt ohne xochitl-Neustart auf die offene Seite gezeichnet."
        )
        return {
            "ergebnis": base_result,
            "methode": "evdev.dry_run",
            "fehlgeschlagen": [],
        }

    target_host = host
    if not target_host:
        health_fn = health_runner or (lambda t: transport.check_health(timeout_s=t))
        health = health_fn(connect_timeout_s)
        health_data = health.get("ergebnis") or {}
        if not health_data.get("reachable") or not health_data.get("host"):
            return {
                "ergebnis": base_result,
                "methode": "evdev_unreachable",
                "fehlgeschlagen": list(health.get("fehlgeschlagen") or [])
                + [{"methode": "health", "grund": "Tablet über keinen Transportweg erreichbar."}],
            }
        target_host = str(health_data["host"])

    runner = stream_runner or _default_stream_evdev_paced
    ok, duration_ms, err = runner(
        target_host,
        reports,
        device,
        pace_val,
        float(timeout_s),
        float(connect_timeout_s),
    )
    base_result["host"] = target_host
    base_result["duration_ms"] = round(duration_ms, 1)
    if not ok:
        return {
            "ergebnis": base_result,
            "methode": "evdev_failed",
            "fehlgeschlagen": [{"methode": "evdev_stream", "grund": err or "unbekannter Fehler"}],
        }

    base_result["injected"] = True
    base_result["hinweis"] = (
        "Striche gepaced über /dev/input/event2 gesendet — xochitl wurde nicht neu gestartet "
        "(nutzt aktuellen Stift/Farbe am Tablet in der aktiven Ebene)."
    )
    return {
        "ergebnis": base_result,
        "methode": "evdev.live_inject",
        "fehlgeschlagen": [],
    }
