---
name: remarkable-write
description: Sicheres Schreiben auf .rm-Kopien — annotate_page (underline/tick/circle/strikethrough) mit dry_run zuerst, append_text via pur; push_page_safe getrennt und dry_run=True Default.
---

# remarkable-write

## Grundregeln

- Nur **`delivery="file"`** auf **Kopien**; `live_inject` nicht als Standard (wird abgelehnt).
- Original-`.rm` nicht überschreiben — `output_rm_path` setzen oder neue Kopie benennen.
- Vor Tablet-Upload: Integrator/Freigabe; parallel keine zweite Schreib-Session aufs Gerät.

## Annotieren (Handschrift-Striche)

MCP **`annotate_page`** mit `gesture`: `underline` | `tick` | `circle` | `strikethrough`.

1. Ziel aus vorherigem **`read_page`** (`element_id`, Zeile, `query`, `rect`).
2. **`dry_run=True`** — **`preview_png_path`** öffnen und `metrics` prüfen (Strichlage, BP-03 bei `fraction=0.25`).
3. **`dry_run=False`**, gleiches Ziel, `delivery="file"`, Ausgabepfad notieren.

## Typisierter Text (pur)

MCP **`append_text`** — Text an freie Zeile/Region; ebenfalls `dry_run` zuerst sinnvoll.

## Geräte-Upload (strikt getrennt)

MCP **`push_page_safe`**:

- Default **`dry_run=True`** — Delta, Gates und Backup-Plan lesen.
- Live nur nach expliziter Freigabe, gültigem **`health`**, und unverändertem Original-Hash der Basisdatei.
- **`REMARKABLE_ATLAS_DISABLE_PUSH=1`**: kein echter Push (BP-02, xochitl-Neustart / Rauswurf aus offener Seite); Dry-Run weiter nutzen.

## Tablet-Tinte beobachten (BP-01)

Vor und während Samuel auf der **offenen Geräteseite** schreibt (nicht für reine Kopien auf dem Mac):

1. `watch_pen_start`
2. Nach Strichen: `watch_pen_read`
3. `watch_pen_stop`
4. Gespeicherten Stand per `read_page` + `wait_for_save_s` / `save_status` bestätigen — Hash allein reicht direkt nach „done“ oft nicht.

Siehe `/Users/samuelfleig/Projects/01_WORK/Remarkable/.worktrees/atlas-docs-bp-protocol/BEKANNTE-PROBLEME.md`.

## Nicht hier

- PDF/Material in Bibliothek legen → `remarkable-files` (+ ggf. `rm_push.py`).
- Seite nur lesen → `remarkable-read`.

## Verbote

- Kein Code aus **`SchlangebeißtinSchwanz`**.
- Keine Änderung an **`canonical_model.py`** ohne Owner-Okay (SHA-Pin in `rules/AGENTS.md`).