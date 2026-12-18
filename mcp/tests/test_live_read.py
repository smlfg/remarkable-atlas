"""Zuverlässigkeits-Tests für den Live-Lese-Weg (watch_pen_start/read/stop, BP-01).

Alles offline: entweder mit einem Fake-Stream oder mit einem Fake-`ssh` im PATH.
Kein Test spricht mit dem echten Tablet.
"""

from __future__ import annotations

import os
import queue
import shlex
import stat
import struct
import subprocess
import threading
import time
from pathlib import Path

import pytest

from remarkable_atlas_mcp import pen_watch_adapter as pwa

EVENT = struct.Struct("<qqHHi")
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT = 0
BTN_TOUCH = 330
ABS_X, ABS_Y, ABS_PRESSURE = 0, 1, 24


# ---------------------------------------------------------------- Hilfsfunktionen


def _pack(etype: int, code: int, value: int, t: int = 1_000_000) -> bytes:
    return EVENT.pack(t, 0, etype, code, value)


def _stroke_down(x0: int = 5500, y0: int = 7600) -> bytes:
    """Stift setzt auf und zieht, hebt aber noch NICHT ab."""
    parts = [_pack(EV_KEY, BTN_TOUCH, 1)]
    for dx, dy in [(0, 0), (400, 200), (800, 400)]:
        parts += [
            _pack(EV_ABS, ABS_X, x0 + dx),
            _pack(EV_ABS, ABS_Y, y0 + dy),
            _pack(EV_ABS, ABS_PRESSURE, 2000),
            _pack(EV_SYN, SYN_REPORT, 0),
        ]
    return b"".join(parts)


def _stroke_up() -> bytes:
    return _pack(EV_KEY, BTN_TOUCH, 0) + _pack(EV_SYN, SYN_REPORT, 0)


def _full_stroke(x0: int = 5500, y0: int = 7600) -> bytes:
    return _stroke_down(x0, y0) + _stroke_up()


class _FakeStream:
    """Stream mit festen Chunks; optionale Sentinels (z. B. RECONNECT)."""

    def __init__(self, chunks: list) -> None:
        self._q: queue.Queue = queue.Queue()
        for chunk in chunks:
            self._q.put(chunk)
        self.closed = False

    def push(self, chunk) -> None:
        self._q.put(chunk)

    def poll(self, timeout: float = 0.1):
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.closed = True


def _start_fake(stream: _FakeStream) -> dict:
    return pwa.watch_pen_start_impl(
        host="remarkable-usb",
        stream_factory=lambda _h, _d: stream,
    )


def _wait_until(cond, timeout: float = 5.0, step: float = 0.02) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture(autouse=True)
def _reset_session():
    def _reset() -> None:
        with pwa._SESSION_LOCK:
            if pwa._ACTIVE_SESSION is not None:
                pwa._close_session(pwa._ACTIVE_SESSION)
                pwa._ACTIVE_SESSION = None

    _reset()
    yield
    _reset()


