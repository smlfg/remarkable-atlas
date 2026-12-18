"""Tablet-Erreichbarkeit per SSH-Alias (nur Probe, kein Schreiben aufs Gerät)."""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TRANSPORT_CHAIN: list[tuple[str, str]] = [
    ("usb", "remarkable-usb"),
    ("wlan", "remarkable-wlan"),
    ("tailscale", "remarkable-ts"),
]

_MODULE_STARTED_AT = (
    datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
)

ProbeRunner = Callable[[str, float], tuple[bool, str]]


def _default_ssh_probe(host: str, timeout_s: float) -> tuple[bool, str]:
    connect_timeout = max(1, int(timeout_s))
    try:
        proc = subprocess.run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                f"ConnectTimeout={connect_timeout}",
                host,
                "echo",
                "ok",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s + 1.0,
        )
    except subprocess.TimeoutExpired:
        return False, "ssh timeout"
    except OSError as exc:
        return False, str(exc)

    if proc.returncode == 0 and (proc.stdout or "").strip() == "ok":
        return True, ""
    detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
    return False, detail[:500] if detail else "ssh failed"


def server_metadata(
    repo_root: Path | None = None,
    started_at: str | None = None,
) -> dict[str, Any]:
    """Laufzeit- und Git-Metadaten des MCP-Server-Prozesses."""
    root = repo_root if repo_root is not None else Path(__file__).resolve().parents[2]
    meta: dict[str, Any] = {
        "started_at": started_at or _MODULE_STARTED_AT,
        "pid": os.getpid(),
        "git_commit": "unknown",
        "git_dirty": None,
    }
    try:
        commit_proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if commit_proc.returncode == 0:
            meta["git_commit"] = (commit_proc.stdout or "").strip() or "unknown"
    except (subprocess.TimeoutExpired, OSError):
        pass
    try:
        status_proc = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if status_proc.returncode == 0:
            meta["git_dirty"] = bool((status_proc.stdout or "").strip())
    except (subprocess.TimeoutExpired, OSError):
        pass
    return meta


def check_health(
    timeout_s: float = 3.0,
    probe_runner: ProbeRunner | None = None,
    *,
    started_at: str | None = None,
    repo_root: Path | None = None,
    server: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Prüft usb → wlan → tailscale; erste erreichbare Methode gewinnt."""
    probe = probe_runner or _default_ssh_probe
    fehlgeschlagen: list[dict[str, str]] = []
    if server is None:
        server = server_metadata(repo_root=repo_root, started_at=started_at)

    for methode, host in TRANSPORT_CHAIN:
        ok, grund = probe(host, timeout_s)
        if ok:
            return {
                "ergebnis": {
                    "transport": methode,
                    "host": host,
                    "reachable": True,
                    "server": server,
                },
                "methode": methode,
                "fehlgeschlagen": fehlgeschlagen,
            }
        fehlgeschlagen.append(
            {"methode": methode, "grund": grund or "unreachable"},
        )

    return {
        "ergebnis": {
            "transport": None,
            "host": None,
            "reachable": False,
            "server": server,
        },
        "methode": "none",
        "fehlgeschlagen": fehlgeschlagen,
    }


@dataclass
class DeviceFetchResult:
    data: bytes
    sha256: str
    remote_size_bytes: int
    remote_mtime_epoch_s: float | None = None


def fetch_device_page_snapshot(
    device_page_path: str,
    *,
    host: str,
    timeout_s: float,
    fetcher: Callable[[str, str, float], DeviceFetchResult] | None = None,
) -> DeviceFetchResult:
    """Read-only Snapshot. Tests injizieren `fetcher`; der Default nutzt ssh cat."""
    if fetcher is not None:
        result = fetcher(device_page_path, host, timeout_s)
        if isinstance(result, DeviceFetchResult):
            return result
        data = bytes(result)
        return DeviceFetchResult(
            data=data,
            sha256=hashlib.sha256(data).hexdigest(),
            remote_size_bytes=len(data),
        )
    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={max(1, int(timeout_s))}",
            host,
            "cat",
            device_page_path,
        ],
        capture_output=True,
        timeout=timeout_s + 2.0,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(detail or f"ssh cat exit {proc.returncode}")
    data = proc.stdout
    if not data:
        raise RuntimeError("leerer Geräte-Snapshot")
    return DeviceFetchResult(
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        remote_size_bytes=len(data),
    )