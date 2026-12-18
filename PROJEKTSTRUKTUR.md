# PROJEKTSTRUKTUR — Landkarte, Lernpakete & Goldset

## 1. Repo-Landkarte

### Aktive Produkt- und Arbeits-Repos

| Repo / Pfad | Rolle | Stand / Tags | Status |
|---|---|---|---|
| `/Users/samuelfleig/Projects/01_WORK/Remarkable/Remarkable-mcp-for-Human-Agent-Interaction` | **Produkt-Repo** (herausgelöst per `git-filter-repo`: `canonical_model.py`, `corpus/`, `mcp/`, `VERSIONS.md`, `README.md`) | **PRIVATE**, `main` @ `2a6458f`, Tags `v0.1.0-core-mcp` (`4d63009`), `v0.2.0-feature-1-model-v3` (`2a6458f`) | Aktiv, getaggt, verbindliche Produkt-Basis |
| `/Users/samuelfleig/Projects/01_WORK/Remarkable/atlas` | **Swarm- & Integrations-Repo** (`codex/mcp-integration`, Worker-Worktrees unter `../.worktrees/`, Bestandsdoku, Verträge `AGENTS.md`, `SPEC.md`, `PROJEKTSTRUKTUR.md`) | `codex/mcp-integration` @ `e6aa391` | Aktiv für Entwicklung & Doku |
| `/Users/samuelfleig/Projects/01_WORK/Remarkable/.worktrees/*` | Isolierte Git-Worktrees pro Worker (je Aufgabe 1 Worktree) | `atlas-model-v3`, `atlas-tool-*`, `atlas-grok-integrate` etc. | Temporäre Arbeitsbereiche (nicht in `main` pushen) |

### Die 12 Alt-Repos aus `BESTAND-2026-11-17.md` — Was gehört wohin, was bleibt unangetastet

*(Quelle: `BESTAND-2026-11-17.md`, 24 geprüfte Projektordner; die 12 relevanten technischen Vorläufer-Repos sind hier verbindlich zugeordnet)*

| # | Alt-Repo | Bestand (2026-11-17) | Verwendung im MCP / Regel |
|---|---|---|---|
| 1 | `budget` | 41 grün, Delta-Push `190 B` statt `23,9 KB`, SHA-256-Gates | **Reuse (Adapter `push_adapter.py`):** unverändert belassen, über `push_page_safe` ansprechen |
| 2 | `pur` | 31 grün, byte-erhaltendes Text-Anhängen | **Reuse (Adapter `text_adapter.py`):** unverändert belassen, lehnt 2. `RootTextBlock` ab |
| 3 | `underline` | 54 grün, Geometrie + `render.py` + `tick.py` + `plan.py` | **Reuse (Geometrie/Plan):** `underline`/`tick`-Planung nutzen; `write.py` hat bekannten `_crdt_ids`-Dataclass-Bug → sequenzielles Schreiben läuft über `_append_strokes_safe` in `server.py` |
| 4 | `MinimalreMarkableOCRPipeline` | `.venv_structure` (`ocr.formula`, `93,4 %` / `95 %` eigene Schrift), `ocr/vision_ocr` (`~41 ms`) | **Reuse (OCR-Backend):** unverändert belassen; `ocr.formula` zwingend über `.venv_structure` aufrufen (nicht direkt `.venv_tt`) |
| 5 | `CherryPicking` | 201 grün, 12 Geräteläufe, `ink.py` | **Referenz/eingefroren:** nicht anfassen; `paper_px`-Erkenntnisse stecken bereits in `canonical_model.py` |
| 6 | `algebra-agent` | 754 Tests, 17 rot im Live-Pfad (`inject.py`) | **Nie als Default:** `evdev`-Injektion nur explizit (`live_inject`), Dateiweg hat Vorrang; Repo nicht mehr anfassen |
| 7 | `keepitsimple` | `live_mirror`, `test_layout.py` rot | **Nie als Strategie einbinden:** unberührt lassen |
| 8 | `SchlangebeißtinSchwanz` | H2A `evdev` (`evdev_codec.py`, gepaced Streaming), historischer Test „never overwrites ink“ rot | **Freigegeben (Owner-Entscheidung 18.12.2026):** `evdev_codec.py` / gepaced Streaming für optionales nahtloses Live-Schreiben (`live_inject_adapter.py` / `draw_live_evdev`, Default `dry_run=True`) ohne `xochitl`-Neustart; eigene MCP-Tests Pflicht |
| 9 | `Flywheelliveinput` | 40 grün, Trace-Erfassung | **Nur Messreferenz:** im MCP nicht aktiv einbauen, unangetastet lassen |
| 10 | `urgent-Math-help` | 49 grün, LGS-Checker logisch defekt | **Unberührt / Archiv:** nicht in MCP übernehmen |
| 11 | `InkpartnerPairProgramming` | 97 Tests: 70 grün, 1 rot (`guards.py` deaktiviert), 26 Fehler | **Unberührt / Archiv:** Guard-Warnung als Negativbeispiel, kein Code-Reuse |
| 12 | `penecho` / `algebra-graveyard` | `penecho`: 0 `tablet_writeback`, `algebra-graveyard`: 188-Versuche-Archiv | **Nur Archiv / Governance-Vorlage:** nie mehr anfassen |

