---
name: remarkable-write
description: Sicheres Schreiben auf .rm-Kopien — annotate_page (underline/tick/circle) mit dry_run zuerst, append_text via pur; push_page_safe getrennt und dry_run=True Default.
---

# remarkable-write

## Grundregeln

- Nur **`delivery="file"`** auf **Kopien**; `live_inject` nicht als Standard (wird abgelehnt).
- Original-`.rm` nicht überschreiben — `output_rm_path` setzen oder neue Kopie benennen.
- Vor Tablet-Upload: Integrator/Freigabe; parallel keine zweite Schreib-Session aufs Gerät.

## Annotieren (Handschrift-Striche)

MCP **`annotate_page`** mit `gesture`: `underline` | `tick` | `circle`.

1. Ziel aus vorherigem **`read_page`** (`element_id`, Zeile, `query`, `rect`).
2. **`dry_run=True`** — Vorschau-PNG und `metrics` prüfen.
3. **`dry_run=False`**, gleiches Ziel, `delivery="file"`, Ausgabepfad notieren.

## Typisierter Text (pur)

MCP **`append_text`** — Text an freie Zeile/Region; ebenfalls `dry_run` zuerst sinnvoll.

## Geräte-Upload (strikt getrennt)

MCP **`push_page_safe`**:

- Default **`dry_run=True`** — Delta, Gates und Backup-Plan lesen.
- Live nur nach expliziter Freigabe, gültigem **`health`**, und unverändertem Original-Hash der Basisdatei.

## Nicht hier

- PDF/Material in Bibliothek legen → `remarkable-files` (+ ggf. `rm_push.py`).
- Seite nur lesen → `remarkable-read`.

## Verbote

- Kein Code aus **`SchlangebeißtinSchwanz`**.
- Keine Änderung an **`canonical_model.py`** ohne Owner-Okay (SHA-Pin in `rules/AGENTS.md`).