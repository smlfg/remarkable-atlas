# Bekannte Probleme und Fixes (reMarkable Atlas)

Kompakte Protokollierung für Außen-Tests und Agenten. Siehe auch `bench/MCP-ANFORDERUNGEN.md` (Anforderungen MCP-R01–R17) und Plugin-`rules/AGENTS.md` (BP-01-Verhalten).

## BP-01 · Verzögertes und unregelmäßiges Tablet-Speichern (xochitl)

**Symptom:** Auf dem Tablet erscheint „done“ (Speichern abgeschlossen), der Agent holt die Seite kurz danach per `read_page` / Hash — und meldet fälschlich „nichts geändert“, obwohl Samuel gerade geschrieben hat.

**Beleg Lauf 2 (18.12.2026, Notizbuch „Branch“):** „done“ **21:35:05**, `read_page` **21:35:09**, `.rm` auf dem Gerät tatsächlich aktualisiert **21:35:18** (~9 s Verzögerung; Hash wirkte zwischenzeitlich unverändert).

**Frühere Messungen:**

| Quelle | Verzögerung |
|--------|-------------|
| `CherryPicking/docs/STATUS.md` | 10,1 s |
| `keepitsimple/archiv/REPORT-xochitl.md` (Archiv) | 24 s / 33 s / 79 s |

**Bekannter Fix (ADR-010):** Live-Lesen aus dem Stiftstrom statt nur aus der `.rm`-Datei.

- ADR: `/Users/samuelfleig/Projects/01_WORK/Remarkable/CherryPicking/docs/adr/010-live-read-from-pen-stream.md`
- Referenzimplementierung: `/Users/samuelfleig/Projects/01_WORK/Remarkable/CherryPicking/src/cherry/pen.py` (read-only `/dev/input/event2`; 0 verlorene Striche; Daten typisch 0,2–0,5 s alt)

**Im MCP (Zielbild, MCP-R17):**

- Stiftstrom: `watch_pen_start` → während Schreiben `watch_pen_read` → `watch_pen_stop`
- Dateiweg: `read_page` mit `device_page_path`, optional `wait_for_save_s`, Felder `previous_sha256` und `save_status="not_yet_saved"` statt „leer“ zu behaupten

**Grenzen:**

- Strom zeigt nur Striche, die **während** des Zuhörens entstehen (kein rückwirkendes Replay der ganzen Seite).
- Undo, Lasso und andere UI-Aktionen sind im Strom unsichtbar.
- Persistierte **`.rm` auf dem Gerät** bleibt die Bestätigung für gespeicherten Stand.

---

## BP-02 · xochitl-Neustart beim Zurückschreiben (`budget/device.py`)

**Symptom:** Delta-Push / Zurückschreiben einer `.rm` stoppt und startet **xochitl** neu — Samuel wird aus der **offenen Seite** geworfen.

**Schutz:** Umgebungsvariable **`REMARKABLE_ATLAS_DISABLE_PUSH=1`** — Schreibsperre für echten Push; **Dry-Run** von `push_page_safe` bleibt erlaubt.

**Lösung ohne Neustart (Owner-Freigabe 18.12.2026):** MCP-Tool **`draw_live_evdev`** (`mcp/remarkable_atlas_mcp/live_inject_adapter.py`, nutzt `SchlangebeißtinSchwanz/evdev_codec.py` + gepaced `/dev/input/event2`-Streaming). Zeichnet direkt auf die offene Paper-Pro-Seite ohne `xochitl`-Neustart (kein Rauswurf). Default `dry_run=True`. Hinweis: `evdev`-Striche nutzen den aktuell gewählten Stift/die aktuelle Farbe am Tablet und landen in der aktiven Ebene.

---

## BP-03 · `underline/plan.py` — `fraction=0.25` verkürzt die Unterstreichung

**Symptom:** Schleifenreihenfolge „`step` außen, `fraction` innen“ bei Unterlänge: Strich nur ~25 % der Zielbreite statt voller Breite mit 4 px tiefer Verlauf.

**Beleg Lauf 2:** `annotate_page` mit `fraction: 0.25` unterstrich nur unter „unter“, nicht das ganze Wort; Vorschau-PNG lag außerhalb des erwarteten Lesebereichs.

**Fix (geplant / Parallel-Worktree):** `mcp/remarkable_atlas_mcp/underline_fix.py` — volle Breite zuerst, negativer linker Rand für negative Wort-x, Vorschau-PNG im Antwortvertrag (`preview_png_path`). **Kein Status „behoben“** ohne frischen Außen-Nachlauf (MCP-R15).

---

## BP-04 · Leere Notizbuchseite ergab einen Fehler

**Symptom:** Seite angelegt, nie beschrieben: es gibt keine `.rm` auf dem Gerät, `read_page(device_page_path=...)` meldete `is_error=True`.

**Ergebnis:** Steht die Seite in der `.content`-Datei, kommt `is_error=False`, `stroke_count=0`, `save_status="empty_page"` und ein Hinweis auf verzögertes Speichern (BP-01). Mit `wait_for_save_s` wird auf den ersten Strich gewartet. Steht sie dort nicht, bleibt es ein Fehler. Offline getestet; am echten Tablet: **UNKNOWN**.

## Fehler-Backlog auf GitHub

Deterministische Toolfehler werden automatisch ein Issue, wenn `REMARKABLE_ATLAS_ISSUE_REPO=owner/name` gesetzt ist (Standard aus, nur private Repos). Ablage, Zähler und Log: `~/.local/state/remarkable-atlas/issues/<owner__name>/`. Lag eine Seite vor, hängt der Problemfall am Issue: Bild, `page.rm` und `case.json` auf dem Branch `issue-cases` im privaten Zielrepo. Nachstellen mit `python3 -m remarkable_atlas_mcp.issue_reporter <Ordner>` (1 = Fehler noch da, 0 = gelöst, 2 = anderer Fehler). Was nicht gemeldet wird, steht in `_EXPECTED` in `mcp/remarkable_atlas_mcp/issue_reporter.py`. Mit Fake-`gh` getestet; echtes Issue aus einer Hermes-Session am 18.12.2026 belegt (Issue 1, Wiederholung nur gezählt).

Vom Nutzer gemeldet: Sagt Samuel „Issue“, ruft der Agent `report_issue` auf. Das Issue enthält seine Worte, die Beobachtung des Agenten, den Chat-Ausschnitt und das Bild der zuletzt gelesenen Seite. Hermes lädt Tool-Beschreibungen erst nach gezielter Suche, deshalb braucht es dort zusätzlich eine feste Regel in `SOUL.md`; ohne sie fragt er nach, statt einzureichen (belegt am 19.12.2026).
