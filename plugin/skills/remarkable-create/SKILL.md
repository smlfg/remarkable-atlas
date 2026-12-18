---
name: remarkable-create
description: Tablet-PDFs, Arbeitsblätter und Lernseiten über grüne 02_STUDIUM-Skripte; Policy-Skills blatt-* für Inhalt, Layout und Abnahme.
---

# remarkable-create

## Grüne Erzeugungs-Skripte

| Artefakt | Skript |
|----------|--------|
| Übungs-/Arbeitsblatt (PDF) | `/Users/samuelfleig/Projects/02_STUDIUM/skills/uebungsblatt-erstellen/scripts/arbeitsblatt.py` |
| Beliebiges Material → PDF | `/Users/samuelfleig/Projects/02_STUDIUM/skills/material-aufs-tablet/scripts/material_to_pdf.py` |
| Lernseiten-Bündel | `/Users/samuelfleig/Projects/02_STUDIUM/skills/lernseiten/scripts/lernseiten_bauen.py` |

Vor dem Lauf: `--help` lesen. Ausgabe lokal prüfen, dann Upload über `remarkable-files` (`rm_push.py`, `auf_tablet.py`, …).

## Policy-Skills (Inhalt & Qualität)

Vor inhaltlicher Arbeit die Claude-Skills lesen und einhalten:

- `blatt-kontext` — Modul, Woche, Lernziel
- `blatt-thema-aktuell` — zum aktuellen Stoff
- `blatt-quellenpflicht` — belegte Quellen
- `blatt-keine-loesungen` — keine fertigen Lösungen aufs Tablet
- `blatt-rechnen-pruefen` — Rechnungen verifizieren
- `blatt-layout-remarkable` — lesbar auf dem Papier-Tablet
- `blatt-abnahme` — Owner-Abnahme vor Freigabe

Pfade (harness-neutral, lokal verifiziert): `/Users/samuelfleig/Projects/02_STUDIUM/skills/` (jeweils `<skill-ordner>/SKILL.md`).

## Ablauf

1. Policy-Skills → Inhalt festlegen.
2. Erzeugungs-Skript lokal ausführen (kein `--force`/`--yolo`).
3. **`health`** wenn Upload ans Gerät folgt.
4. Upload via `remarkable-files` — seriell, ein Lauf.

## Nicht hier

- OCR/Lesen bestehender Seiten → `remarkable-read`
- Unterstreichungen/Tutor-Ink → `remarkable-write`
- Lernfreigabe für Algebra-Tutor-Session → `rules/AGENTS.md` + Remarkable-Lern-Gate