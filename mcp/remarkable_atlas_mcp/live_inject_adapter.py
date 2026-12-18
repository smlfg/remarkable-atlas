"""Optionales nahtloses Live-Zeichnen über `/dev/input/event2` ohne `xochitl`-Neustart.

Nutzt `SchlangebeißtinSchwanz/evdev_codec.py` (Owner-Freigabe 18.12.2026) für die
Umrechnung von Seiten-Pixeln in gepaced 24-Byte-`input_event`-Reports.
Standard ist immer `dry_run=True` (null SSH-Verbindung).
"""

from __future__ import annotations

import math
import re
import shlex
import struct
import subprocess
import sys
import threading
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

# Nur echte Eingabegeräte: `dd of=<device>` läuft auf dem Tablet als root.
_DEVICE_RE = re.compile(r"/dev/input/event\d{1,3}")
# ssh-Alias / user@host / IP: darf nie mit "-" beginnen (sonst Option-Injection, z. B. -oProxyCommand=...).
_HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,252}")

# Digitizer „Elan marker input“ (evtest /dev/input/event2): ABS_PRESSURE Max 4096.
PRESSURE_MAX = 4096
MAX_PACE_S = 0.5
MAX_TIMEOUT_S = 600.0
# Der Codec klemmt Seitenpunkte still auf 8..W-8 / 8..H-8 (`_page_to_digitizer`).
_CLAMP_MARGIN_PX = 8.0

# Linux-ABI-Konstanten (gleich wie im Codec) für Zustandsableitung und Abhebe-Frames.
_EV = struct.Struct("<qqHHi")
_EV_SYN, _EV_KEY, _EV_ABS = 0x00, 0x01, 0x03
_BTN_TOOL_PEN, _BTN_TOUCH = 0x140, 0x14A
_ABS_X, _ABS_Y, _ABS_PRESSURE, _ABS_DISTANCE = 0x00, 0x01, 0x18, 0x19

# Ergebnis eines Runners: (ok, dauer_ms, fehlertext) oder zusätzlich ein Fortschritts-Dict.
StreamRunner = Callable[[str, list[bytes], str, float, float, float], tuple]
HealthRunner = Callable[[float], dict[str, Any]]


def _pen_state_of(reports: list[bytes]) -> dict[str, int]:
    """Letzter Stift-Zustand (touch/tool/x/y) nach den gegebenen Reports."""
    st = {"touch": 0, "tool": 0, "x": 0, "y": 0}
    for rep in reports:
        for off in range(0, len(rep) - _EV.size + 1, _EV.size):
            _s, _u, et, code, val = _EV.unpack_from(rep, off)
            if et == _EV_KEY and code == _BTN_TOUCH:
                st["touch"] = 1 if val else 0
            elif et == _EV_KEY and code == _BTN_TOOL_PEN:
                st["tool"] = 1 if val else 0
            elif et == _EV_ABS and code == _ABS_X:
                st["x"] = val
            elif et == _EV_ABS and code == _ABS_Y:
                st["y"] = val
    return st


def _release_reports(sent: list[bytes]) -> list[bytes]:
    """Frames, die einen mitten im Strich abgebrochenen Strom sauber beenden (Stift hoch, Digitizer verlassen)."""
    st = _pen_state_of(sent)

    def frame(items: tuple[tuple[int, int, int], ...]) -> bytes:
        body = b"".join(_EV.pack(0, 0, t, c, int(v)) for t, c, v in items)
        return body + _EV.pack(0, 0, _EV_SYN, 0, 0)

    out: list[bytes] = []
    if st["touch"]:
        out.append(
            frame(
                (
                    (_EV_KEY, _BTN_TOUCH, 0),
                    (_EV_ABS, _ABS_X, st["x"]),
                    (_EV_ABS, _ABS_Y, st["y"]),
                    (_EV_ABS, _ABS_PRESSURE, 0),
                    (_EV_ABS, _ABS_DISTANCE, 18000),
                )
            )
        )
    if st["touch"] or st["tool"]:
        out.append(
            frame(
                (
                    (_EV_KEY, _BTN_TOOL_PEN, 0),
                    (_EV_ABS, _ABS_X, st["x"]),
                    (_EV_ABS, _ABS_Y, st["y"]),
                    (_EV_ABS, _ABS_PRESSURE, 0),
                    (_EV_ABS, _ABS_DISTANCE, 0),
                )
            )
        )
    return out


def _pen_state_label(sent_reports: list[bytes], release_sent: bool, complete: bool) -> str:
    """`released` | `untouched` | `possibly_down` | `possibly_hovering` (ehrliche Einschätzung am Tablet)."""
    if complete:
        return "released"
    if not sent_reports:
        return "untouched"
    st = _pen_state_of(sent_reports)
    if not st["touch"] and not st["tool"]:
        return "released"
    if release_sent:
        return "released"
    return "possibly_down" if st["touch"] else "possibly_hovering"