@pytest.fixture
def fake_ssh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Legt ein Fake-`ssh` an erster Stelle in den PATH. Modus per FAKE_SSH_MODE."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    pidfile = tmp_path / "ssh.pids"
    counter = tmp_path / "ssh.count"
    stroke = tmp_path / "stroke.bin"
    stroke.write_bytes(_full_stroke())
    script = bindir / "ssh"
    script.write_text(
        "#!/bin/sh\n"
        'echo $$ >> "$FAKE_PIDFILE"\n'
        'n=$(cat "$FAKE_COUNTER" 2>/dev/null || echo 0)\n'
        'echo $((n + 1)) > "$FAKE_COUNTER"\n'
        'case "$FAKE_SSH_MODE" in\n'
        "  fail)\n"
        '    echo "ssh: Could not resolve hostname nowhere.invalid" >&2; exit 255;;\n'
        "  ok)\n"
        "    printf 'ATLAS-READY\\n'; cat \"$FAKE_STROKE\"; exec sleep 30;;\n"
        "  die_after_first)\n"
        '    if [ "$n" -ge 1 ]; then echo "Connection refused" >&2; exit 255; fi\n'
        "    printf 'ATLAS-READY\\n'; sleep 0.3\n"
        '    echo "Connection reset by peer" >&2; exit 255;;\n'
        "esac\n",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_PIDFILE", str(pidfile))
    monkeypatch.setenv("FAKE_COUNTER", str(counter))
    monkeypatch.setenv("FAKE_STROKE", str(stroke))

    class _Ctl:
        def mode(self, value: str) -> None:
            monkeypatch.setenv("FAKE_SSH_MODE", value)

        def pids(self) -> list[int]:
            if not pidfile.exists():
                return []
            return [int(x) for x in pidfile.read_text().split()]

        def starts(self) -> int:
            return int(counter.read_text()) if counter.exists() else 0

    return _Ctl()


# ------------------------------------------------- Prüfpunkt 1: toter Strom ehrlich


def test_start_with_unreachable_host_is_not_active(fake_ssh):
    fake_ssh.mode("fail")
    out = pwa.watch_pen_start_impl(host="nowhere.invalid", connect_timeout_s=3.0)
    assert out["ergebnis"]["active"] is False
    assert out["ergebnis"]["watch_id"] is None
    assert out["fehlgeschlagen"], "Fehlschlag muss in fehlgeschlagen stehen"
    assert "Could not resolve hostname" in out["fehlgeschlagen"][0]["grund"]
    assert pwa._ACTIVE_SESSION is None


def test_read_after_connection_drop_reports_dead_stream(fake_ssh):
    fake_ssh.mode("die_after_first")
    start = pwa.watch_pen_start_impl(host="remarkable-usb", connect_timeout_s=3.0)
    assert start["ergebnis"]["active"] is True

    stream = pwa._ACTIVE_SESSION.stream
    assert _wait_until(lambda: not stream.status()["connected"], timeout=3.0)

    read = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]
    assert read["ergebnis"]["active"] is False
    assert read["fehlgeschlagen"], "toter Strom darf nicht als 'aktiv, 0 Striche' gelten"
    assert "Connection reset by peer" in read["fehlgeschlagen"][0]["grund"]
    pwa.watch_pen_stop_impl()


# ------------------------------------- Prüfpunkt 2: Striche gehen nicht verloren


def test_stop_counts_events_still_buffered():
    stream = _FakeStream([_full_stroke()])
    _start_fake(stream)
    stop = pwa.watch_pen_stop_impl()["ergebnis"]  # kein read dazwischen
    assert stop["stroke_count"] == 1
    assert stop["events"] > 0
    assert stream.closed is True


def test_read_drains_whole_backlog_even_with_zero_timeout():
    stream = _FakeStream([_full_stroke(5000 + 300 * i) for i in range(3)])
    _start_fake(stream)
    read = pwa.watch_pen_read_impl(drain_timeout_s=0.0)["result"]["ergebnis"]
    assert read["new_stroke_count"] == 3


def test_stroke_in_progress_is_reported_and_arrives_complete_later():
    stream = _FakeStream([_stroke_down()])
    _start_fake(stream)
    r1 = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]["ergebnis"]
    assert r1["new_stroke_count"] == 0
    assert r1["pen_down"] is True  # Strich läuft noch, wird nicht verschwiegen

    stream.push(_stroke_up())
    r2 = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]["ergebnis"]
    assert r2["new_stroke_count"] == 1
    assert r2["pen_down"] is False
    r3 = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]["ergebnis"]
    assert r3["new_stroke_count"] == 0


def test_stop_reports_unfinished_stroke():
    stream = _FakeStream([_stroke_down()])
    _start_fake(stream)
    stop = pwa.watch_pen_stop_impl()["ergebnis"]
    assert stop["stroke_count"] == 0
    assert stop["unfinished_stroke_points"] == 3


def test_reconnect_resyncs_partial_event():
    """Abgerissene Verbindung mitten im Event darf den Parser nicht dauerhaft verschieben."""
    stream = _FakeStream([_full_stroke()[:10], pwa.RECONNECT, _full_stroke(6000, 8000)])
    _start_fake(stream)
    read = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]["ergebnis"]
    assert read["new_stroke_count"] == 1
    assert read["dropped"] >= 1  # ehrlich: es gab einen Bruch


