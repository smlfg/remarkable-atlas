"""Read-only Live-Stiftstrom (ADR-010); schreibt nicht aufs Gerät."""

from __future__ import annotations

import atexit
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import queue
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
    EV_SYN,
    EVENT,
    PEN_DEVICE,
    ROTATE,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    SYN_DROPPED,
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


READY_MARKER = b"ATLAS-READY\n"
RECONNECT = object()  # Sentinel in der Queue: ab hier neue ssh-Verbindung

_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@:-]*$")
_DEVICE_RE = re.compile(r"^/dev/input/event[0-9]{1,3}$")


def _remote_command(device: str) -> str:
    """Remote-Befehl: nur lesen (`cat`), plus Watchdog gegen verwaiste Prozesse.

    Ohne pty stirbt das entfernte `cat` nicht, wenn ssh lokal beendet wird, es
    haengt auf dem Geraet bis zum naechsten Stiftereignis. Der Watchdog liest die
    ssh-stdin (Kopie auf fd 3); bei EOF (lokale Seite weg) beendet er `cat`.
    """
    return (
        "exec 3<&0; P=$$; "
        "( cat <&3 >/dev/null 2>&1; kill $P ) >/dev/null 2>&1 & "
        f"echo ATLAS-READY; exec cat {shlex.quote(device)}"
    )


def _ssh_argv(host: str, remote: str) -> list[str]:
    return [
        "ssh", "-T",
        "-o", "BatchMode=yes",
        "-o", "ServerAliveInterval=5",
        "-o", "ConnectTimeout=5",
        "--", host, remote,
    ]


