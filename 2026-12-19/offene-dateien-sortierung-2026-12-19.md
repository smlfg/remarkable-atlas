# Offene Dateien — Sortierung (Stand 19.12.2026, 18:40)

Zweck: Jeder offene Posten bekommt genau eine Klasse. Nichts wurde gelöscht.
Nichts wurde committet. Jede Ausführung braucht Samuels Freigabe je Commit.

Ausgangslage: `atlas` hatte 329 untracked Dateien und 1 geänderte Datei.
Nach der `.gitignore`-Ergänzung (siehe Klasse B): 37 sichtbare untracked Dateien,
348 ignorierte Dateien, 3 geänderte Dateien (davon 2 aus dieser Sortierung).

Produkt-Repo: 1 untracked Datei (`mcp/uv.lock`), `main` 3 Commits ahead vs. `origin/main`.

## A. Commit-Kandidaten in `atlas` (Vorschlag, nicht ausgeführt)

| Posten | Was | Vorschlag |
| --- | --- | --- |
| `.githooks/commit-msg` | Eval-Gate-Hook (`AGENTS.md` §8) | Eigener Commit `chore(hooks): Eval-Gate commit-msg`. Danach `git config core.hooksPath .githooks` aktivieren. |
| `plugin/mcp_config.json` (geändert) | Zeiger auf Produkt-Repo statt `atlas/mcp` (1 Zeile, absolut) | Eigener Commit, gleiche Richtung wie Produkt-Commit `2d8da62` (18:06, „fix plugin config path“). Absoluter lokaler Pfad ist der bestehende Stil dieser Datei. |
| `.gitignore` (geändert, diese Sortierung) | `.archify/`, `bench/runs/`, `__pycache__/`, `.pytest_cache/`, `.venv/` | Mit den Doku-Updates in einem Commit `docs: Projektstruktur auf Produkt-Stand 19.12. aktualisieren`. |
| `PROJEKTSTRUKTUR.md` (geändert, diese Sortierung) | Produkt `a740cb8`, atlas `7011d3b`, Manifest gefunden, §4 neu | Gleicher Commit wie `.gitignore`. Reine Doku/Hook-Commits dürfen ohne `Eval:` laufen (§8), `Tests:`-Zeile mit `git status`-/Hash-Checks angeben. |
| `2026-12-19/*.md` | Transport-Inventur + diese Sortierliste | Mit dem Doku-Commit oder eigenem `docs:`-Commit. Die Inventur ist eine Momentaufnahme („Git-Status sauber“ galt nur damals). |

## B. Lokal behalten, ignoriert (bereits wirksam)

| Posten | Umfang | Warum ignoriert |
| --- | --- | --- |
| `.archify/` | 28 Dateien, 5,8 MB | Erzeugte Visualisierungen. Produkt-Repo ignoriert `.archify/` bereits. |
| `bench/runs/` | ~264 Dateien, 5,5 MB | Lauf-Artefakte vom 18.12. Produkt-Repo ignoriert `bench/runs/` bereits. |
| `__pycache__/`, `.pytest_cache/`, `.venv/` | laufend | Standard-Artefakte, wie im Produkt-Repo. |

## C. Sichtbar offen — Entscheidung je Posten nötig

| Posten | Umfang | Option 1 | Option 2 |
| --- | --- | --- | --- |
| `bench/agent/` (ohne `site/.git`) | 18 Dateien: Generator, Harness, Schema, Daten, Site-Texte | Eigenes Repo / separat pflegen (enthält mit `site/` ein verschachteltes Repo `smlfg/remarkable-agent-benchmark`, sauber) | In `atlas` committen, `site/`-Repo dabei ausklammern. Nicht mischen, bevor die Herkunft geklärt ist. |
| `2026-12-19/previews/` + `snapshots/` | 6 PNG, 9 `.rm`, 472 KB gesamt mit den `.md` | Ignorieren: `.gitignore` um `2026-12-19/previews/` und `2026-12-19/snapshots/` ergänzen, lokal als Belege behalten | Nach `bench/runs/2026-12-18/` einsortieren (dann ebenfalls ignoriert) |
| `MCP-Plugin für reMarkable - Claude.pdf` | 1 Datei, 1,3 MB | Prüfen, ob Duplikat von `2026-12-19/2026-12-18_mcp-plugin-remarkable-claude.txt` (73 KB). Wenn ja: löschen oder ignorieren | Als Referenz behalten und ignorieren (`*.pdf` wäre zu breit — nur diese Datei eintragen) |
| `2026-12-19/*.txt` | 1 Datei, 73 KB (Plugin-Transkript vom 18.12.) | Mit den `.md` committen (Klasse A) oder mit dem PDF zusammen entscheiden | — |

## D. Produkt-Repo (Vorschlag, nicht ausgeführt)

| Posten | Was | Vorschlag |
| --- | --- | --- |
| `mcp/uv.lock` | 296 KB, Lockfile zu `mcp/pyproject.toml` | Committen (Lockfiles werden versioniert). Eigener Commit mit `Eval:`/`Tests:` nach §8, wenn Code in `mcp/` berührt ist — hier nur Lockfile, trotzdem sauber begründen. |
| 3 Commits ahead (`2d8da62`, `b3c48da`, `a740cb8`) | `report_issue`-Merge, 17 Tools, Feature-5-Doku | Pushen erst nach Status-Prüfung (kein Tag auf roten Tests). `v0.5.1-rc1` ist nur Doku in `VERSIONS.md`, kein Tag. |

## E. Löschen — erst nach Merge-Liste, nichts blind löschen

- 33 Worktrees / 34 Branches in `atlas`: erst Liste „schon in `7011d3b` enthalten?“ erzeugen,
  dann nur die enthaltenen entfernen. Die drei Claude-Worktrees unter `pytest-of-samuelfleig/`
  sind Test-Artefakte und gehören nicht in die Produkt-Historie.
- Nichts aus Klasse B/C löschen, bevor A/D entschieden sind.

## Nächster Schritt (genau einer)

Samuel wählt für C und D. Danach: Klasse-A-Commits in `atlas`, dann Produkt-Push.
Bis dahin bleibt der Stand: sortiert, aber uncommittet.

## Ausführung am 19.12. abends (Nachtrag)

- Klasse A in `atlas` committet: `.githooks/commit-msg`, `plugin/mcp_config.json`,
  `.gitignore` + `PROJEKTSTRUKTUR.md` + die `.md`/`.txt` in `2026-12-19/`.
- `2026-12-19/previews/` und `snapshots/` sowie `bench/agent/site/` ignoriert (lokal behalten).
- PDF als verifiziertes Duplikat der `.txt` (gleicher Textanfang) in den Papierkorb bewegt.
- `bench/agent/` **nicht** committet: 2 rote Tests (`20 passed, 2 failed`) —
  H05-Order-Grader gibt 0.5 statt 1.0; Site-Prüfung scheitert im verschachtelten
  Site-Repo (`smlfg/remarkable-agent-benchmark`). Bleibt als ein offener Block stehen.
- Produkt-Repo **nicht** angefasst: frische ungeklärte Änderung an
  `mcp/remarkable_atlas_mcp/read_adapter.py` plus `mcp/uv.lock` und 3 ahead.
  Push erst, wenn dieser Arbeitsbaum geklärt ist.
