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

- `health`, `read_page`, `list_ocr_engines`, `render_crop`, `ocr_target`, `ocr_consensus`
- `annotate_page`, `append_text`, `push_page_safe`

Nicht für große Bibliotheks-Syncs oder willkürliche Dokument-Erzeugung ohne Adapter.

### SamMorrowDrums/remarkable-mcp

Separater MCP-Server für **Cloud-/Bibliotheks-Operationen** am reMarkable-Konto (listen, ablegen, typische Dokument-Transfers). Nur Tools nutzen, die in der IDE für diesen Server registriert sind — nicht mit Atlas-Leseschreiben vermischen.

### Lokale `02_STUDIUM`-Skripte (grün, gepflegt)

Material, Folien, Übungsblatt-Push/Pull, Lernseiten — siehe `remarkable-files` und `remarkable-create`. Keine Duplikation der Skript-Logik im Chat; Skripte per absolutem Pfad aufrufen.

## Harte Grenzen

- Kein `live_inject` als Default; kein paralleles Schreiben aufs Tablet.
- Kein `SchlangebeißtinSchwanz`, kein `studium_sync/sync.py`, kein `abgleich.py`.
- Lernfreigabe-Gate aus Plugin-`rules/AGENTS.md` vor produktiver Tutor-Mathe-Session.

## Nächster Skill

Nach Zuordnung den passenden Skill **vollständig** lesen und nur dort beschriebene Werkzeuge verwenden.