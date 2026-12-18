---
name: remarkable-files
description: Tablet-Erreichbarkeit, Bibliothek via SamMorrowDrums/remarkable-mcp, Material-Upload über grüne 02_STUDIUM-Skripte und lokales rm-usb-ui — mit Sperrliste defekter Sync-Tools.
---

# remarkable-files

## 1. Health

MCP **`health`** (`remarkable-atlas`): `usb` → `wlan` → `tailscale`. Ohne `reachable: true` keine Upload-/Geräteaktion starten.

## 2. Bibliothek (Cloud)

**SamMorrowDrums/remarkable-mcp** — Dokumente/Ordner am Konto verwalten. Nur registrierte MCP-Tools dieses Servers verwenden. Nicht mit `push_page_safe` (Ink-Delta) verwechseln.

## 3. Material & PDFs aufs Tablet (grüne Skripte)

| Zweck | Skript |
|-------|--------|
| Übungsblatt/PDF push | `/Users/samuelfleig/Projects/02_STUDIUM/skills/uebungsblatt-erstellen/scripts/rm_push.py` |
| Lesematerial / Folienauszug | `/Users/samuelfleig/Projects/02_STUDIUM/skills/material-aufs-tablet/scripts/auf_tablet.py` |
| Folienreihe Serie | `/Users/samuelfleig/Projects/02_STUDIUM/skills/folienreihe-aufs-tablet/scripts/serie_aufs_tablet.py` |
| Umbenennen auf Tablet | `/Users/samuelfleig/Projects/02_STUDIUM/skills/folienreihe-aufs-tablet/scripts/rm_rename.py` |

Immer `--help` des Skripts lesen; Zielordner und Modulnummern aus Quellpfaden ableiten (siehe Skill `material-aufs-tablet`).

## 4. Lokales USB-Web-UI

USB-Modus am Gerät, dann:

```bash
python3 /Users/samuelfleig/Projects/01_WORK/Remarkable/rm-usb-ui/server.py
```

Browser-UI nur für erlaubte lokale Dateioperationen — nicht als Ersatz für `push_page_safe`-Ink-Gates.

## 5. Ink auf bestehende `.rm` (Atlas)

Gezielter Delta-Push nach lokaler Bearbeitung: **`push_page_safe`** (`dry_run=True` zuerst) — Details in `remarkable-write`.

## Explizit gesperrt

- **`studium_sync/sync.py`** und **`abgleich.py`** — nicht aufrufen, nicht reparieren im Agentenlauf.
- Parallele Tablet-Schreibzugriffe. (`SchlangebeißtinSchwanz` ist seit 18.12.2026 für `draw_live_evdev` in `remarkable-write` freigegeben.)

## Pull (optional)

`/Users/samuelfleig/Projects/02_STUDIUM/skills/uebungsblatt-erstellen/scripts/rm_pull.py` — siehe `remarkable-read`.