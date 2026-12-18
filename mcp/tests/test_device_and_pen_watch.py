"""Offline-Tests für device_adapter und pen_watch_adapter."""

from __future__ import annotations

import hashlib
import json
import queue
import struct
import sys
from pathlib import Path

import pytest

_MCP = Path(__file__).resolve().parents[1]
if str(_MCP) not in sys.path:
    sys.path.insert(0, str(_MCP))

from remarkable_atlas_mcp import device_adapter as da  # noqa: E402
from remarkable_atlas_mcp import pen_watch_adapter as pwa  # noqa: E402
from remarkable_atlas_mcp.device_adapter import (  # noqa: E402
    NOT_YET_SAVED_HINT,
    XOCHITL_DIR,
)

EVENT = struct.Struct("<qqHHi")
EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT = 0
BTN_TOUCH = 330
ABS_X, ABS_Y, ABS_PRESSURE = 0, 1, 24

NB_OK = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
NB_TRASH = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
NB_BRANCH = "cccccccc-cccc-cccc-cccc-cccccccccccc"
NB_BRANCHING = "dddddddd-dddd-dddd-dddd-dddddddddddd"
PAGE_A = "11111111-1111-1111-1111-111111111111"
PAGE_B = "22222222-2222-2222-2222-222222222222"
PAGE_TOMB = "33333333-3333-3333-3333-333333333333"


def _health_ok(_timeout_s: float = 3.0):
    return {
        "ergebnis": {"transport": "usb", "host": "remarkable-usb", "reachable": True},
        "methode": "usb",
        "fehlgeschlagen": [],
    }


def _meta(doc: str, *, name: str, deleted: bool = False, parent: str = "") -> dict:
    return {
        "type": "DocumentType",
        "visibleName": name,
        "deleted": deleted,
        "parent": parent,
        "fileType": "notebook",
    }


def _content_cpages() -> dict:
    return {
        "fileType": "notebook",
        "cPages": {
            "pages": [
                {"id": PAGE_A, "idx": {"value": "a"}},
                {"id": PAGE_TOMB, "idx": {}},
                {"id": PAGE_B, "idx": {"value": "b"}},
            ],
        },
    }


def _blob(doc: str, meta: dict, content: dict) -> str:
    base = f"{XOCHITL_DIR}/{doc}"
    return f"{base}.metadata\0{json.dumps(meta)}\0{json.dumps(content)}\0"


def _list_ssh_output() -> str:
    parts = [
        _blob(NB_OK, _meta(NB_OK, name="Algebra"), {"fileType": "notebook", "pages": [PAGE_A]}),
        _blob(
            NB_TRASH,
            _meta(NB_TRASH, name="TrashBook", parent="trash"),
            {"fileType": "notebook", "pages": []},
        ),
        _blob(
            NB_BRANCH,
            _meta(NB_BRANCH, name="Branch"),
            _content_cpages(),
        ),
        _blob(
            NB_BRANCHING,
            _meta(NB_BRANCHING, name="Branching"),
            {"fileType": "notebook", "pages": [PAGE_A]},
        ),
        _blob(
            "not-a-uuid",
            {"type": "DocumentType", "visibleName": "Bad"},
            {"fileType": "notebook", "pages": []},
        ),
    ]
    return "".join(parts)


def _ssh_list_runner(_host: str, cmd: str, _timeout: float):
    assert "printf" in cmd and XOCHITL_DIR in cmd
    return 0, _list_ssh_output(), ""


def test_list_notebooks_filters_and_pages():
    out = da.list_notebooks_impl(
        host="remarkable-usb",
        ssh_runner=_ssh_list_runner,
        health_runner=_health_ok,
    )
    assert out["fehlgeschlagen"] == []
    books = {b["name"]: b for b in out["ergebnis"]["notebooks"]}
    assert "TrashBook" not in books
    assert "Bad" not in books
    branch = books["Branch"]
    assert branch["page_count"] == 2
    uuids = [p["page_uuid"] for p in branch["pages"]]
    assert uuids == [PAGE_A, PAGE_B]
    assert PAGE_TOMB not in uuids


