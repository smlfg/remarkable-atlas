"""Sicherer Datei-Push: Präfix-Delta-Prüfung und budget.device.push_delta."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BUDGET_ROOT = Path("/Users/samuelfleig/Projects/01_WORK/Remarkable/budget")

for entry in (_BUDGET_ROOT,):
    s = str(entry)
    if s not in sys.path:
        sys.path.append(s)

from budget.delta import PrefixMismatch, digest, split  # noqa: E402
from budget.device import (  # noqa: E402
    ConflictError,
    TransferError,
    VerifyError,
    push_delta,
)
from remarkable_atlas_mcp import transport as transport_mod  # noqa: E402


def _read_file(path: str | Path) -> tuple[bytes | None, dict[str, str] | None]:
    try:
        return Path(path).read_bytes(), None
    except OSError as exc:
        return None, {"methode": "local.read", "grund": str(exc)}


def _default_backup(out_bytes: bytes) -> str:
    out_sha = digest(out_bytes)
    return str(Path("/tmp") / f"budget-backup-{out_sha[:12]}.rm")


def _digest_gate_summary(
    base_bytes: bytes,
    out_bytes: bytes,
    *,
    prefix_identical: bool,
    tail_len: int,
) -> dict[str, Any]:
    return {
        "base_sha256": digest(base_bytes),
        "out_sha256": digest(out_bytes),
        "prefix_identical": bool(prefix_identical),
        "base_bytes": len(base_bytes),
        "out_bytes": len(out_bytes),
        "tail_bytes": tail_len if prefix_identical else 0,
    }


def _honesty_metrics(
    *,
    gate: dict[str, Any],
    health_reachable: bool | None = None,
    transport_name: str | None = None,
) -> dict[str, Any]:
    return {
        "maturity": "host_only",
        "ssh_real_device_verified": False,
        "xochitl_tail_display_verified": False,
        "health_reachable": health_reachable,
        "transport": transport_name,
        "digest_gate": gate,
    }


def push_page_safe_impl(
    local_base_rm: str | Path,
    local_out_rm: str | Path,
    device_page_path: str,
    *,
    host: str | None = None,
    dry_run: bool = True,
    backup_path: str | None = None,
    transport_override: Any | None = None,
    timeout_s: float = 3.0,
) -> dict[str, Any]:
    """Präfix-sicheren Delta-Push (oder Dry-Run) auf eine Geräteseite."""
    fehlgeschlagen: list[dict[str, str]] = []

    base_bytes, base_err = _read_file(local_base_rm)
    if base_err:
        fehlgeschlagen.append(base_err)
        return {
            "ergebnis": {"device_page_path": device_page_path, "dry_run": dry_run},
            "methode": "budget.delta.abort",
            "fehlgeschlagen": fehlgeschlagen,
        }

    out_bytes, out_err = _read_file(local_out_rm)
    if out_err:
        fehlgeschlagen.append(out_err)
        return {
            "ergebnis": {"device_page_path": device_page_path, "dry_run": dry_run},
            "methode": "budget.delta.abort",
            "fehlgeschlagen": fehlgeschlagen,
        }

    try:
        tail_bytes = split(base_bytes, out_bytes)
    except PrefixMismatch as exc:
        gate = _digest_gate_summary(
            base_bytes,
            out_bytes,
            prefix_identical=False,
            tail_len=0,
        )
        fehlgeschlagen.append({"methode": "budget.delta.split", "grund": str(exc)})
        return {
            "ergebnis": {
                "device_page_path": device_page_path,
                "dry_run": dry_run,
                "maturity": "host_only",
                "base_bytes": len(base_bytes),
                "out_bytes": len(out_bytes),
                "rejected": True,
                "metrics": _honesty_metrics(gate=gate),
            },
            "methode": "budget.delta.prefix_rejected",
            "fehlgeschlagen": fehlgeschlagen,
        }

    base_sha = digest(base_bytes)
    out_sha = digest(out_bytes)
    gate = _digest_gate_summary(
        base_bytes,
        out_bytes,
        prefix_identical=True,
        tail_len=len(tail_bytes),
    )
    resolved_backup = backup_path if backup_path is not None else _default_backup(out_bytes)

    if dry_run:
        return {
            "ergebnis": {
                "dry_run": True,
                "maturity": "host_only",
                "base_bytes": len(base_bytes),
                "out_bytes": len(out_bytes),
                "tail_bytes": len(tail_bytes),
                "tail_sha": digest(tail_bytes),
                "base_sha": base_sha,
                "out_sha": out_sha,
                "device_page_path": device_page_path,
                "backup_path": resolved_backup,
                "metrics": _honesty_metrics(gate=gate),
            },
            "methode": "budget.delta.dry_run",
            "fehlgeschlagen": fehlgeschlagen,
        }

    push_lock = os.environ.get("REMARKABLE_ATLAS_DISABLE_PUSH", "").strip().lower()
    if push_lock in {"1", "true", "yes"}:
        fehlgeschlagen.append(
            {
                "methode": "schreibsperre",
                "grund": (
                    "Schreibsperre aktiv (REMARKABLE_ATLAS_DISABLE_PUSH=1): "
                    "Live-Push deaktiviert, bis Schreiben ohne xochitl-Neustart läuft."
                ),
            },
        )
        return {
            "ergebnis": {
                "dry_run": False,
                "maturity": "host_only",
                "rejected": True,
                "device_page_path": device_page_path,
                "base_bytes": len(base_bytes),
                "out_bytes": len(out_bytes),
                "tail_bytes": len(tail_bytes),
                "base_sha": base_sha,
                "out_sha": out_sha,
                "metrics": _honesty_metrics(gate=gate),
            },
            "methode": "push_disabled",
            "fehlgeschlagen": fehlgeschlagen,
        }

    transport_obj = transport_override
    selected_host = host
    transport_methode = "override"
    health_reachable: bool | None = None
    transport_name: str | None = "override" if transport_override is not None else None

    if transport_obj is None:
        health = transport_mod.check_health(timeout_s=timeout_s)
        transport_methode = str(health.get("methode", "transport"))
        ergebnis = health.get("ergebnis") or {}
        health_reachable = bool(ergebnis.get("reachable"))
        transport_name = ergebnis.get("transport")
        if not health_reachable:
            fehlgeschlagen.extend(health.get("fehlgeschlagen") or [])
            return {
                "ergebnis": {
                    "device_page_path": device_page_path,
                    "dry_run": False,
                    "maturity": "host_only",
                    "reachable": False,
                    "host": None,
                    "metrics": _honesty_metrics(
                        gate=gate,
                        health_reachable=False,
                        transport_name=transport_name,
                    ),
                },
                "methode": transport_methode,
                "fehlgeschlagen": fehlgeschlagen,
            }
        selected_host = ergebnis.get("host") or host
        if not selected_host:
            fehlgeschlagen.append(
                {"methode": "transport.check_health", "grund": "kein host nach health-check"},
            )
            return {
                "ergebnis": {
                    "device_page_path": device_page_path,
                    "dry_run": False,
                    "maturity": "host_only",
                    "reachable": False,
                    "metrics": _honesty_metrics(
                        gate=gate,
                        health_reachable=health_reachable,
                        transport_name=transport_name,
                    ),
                },
                "methode": transport_methode,
                "fehlgeschlagen": fehlgeschlagen,
            }
        from budget.device import SSHTransport  # noqa: WPS433 — nur ohne override

        transport_obj = SSHTransport(str(selected_host))

    try:
        report = push_delta(
            transport_obj,
            device_page_path,
            base_bytes,
            out_bytes,
            backup=resolved_backup,
        )
    except ConflictError as exc:
        fehlgeschlagen.append({"methode": "budget.device.ConflictError", "grund": str(exc)})
        return {
            "ergebnis": {
                "device_page_path": device_page_path,
                "dry_run": False,
                "maturity": "host_only",
                "metrics": _honesty_metrics(
                    gate=gate,
                    health_reachable=health_reachable,
                    transport_name=transport_name,
                ),
            },
            "methode": "budget.device.push_delta",
            "fehlgeschlagen": fehlgeschlagen,
        }
    except VerifyError as exc:
        fehlgeschlagen.append({"methode": "budget.device.VerifyError", "grund": str(exc)})
        return {
            "ergebnis": {
                "device_page_path": device_page_path,
                "dry_run": False,
                "maturity": "host_only",
                "metrics": _honesty_metrics(
                    gate=gate,
                    health_reachable=health_reachable,
                    transport_name=transport_name,
                ),
            },
            "methode": "budget.device.push_delta",
            "fehlgeschlagen": fehlgeschlagen,
        }
    except TransferError as exc:
        fehlgeschlagen.append({"methode": "budget.device.TransferError", "grund": str(exc)})
        return {
            "ergebnis": {
                "device_page_path": device_page_path,
                "dry_run": False,
                "maturity": "host_only",
                "metrics": _honesty_metrics(
                    gate=gate,
                    health_reachable=health_reachable,
                    transport_name=transport_name,
                ),
            },
            "methode": "budget.device.push_delta",
            "fehlgeschlagen": fehlgeschlagen,
        }

    methode = (
        f"budget.device.push_delta({getattr(transport_obj, 'name', transport_methode)})"
    )
    return {
        "ergebnis": {
            "dry_run": False,
            "maturity": "host_only",
            "device_page_path": device_page_path,
            "host": selected_host,
            "metrics": _honesty_metrics(
                gate=gate,
                health_reachable=health_reachable,
                transport_name=transport_name,
            ),
            "base_bytes": report.base_bytes,
            "out_bytes": report.out_bytes,
            "tail_bytes": report.tail_bytes,
            "wire_bytes": report.wire_bytes,
            "round_trips": report.round_trips,
            "base_sha": report.base_sha,
            "out_sha": report.out_sha,
            "device_sha": report.device_sha,
            "backup_path": report.backup,
            "seconds": report.seconds,
            "notes": report.notes,
        },
        "methode": methode,
        "fehlgeschlagen": fehlgeschlagen,
    }