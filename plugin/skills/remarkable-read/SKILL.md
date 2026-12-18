---
name: remarkable-read
description: Eskalierende Lesekette für reMarkable-Seiten — Bild zuerst, dann OCR-Tools; lokales rm_pull als Alternative; uncertain/text_confidence=null nie als Fakt.
---

# remarkable-read

## Vorbedingung

- **`health`** (`remarkable-atlas`) wenn später Gerätebezug nötig ist.
- Arbeite bevorzugt auf **lokalen** `.rm`-Pfaden (Kopien), nicht auf Live-Gerätedateien.

## Lesekette (eskalierend)

1. **`read_page`** — PNG zuerst ansehen; Summary-JSON nur als Strukturhilfe (`include_strokes=false` Default). Vom Tablet: `device_page_path` setzen; bei frisch geschriebener Tinte optional **`wait_for_save_s`** und Felder `save_status` / `previous_sha256` (BP-01, MCP-R17) — nie „leer“ behaupten, wenn nur der Hash noch alt ist.
2. **`find_notebook_pages`** — Notizbuch/Seiten auf dem Gerät finden (Voraussetzung für `device_page_path` in Lauf 2).
3. **`list_ocr_engines`** — verfügbare lokale Engines prüfen.
4. **`render_crop`** — Ausschnitt für ein Ziel (`element_id`, Zeilen-`index`, `query`, oder `rect`).
5. **`ocr_target`** — eine Engine auf das Ziel.
6. **`ocr_consensus`** — mehrere Engines, nur bei echtem Übereinstimmungstext vertrauen; niedrige `agreement` (z. B. 0,61) = **kein Konsens**.

Zielangaben müssen zu `read_page`-IDs passen (siehe `SPEC.md` im Atlas-Worktree).

## Ehrlichkeit

- **`text_confidence: null`** und **`uncertain: true`**: Text **nicht** als gesichert ausgeben; im Tutor nicht als Fehler „beweisen“.
- `agreement` ≠ fachliche Richtigkeit — immer Bild + Kontext.

## Live-Stift (BP-01, parallel zu read_page)

Wenn Samuel **gerade** auf der offenen Seite schreibt und die `.rm` noch nachhängt:

- `watch_pen_start` → `watch_pen_read` (während des Schreibens) → `watch_pen_stop`
- `watch_pen_read` liefert den Abschnitt nach einer Schreibpause (`wait_for_pause_s`, Standard 3 s). Nicht nach „fertig“ fragen; für den nächsten Abschnitt erneut aufrufen.

Details: `BEKANNTE-PROBLEME.md` im Worktree und ADR-010 unter `/Users/samuelfleig/Projects/01_WORK/Remarkable/CherryPicking/docs/adr/010-live-read-from-pen-stream.md`.

## Lokale Alternative (Pull)

Seite vom Tablet holen / lokale Spiegelung:

```bash
python3 /Users/samuelfleig/Projects/02_STUDIUM/skills/uebungsblatt-erstellen/scripts/rm_pull.py --help
```

Parameter und Pfade dem Skript-Hilfetext entnehmen; danach Lesekette auf der gezogenen `.rm`/`png`.

## Nicht hier

- Schreiben → `remarkable-write`
- Bibliothek/Push → `remarkable-files`
- Neue Arbeitsblätter bauen → `remarkable-create`