class GuardedPenStream:
    """Read-only Stiftstrom ueber ssh (ersetzt cherry.pen.LivePenStream im MCP).

    Unterschiede zur Referenz: stdin ist eine eigene Pipe (ssh erbt nicht das
    stdio des MCP-Servers), Remote-Watchdog gegen verwaiste ``cat``, sichtbarer
    Verbindungszustand (Marker, stderr, Exit-Code) und ein RECONNECT-Sentinel,
    damit halbe Events den Parser nicht dauerhaft verschieben.
    """

    def __init__(self, host: str, device: str) -> None:
        self._argv = _ssh_argv(host, _remote_command(device))
        self._q: "queue.Queue[Any]" = queue.Queue()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._connected = False
        self._restarts = 0
        self._last_error: str | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # -- oeffentliche Schnittstelle (wie LivePenStream) --------------------------------

    def poll(self, timeout: float = 0.1) -> Any:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def status(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            return {
                "connected": bool(self._connected and proc is not None and proc.poll() is None),
                "restarts": self._restarts,
                "last_error": self._last_error,
                "closed": self._stop.is_set(),
            }

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            proc = self._proc
        if proc is not None:
            for stream in (proc.stdin,):
                try:
                    if stream:
                        stream.close()  # EOF -> Remote-Watchdog beendet cat
                except OSError:
                    pass
            try:
                proc.terminate()
            except OSError:
                pass
        self._thread.join(timeout=2)
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    # -- Leser-Thread ------------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                if self._stop.is_set():
                    return
                try:
                    proc = subprocess.Popen(
                        self._argv,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                except OSError as exc:
                    self._last_error = f"ssh nicht startbar: {exc}"
                    self._restarts += 1
                    proc = None
                else:
                    self._proc = proc
                    self._connected = False
            if proc is None:
                self._stop.wait(1.0)
                continue
            self._pump(proc)
            rc = proc.wait()
            try:
                err = (proc.stderr.read(2000) or b"").decode("utf-8", "replace").strip()
            except OSError:
                err = ""
            with self._lock:
                self._proc = None
                self._connected = False
                if not self._stop.is_set():
                    self._restarts += 1
                    self._last_error = f"ssh beendet (exit {rc})" + (f": {err}" if err else "")
            if self._stop.is_set():
                return
            self._q.put(RECONNECT)
            self._stop.wait(1.0)

    def _pump(self, proc: subprocess.Popen) -> None:
        fd = proc.stdout.fileno()
        head = b""
        ready = False
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                return
            if not chunk:
                return
            if not ready:
                head += chunk
                if len(head) < len(READY_MARKER):
                    if not READY_MARKER.startswith(head):
                        self._protocol_error(proc, head)
                        return
                    continue
                if not head.startswith(READY_MARKER):
                    self._protocol_error(proc, head)
                    return
                chunk = head[len(READY_MARKER):]
                ready = True
                with self._lock:
                    self._connected = True
                    self._last_error = None
                if not chunk:
                    continue
            self._q.put(chunk)

    def _protocol_error(self, proc: subprocess.Popen, head: bytes) -> None:
        with self._lock:
            self._last_error = f"unerwartete Ausgabe statt Bereit-Marker: {head[:40]!r}"
        try:
            proc.terminate()
        except OSError:
            pass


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


def _apply_chunk(session: _PenSession, chunk: Any) -> None:
    if chunk is RECONNECT:
        # Verbindung war weg: halbes Event verwerfen und laufenden Strich als
        # unzuverlaessig abbrechen (wie SYN_DROPPED), statt den Parser zu verschieben.
        session.builder._buf.clear()
        session.builder.feed(EVENT.pack(0, 0, EV_SYN, SYN_DROPPED, 0))
    else:
        session.builder.feed(chunk)


def _drain_pending(session: _PenSession, max_chunks: int = 100_000) -> None:
    """Alles verarbeiten, was schon in der Queue liegt (ohne zu warten)."""
    for _ in range(max_chunks):
        chunk = session.stream.poll(timeout=0)
        if chunk is None:
            return
        _apply_chunk(session, chunk)


def _stream_status(session: _PenSession) -> dict[str, Any] | None:
    getter = getattr(session.stream, "status", None)
    if getter is None:
        return None
    try:
        return getter()
    except Exception:
        return None


def _unfinished_points(session: _PenSession) -> int:
    active = session.builder.active
    return len(active.points) if active is not None else 0


def _close_session(session: _PenSession | None) -> dict[str, Any] | None:
    if session is None:
        return None
    try:
        _drain_pending(session)  # noch gepufferte Events zaehlen mit
    except Exception:
        pass
    try:
        session.stream.close()
    except Exception:
        pass
    return {
        "watch_id": session.watch_id,
        "stroke_count": len(session.builder.strokes),
        "events": session.builder.events,
        "dropped": session.builder.dropped,
        "unfinished_stroke_points": _unfinished_points(session),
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


def _start_failed(
    host: str | None, device: str, fehlgeschlagen: list[dict[str, str]]
) -> dict[str, Any]:
    return {
        "ergebnis": {
            "watch_id": None,
            "active": False,
            "host": host,
            "device": device,
            "started_at": None,
            "hinweis": None,
        },
        "methode": "pen_watch_adapter.GuardedPenStream",
        "fehlgeschlagen": fehlgeschlagen,
    }


def _await_connection(stream: Any, timeout_s: float) -> str | None:
    """None = verbunden (oder Stream ohne Statusanzeige); sonst der Grund des Scheiterns."""
    getter = getattr(stream, "status", None)
    if getter is None:
        return None
    deadline = time.monotonic() + max(0.0, timeout_s)
    while True:
        st = getter()
        if st.get("connected"):
            return None
        if st.get("restarts", 0) > 0 or st.get("closed"):
            return st.get("last_error") or "Verbindung zum Gerät fehlgeschlagen"
        if time.monotonic() >= deadline:
            return st.get("last_error") or f"keine Verbindung zum Gerät innerhalb {timeout_s}s"
        time.sleep(0.02)


def watch_pen_start_impl(
    host: str | None = None,
    device: str = PEN_DEVICE,
    timeout_s: float = 5.0,
    health_runner: HealthRunner | None = None,
    stream_factory: StreamFactory | None = None,
    connect_timeout_s: float = 6.5,
) -> dict[str, Any]:
    global _ACTIVE_SESSION
    fehlgeschlagen: list[dict[str, str]] = []
    if not _DEVICE_RE.match(device or ""):
        return _start_failed(
            None, device, [{"methode": "watch_pen_start", "grund": f"device ungültig (nur /dev/input/eventN): {device!r}"}]
        )
    if host is not None and not _HOST_RE.match(host):
        return _start_failed(
            None, device, [{"methode": "watch_pen_start", "grund": f"host ungültig: {host!r}"}]
        )
    selected_host, health_failed = _resolve_host(host, timeout_s, health_runner)
    fehlgeschlagen.extend(health_failed)
    if selected_host is None:
        return _start_failed(None, device, fehlgeschlagen)
    if not _HOST_RE.match(selected_host):
        fehlgeschlagen.append({"methode": "watch_pen_start", "grund": f"host ungültig: {selected_host!r}"})
        return _start_failed(None, device, fehlgeschlagen)

    factory = stream_factory or (lambda h, d: GuardedPenStream(h, d))
    with _SESSION_LOCK:
        if _ACTIVE_SESSION is not None:
            _close_session(_ACTIVE_SESSION)
            _ACTIVE_SESSION = None
        watch_id = str(uuid.uuid4())
        try:
            stream = factory(selected_host, device)
        except Exception as exc:
            fehlgeschlagen.append({"methode": "GuardedPenStream", "grund": str(exc)})
            return _start_failed(selected_host, device, fehlgeschlagen)
        reason = _await_connection(stream, connect_timeout_s)
        if reason is not None:
            try:
                stream.close()
            except Exception:
                pass
            fehlgeschlagen.append({"methode": "GuardedPenStream", "grund": reason})
            return _start_failed(selected_host, device, fehlgeschlagen)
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
            "hinweis": (
                "Read-only Stiftstrom aktiv (ADR-010). Schreibt nicht aufs Gerät. Jetzt "
                "watch_pen_read aufrufen: es wartet selbst auf eine Schreibpause, kein "
                "'fertig' vom Nutzer nötig."
            ),
        },
        "methode": "pen_watch_adapter.GuardedPenStream",
        "fehlgeschlagen": fehlgeschlagen,
    }


# Pausenerkennung nach dem Vorbild von SchlangebeißtinSchwanz/loop_human.py (settle_s).
MAX_PAUSE_S = 30.0
MAX_WAIT_S = 100.0  # unter dem 120-s-Toollimit der Harnesse bleiben
_DISCONNECT_GRACE_S = 5.0


def _seconds(value: float, upper: float) -> float:
    number = float(value)
    return min(upper, max(0.0, number)) if math.isfinite(number) else 0.0


def _wait_for_pause(
    session: _PenSession,
    pause_s: float,
    max_wait_s: float,
    *,
    only_ink: bool,
) -> tuple[str, float]:
    """Wartet, bis nach neuen Strichen der Stift `pause_s` nicht aufsetzt.

    Grund: 'pause' | 'max_wait' | 'disconnected' | 'stopped'. Die Sperre wird nur kurz
    gehalten, damit `watch_pen_stop` während des Wartens durchkommt.
    """
    deadline = time.monotonic() + max_wait_s
    last_contact = time.monotonic()
    seen = -1
    offline_since: float | None = None
    while True:
        with _SESSION_LOCK:
            if _ACTIVE_SESSION is not session:
                return "stopped", 0.0
            _drain_pending(session)
            pen_down = session.builder.active is not None
            new = list(session.builder.strokes[session.last_stroke_count :])
            state = _stream_status(session)
        now = time.monotonic()
        if pen_down or len(new) != seen:
            last_contact, seen = now, len(new)
        quiet = now - last_contact
        if not pen_down and quiet >= pause_s:
            # Reine Randtipper (Werkzeugleiste) sind kein geschriebener Abschnitt.
            ink = filter_ui_strokes(new)[0] if only_ink and new else new
            if ink:
                return "pause", quiet
        if state is not None and not state.get("connected"):
            offline_since = offline_since if offline_since is not None else now
            if now - offline_since >= _DISCONNECT_GRACE_S:
                return "disconnected", quiet
        else:
            offline_since = None
        if now >= deadline:
            return "max_wait", quiet
        time.sleep(0.05)


def watch_pen_read_impl(
    png_out_path: str | None = None,
    only_new: bool = True,
    filter_ui: bool = True,
    crop: bool = True,
    pad: int = 40,
    drain_timeout_s: float = 0.15,
    wait_for_pause_s: float = 0.0,
    max_wait_s: float = 60.0,
) -> dict[str, Any]:
    """Striche lesen. `wait_for_pause_s` > 0: erst liefern, wenn der Stift so lange ruht."""
    pause_s = _seconds(wait_for_pause_s, MAX_PAUSE_S)
    end_reason, quiet_s = "snapshot", 0.0
    if pause_s > 0:
        with _SESSION_LOCK:
            waiting_for = _ACTIVE_SESSION
        if waiting_for is not None:
            end_reason, quiet_s = _wait_for_pause(
                waiting_for, pause_s, _seconds(max_wait_s, MAX_WAIT_S), only_ink=filter_ui
            )
            drain_timeout_s = 0.0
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
        while time.monotonic() < deadline:
            chunk = session.stream.poll(timeout=min(0.05, max(0.0, deadline - time.monotonic())))
            if chunk is not None:
                _apply_chunk(session, chunk)
        _drain_pending(session)  # Rueckstand komplett abarbeiten, auch bei drain_timeout_s=0

        if end_reason == "max_wait":
            # Abschnitt noch offen: nichts als gelesen markieren, der naechste Aufruf
            # liefert ihn dann am Stueck.
            pending = len(session.builder.strokes) - session.last_stroke_count
            writing = pending > 0 or session.builder.active is not None
            return {
                "result": {
                    "ergebnis": {
                        "watch_id": session.watch_id,
                        "active": True,
                        "pen_down": session.builder.active is not None,
                        "chunk_complete": False,
                        "end_reason": end_reason,
                        "quiet_s": round(quiet_s, 2),
                        "stroke_count": len(session.builder.strokes),
                        "new_stroke_count": 0,
                        "pending_stroke_count": pending,
                        "filtered_out": 0,
                        "events": session.builder.events,
                        "dropped": session.builder.dropped,
                        "png_path": None,
                        "has_image": False,
                        "hinweis": (
                            "Es wird noch geschrieben. watch_pen_read erneut aufrufen, dann kommt "
                            "der ganze Abschnitt."
                            if writing
                            else "Noch nichts geschrieben. watch_pen_read erneut aufrufen und weiter warten."
                        ),
                        "caveats": CAVEATS,
                    },
                    "methode": "cherry.pen.StrokeBuilder",
                    "fehlgeschlagen": [],
                },
                "png_bytes": None,
            }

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

        stream_state = _stream_status(session)
        stream_ok = stream_state is None or bool(stream_state.get("connected"))
        read_failed: list[dict[str, str]] = []
        if not stream_ok:
            read_failed.append(
                {
                    "methode": "GuardedPenStream",
                    "grund": "Stiftstrom getrennt, keine neuen Striche bis zur Wiederverbindung: "
                    + str(stream_state.get("last_error") or "Verbindung verloren"),
                }
            )

        ergebnis = {
            "watch_id": session.watch_id,
            "active": stream_ok,
            "pen_down": session.builder.active is not None,
            "chunk_complete": end_reason == "pause",
            "end_reason": end_reason,
            "quiet_s": round(quiet_s, 2),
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
            "fehlgeschlagen": read_failed,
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
                "unfinished_stroke_points": 0,
                "duration_s": 0.0,
            },
            "methode": "pen_watch_adapter.GuardedPenStream",
            "fehlgeschlagen": [{"methode": "watch_pen", "grund": "keine aktive Session"}],
        }
    stats["active"] = False
    return {
        "ergebnis": stats,
        "methode": "pen_watch_adapter.GuardedPenStream",
        "fehlgeschlagen": [],
    }