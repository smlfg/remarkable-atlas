# AGENTS — Verbindliche Arbeitsregeln (`remarkable-mcp`)

Gilt für jeden Agenten und jedes Modell in `atlas` und im Produkt-Repo `Remarkable-mcp-for-Human-Agent-Interaction`. Ergänzt `../AGENTS.md` (Lernfreigabe-Gate) und schwächt es nie ab.

## 1. Do / DoNot

### Do
- Lies `SPEC.md` und `PROJEKTSTRUKTUR.md`, bevor du einen Brief schreibst oder Code anfasst.
- Nutze bestehende, nachweislich grüne Adapter (`budget`, `pur`, `underline`, `MinimalreMarkableOCRPipeline`).
- Melde jeden nötigen Vertragsbruch oder jede fehlende SPEC-Anforderung als `blocked` mit Beleg, statt eigenmächtig umzubauen.
- Markiere alles Ungeprüfte oder Fehlende wörtlich als `UNKNOWN`.

### DoNot
- Kein Code außerhalb deines zugewiesenen Worktrees und deiner zugewiesenen Dateien.
- Keine eigenen `evdev`-Live-Injektionen als Standard (`delivery="file"` ist Pflicht-Default).
- Kein neuer 16. Leseweg und keine neuen Kalibrierungsseiten (Erkennung ist kein Fertig-Kriterium).
- Keine stillschweigenden Scope-Kürzungen bei `health`/Transport oder Fehlerfällen.
- Keine Änderung an `canonical_model.py` ohne explizites Owner-Okay.

## 2. Vertrag: `canonical_model.py`

- `canonical_model.py` ist **eingefroren**.
- Aktiver v3-SHA-256 (im Produkt-Repo `Remarkable-mcp-for-Human-Agent-Interaction` unter Tag `v0.2.0-feature-1-model-v3` sowie in `atlas` @ `e6aa391`):
  `abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517`
- Vor jedem Worktree-Merge Hash prüfen. Abweichung ohne Owner-Okay = harter Abbruch.
- Wer eine Feld- oder Vertragsänderung braucht, liefert einen Änderungsantrag (Feld, Begründung, betroffene Adapter) und stoppt.

## 3. Parallelität & Integration

- Parallelität nur mit **je eigenem Git-Worktree** und **je eigener Kategorie / Modul-Zuständigkeit**.
- Nur der **Integrator** (eine Rolle) prüft Diffs, führt Gesamttests aus und mergt in den Integrations-Branch.
- **Niemand schreibt gleichzeitig aufs Tablet.** Tablet-Schreibzugriffe laufen ausschließlich seriell — Datei-Delta über `budget` (`push_page_safe` + SHA-256-Konflikt-Gate + Backup am Gerät) oder optionales nahtloses Live-Schreiben über `draw_live_evdev` (`dry_run=True` Default, explizite Owner-Freigabe).

## 4. Git & Versionierung (verbindlich)

- **Produkt-Repo ≠ Swarm-Repo:**
  - Produkt-Repo (getaggt, **PRIVATE**): `/Users/samuelfleig/Projects/01_WORK/Remarkable/Remarkable-mcp-for-Human-Agent-Interaction`
  - Swarm-/Integrations-Repo: `/Users/samuelfleig/Projects/01_WORK/Remarkable/atlas`
- **Commit-Regel:** Jede Änderung = genau ein sauberer Commit mit:
  1. Zweckzeile,
  2. Begründung,
  3. Test-Evidence (exakter Befehl + beobachtetes Ergebnis).
- **Tags & Releases (Produkt-Repo):**
  - Immer **annotierte Tags** (`git tag -a ...`), **NIE** verschieben oder überschreiben.
  - Features streng in Reihenfolge als `vX.Y.0-feature-N-<name>` (nach `v0.1.0-core-mcp`, `v0.2.0-feature-1-model-v3`).
  - Je Tag genau ein Release-Abschnitt in `VERSIONS.md` des Produkt-Repos plus GitHub-Release mit demselben Stand.
- **Blockaden:**
  - **KEIN Tag auf roten Tests.**
  - **KEIN Push mit ungeklärtem `git status`** (keine uncommitteten Reste, keine Cache-/Log-Artefakte).

## 5. Privacy-Sperre