# ------------------------------------------------ Prüfpunkt 3: only_new exakt einmal


def test_each_stroke_exactly_once_and_only_new_false_resets_nothing():
    stream = _FakeStream([_full_stroke(5000)])
    _start_fake(stream)
    r1 = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]["ergebnis"]
    assert (r1["stroke_count"], r1["new_stroke_count"]) == (1, 1)

    stream.push(_full_stroke(6000))
    r2 = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]["ergebnis"]
    assert (r2["stroke_count"], r2["new_stroke_count"]) == (2, 1)

    # only_new=False liefert alles und zählt als "gesehen"
    r3 = pwa.watch_pen_read_impl(only_new=False, drain_timeout_s=0.05)["result"]["ergebnis"]
    assert (r3["stroke_count"], r3["new_stroke_count"]) == (2, 2)

    stream.push(_full_stroke(7000))
    r4 = pwa.watch_pen_read_impl(drain_timeout_s=0.05)["result"]["ergebnis"]
    assert (r4["stroke_count"], r4["new_stroke_count"]) == (3, 1)


# ------------------------------------ Prüfpunkt 4: keine übrig gebliebenen Prozesse


def test_stop_leaves_no_local_ssh_process(fake_ssh):
    fake_ssh.mode("ok")
    start = pwa.watch_pen_start_impl(host="remarkable-usb", connect_timeout_s=3.0)
    assert start["ergebnis"]["active"] is True
    (pid,) = fake_ssh.pids()
    assert _pid_alive(pid)

    read = pwa.watch_pen_read_impl(drain_timeout_s=0.5)["result"]["ergebnis"]
    assert read["new_stroke_count"] == 1  # Marker wird abgestreift, Strich kommt an
    pwa.watch_pen_stop_impl()
    assert _wait_until(lambda: not _pid_alive(pid), timeout=3.0)


def test_double_start_closes_first_stream(fake_ssh):
    fake_ssh.mode("ok")
    pwa.watch_pen_start_impl(host="remarkable-usb", connect_timeout_s=3.0)
    (first,) = fake_ssh.pids()
    pwa.watch_pen_start_impl(host="remarkable-usb", connect_timeout_s=3.0)
    assert _wait_until(lambda: not _pid_alive(first), timeout=3.0)
    second = [p for p in fake_ssh.pids() if p != first]
    assert second and _pid_alive(second[-1])
    pwa.watch_pen_stop_impl()
    assert _wait_until(lambda: not _pid_alive(second[-1]), timeout=3.0)


def test_stop_without_start_is_clean():
    out = pwa.watch_pen_stop_impl()
    assert out["ergebnis"]["active"] is False
    assert out["fehlgeschlagen"]


def test_exit_hook_closes_stream():
    stream = _FakeStream([])
    _start_fake(stream)
    pwa._cleanup_on_exit()
    assert stream.closed is True
    assert pwa._ACTIVE_SESSION is None


def test_ssh_child_does_not_inherit_parent_stdin(fake_ssh, monkeypatch):
    """Sonst könnte ssh den stdio-Kanal des MCP-Servers (JSON-RPC) leer lesen."""
    fake_ssh.mode("ok")
    seen: list[dict] = []
    real_popen = subprocess.Popen

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    pwa.watch_pen_start_impl(host="remarkable-usb", connect_timeout_s=3.0)
    pwa.watch_pen_stop_impl()
    assert seen and seen[0].get("stdin") == subprocess.PIPE


# --------- Prüfpunkt 4b: Remote-`cat` auf dem Tablet stirbt, wenn die Verbindung fällt


