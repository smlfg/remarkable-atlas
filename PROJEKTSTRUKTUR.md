# PROJEKTSTRUKTUR — Landkarte, Lernpakete & Goldset

## 1. Repo-Landkarte

### Aktive Produkt- und Arbeits-Repos

| Repo / Pfad | Rolle | Stand / Tags | Status |
|---|---|---|---|
| `/Users/samuelfleig/Projects/01_WORK/Remarkable/Remarkable-mcp-for-Human-Agent-Interaction` | **Produkt-Repo — kanonisch** (herausgelöst per `git-filter-repo`: `canonical_model.py`, `corpus/`, `mcp/`, `VERSIONS.md`, `README.md`) | **PRIVATE**, `main` @ `a740cb8` (19.12. 18:33, **3 ahead** vs. `origin/main` @ `63f3ff8`), Tags `v0.1.0-core-mcp` (`4d63009`) bis `v0.5.0-feature-4-live-tools` (`a08a4fd`); PRs #9–#16 + `v0.5.1-rc1` nur in `VERSIONS.md`, **untagged**; 17 Tools | Aktiv, verbindliche Produkt-Basis — hier wird weiterentwickelt |
| `/Users/samuelfleig/Projects/01_WORK/Remarkable/atlas` | **Swarm- & Integrations-Repo — eingefroren** (19.12.2026: `atlas/mcp` wird nicht mehr weiterentwickelt, nichts gelöscht; Bestandsdoku, Verträge `AGENTS.md`, `SPEC.md`, diese Datei) | `codex/mcp-integration` @ `7011d3b` (19.12. 17:58) | Nur noch Bestand & Doku; 33 Worktrees / 34 Branches sind Bau-Spuren, keine zweite Wahrheit |
| `/Users/samuelfleig/Projects/01_WORK/Remarkable/remarkable-eval-sessions` | **Einziges Session-Archiv (PRIVATE)** — Session-Protokolle, Rohchats, Session-Berichte und daraus erzeugte Übersichten (`smlfg/remarkable-eval-sessions`) | `master` | Session-Ablage verbindlich nach `../AGENTS.md` §6 und `../remarkable-eval-sessions/AGENTS.md`; nie öffentlich |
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

Das Goldset ist geliefert und eingefroren (Stand 19.12.2026):

- **Manifest-Pfad:** `corpus/manifest.json` (in beiden Repos identisch vorhanden, `frozen_at: 2026-12-18`, 18 Seiten, je Eintrag Quell-`.rm` + Notizbuch + Inhaltstypen).
- **Eingefrorene Seitenliste:** Die 18 Seiten im Manifest **nie erweitern** (keine neuen Kalibrierungsseiten).
- **Vier getrennte Metriken (nie zu einer Zahl vermischen):**
  1. **(a) Darstellbarkeit ohne Sonderfall:** `ja` / `nein` je Seite über denselben generischen Parser.
  2. **(b) Erkennungsqualität:** als **eigene Kurve** (Zeichen-/Struktur-Metrik getrennt pro Engine/Konsens, nie mit Darstellbarkeit vermengen).
  3. **(c) Antwortgröße in Zeichen pro Tool:** getrennt gemessen je Tool und Modus (`summary` vs. `include_strokes=true`).
  4. **(d) Laufzeit pro Strategie:** Latenz in Sekunden/ms je OCR-/VLM-Engine und je Werkzeugkette.
- **Lernstand-Bindung:** Jeder Benchmark-Lauf protokolliert zwingend den vollständigen `Lernstand NN` mit Commit-Hashes (und Dirty State).

---

## 4. Offene Punkte (Stand 2026-12-19, 18:33)

1. **Produkt-`main` läuft `atlas` davon:**
   Features aus `atlas` sind im Produkt-Repo getaggt (`v0.3.0-feature-2-tools`, `v0.4.0-feature-3-plugin`, `v0.5.0-feature-4-live-tools`). Darüber hinaus: acht Nacht-PRs (#9–#16, 00:44–08:56), `v0.5.1-rc1` nur in `VERSIONS.md` dokumentiert (**kein Tag**), abends `report_issue`-Merge, Tailscale-Adapter (17 Tools) und Feature-5-Doku. Lokal **3 Commits ahead** vs. `origin/main` (`63f3ff8`) — **nicht gepusht**. Tag erst bei grüner Eval (siehe `AGENTS.md` §8).
2. **Tablet-Abnahme offen:**
   Chat-E2E je Tool am echten Tablet ist `UNKNOWN` (Freeze-Commit `1a3933a`: `health()` sauber fehlgeschlagen, Tablet offline; lokaler D3-Check grün). Ohne diesen Schritt kein freigegebener Lernstand (`UNKNOWN`-Sperre, Abschnitt 2).
3. **Transport / SSH** (Quelle: `2026-12-19/2026-12-19_inventur-atlas-transport.md`):
   USB (`remarkable-usb`, `10.11.99.1`) aktiv, Cloud (`rmapi`) aktiv, lokales Ollama aktiv. WLAN-SSH nicht erreichbar (keine IPv4 auf `wlan0`, kein `remarkable-wlan`-Alias in `~/.ssh/config`); Tailscale offline.
4. **Aufräumen in `atlas` (Sortierliste: `2026-12-19/offene-dateien-sortierung-2026-12-19.md`):**
   `atlas/mcp` eingefroren; 33 Worktrees / 34 Branches aufräumen erst nach Merge-Liste, nie blind. Sortierung am 19.12. abends ausgeführt: Hooks, Plugin-Config und Doku committet, Artefakte ignoriert, PDF-Duplikat in den Papierkorb. **Offen bleibt:** `bench/agent/` (2 rote Tests: H05-Order-Grader + Site-Prüfung im verschachtelten Site-Repo) und das Produkt-Repo (ungeklärte `read_adapter.py`-Änderung + `mcp/uv.lock` + 3 ahead, Push blockiert).
5. **Sichtbarkeit:**
   Produkt-Repo bleibt `PRIVATE`; Umstellung entscheidet nur Samuel.
