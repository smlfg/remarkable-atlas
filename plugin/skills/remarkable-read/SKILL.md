---
name: remarkable-read
description: Eskalierende Lesekette für reMarkable-Seiten — Bild zuerst, dann OCR-Tools; lokales rm_pull als Alternative; uncertain/text_confidence=null nie als Fakt.
---

# remarkable-read

## Vorbedingung

- **`health`** (`remarkable-atlas`) wenn später Gerätebezug nötig ist.
- Arbeite bevorzugt auf **lokalen** `.rm`-Pfaden (Kopien), nicht auf Live-Gerätedateien.

## Lesekette (eskalierend)

1. **`read_page`** — PNG zuerst ansehen; Summary-JSON nur als Strukturhilfe (`include_strokes=false` Default).
2. **`list_ocr_engines`** — verfügbare lokale Engines prüfen.
3. **`render_crop`** — Ausschnitt für ein Ziel (`element_id`, Zeilen-`index`, `query`, oder `rect`).
4. **`ocr_target`** — eine Engine auf das Ziel.
5. **`ocr_consensus`** — mehrere Engines, nur bei echtem Übereinstimmungstext vertrauen.

Zielangaben müssen zu `read_page`-IDs passen (siehe `SPEC.md` im Atlas-Worktree).

## Ehrlichkeit

- **`text_confidence: null`** und **`uncertain: true`**: Text **nicht** als gesichert ausgeben; im Tutor nicht als Fehler „beweisen“.
- `agreement` ≠ fachliche Richtigkeit — immer Bild + Kontext.
- Corpus-Privacy: Seiten **15** und **19** nicht in öffentliche Artefakte übernehmen.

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