def test_find_exact_branch_and_ambiguity_and_missing():
    find = da.find_notebook_pages_impl(
        "Branch",
        host="remarkable-usb",
        ssh_runner=_ssh_list_runner,
        health_runner=_health_ok,
    )
    assert find["fehlgeschlagen"] == []
    er = find["ergebnis"]
    assert er["found"] is True
    assert er["ambiguous"] is False
    assert er["notebook"]["name"] == "Branch"
    assert er["device_page_path"] == f"{XOCHITL_DIR}/{NB_BRANCH}/{PAGE_A}.rm"

    amb = da.find_notebook_pages_impl(
        "Bran",
        host="remarkable-usb",
        ssh_runner=_ssh_list_runner,
        health_runner=_health_ok,
    )
    aer = amb["ergebnis"]
    assert aer["ambiguous"] is True
    assert aer["device_page_path"] is None
    assert len(aer["matches"]) >= 2
    assert any(f["methode"] == "ambiguity" for f in amb["fehlgeschlagen"])

    miss = da.find_notebook_pages_impl(
        "NichtDa",
        host="remarkable-usb",
        ssh_runner=_ssh_list_runner,
        health_runner=_health_ok,
    )
    assert miss["ergebnis"]["found"] is False
    assert miss["fehlgeschlagen"]


def test_fetch_initial_and_updated_and_not_yet_saved(tmp_path: Path):
    page_path = f"{XOCHITL_DIR}/{PAGE_A}.rm"
    content_v1 = b"rm-version-one"
    content_v2 = b"rm-version-two"
    sha1 = hashlib.sha256(content_v1).hexdigest()
    sha2 = hashlib.sha256(content_v2).hexdigest()
    blobs = {sha1: content_v1, sha2: content_v2}

    def scp_runner(_host: str, remote: str, local: str, _timeout: float):
        assert remote == page_path
        data = blobs[state["sha"]]
        Path(local).write_bytes(data)
        return 0, ""

    state = {"sha": sha1, "calls": 0}

    def ssh_meta(_host: str, cmd: str, _timeout: float):
        state["calls"] += 1
        return 0, f"{state['sha']}  {page_path}\n1700000000\n", ""

    initial = da.fetch_device_page_impl(
        page_path,
        str(tmp_path),
        host="remarkable-usb",
        ssh_runner=ssh_meta,
        scp_runner=scp_runner,
        health_runner=_health_ok,
    )
    assert initial["fehlgeschlagen"] == []
    assert initial["ergebnis"]["save_status"] == "initial"
    assert initial["ergebnis"]["sha256"] == sha1
    assert Path(initial["ergebnis"]["local_rm_path"]).read_bytes() == content_v1

    state["sha"] = sha2
    updated = da.fetch_device_page_impl(
        page_path,
        str(tmp_path),
        host="remarkable-usb",
        previous_sha256=sha1,
        ssh_runner=ssh_meta,
        scp_runner=scp_runner,
        health_runner=_health_ok,
    )
    assert updated["ergebnis"]["save_status"] == "updated"
    assert updated["ergebnis"]["sha256"] == sha2

    poll_state = {"sha": sha1, "n": 0}

    def ssh_poll(_host: str, _cmd: str, _timeout: float):
        poll_state["n"] += 1
        if poll_state["n"] >= 3:
            poll_state["sha"] = sha2
        return 0, f"{poll_state['sha']}  {page_path}\n1700000001\n", ""

    polled = da.fetch_device_page_impl(
        page_path,
        str(tmp_path),
        host="remarkable-usb",
        previous_sha256=sha1,
        wait_for_save_s=2.0,
        poll_interval_s=1.0,
        ssh_runner=ssh_poll,
        scp_runner=scp_runner,
        health_runner=_health_ok,
        sleep_fn=lambda _s: None,
    )
    assert polled["ergebnis"]["save_status"] == "updated"
    assert polled["ergebnis"]["polls"] >= 2

    def ssh_stale(_host: str, _cmd: str, _timeout: float):
        return 0, f"{sha1}  {page_path}\n1700000002\n", ""

    def scp_stale(_host: str, remote: str, local: str, _timeout: float):
        Path(local).write_bytes(content_v1)
        return 0, ""

    stale = da.fetch_device_page_impl(
        page_path,
        str(tmp_path),
        host="remarkable-usb",
        previous_sha256=sha1,
        wait_for_save_s=2.0,
        poll_interval_s=1.0,
        ssh_runner=ssh_stale,
        scp_runner=scp_stale,
        health_runner=_health_ok,
        sleep_fn=lambda _s: None,
    )
    assert stale["ergebnis"]["save_status"] == "not_yet_saved"
    assert stale["ergebnis"]["hinweis"] == NOT_YET_SAVED_HINT