def _default_stream_evdev_paced(
    host: str,
    reports: list[bytes],
    device: str,
    pace_s: float,
    timeout_s: float,
    connect_timeout_s: float,
) -> tuple[bool, float, str, dict[str, Any]]:
    """Streamt 24-Byte-Reports im Stift-Takt an `dd bs=24 iflag=fullblock of=<device>`.

    `timeout_s` ist die Gesamtdauer ab Verbindungsstart (Senden inklusive). Bei Abbruch vor dem Ende
    wird – sofern die Leitung noch lebt – ein Abheben (Pen-Up + Digitizer verlassen) nachgeschoben.
    Vierter Rückgabewert: Fortschritt (`reports_sent` = an ssh übergebene Reports, `pen_state`).
    """
    if not _DEVICE_RE.fullmatch(device or ""):
        raise ValueError(f"unzulässiges Eingabegerät: {device!r}")
    if not _HOST_RE.fullmatch(host or ""):
        raise ValueError(f"unzulässiger Host: {host!r}")
    t0 = time.perf_counter()
    deadline = t0 + timeout_s
    remote_cmd = f"dd bs=24 iflag=fullblock of={shlex.quote(device)} 2>/dev/null"
    proc = subprocess.Popen(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={max(1, int(round(connect_timeout_s)))}",
            "--",
            host,
            remote_cmd,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    total = len(reports)
    stop = threading.Event()
    state: dict[str, Any] = {"sent": 0, "release_sent": False, "error": ""}

    def _sender() -> None:
        try:
            assert proc.stdin is not None
            next_t = time.perf_counter()
            for rep in reports:
                if stop.is_set():
                    break
                proc.stdin.write(rep)
                proc.stdin.flush()
                state["sent"] += 1
                if pace_s > 0:
                    next_t += pace_s
                    delay = next_t - time.perf_counter()
                    if delay > 0:
                        stop.wait(delay)
            if state["sent"] < total:
                release = _release_reports(reports[: state["sent"]])
                for rep in release:
                    proc.stdin.write(rep)
                    proc.stdin.flush()
                state["release_sent"] = bool(release)
        except (OSError, ValueError) as exc:
            state["error"] = str(exc) or exc.__class__.__name__

    sender = threading.Thread(target=_sender, name="evdev-sender", daemon=True)
    sender.start()
    timed_out = False
    sender.join(max(0.0, deadline - time.perf_counter()))
    if sender.is_alive():
        timed_out = True
        stop.set()  # Sender hebt den Stift an, falls die Leitung noch Daten annimmt
        sender.join(min(1.0, max(0.1, timeout_s * 0.25)))
        if sender.is_alive():  # hängt in write(): ssh hart beenden, write bricht mit BrokenPipe ab
            try:
                proc.kill()
            except OSError:
                pass
            sender.join(2.0)

    stderr_text = ""
    try:
        _out, err = proc.communicate(timeout=max(0.5, min(5.0, deadline - time.perf_counter() + 1.0)))
        stderr_text = (err or b"").decode("utf-8", errors="replace").strip()
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.communicate(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass
    except OSError as exc:
        state["error"] = state["error"] or str(exc)
    finally:
        for stream in (getattr(proc, "stdin", None), getattr(proc, "stderr", None)):
            if stream is not None and not getattr(stream, "closed", True):
                try:
                    stream.close()
                except OSError:
                    pass

    duration_ms = (time.perf_counter() - t0) * 1000.0
    sent = int(state["sent"])
    complete = sent >= total and not state["error"] and not timed_out
    progress = {
        "reports_sent": sent,
        "reports_total": total,
        "pen_release_sent": bool(state["release_sent"]),
        "pen_state": _pen_state_label(reports[:sent], bool(state["release_sent"]), complete),
    }
    if timed_out:
        return False, duration_ms, f"evdev-Stream Timeout nach {timeout_s:.1f}s ({sent}/{total} Reports gesendet)", progress
    if state["error"]:
        return False, duration_ms, f"{state['error']} ({sent}/{total} Reports gesendet)", progress
    if proc.returncode != 0:
        progress["pen_state"] = "unknown"  # alles abgeschickt, aber ssh/dd meldet Fehler: Ankunft unklar
        return False, duration_ms, stderr_text or f"ssh/dd exit {proc.returncode}", progress
    return True, duration_ms, "", progress


def _base_result(
    *,
    dry_run: bool,
    stroke_count: int,
    device: Any,
    host: Any,
    syn_frames: int = 0,
    report_count: int = 0,
    payload_bytes: int = 0,
) -> dict[str, Any]:
    return {
        "dry_run": bool(dry_run),
        "injected": False,
        "xochitl_restarted": False,
        "stroke_count": stroke_count,
        "syn_frames": syn_frames,
        "report_count": report_count,
        "payload_bytes": payload_bytes,
        "device": device,
        "host": host,
    }


def _rejected(
    methode_grund: str,
    grund: str,
    *,
    dry_run: bool,
    stroke_count: int,
    device: Any,
    host: Any,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    erg = _base_result(dry_run=dry_run, stroke_count=stroke_count, device=device, host=host)
    erg.update(extra or {})
    return {
        "ergebnis": erg,
        "methode": "rejected",
        "fehlgeschlagen": [{"methode": methode_grund, "grund": grund}],
    }


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _check_points(strokes: list[dict[str, Any]], width: float, height: float) -> tuple[str | None, int]:
    """Prüft Punktformat und zählt Punkte, die der Codec still auf den Rand klemmen würde."""
    out_of_bounds = 0
    for si, st in enumerate(strokes):
        pts = st.get("points") if isinstance(st, dict) else None
        if not isinstance(pts, (list, tuple)):
            return f"Strich {si}: 'points' fehlt oder ist keine Liste.", 0
        for pi, p in enumerate(pts):
            try:
                x, y = float(p[0]), float(p[1])
            except (TypeError, ValueError, IndexError, KeyError):
                return f"Strich {si}, Punkt {pi}: keine Koordinate (x, y).", 0
            if not (math.isfinite(x) and math.isfinite(y)):
                return f"Strich {si}, Punkt {pi}: Koordinate nicht endlich.", 0
            if not (
                _CLAMP_MARGIN_PX <= x <= width - _CLAMP_MARGIN_PX
                and _CLAMP_MARGIN_PX <= y <= height - _CLAMP_MARGIN_PX
            ):
                out_of_bounds += 1
    return None, out_of_bounds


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
    """Konvertiert geplante Striche in einen gepaced `evdev`-Stream (Default: `dry_run=True`).

    Alle Eingaben werden vor jeder Verbindung geprüft (auch im Dry-Run). `timeout_s` gilt für die
    Gesamtdauer des Streams, nicht nur für das Ende.
    """
    n_strokes = len(strokes) if strokes else 0

    def reject(methode: str, grund: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        return _rejected(
            methode, grund, dry_run=dry_run, stroke_count=n_strokes, device=device, host=host, extra=extra
        )

    if not isinstance(device, str) or not _DEVICE_RE.fullmatch(device):
        return reject(
            "device",
            f"Eingabegerät {device!r} nicht erlaubt: nur /dev/input/event<N> (dd läuft als root).",
        )
    if host and (not isinstance(host, str) or not _HOST_RE.fullmatch(host)):
        return reject("host", f"Host {host!r} nicht erlaubt (nur Alias/Name ohne führendes '-' oder Leerzeichen).")
    if not _finite(pace_s):
        return reject("pace_s", "pace_s muss eine endliche Zahl sein.")
    if not _finite(timeout_s) or not (0.0 < float(timeout_s) <= MAX_TIMEOUT_S):
        return reject("timeout", f"timeout_s muss endlich sein und in (0, {MAX_TIMEOUT_S:g}] liegen.")
    if not _finite(connect_timeout_s) or float(connect_timeout_s) <= 0:
        return reject("timeout", "connect_timeout_s muss endlich und > 0 sein.")
    try:
        pressure_i = int(pressure)
    except (TypeError, ValueError, OverflowError):
        return reject("pressure", "pressure muss eine ganze Zahl sein.")
    if not (1 <= pressure_i <= PRESSURE_MAX):
        return reject("pressure", f"pressure {pressure_i} außerhalb 1..{PRESSURE_MAX} (Digitizer-Maximum).")

    if not strokes:
        return {
            "ergebnis": _base_result(dry_run=dry_run, stroke_count=0, device=device, host=host),
            "methode": "rejected",
            "fehlgeschlagen": [
                {"methode": "strokes", "grund": "Keine Striche zum Zeichnen vorhanden."}
            ],
        }

    try:
        codec = _load_evdev_codec()
    except Exception as exc:  # noqa: BLE001
        return {
            "ergebnis": _base_result(dry_run=dry_run, stroke_count=n_strokes, device=device, host=host),
            "methode": "evdev_codec_unavailable",
            "fehlgeschlagen": [{"methode": "evdev_codec", "grund": str(exc)}],
        }

    bad_points, out_of_bounds = _check_points(
        strokes, float(codec.PAGE_WIDTH), float(codec.PAGE_HEIGHT)
    )
    if bad_points:
        return reject("points", bad_points)
    if out_of_bounds:
        return reject(
            "bounds",
            f"{out_of_bounds} Punkt(e) außerhalb der sichtbaren Seite "
            f"({_CLAMP_MARGIN_PX:g}..{codec.PAGE_WIDTH - _CLAMP_MARGIN_PX:g} x "
            f"{_CLAMP_MARGIN_PX:g}..{codec.PAGE_HEIGHT - _CLAMP_MARGIN_PX:g} px): der Codec würde sie still "
            "an den Rand klemmen und den Strich verzerren (gescrollte/Overscan-Seite?).",
            extra={"out_of_bounds_points": out_of_bounds},
        )

    try:
        payload, syn_frames = codec.build_evdev_stream(strokes, pressure=pressure_i)
        reports = codec.split_evdev_reports(payload)
    except Exception as exc:  # noqa: BLE001
        return reject("evdev_codec", f"Codec konnte keinen Strom bauen: {exc}")
    if not payload or not reports:
        return {
            "ergebnis": _base_result(dry_run=dry_run, stroke_count=n_strokes, device=device, host=host),
            "methode": "rejected",
            "fehlgeschlagen": [
                {"methode": "evdev_codec", "grund": "Striche enthielten zu wenige Punkte (< 2)."}
            ],
        }

    pace_val = min(MAX_PACE_S, max(0.0, float(pace_s)))
    estimated_ms = round(len(reports) * pace_val * 1000.0, 1)
    drawn = sum(1 for st in strokes if len(st.get("points", [])) >= 2)
    base_result = _base_result(
        dry_run=dry_run,
        stroke_count=n_strokes,
        device=device,
        host=host,
        syn_frames=int(syn_frames),
        report_count=len(reports),
        payload_bytes=len(payload),
    )
    base_result.update(
        {
            "strokes_drawn": drawn,
            "strokes_skipped": n_strokes - drawn,
            "estimated_ms": estimated_ms,
            "fits_timeout": estimated_ms / 1000.0 <= float(timeout_s),
            "pace_s": pace_val,
            "reports_sent": 0,
            "pen_state": "untouched",
        }
    )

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

    if not base_result["fits_timeout"]:
        base_result["dry_run"] = False
        return {
            "ergebnis": base_result,
            "methode": "rejected",
            "fehlgeschlagen": [
                {
                    "methode": "timeout",
                    "grund": (
                        f"Geschätzte Sendedauer {estimated_ms / 1000.0:.1f}s > timeout_s={float(timeout_s):g}s: "
                        "Strich würde mittendrin abbrechen. Nichts gesendet."
                    ),
                }
            ],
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
        if not _HOST_RE.fullmatch(target_host):
            return reject("host", f"Health lieferte unzulässigen Host {target_host!r}.")

    runner = stream_runner or _default_stream_evdev_paced
    progress: dict[str, Any] | None = None
    try:
        res = runner(
            target_host,
            reports,
            device,
            pace_val,
            float(timeout_s),
            float(connect_timeout_s),
        )
        ok, duration_ms, err = bool(res[0]), float(res[1]), str(res[2] or "")
        if len(res) > 3 and isinstance(res[3], dict):
            progress = res[3]
    except Exception as exc:  # noqa: BLE001 - Runner-Fehler ehrlich melden statt Tool-Absturz
        ok, duration_ms, err = False, 0.0, f"Runner-Fehler: {exc}"
        progress = None
    base_result["host"] = target_host
    base_result["duration_ms"] = round(duration_ms, 1)
    if progress is not None:
        base_result["reports_sent"] = progress.get("reports_sent")
        base_result["pen_state"] = progress.get("pen_state", "unknown")
        base_result["pen_release_sent"] = progress.get("pen_release_sent")
    elif ok:
        base_result["reports_sent"] = len(reports)
        base_result["pen_state"] = "released"
    else:
        base_result["reports_sent"] = None  # unbekannt: Runner meldete keinen Fortschritt
        base_result["pen_state"] = "unknown"
    if not ok:
        grund = err or "unbekannter Fehler"
        sent = base_result["reports_sent"]
        if sent is not None and f"{sent}/{len(reports)}" not in grund:
            grund += f" ({sent}/{len(reports)} Reports gesendet)"
        grund += f"; Stift-Zustand am Tablet: {base_result['pen_state']}"
        return {
            "ergebnis": base_result,
            "methode": "evdev_failed",
            "fehlgeschlagen": [{"methode": "evdev_stream", "grund": grund}],
        }

    base_result["injected"] = True
    base_result["hinweis"] = (
        f"Striche gepaced über {device} gesendet — xochitl wurde nicht neu gestartet "
        "(nutzt aktuellen Stift/Farbe am Tablet in der aktiven Ebene)."
    )
    return {
        "ergebnis": base_result,
        "methode": "evdev.live_inject",
        "fehlgeschlagen": [],
    }