def _spawn_remote(command: str, fifo: Path) -> subprocess.Popen:
    return subprocess.Popen(
        ["sh", "-c", command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def _make_blocking_fifo(tmp_path: Path):
    fifo = tmp_path / "event2"
    os.mkfifo(fifo)
    # Schreiber offen halten, sonst liefert cat sofort EOF; gelesen wird nichts (wie ein stiller Stift).
    keeper = os.open(fifo, os.O_RDWR)
    return fifo, keeper


def test_plain_cat_survives_connection_loss(tmp_path: Path):
    """Belegt das Ursprungsproblem: ohne Watchdog bleibt `cat` hängen."""
    fifo, keeper = _make_blocking_fifo(tmp_path)
    proc = _spawn_remote("exec cat " + shlex.quote(str(fifo)), fifo)
    try:
        time.sleep(0.3)
        proc.stdin.close()
        time.sleep(0.8)
        assert proc.poll() is None  # läuft weiter: Leck
    finally:
        proc.kill()
        proc.wait()
        os.close(keeper)


def test_remote_command_kills_cat_when_stdin_closes(tmp_path: Path):
    fifo, keeper = _make_blocking_fifo(tmp_path)
    cmd = pwa._remote_command(str(fifo))
    proc = _spawn_remote(cmd, fifo)
    try:
        assert proc.stdout.read(len(pwa.READY_MARKER)) == pwa.READY_MARKER
        assert proc.poll() is None
        proc.stdin.close()  # lokale Seite weg, wie bei beendetem ssh
        assert _wait_until(lambda: proc.poll() is not None, timeout=3.0)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        os.close(keeper)


def test_remote_command_only_reads(tmp_path: Path):
    """Prüfpunkt 6: Der Remote-Befehl enthält nur cat/echo/kill, keine Schreib-Umleitung aufs Gerät."""
    cmd = pwa._remote_command("/dev/input/event2")
    assert "cat /dev/input/event2" in cmd
    assert ">/dev/input" not in cmd and "> /dev/input" not in cmd
    for forbidden in ("rm ", "systemctl", "reboot", "dd ", "tee ", "xochitl"):
        assert forbidden not in cmd


# ------------------------------- Prüfpunkt 5: host/device sicher im Kommando


@pytest.mark.parametrize(
    "device",
    ["/etc/shadow", "/dev/input/event2; reboot", "/dev/input/event2 && id", "$(id)", ""],
)
def test_unsafe_device_is_rejected_before_any_connection(device):
    calls: list = []
    out = pwa.watch_pen_start_impl(
        host="remarkable-usb",
        device=device,
        stream_factory=lambda h, d: calls.append((h, d)),
    )
    assert out["ergebnis"]["active"] is False
    assert out["fehlgeschlagen"]
    assert calls == []


@pytest.mark.parametrize(
    "host",
    ["-oProxyCommand=touch /tmp/pwned", "-F/etc/passwd", "host name", "a;b", ""],
)
def test_unsafe_host_is_rejected_before_any_connection(host):
    calls: list = []
    out = pwa.watch_pen_start_impl(
        host=host,
        stream_factory=lambda h, d: calls.append((h, d)),
    )
    assert out["ergebnis"]["active"] is False
    assert out["fehlgeschlagen"]
    assert calls == []


def test_ssh_argv_ends_options_before_host():
    argv = pwa._ssh_argv("remarkable-usb", "echo hi")
    assert argv[0] == "ssh"
    assert argv[-2:] == ["remarkable-usb", "echo hi"]
    assert argv[-3] == "--"
    assert "BatchMode=yes" in argv


# ---------------------------------------------------------------- Pausenerkennung


def _later(delay: float, fn) -> threading.Timer:
    timer = threading.Timer(delay, fn)
    timer.daemon = True
    timer.start()
    return timer


def _read(**kw) -> dict:
    return pwa.watch_pen_read_impl(**kw)["result"]["ergebnis"]


def test_pause_collects_whole_chunk_without_keyword():
    stream = _FakeStream([_full_stroke()])
    _start_fake(stream)
    _later(0.15, lambda: stream.push(_full_stroke(6500, 8000)))
    _later(0.35, lambda: stream.push(_full_stroke(7500, 8400)))
    t0 = time.monotonic()
    out = _read(wait_for_pause_s=0.5, max_wait_s=5)
    assert (out["chunk_complete"], out["end_reason"]) == (True, "pause")
    assert out["new_stroke_count"] == 3 and out["has_image"]
    assert 0.8 <= time.monotonic() - t0 < 3


def test_pen_resting_on_paper_is_not_a_pause():
    stream = _FakeStream([_stroke_down()])
    _start_fake(stream)
    _later(0.6, lambda: stream.push(_stroke_up()))
    t0 = time.monotonic()
    out = _read(wait_for_pause_s=0.2, max_wait_s=5)
    assert time.monotonic() - t0 >= 0.75
    assert out["end_reason"] == "pause" and out["new_stroke_count"] == 1


def test_max_wait_keeps_open_chunk_for_next_read():
    stream = _FakeStream([_full_stroke(), _stroke_down(6500, 8000)])
    _start_fake(stream)
    first = _read(wait_for_pause_s=0.2, max_wait_s=0.4)
    assert (first["chunk_complete"], first["end_reason"]) == (False, "max_wait")
    assert first["new_stroke_count"] == 0 and first["pending_stroke_count"] == 1
    assert first["pen_down"] is True and not first["has_image"]
    stream.push(_stroke_up())
    second = _read(wait_for_pause_s=0.2, max_wait_s=5)
    assert second["chunk_complete"] and second["new_stroke_count"] == 2
    third = _read(wait_for_pause_s=0.1, max_wait_s=0.3)
    assert third["end_reason"] == "max_wait" and third["pending_stroke_count"] == 0


def test_stop_interrupts_waiting_read():
    _start_fake(_FakeStream([]))
    _later(0.2, pwa.watch_pen_stop_impl)
    t0 = time.monotonic()
    res = pwa.watch_pen_read_impl(wait_for_pause_s=0.2, max_wait_s=10)["result"]
    assert time.monotonic() - t0 < 2
    assert res["ergebnis"]["active"] is False and res["fehlgeschlagen"]


def test_lost_connection_ends_waiting(monkeypatch):
    monkeypatch.setattr(pwa, "_DISCONNECT_GRACE_S", 0.2)
    stream = _FakeStream([_full_stroke()])
    stream.status = lambda: {"connected": True, "restarts": 0, "last_error": None, "closed": False}
    _start_fake(stream)
    stream.status = lambda: {"connected": False, "restarts": 1, "last_error": "weg", "closed": False}
    t0 = time.monotonic()
    res = pwa.watch_pen_read_impl(wait_for_pause_s=3, max_wait_s=10)["result"]
    assert time.monotonic() - t0 < 2
    out = res["ergebnis"]
    assert (out["end_reason"], out["chunk_complete"], out["new_stroke_count"]) == ("disconnected", False, 1)
    assert res["fehlgeschlagen"]


def test_toolbar_taps_alone_are_not_a_chunk(monkeypatch):
    _start_fake(_FakeStream([_full_stroke()]))
    monkeypatch.setattr(pwa, "filter_ui_strokes", lambda strokes: ([], len(strokes)))
    out = _read(wait_for_pause_s=0.1, max_wait_s=0.4)
    assert out["end_reason"] == "max_wait" and out["chunk_complete"] is False


def test_zero_pause_is_immediate_snapshot_and_bad_numbers_do_not_hang():
    _start_fake(_FakeStream([_stroke_down()]))
    t0 = time.monotonic()
    assert _read(wait_for_pause_s=0)["end_reason"] == "snapshot"
    assert _read(wait_for_pause_s=float("nan"))["end_reason"] == "snapshot"
    assert _read(wait_for_pause_s=0.1, max_wait_s=float("inf"))["end_reason"] == "max_wait"
    assert time.monotonic() - t0 < 2


def test_tool_waits_for_pause_by_default():
    import asyncio

    from remarkable_atlas_mcp import server

    tool = next(t for t in asyncio.run(server.server.list_tools()) if t.name == "watch_pen_read")
    props = tool.input_schema["properties"]
    assert props["wait_for_pause_s"]["default"] == 3.0 and props["max_wait_s"]["default"] == 60.0