def test_fetch_rejects_path_traversal():
    bad = da.fetch_device_page_impl(
        f"{XOCHITL_DIR}/../etc/passwd.rm",
        "/tmp/cache",
        host="remarkable-usb",
        health_runner=_health_ok,
    )
    assert any(f["methode"] == "device_page_path" for f in bad["fehlgeschlagen"])


def _pack(sec: int, usec: int, etype: int, code: int, value: int) -> bytes:
    return EVENT.pack(sec, usec, etype, code, value)


def _synthetic_stroke_chunk() -> bytes:
    """Ein mittiger Strich im Digitalisierer-Raum (kein Rand-Tap)."""
    x0, y0 = 5500, 7600
    parts: list[bytes] = []
    t = 1_000_000
    parts.append(_pack(t, 0, EV_KEY, BTN_TOUCH, 1))
    for i, (x, y) in enumerate([(x0, y0), (x0 + 400, y0 + 200), (x0 + 800, y0 + 400)]):
        parts.append(_pack(t + i, 0, EV_ABS, ABS_X, x))
        parts.append(_pack(t + i, 0, EV_ABS, ABS_Y, y))
        parts.append(_pack(t + i, 0, EV_ABS, ABS_PRESSURE, 2000))
        parts.append(_pack(t + i, 0, EV_SYN, SYN_REPORT, 0))
    parts.append(_pack(t + 10, 0, EV_KEY, BTN_TOUCH, 0))
    parts.append(_pack(t + 10, 0, EV_SYN, SYN_REPORT, 0))
    return b"".join(parts)


class _FakePenStream:
    def __init__(self, chunks: list[bytes]) -> None:
        self._q: queue.Queue[bytes | None] = queue.Queue()
        for chunk in chunks:
            self._q.put(chunk)
        self.closed = False

    def poll(self, timeout: float = 0.1) -> bytes | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _reset_pen_session():
    with pwa._SESSION_LOCK:
        if pwa._ACTIVE_SESSION is not None:
            pwa._close_session(pwa._ACTIVE_SESSION)
            pwa._ACTIVE_SESSION = None
    yield
    with pwa._SESSION_LOCK:
        if pwa._ACTIVE_SESSION is not None:
            pwa._close_session(pwa._ACTIVE_SESSION)
            pwa._ACTIVE_SESSION = None


def test_pen_watch_synthetic_start_read_stop(tmp_path: Path):
    chunk = _synthetic_stroke_chunk()

    def stream_factory(_host: str, _device: str):
        return _FakePenStream([chunk])

    start = pwa.watch_pen_start_impl(
        host="remarkable-usb",
        health_runner=_health_ok,
        stream_factory=stream_factory,
    )
    assert start["fehlgeschlagen"] == []
    assert start["ergebnis"]["active"] is True
    assert "ADR-010" in (start["ergebnis"]["hinweis"] or "")

    png_path = tmp_path / "stroke.png"
    read1 = pwa.watch_pen_read_impl(
        png_out_path=str(png_path),
        only_new=True,
        drain_timeout_s=0.2,
    )
    r1 = read1["result"]["ergebnis"]
    assert read1["result"]["fehlgeschlagen"] == []
    assert r1["new_stroke_count"] == 1
    assert r1["has_image"] is True
    assert read1["png_bytes"] is not None
    assert read1["png_bytes"][:8] == b"\x89PNG\r\n\x1a\n"
    assert png_path.is_file()

    read2 = pwa.watch_pen_read_impl(only_new=True, drain_timeout_s=0.05)
    r2 = read2["result"]["ergebnis"]
    assert r2["new_stroke_count"] == 0
    assert r2["has_image"] is False

    stop = pwa.watch_pen_stop_impl()
    assert stop["fehlgeschlagen"] == []
    assert stop["ergebnis"]["stroke_count"] >= 1
    assert stop["ergebnis"]["active"] is False