"""Tests für remarkable_atlas_mcp.push_adapter."""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
_BUDGET = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/budget")
_UNDERLINE = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/underline")
_CANONICAL_HASH = (
    "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"
)

for entry in (_REPO, _MCP, _BUDGET):
    s = str(entry)
    if s not in sys.path:
        sys.path.append(s)

from budget.delta import apply_delta, digest, split  # noqa: E402
from budget.device import ConflictError, LocalTransport, push_delta  # noqa: E402

from remarkable_atlas_mcp import push_adapter as pa  # noqa: E402

FAKE_SYSTEMCTL = """#!/bin/sh
STATE="{state}"
LOG="{log}"
case "$1" in
  stop)  echo stopped > "$STATE"; echo "stop xochitl" >> "$LOG"; exit 0 ;;
  start) echo running > "$STATE"; echo "start xochitl" >> "$LOG"; exit 0 ;;
  is-active)
    echo "is-active xochitl" >> "$LOG"
    if [ "$(cat "$STATE" 2>/dev/null)" = "running" ]; then exit 0; fi
    exit 1
    ;;
esac
echo "$1" >> "$LOG"
exit 0
"""


class _FakeDevice:
    def __init__(self, page: bytes):
        self.root = Path(tempfile.mkdtemp(prefix="push-adapter-fake-"))
        self.state = self.root / "xochitl.state"
        self.log = self.root / "xochitl.log"
        self.page = self.root / "page.rm"
        self.backup = self.root / "backup.rm"
        self.state.write_text("running\n")
        self.log.write_text("")
        self.systemctl = self.root / "systemctl"
        self.systemctl.write_text(FAKE_SYSTEMCTL.format(state=self.state, log=self.log))
        self.systemctl.chmod(0o755)
        self.page.write_bytes(page)

    def read_page(self) -> bytes:
        return self.page.read_bytes()

    def write_page(self, data: bytes) -> None:
        self.page.write_bytes(data)

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def test_dry_run_computes_exact_hashes_and_tail(tmp_path: Path):
    base = b"\x00\x01original-page-bytes\x02"
    tail = b"\x03new-tail-bytes\x04"
    out = base + tail
    base_path = tmp_path / "base.rm"
    out_path = tmp_path / "out.rm"
    base_path.write_bytes(base)
    out_path.write_bytes(out)
    backup = str(tmp_path / "device-backup.rm")

    result = pa.push_page_safe_impl(
        base_path,
        out_path,
        "/fake/device/page.rm",
        dry_run=True,
        backup_path=backup,
    )

    assert result["methode"] == "budget.delta.dry_run"
    assert result["fehlgeschlagen"] == []
    er = result["ergebnis"]
    assert er["dry_run"] is True
    assert er["base_sha"] == digest(base)
    assert er["out_sha"] == digest(out)
    assert er["tail_bytes"] == len(tail)
    assert er["tail_sha"] == digest(tail)
    assert er["base_bytes"] == len(base)
    assert er["out_bytes"] == len(out)
    assert er["backup_path"] == backup
    assert er["device_page_path"] == "/fake/device/page.rm"
    assert er["maturity"] == "host_only"
    assert er["metrics"]["maturity"] == "host_only"
    assert er["metrics"]["ssh_real_device_verified"] is False
    assert er["metrics"]["xochitl_tail_display_verified"] is False
    assert er["metrics"]["digest_gate"]["prefix_identical"] is True
    assert er["metrics"]["digest_gate"]["tail_bytes"] == len(tail)


@pytest.mark.skipif(not _UNDERLINE.is_dir(), reason="underline repo missing")
def test_dry_run_append_strokes_prefix_delta(tmp_path: Path):
    if str(_UNDERLINE) not in sys.path:
        sys.path.append(str(_UNDERLINE))
    from underline_agent import write  # noqa: WPS433

    corpus_rm = _REPO / "corpus/pages/17_underline_real_x.rm"
    base_path = tmp_path / "base.rm"
    out_path = tmp_path / "out.rm"
    shutil.copy(corpus_rm, base_path)
    write.append_strokes(str(base_path), [], str(out_path))

    base = base_path.read_bytes()
    out = out_path.read_bytes()
    assert out.startswith(base)
    tail = split(base, out)

    result = pa.push_page_safe_impl(
        base_path,
        out_path,
        "/device/page.rm",
        dry_run=True,
    )
    er = result["ergebnis"]
    assert er["tail_bytes"] == len(tail)
    assert er["tail_sha"] == digest(tail)
    assert er["base_sha"] == digest(base)
    assert er["out_sha"] == digest(out)


