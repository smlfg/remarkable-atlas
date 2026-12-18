---
name: remarkable-workflow
description: Router für reMarkable-Arbeit — zuerst health, dann Lesen, Schreiben, Dateien oder Erstellung; wählt remarkable-atlas MCP, SamMorrowDrums/remarkable-mcp oder grüne 02_STUDIUM-Skripte.
---

# remarkable-workflow

## Start (immer)

1. MCP **`health`** (`remarkable-atlas`) — Transport `usb` → `wlan` → `tailscale`.
2. Intent zuordnen (eine Kategorie). Bei Unsicherheit: kleinster sicherer Schritt (meist Lesen auf lokaler `.rm`-Kopie).

## Vier Oberkategorien

| Kategorie | Wann | Skill |
|-----------|------|--------|
| **Lesen** | Inhalt verstehen, OCR, Tutor-Vorbereitung | `remarkable-read` |
| **Schreiben** | Unterstreichen, Haken, Kreis, `pur`-Text auf **Kopie** | `remarkable-write` |
| **Dateiverwaltung** | Ordner, Bibliothek, Material/PDF aufs Tablet, USB-UI | `remarkable-files` |
| **Erstellung** | Arbeitsblätter, Lernseiten, Material-PDFs erzeugen | `remarkable-create` |

## Wer macht was?

### remarkable-atlas MCP (`mcp/remarkable_atlas_mcp`)

Tablet-Erreichbarkeit, **lokale** `.rm`-Bearbeitung und Delta-Push:

- `health`, `read_page`, `list_ocr_engines`, `render_crop`, `ocr_target`, `ocr_consensus`, `find_notebook_pages`
- `annotate_page`, `append_text`, `push_page_safe`, `draw_live_evdev`
- BP-01 (MCP-R17): `watch_pen_start`, `watch_pen_read`, `watch_pen_stop`

Nicht für große Bibliotheks-Syncs oder willkürliche Dokument-Erzeugung ohne Adapter.

### SamMorrowDrums/remarkable-mcp

Separater MCP-Server für **Cloud-/Bibliotheks-Operationen** am reMarkable-Konto (listen, ablegen, typische Dokument-Transfers). Nur Tools nutzen, die in der IDE für diesen Server registriert sind — nicht mit Atlas-Leseschreiben vermischen.

### Lokale `02_STUDIUM`-Skripte (grün, gepflegt)

Material, Folien, Übungsblatt-Push/Pull, Lernseiten — siehe `remarkable-files` und `remarkable-create`. Keine Duplikation der Skript-Logik im Chat; Skripte per absolutem Pfad aufrufen.

## BP-01 — Verzögertes Tablet-Speichern

Protokoll: `/Users/samuelfleig/Projects/01_WORK/Remarkable/atlas/BEKANNTE-PROBLEME.md`

1. **Vor** dem Beobachten handschriftlicher Änderungen auf dem Gerät: `watch_pen_start`.
2. Während Samuel schreibt: `watch_pen_read` (Live-Stift aus `/dev/input/event2`, ADR-010).
3. **Nach** dem Schreiben: `watch_pen_stop`.
4. Auf dem Dateiweg: `read_page` mit `device_page_path`, ggf. `wait_for_save_s`; `save_status="not_yet_saved"` und unverändert wirkender Hash **nicht** als „nichts geschrieben“ interpretieren.

Referenz Stiftstrom: `/Users/samuelfleig/Projects/01_WORK/Remarkable/CherryPicking/docs/adr/010-live-read-from-pen-stream.md`

## Harte Grenzen

- Kein `live_inject` als Default (`draw_live_evdev` immer erst `dry_run=True`, nur mit Freigabe); kein paralleles Schreiben aufs Tablet.
- Echter `push_page_safe` ohne Owner-Freigabe vermeiden; bei Tests `REMARKABLE_ATLAS_DISABLE_PUSH=1` setzen (BP-02).
- Kein `studium_sync/sync.py`, kein `abgleich.py`. (`SchlangebeißtinSchwanz` ist seit 18.12.2026 für `draw_live_evdev` freigegeben.)
- Lernfreigabe-Gate aus Plugin-`rules/AGENTS.md` vor produktiver Tutor-Mathe-Session.

## Nächster Skill

Nach Zuordnung den passenden Skill **vollständig** lesen und nur dort beschriebene Werkzeuge verwenden.