- Corpus-Seite **15** (`corpus/pages/15_bruegge_phase_noten_curve.rm` — Brügge/Kunde) und Corpus-Seite **19** (`corpus/pages/19_vw_logo_konsum_sketch.rm` — VW) sind nicht öffentlich.
- Beide Seiten bleiben aus jedem öffentlichen Repo und aus jeder öffentlichen Git-Historie heraus.
- Das Produkt-Repo bleibt **PRIVATE**, bis Seiten 15 und 19 per `git-filter-repo` aus Dateien und Historie entfernt und alle Tags auf der bereinigten Historie neu gesetzt wurden.
- Bis zur Bereinigung: **nichts davon in ein öffentliches Remote pushen.**

## 6. Verboten & Freigaben

- **`SchlangebeißtinSchwanz` (Owner-Freigabe 18.12.2026):** Darf für nahtloses Live-`evdev`-Schreiben auf der offenen Paper-Pro-Seite ohne `xochitl`-Neustart verwendet werden (`evdev_codec.py`, gepaced Streaming in `live_inject_adapter.py` / `draw_live_evdev`, Default `dry_run=True`, mit eigenen MCP-Tests).
- `evdev`-Live-Injektion bleibt **kein** Default-Schreibweg (`annotate_page` bleibt strikt `delivery="file"` auf Kopien; `draw_live_evdev` startet immer mit `dry_run=True`).
- Neuen 16. Leseweg oder neue Kalibrierungsseiten bauen.
- `Atlas`-Root per `sys.path.insert(0, ...)` vor `site-packages` schieben (`atlas/mcp/` darf PyPI `mcp` niemals überschatten; nur `sys.path.append` oder `importlib`).

## 7. Pflichtformat für Delegations-Briefe

Jeder Worker-Brief muss genau diese **7 Felder** enthalten. Fehlt ein Feld, ist der Brief bzw. die Antwort ungültig:

1. `objective` — exakt ein messbares Ziel
2. `artifact` — exakte Zieldateien (Write-Boundary)
3. `done_criteria` — konkrete Prüfungen (inkl. Befehl / Chat-E2E)
4. `non_goals` — was ausdrücklich ausgeschlossen ist
5. `constraints` — Hash-Pinning, Privacy, Verbote, Timeouts
6. `nächster_schritt` — Übergabe-/Integrationsschritt nach Abschluss
7. `rückgabeformat` — exaktes JSON-/Feld-Schema ohne Prosa

## 8. Eval-Pflicht: Ohne Testung keine Implementierung (verbindlich)

> **Regel:** Kein neues MCP-Feature, kein Tool und keine Verhaltensänderung an `mcp/` wird angenommen oder gemergt, solange es nicht **vorher** lokal evaluiert wurde. Wenn ein kleines lokales Modell (`qwen3.6:35b-a3b-64k` über Hermes) das Tool sinnvoll bedienen kann, schafft es ein großes API-Modell sicher auch — genau dieser Härtetest verhindert Scope Creep und unbewiesenen Code.

### Pflichtablauf pro Feature
1. **Vor dem Merge:** Führe **beide Schichten** auf dem eingefrorenen Test-Snapshot (z. B. `Branch`-Seite) aus:
   - **MCP Direkt (Layer 1):** deterministischer Protokoll-Check (Striche, `prefix_identical`, `confidence: null`/Ehrlichkeit, `R01`/`R12`/`R16`).
   - **Lokales Hermes E2E (Layer 2):** `hermes chat --oneshot --provider ollama-launch -m qwen3.6:35b-a3b-64k` (0 API-Tokens, max. 2 parallel, kein Cloud-Fallback).
2. **Merge-Gate:** Merge nur bei **messbarer Verbesserung** und **0 neuen Regressionen** gegenüber der aktuellen Baseline.
3. **Pflichtfeld in der Commit-Message** (technisch erzwungen über `.githooks/commit-msg`):
   - Jede Commit-Message für Code-/Feature-Commits muss enthalten:
     - `Eval:` mit konkretem Ergebnis (z. B. `Eval: Branch 5x5 D=4.5/5 H=4.5/5 vs Baseline 4.0/5 (qwen3.6 lokal, 0 API-Tokens)`)
     - `Tests:` mit exaktem Befehl + Ergebnis (z. B. `Tests: pytest mcp/tests -> 112 passed`)
   - Reine Doku-/Hook-/Chore-Commits (`docs:`, `chore:`, `ci:`) dürfen ohne `Eval:` committet werden, wenn sie **keinen** Produktivcode unter `mcp/` oder `canonical_model.py` anfassen.
   - Kein `--no-verify` ohne explizites Owner-Okay.

### Aktivierung (einmal pro Clone)
```bash
git config core.hooksPath .githooks
```
