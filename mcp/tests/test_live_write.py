"""Belege fuer `draw_live_evdev` / `live_inject_adapter` (Live-Schreiben ohne Tablet-Zugriff).

Alle Tests laufen ohne echtes ssh: ein autouse-Fixture lässt jeden echten `subprocess`-Start und
`transport.check_health` mit einem Fehler abbrechen. Der Echtpfad wird nur mit `FakePopen` bzw.
injiziertem `stream_runner` geprüft.
"""

from __future__ import annotations

import json
import logging
import math
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
for _entry in (_REPO, _MCP):
    if str(_entry) not in sys.path:
        sys.path.append(str(_entry))

from remarkable_atlas_mcp import live_inject_adapter as lia  # noqa: E402
from remarkable_atlas_mcp import transport as transport_mod  # noqa: E402

_PAGE17 = _REPO / "corpus/pages/17_underline_real_x.rm"
_PAGE04 = _REPO / "corpus/pages/04_bwl_scrolled_overscan.rm"

_EV = struct.Struct("<qqHHi")
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
BTN_TOOL_PEN, BTN_TOUCH = 0x140, 0x14A
ABS_X, ABS_Y, ABS_PRESSURE, ABS_DISTANCE = 0, 1, 0x18, 0x19
DIG_W, DIG_H = 11180, 15340
PAGE_W, PAGE_H = 1620, 2160
PRESSURE_MAX = 4096  # evtest /dev/input/event2 (Elan marker input): ABS_PRESSURE Max 4096

GESTURE_TARGETS = {
    "underline": {"kind": "rect", "bbox": {"x0": 330.9, "y0": 1660.6, "x1": 1175.2, "y1": 1737.9}},
    "tick": {"kind": "rect", "bbox": {"x0": 330.9, "y0": 1660.6, "x1": 1175.2, "y1": 1737.9}},
    "checkbox_tick": {"kind": "rect", "bbox": {"x0": 1150.0, "y0": 1110.0, "x1": 1240.0, "y1": 1200.0}},
    "circle": {"kind": "rect", "bbox": {"x0": 330.9, "y0": 1660.6, "x1": 1175.2, "y1": 1737.9}},
    "strikethrough": {"kind": "rect", "bbox": {"x0": 330.9, "y0": 1660.6, "x1": 1175.2, "y1": 1737.9}},
}


# --------------------------------------------------------------------------- Sicherheitsnetz


