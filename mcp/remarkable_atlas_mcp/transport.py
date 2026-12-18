"""Tablet-Erreichbarkeit per SSH-Alias (nur Probe, kein Schreiben aufs Gerät)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

TRANSPORT_CHAIN: list[tuple[str, str]] = [
    ("usb", "remarkable-usb"),
    ("wlan", "remarkable-wlan"),
    ("tailscale", "remarkable-ts"),
]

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


def check_health(
    timeout_s: float = 3.0,
    probe_runner: ProbeRunner | None = None,
) -> dict[str, Any]:
    """Prüft usb → wlan → tailscale; erste erreichbare Methode gewinnt."""
    probe = probe_runner or _default_ssh_probe
    fehlgeschlagen: list[dict[str, str]] = []

    for methode, host in TRANSPORT_CHAIN:
        ok, grund = probe(host, timeout_s)
        if ok:
            return {
                "ergebnis": {
                    "transport": methode,
                    "host": host,
                    "reachable": True,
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
        },
        "methode": "none",
        "fehlgeschlagen": fehlgeschlagen,
    }