"""Ablehnung von `live_inject` ohne evdev-Verdrahtung.

Der Dateiweg bleibt der einzige Schreibweg. Die Absage nennt Kalibrierung,
SHA-256-Konflikt, Farbe und Scroll, damit der Client nicht auf einen stillen
Geräte-Schreibweg schließt.
"""

from __future__ import annotations

from typing import Any


def reject_live_inject(
    *,
    dry_run: bool,
    tool: str,
    gesture: str | None = None,
    style: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Strukturierte Absage. Kein SSH, kein evdev, keine Kalibrierdatei."""
    del tool
    color = str((style or {}).get("color") or "black")
    failed: list[dict[str, str]] = [
        {
            "methode": "delivery",
            "grund": (
                "live_inject wird nicht unterstützt (kein evdev, nur delivery=file). "
                "atlas MCP implementiert keinen evdev-Weg."
            ),
        },
        {
            "methode": "calibration_gate",
            "grund": (
                "Live-Weg verlangt eine belegte Viewport-Kalibrierung "
                "(Vorläufer: PENECHO_LIVE_CALIBRATION / live_viewport.json); "
                "hier nicht angebunden."
            ),
        },
        {
            "methode": "sha_gate",
            "grund": (
                "Live-Weg verlangt einen SHA-256-Vergleich des Geräte-Snapshots "
                "gegen den Erkennungszeitpunkt. Gerätetransfer nur über "
                "push_page_safe mit SHA-256-Präfix-Gate."
            ),
        },
    ]
    if gesture in {"underline", "tick", "circle"} or color not in {"black", ""}:
        failed.append(
            {
                "methode": "color_gate",
                "grund": (
                    "evdev trägt nur eine Stiftfarbe und keine Agentenfarbe; "
                    f"Geste {gesture!r} / Farbe {color!r} nur mit delivery=file."
                ),
            },
        )
    failed.append(
        {
            "methode": "scroll_gate",
            "grund": (
                "evdev bildet Overscan/Scroll nicht ab "
                "(algebra_inject supports_scrolled_canvas=false). "
                "Sichtbare Seite nur über delivery=file."
            ),
        },
    )
    metrics = {
        "decision_reason": "live_inject_rejected",
        "fraction": None,
        "step_down": None,
        "pad_x": None,
        "pad_y": None,
        "min_clearance": None,
        "iou": None,
        "coverage": None,
        "alt_delivery": "file",
    }
    return {
        "fehlgeschlagen": failed,
        "metrics": metrics,
        "dry_run": dry_run,
    }