def test_prefix_violation_rejected(tmp_path: Path):
    base_path = tmp_path / "base.rm"
    out_path = tmp_path / "out.rm"
    base_path.write_bytes(b"AAAA")
    out_path.write_bytes(b"BBBB")

    result = pa.push_page_safe_impl(
        base_path,
        out_path,
        "/device/page.rm",
        dry_run=True,
    )
    assert result["methode"] == "budget.delta.prefix_rejected"
    assert any(f["methode"] == "budget.delta.split" for f in result["fehlgeschlagen"])
    assert result["ergebnis"].get("rejected") is True


def test_local_transport_push_creates_backup_and_matches_out_sha(tmp_path: Path):
    base = b"\x00\x01device-base\x02"
    tail = b"\x03delta\x04"
    out = apply_delta(base, tail)
    device = _FakeDevice(base)
    try:
        transport = LocalTransport(device.root, systemctl=str(device.systemctl))
        base_path = tmp_path / "base.rm"
        out_path = tmp_path / "out.rm"
        base_path.write_bytes(base)
        out_path.write_bytes(out)
        backup = str(device.backup)

        result = pa.push_page_safe_impl(
            base_path,
            out_path,
            str(device.page),
            dry_run=False,
            backup_path=backup,
            transport_override=transport,
        )
        assert result["fehlgeschlagen"] == []
        assert result["ergebnis"]["device_sha"] == digest(out)
        assert device.read_page() == out
        assert device.backup.exists()
        assert device.backup.read_bytes() == base
        assert Path(result["ergebnis"]["backup_path"]).exists()
    finally:
        device.cleanup()


def test_conflict_when_device_page_changed(tmp_path: Path):
    base = b"stable-base-bytes"
    tail = b"-agent-tail"
    out = base + tail
    device = _FakeDevice(base)
    try:
        transport = LocalTransport(device.root, systemctl=str(device.systemctl))
        base_path = tmp_path / "base.rm"
        out_path = tmp_path / "out.rm"
        base_path.write_bytes(base)
        out_path.write_bytes(out)
        device.write_page(base + b"student-ink")

        result = pa.push_page_safe_impl(
            base_path,
            out_path,
            str(device.page),
            dry_run=False,
            backup_path=str(device.backup),
            transport_override=transport,
        )
        assert any(
            f["methode"] == "budget.device.ConflictError" for f in result["fehlgeschlagen"]
        )
        assert device.read_page() == base + b"student-ink"
        with pytest.raises(ConflictError):
            push_delta(
                transport,
                device.page,
                base,
                out,
                backup=device.backup,
            )
    finally:
        device.cleanup()


def test_unreachable_health_aborts_before_ssh(tmp_path: Path):
    base_path = tmp_path / "base.rm"
    out_path = tmp_path / "out.rm"
    base_path.write_bytes(b"base")
    out_path.write_bytes(b"basetail")

    def boom(*_args, **_kwargs):
        raise AssertionError("SSHTransport must not be constructed")

    health = {
        "ergebnis": {"transport": None, "host": None, "reachable": False},
        "methode": "none",
        "fehlgeschlagen": [{"methode": "usb", "grund": "mock unreachable"}],
    }
    with patch.object(pa.transport_mod, "check_health", return_value=health):
        with patch("budget.device.SSHTransport", side_effect=boom):
            result = pa.push_page_safe_impl(
                base_path,
                out_path,
                "/device/page.rm",
                dry_run=False,
            )
    assert result["ergebnis"]["reachable"] is False
    assert any(f["methode"] == "usb" for f in result["fehlgeschlagen"])


def test_canonical_model_hash_unchanged():
    digest_hex = hashlib.sha256((_REPO / "canonical_model.py").read_bytes()).hexdigest()
    assert digest_hex == _CANONICAL_HASH