*(Restbestand aus `BESTAND-2026-11-17.md`: `remarkable-graveyard`, `ObservabilityQulaitätsManagment`, `AstraWheights`, `Notebook`, `smart_remarkable`, `math-vision`, `remakeWebsite`, `penecho-mac`, `penecho-lens`, `mlops-gedanken`, `Nebenbestand` — sämtlich nur Dokumentation/Archiv/Referenz, im MCP nicht aktiv eingebunden.)*

---

## 2. Lernpaket-Regel (aus `../AGENTS.md`, nicht abgeschwächt)

1. **Ein Paket statt losem Stand:** Vor jeder Evaluierung und jedem Live-Start wird genau ein Paket benannt:
   `Lernstand NN = Input-Version + OCR-Version + Tutor-Version`
   Mit Pfad und Commit/Datei-Hash je Komponente; uncommittete Änderungen ausdrücklich nennen.
2. **`UNKNOWN`-Sperre:** Ist ein Bestandteil `UNKNOWN`, ist der Lernstand **nicht zur Lernfreigabe geeignet**.
3. **Feste Reihenfolge:** Evaluieren auf gespeicherten Mathe-Seiten → kontrollierter Abnahme-Turn mit Samuel (erst nach ausdrücklichem Ja) → Einfrieren. Jede spätere Änderung erzeugt einen neuen Lernstand und wiederholt beide Stufen.
4. **Keine Live-Optimierung:** Während Evaluierung oder Lern-Session bleiben Code, Modelle, Konfiguration und Prozesse unverändert.

---

## 3. Benchmarks & eingefrorenes Goldset

Eine parallele OpenCode-Session bereitet ein eingefrorenes Gold-Evaluierungsset vor. Bis zur Lieferung gilt:

- **Manifest-Pfad:** `UNKNOWN` (wird nach Lieferung hier eingetragen — niemals erfinden).
- **Eingefrorene Seitenliste:** Nach Festlegung wird die Liste **nie erweitert** (keine neuen Kalibrierungsseiten).
- **Vier getrennte Metriken (nie zu einer Zahl vermischen):**
  1. **(a) Darstellbarkeit ohne Sonderfall:** `ja` / `nein` je Seite über denselben generischen Parser.
  2. **(b) Erkennungsqualität:** als **eigene Kurve** (Zeichen-/Struktur-Metrik getrennt pro Engine/Konsens, nie mit Darstellbarkeit vermengen).
  3. **(c) Antwortgröße in Zeichen pro Tool:** getrennt gemessen je Tool und Modus (`summary` vs. `include_strokes=true`).
  4. **(d) Laufzeit pro Strategie:** Latenz in Sekunden/ms je OCR-/VLM-Engine und je Werkzeugkette.
- **Lernstand-Bindung:** Jeder Benchmark-Lauf protokolliert zwingend den vollständigen `Lernstand NN` mit Commit-Hashes (und Dirty State).

---

## 4. Offene Punkte (Stand 2026-12-18)

1. **Swarm-Features noch nicht im Produkt-Repo versioniert:**
   `ocr-engines` (`ocr_engines.py`), `ocr-consensus` (`ocr_consensus.py`), `render-crop` (`render_crop.py`), `append-text` (`text_adapter.py`), `push-safe` (`push_adapter.py`) sowie Groks 9-Tool-Integration (`e6aa391`) liegen bisher nur in `atlas` (`codex/mcp-integration`), noch nicht als Feature-Tags (`v0.3.0-feature-2-...`) in `Remarkable-mcp-for-Human-Agent-Interaction`.
2. **Test- und SPEC-Stand in `atlas`:**
   - Historischer Zwischenstand `445353d` (direkt nach Merge der 5 Worker, vor Groks Integrations-Commit `b22f52b`) hatte **7 rote Tests** (`3×` veraltete v2-Hash-Erwartung, `4×` `ocr_consensus`-Argumentreihenfolge).
   - An `atlas`-HEAD `e6aa391` laufen alle **82 Modul-/Integrationstests grün**, aber die in `SPEC.md` Abschnitt 0 dokumentierten Produkt-Lücken (Summary-Limit ohne `stroke_ids`-Ballast, echte Confidence statt Konstanten/`SequenceMatcher`, Zeilen-Index-/Textsuche-Ziele, Dry-Run-Vorschau-PNG + Begründungen, Transport-Kopplung, Chat-E2E je Tool) sind **noch offen**.
3. **Transport / SSH:**
   Host-Alias `remarkable-wlan` fehlt noch in `~/.ssh/config`; WLAN auf dem Tablet lehnte zuletzt Port 22 ab (`Connection refused`), Tailscale war `offline`.
4. **Privacy-Bereinigung:**
   Corpus-Seiten **15** (`15_bruegge_phase_noten_curve.rm`) und **19** (`19_vw_logo_konsum_sketch.rm`) per `git-filter-repo` aus Produkt-Repo-Historie entfernen und Tags sauber neu setzen, bevor jemals auf `PUBLIC` umgestellt wird.
5. **Goldset-Manifest:**
   Pfad der parallelen OpenCode-Session ist aktuell `UNKNOWN`.