@pytest.fixture(autouse=True)
def _no_real_ssh(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Kein echtes ssh/subprocess und kein echter Health-Check in diesem Modul."""
    attempts: list[str] = []

    def _boom(kind: str):
        def _inner(*args, **kwargs):
            attempts.append(f"{kind}:{args!r}")
            raise AssertionError(f"echter {kind}-Aufruf im Test: {args!r}")

        return _inner

    monkeypatch.setattr(subprocess, "Popen", _boom("Popen"))
    monkeypatch.setattr(subprocess, "run", _boom("run"))
    monkeypatch.setattr(subprocess, "check_output", _boom("check_output"))
    monkeypatch.setattr(subprocess, "call", _boom("call"))
    monkeypatch.setattr(transport_mod, "check_health", _boom("check_health"))
    return attempts


def _quiet_logs() -> None:
    logging.disable(logging.CRITICAL)


_quiet_logs()


# --------------------------------------------------------------------------- Helfer


def _decode(payload: bytes):
    """Zerlegt einen evdev-Strom in SYN-Frames: Liste von Dicts mit Zustand am Frame-Ende."""
    assert len(payload) % _EV.size == 0
    state = {"x": None, "y": None, "pressure": 0, "touch": 0, "tool": 0, "distance": None}
    frames = []
    for off in range(0, len(payload), _EV.size):
        _s, _u, et, code, val = _EV.unpack_from(payload, off)
        if et == EV_ABS:
            if code == ABS_X:
                state["x"] = val
            elif code == ABS_Y:
                state["y"] = val
            elif code == ABS_PRESSURE:
                state["pressure"] = val
            elif code == ABS_DISTANCE:
                state["distance"] = val
        elif et == EV_KEY:
            if code == BTN_TOUCH:
                state["touch"] = val
            elif code == BTN_TOOL_PEN:
                state["tool"] = val
        elif et == EV_SYN:
            frames.append(dict(state))
    return frames


def _to_page(frame: dict) -> tuple[float, float]:
    return frame["x"] * PAGE_W / DIG_W, frame["y"] * PAGE_H / DIG_H


def _decoded_strokes(payload: bytes) -> list[list[tuple[float, float]]]:
    strokes: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] | None = None
    for fr in _decode(payload):
        if fr["touch"] and cur is None:
            cur = []
        if fr["touch"] and cur is not None:
            cur.append(_to_page(fr))
        if not fr["touch"] and cur is not None:
            strokes.append(cur)
            cur = None
    assert cur is None, "Strom endet mit gedrücktem Stift"
    return strokes


def _seg_dist(p, a, b) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _dist_to_polyline(p, poly) -> float:
    if len(poly) == 1:
        return math.hypot(p[0] - poly[0][0], p[1] - poly[0][1])
    return min(_seg_dist(p, poly[i], poly[i + 1]) for i in range(len(poly) - 1))


def _stream(strokes, pressure: int = 1850) -> bytes:
    codec = lia._load_evdev_codec()
    payload, _n = codec.build_evdev_stream(strokes, pressure=pressure)
    return payload


def _plan(gesture: str) -> list[dict]:
    from remarkable_atlas_mcp import server as srv

    res = srv.annotate_page_impl(str(_PAGE17), gesture, GESTURE_TARGETS[gesture], dry_run=True)
    assert res["fehlgeschlagen"] == [], res["fehlgeschlagen"]
    strokes = res["ergebnis"]["strokes"]
    assert strokes
    return strokes


def measure_gesture(gesture: str) -> dict:
    """Dekodiert den erzeugten Strom zurück; liefert maximale Abweichung in Seiten-Pixeln."""
    strokes = _plan(gesture)
    dec = _decoded_strokes(_stream(strokes))
    assert len(dec) == len(strokes)
    dev_dec_to_plan = 0.0  # jeder dekodierte Punkt liegt höchstens so weit vom geplanten Pfad
    dev_plan_to_dec = 0.0  # jeder geplante Punkt liegt höchstens so weit vom dekodierten Pfad
    for planned, got in zip(strokes, dec):
        ppoly = [(float(p[0]), float(p[1])) for p in planned["points"]]
        dev_dec_to_plan = max(dev_dec_to_plan, max(_dist_to_polyline(q, ppoly) for q in got))
        dev_plan_to_dec = max(dev_plan_to_dec, max(_dist_to_polyline(p, got) for p in ppoly))
    return {
        "gesture": gesture,
        "strokes": len(strokes),
        "max_dev_px": round(max(dev_dec_to_plan, dev_plan_to_dec), 3),
        "start_dev_px": round(
            max(math.hypot(g[0][0] - p["points"][0][0], g[0][1] - p["points"][0][1]) for g, p in zip(dec, strokes)),
            3,
        ),
    }


def _assert_stream_invariants(payload: bytes, expected_strokes: int) -> None:
    frames = _decode(payload)
    downs = ups = 0
    prev_touch = 0
    for fr in frames:
        if fr["touch"] and not prev_touch:
            downs += 1
        if prev_touch and not fr["touch"]:
            ups += 1
        prev_touch = fr["touch"]
        # gültiger Wertebereich des Digitizers
        assert 0 <= fr["x"] <= DIG_W and 0 <= fr["y"] <= DIG_H
        assert 0 <= fr["pressure"] <= PRESSURE_MAX
        assert fr["distance"] is None or 0 <= fr["distance"] <= 65535
        if fr["touch"]:
            assert fr["pressure"] > 0, "Stift unten ohne Druck"
            assert fr["tool"] == 1, "Stift unten ohne BTN_TOOL_PEN"
        else:
            assert fr["pressure"] == 0, "Druck ohne Touch (Verbindungsstrich)"
    assert downs == expected_strokes and ups == expected_strokes
    assert frames[0]["tool"] == 1 and frames[0]["touch"] == 0
    assert frames[-1]["tool"] == 0 and frames[-1]["touch"] == 0


def _line(x0, y0, x1, y1, n=8):
    return {"points": [[x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * i / (n - 1), 0.5] for i in range(n)]}


class _Spy:
    def __init__(self, result=None):
        self.calls = 0
        self.result = result

    def __call__(self, *a, **k):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


# --------------------------------------------------------------------------- Punkt 1: device / host


BAD_DEVICES = [
    "/etc/passwd",
    "/dev/sda",
    "/dev/input/event2; rm -rf /",
    "/dev/input/event2\n",
    "/dev/input/event2 of=/etc/shadow",
    "/dev/input/../../etc/passwd",
    "/dev/input/event",
    "/dev/input/mouse0",
    "event2",
    "",
]


@pytest.mark.parametrize("device", BAD_DEVICES)
@pytest.mark.parametrize("dry_run", [True, False])
def test_device_must_be_input_event_node(device, dry_run, _no_real_ssh):
    health, stream = _Spy({"ergebnis": {"reachable": True, "host": "remarkable-usb"}}), _Spy((True, 1.0, ""))
    out = lia.inject_strokes_live_impl(
        [_line(300, 300, 700, 300)],
        device=device,
        dry_run=dry_run,
        health_runner=health,
        stream_runner=stream,
    )
    assert out["methode"] == "rejected"
    assert any(f["methode"] == "device" for f in out["fehlgeschlagen"])
    assert out["ergebnis"]["injected"] is False
    assert health.calls == 0 and stream.calls == 0 and _no_real_ssh == []


@pytest.mark.parametrize("device", ["/dev/input/event0", "/dev/input/event2", "/dev/input/event15"])
def test_valid_event_devices_pass_dry_run(device):
    out = lia.inject_strokes_live_impl([_line(300, 300, 700, 300)], device=device, dry_run=True)
    assert out["methode"] == "evdev.dry_run"


BAD_HOSTS = ["-oProxyCommand=touch /tmp/pwn", "-J evil", "a b", "host;rm -rf /", "host\nx", "-", "--"]


@pytest.mark.parametrize("host", BAD_HOSTS)
def test_host_cannot_inject_ssh_options(host, _no_real_ssh):
    # ohne injizierten Runner: Echtpfad müsste ssh starten -> das Fixture bricht dann hart ab
    out = lia.inject_strokes_live_impl([_line(300, 300, 700, 300)], host=host, dry_run=False)
    assert out["methode"] == "rejected"
    assert any(f["methode"] == "host" for f in out["fehlgeschlagen"])
    assert _no_real_ssh == []


def test_hostile_host_from_health_is_rejected(_no_real_ssh):
    health = _Spy({"ergebnis": {"reachable": True, "host": "-oProxyCommand=x"}, "fehlgeschlagen": []})
    out = lia.inject_strokes_live_impl([_line(300, 300, 700, 300)], dry_run=False, health_runner=health)
    assert out["methode"] == "rejected"
    assert _no_real_ssh == []


# --------------------------------------------------------------------------- FakePopen


class FakeStdin:
    def __init__(self, *, fail_after: int | None = None, block_after: int | None = None):
        self.writes: list[bytes] = []
        self.fail_after = fail_after
        self.block_after = block_after
        self.unblock = threading.Event()
        self.closed = False

    def write(self, data: bytes) -> int:
        if self.block_after is not None and len(self.writes) >= self.block_after:
            self.unblock.wait(30)
            raise BrokenPipeError("ssh beendet")
        if self.fail_after is not None and len(self.writes) >= self.fail_after:
            raise BrokenPipeError("Broken pipe")
        self.writes.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeProc:
    def __init__(self, argv, **kw):
        self.argv = argv
        self.kw = kw
        self.stdin = kw.pop("_stdin")
        self.killed = False
        self.returncode: int | None = None
        self.exit_code = 0
        self.stderr_bytes = b""

    def communicate(self, timeout=None):
        self.returncode = -9 if self.killed else self.exit_code
        return b"", self.stderr_bytes

    def kill(self):
        self.killed = True
        self.stdin.unblock.set()

    def poll(self):
        return self.returncode


def _install_fake_popen(monkeypatch, stdin: FakeStdin, *, exit_code: int = 0) -> list[FakeProc]:
    made: list[FakeProc] = []

    def _popen(argv, **kw):
        assert argv[0] == "ssh", argv
        p = FakeProc(argv, _stdin=stdin, **kw)
        p.exit_code = exit_code
        made.append(p)
        return p

    monkeypatch.setattr(subprocess, "Popen", _popen)
    return made


def _reports_for(strokes) -> list[bytes]:
    codec = lia._load_evdev_codec()
    return codec.split_evdev_reports(_stream(strokes))


def _unpack(result):
    ok, ms, err, *rest = result
    return ok, ms, err, (rest[0] if rest else None)


STROKES = [_line(300, 300, 700, 300, 40)]


def test_ssh_argv_has_double_dash_before_host(monkeypatch):
    stdin = FakeStdin()
    made = _install_fake_popen(monkeypatch, stdin)
    reports = _reports_for(STROKES)
    res = lia._default_stream_evdev_paced("remarkable-usb", reports, "/dev/input/event2", 0.0, 5.0, 3.0)
    assert res[0] is True
    argv = made[0].argv
    i = argv.index("remarkable-usb")
    assert argv[i - 1] == "--"
    assert len(stdin.writes) == len(reports)
    assert b"".join(stdin.writes) == b"".join(reports)


# --------------------------------------------------------------------------- Punkt 2: Abbruch mitten im Strich


def test_broken_pipe_mid_stroke_reports_progress_and_pen_state(monkeypatch):
    stdin = FakeStdin(fail_after=12)
    _install_fake_popen(monkeypatch, stdin)
    reports = _reports_for(STROKES)
    ok, _ms, err, prog = _unpack(
        lia._default_stream_evdev_paced("remarkable-usb", reports, "/dev/input/event2", 0.0, 5.0, 3.0)
    )
    assert ok is False and err
    assert prog is not None
    assert prog["reports_sent"] == 12 and prog["reports_total"] == len(reports)
    # Pipe ist tot: ein Abheben kann nicht mehr ankommen -> ehrlich "possibly_down", nicht "released"
    assert prog["pen_state"] == "possibly_down"
    assert prog["pen_release_sent"] is False


def test_timeout_during_pacing_lifts_pen_before_exit(monkeypatch):
    stdin = FakeStdin()
    made = _install_fake_popen(monkeypatch, stdin)
    reports = _reports_for(STROKES)
    t0 = time.perf_counter()
    ok, _ms, err, prog = _unpack(
        lia._default_stream_evdev_paced("remarkable-usb", reports, "/dev/input/event2", 0.01, 0.2, 3.0)
    )
    assert time.perf_counter() - t0 < 2.0
    assert ok is False and "Timeout" in err
    assert prog["reports_sent"] < len(reports)
    # Alles, was an ssh ging, muss mit angehobenem Stift und verlassenem Digitizer enden.
    last = _decode(b"".join(stdin.writes))[-1]
    assert last["touch"] == 0 and last["tool"] == 0 and last["pressure"] == 0
    assert prog["pen_release_sent"] is True and prog["pen_state"] == "released"
    assert made[0].returncode is not None  # Prozess wurde eingesammelt


def test_hanging_ssh_does_not_block_past_timeout(monkeypatch):
    stdin = FakeStdin(block_after=8)
    made = _install_fake_popen(monkeypatch, stdin)
    reports = _reports_for(STROKES)
    t0 = time.perf_counter()
    ok, _ms, err, prog = _unpack(
        lia._default_stream_evdev_paced("remarkable-usb", reports, "/dev/input/event2", 0.0, 0.4, 3.0)
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0, f"blockiert {elapsed:.1f}s trotz timeout_s=0.4"
    assert ok is False and "Timeout" in err
    assert made[0].killed
    assert prog["reports_sent"] == 8
    assert prog["pen_state"] in {"possibly_down", "unknown"} and prog["pen_release_sent"] is False


def _inject(strokes, **kw):
    kw.setdefault("host", "remarkable-usb")
    kw.setdefault("dry_run", False)
    return lia.inject_strokes_live_impl(strokes, **kw)


def test_failure_report_contains_sent_counts_and_pen_state_from_runner():
    def runner(host, reports, device, pace, timeout, connect):
        return False, 5.0, "Broken pipe", {
            "reports_sent": 12,
            "reports_total": len(reports),
            "pen_release_sent": False,
            "pen_state": "possibly_down",
        }

    out = _inject(STROKES, stream_runner=runner)
    assert out["methode"] == "evdev_failed"
    erg = out["ergebnis"]
    assert erg["injected"] is False
    assert erg["reports_sent"] == 12 and erg["pen_state"] == "possibly_down"
    assert "12/" in out["fehlgeschlagen"][0]["grund"]


def test_three_tuple_runner_failure_is_honestly_unknown():
    out = _inject(STROKES, stream_runner=lambda *a: (False, 1.0, "kaputt"))
    erg = out["ergebnis"]
    assert out["methode"] == "evdev_failed"
    assert erg["reports_sent"] is None and erg["pen_state"] == "unknown"


def test_runner_exception_is_reported_not_raised():
    def runner(*a):
        raise RuntimeError("ssh weg")

    out = _inject(STROKES, stream_runner=runner)
    assert out["methode"] == "evdev_failed"
    assert out["ergebnis"]["pen_state"] == "unknown"
    assert "ssh weg" in out["fehlgeschlagen"][0]["grund"]


def test_three_tuple_success_still_works():
    out = _inject(STROKES, stream_runner=lambda *a: (True, 2.0, ""))
    assert out["methode"] == "evdev.live_inject"
    assert out["ergebnis"]["injected"] is True
    assert out["ergebnis"]["reports_sent"] == out["ergebnis"]["report_count"]


# --------------------------------------------------------------------------- Punkt 3: Timeout


def test_estimated_duration_longer_than_timeout_is_rejected_before_connecting(_no_real_ssh):
    stream = _Spy((True, 1.0, ""))
    out = _inject(STROKES, pace_s=0.5, timeout_s=1.0, stream_runner=stream)
    assert out["methode"] == "rejected"
    assert any(f["methode"] == "timeout" for f in out["fehlgeschlagen"])
    assert stream.calls == 0


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0.0, -1.0])
def test_timeout_must_be_finite_positive(bad):
    stream = _Spy((True, 1.0, ""))
    out = _inject(STROKES, timeout_s=bad, stream_runner=stream)
    assert out["methode"] == "rejected" and stream.calls == 0


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_pace_must_be_finite(bad):
    stream = _Spy((True, 1.0, ""))
    out = _inject(STROKES, pace_s=bad, stream_runner=stream)
    assert out["methode"] == "rejected" and stream.calls == 0


@pytest.mark.parametrize("pressure", [0, -5, PRESSURE_MAX + 1, 10**9])
def test_pressure_must_be_within_digitizer_range(pressure):
    stream = _Spy((True, 1.0, ""))
    out = _inject(STROKES, pressure=pressure, stream_runner=stream)
    assert out["methode"] == "rejected" and stream.calls == 0


# --------------------------------------------------------------------------- Punkt 4: Round-Trip


@pytest.mark.parametrize("gesture", list(GESTURE_TARGETS))
def test_roundtrip_gesture_matches_plan_within_one_pixel(gesture):
    m = measure_gesture(gesture)
    assert m["max_dev_px"] <= 1.0, m
    assert m["start_dev_px"] <= 1.0, m
    _assert_stream_invariants(_stream(_plan(gesture)), m["strokes"])


def test_two_strokes_have_no_connecting_line():
    a = _line(300, 300, 700, 300, 10)
    b = _line(900, 1500, 1300, 1500, 10)
    payload = _stream([a, b])
    _assert_stream_invariants(payload, 2)
    dec = _decoded_strokes(payload)
    assert len(dec) == 2
    # Strich 2 beginnt am Anfang von b, nicht am Ende von a
    assert math.hypot(dec[1][0][0] - 900, dec[1][0][1] - 1500) <= 1.0
    assert math.hypot(dec[0][-1][0] - 700, dec[0][-1][1] - 300) <= 1.0
    # Zwischen Abheben und Aufsetzen nie Druck oder Touch
    frames = _decode(payload)
    touch_idx = [i for i, f in enumerate(frames) if f["touch"]]
    gap_start = next(i for i in touch_idx if i + 1 < len(frames) and not frames[i + 1]["touch"]) + 1
    gap_end = touch_idx[-1]
    # erster Touch-Frame von Strich 2 = erster Touch-Index nach der Luecke
    gap_end = next(i for i in touch_idx if i > gap_start)
    assert gap_end - gap_start >= 2
    for f in frames[gap_start:gap_end]:
        assert f["pressure"] == 0 and f["touch"] == 0


def test_gesture_streams_through_inject_end_to_end_with_fake_runner():
    strokes = _plan("circle")
    seen = {}

    def runner(host, reports, device, pace, timeout, connect):
        seen["bytes"] = b"".join(reports)
        seen["device"] = device
        return True, 1.0, ""

    out = _inject(strokes, stream_runner=runner)
    assert out["methode"] == "evdev.live_inject"
    assert seen["device"] == "/dev/input/event2"
    assert seen["bytes"] == _stream(strokes)


# --- stilles Klemmen am Seitenrand (Codec klemmt auf 8..W-8 / 8..H-8 ohne Meldung)


def test_points_outside_page_are_rejected_not_silently_clamped(_no_real_ssh):
    stream = _Spy((True, 1.0, ""))
    out = _inject([_line(-250, 300, 700, 300)], stream_runner=stream)
    assert out["methode"] == "rejected"
    assert any(f["methode"] == "bounds" for f in out["fehlgeschlagen"])
    assert out["ergebnis"].get("out_of_bounds_points", 0) > 0
    assert stream.calls == 0


def test_overscan_page_plan_is_rejected():
    """Echte Daten: Plan auf der gescrollten Overscan-Seite liegt ausserhalb 0..1620 / 0..2160."""
    from remarkable_atlas_mcp import server as srv

    target = {"kind": "rect", "bbox": {"x0": -109.1, "y0": 1936.1, "x1": 286.0, "y1": 2041.9}}
    plan = srv.annotate_page_impl(str(_PAGE04), "underline", target, dry_run=True)
    strokes = plan["ergebnis"]["strokes"]
    assert strokes and min(p[0] for p in strokes[0]["points"]) < 0  # Vorbedingung des Belegs
    out = lia.inject_strokes_live_impl(strokes, dry_run=True)
    assert out["methode"] == "rejected"
    assert any(f["methode"] == "bounds" for f in out["fehlgeschlagen"])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "x", None])
def test_malformed_points_are_rejected_not_raised(bad):
    out = lia.inject_strokes_live_impl([{"points": [[300, 300, 0.5], [bad, 400, 0.5]]}], dry_run=True)
    assert out["methode"] == "rejected"


def test_skipped_single_point_strokes_are_reported():
    out = lia.inject_strokes_live_impl([_line(300, 300, 700, 300), {"points": [[400, 400, 0.5]]}], dry_run=True)
    erg = out["ergebnis"]
    assert erg["stroke_count"] == 2 and erg["strokes_skipped"] == 1 and erg["strokes_drawn"] == 1


# --------------------------------------------------------------------------- Punkt 5: Dry-Run


def test_dry_run_never_connects(_no_real_ssh):
    health, stream = _Spy(RuntimeError("health")), _Spy(RuntimeError("stream"))
    for host in (None, "remarkable-usb"):
        out = lia.inject_strokes_live_impl(
            STROKES, host=host, dry_run=True, health_runner=health, stream_runner=stream
        )
        assert out["methode"] == "evdev.dry_run"
        assert out["ergebnis"]["injected"] is False and out["ergebnis"]["dry_run"] is True
        json.dumps(out)
    # Default ist dry_run=True
    out = lia.inject_strokes_live_impl(STROKES, health_runner=health, stream_runner=stream)
    assert out["methode"] == "evdev.dry_run"
    assert health.calls == 0 and stream.calls == 0 and _no_real_ssh == []


def test_server_tool_default_is_dry_run():
    import inspect

    from remarkable_atlas_mcp import server as srv

    assert inspect.signature(srv.draw_live_evdev_impl).parameters["dry_run"].default is True
    assert inspect.signature(lia.inject_strokes_live_impl).parameters["dry_run"].default is True


def test_hint_names_actual_device_not_event2():
    out = _inject(STROKES, device="/dev/input/event7", stream_runner=lambda *a: (True, 1.0, ""))
    assert "/dev/input/event7" in out["ergebnis"]["hinweis"]
