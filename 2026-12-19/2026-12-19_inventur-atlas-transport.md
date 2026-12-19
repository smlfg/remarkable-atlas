Die Inventur ist abgeschlossen (über `composer-2.5` Read-Only-Scans + eigene Verifikation). Es wurde **noch kein Code angelegt** (`atlas` Git-Status ist sauber) und **nichts auf dem Tablet verändert**.

---

## 1. Transport-Status heute (lesend geprüft)

- **USB-Kabel (`10.11.99.1`)**: **aktiv** — USB-Webinterface HTTP `200`, SSH `remarkable-usb` erreichbar (`Linux imx8mm-ferrari 6.12.49 aarch64`).
- **WLAN-SSH**: **heute nicht erreichbar** — `wlan0` auf dem Tablet hat aktuell keine IPv4-Adresse; in `~/.ssh/config` gibt es zudem noch keinen eigenen WLAN-Host-Alias neben `remarkable` (`10.11.99.1`).
- **Tailscale (`remarkable-ts`, `100.68.206.97:2022`)**: **offline** — laut `tailscale status` seit 41 Tagen offline, Port 2022 Timeout. (`remarkable-relay` über `hetzner-agent` scheitert aktuell an geändertem Host-Key von `167.233.28.242`).
- **Cloud (`rmapi`)**: **aktiv** — `rmapi ls` liefert Live-Ordnerliste.
- **Lokales Ollama (`localhost:11434`)**: **aktiv** — u. a. `glm-ocr:q8_0`, `qwen2.5vl:7b`, `lfm3-vl:latest`, `gemma4:26b` verfügbar.

---

## 2. Inventur-Tabelle (Studiums-Ordner, `remarkable-atlas`, `keepitsimple` & verlinkte Geschwister-Module)

> **Hinweis zu `remarkable-atlas` & Skill-Spiegeln:**
> - [atlas](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/atlas) enthält aktuell **keine ausführbaren Skripte**, sondern Portfolio-Doku ([README.md](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/atlas/README.md), [BESTAND-2026-11-17.md](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/atlas/BESTAND-2026-11-17.md), [skills-paper-pro.md](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/atlas/projekte/skills-paper-pro.md)) und verweist auf die getesteten Baustein-Repos im selben Eltern-Ordner (`budget`, `pur`, `underline`, `CherryPicking`, `algebra-agent`, `SchlangebeißtinSchwanz`). Diese direkten Code-Träger stehen unten mit in der Tabelle, da `keepitsimple` ausdrücklich **nicht** aufs Gerät schreibt.
> - Die Tablet-Skills unter [02_STUDIUM/skills](file:///Users/samuelfleig/Projects/02_STUDIUM/skills) sind laut `diff -rq` byte-identisch mit `~/.agents/skills/` (Ausnahme: [papier-abgleich](file:///Users/samuelfleig/.agents/skills/papier-abgleich/SKILL.md) liegt nur unter `~/.agents/skills`). Reine Policy-/Regel-Skills ohne eigenes CLI (`blatt-abnahme`, `blatt-keine-loesungen`, `blatt-layout-remarkable`, `blatt-lieferung-feedback`, `lernseiten-informatik`, `notebooklm-studium`, sowie das Duo `remarkable-mitschrift` in [U01](file:///Users/samuelfleig/Projects/02_STUDIUM/Uni-Betrieb/U01/testprofil/hhn-informatik/skills/remarkable-mitschrift/SKILL.md)) steuern nur Abläufe oder externe MCP-Calls.

| Pfad | Was es tut | Kategorie | Abhängigkeiten | Funktioniert heute |
|---|---|---|---|---|
| [auf_tablet.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/material-aufs-tablet/scripts/auf_tablet.py) | Konvertiert Material, löst Kursordner per `rmapi`, pusht per `rm_push.py` (Cloud-Fallback `rmapi put`) | schreiben | `python3`, `rmapi`, `material_to_pdf.py`, `rm_push.py` | **ja** (`--help` Exit 0, `rmapi` & Chrome ok) |
| [material_to_pdf.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/material-aufs-tablet/scripts/material_to_pdf.py) | Wandelt HTML-Folien (Zettel), PDF, Bilder, MD/DOCX/EPUB/PPTX in Tablet-PDFs | erstellen | `python3`, Google Chrome headless, `bs4`, `pymupdf`, `pandoc`, `Pillow` | **ja** (`--help` Exit 0, Chrome & `pymupdf` da) |
| [arbeitsblatt.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/uebungsblatt-erstellen/scripts/arbeitsblatt.py) | Baut A4-Übungsblatt-PDFs aus Markdown mit Pflicht-Schreiblinien | erstellen | `python3` (reine Stdlib) | **ja** (CLI-Check ok) |
| [rm_push.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/uebungsblatt-erstellen/scripts/rm_push.py) | Lädt PDF inkl. xochitl-Metadaten per `scp`/`ssh` hoch, startet `xochitl` neu, verifiziert Bytes | schreiben | `ssh`/`scp` (`remarkable-usb`/`remarkable-ts`/`remarkable-relay`), `rmapi stat` | **ja** (`--help` Exit 0, `remarkable-usb` & `rmapi` live) |
| [rm_pull.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/uebungsblatt-erstellen/scripts/rm_pull.py) | Holt `.rm` per `ssh`, rendert SVG + überlappende PNG-Streifen + `manifest.md` | lesen | `ssh`/`scp`, `~/.local/bin/rmc`, `rsvg-convert`, `Pillow` | **ja** (`--help` Exit 0, `rmc` & `rsvg-convert` da) |
| [serie_aufs_tablet.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/folienreihe-aufs-tablet/scripts/serie_aufs_tablet.py) | Batch-Pipeline für ganze HTML-Folienreihen inkl. Auto-Fit, QA-PNGs, Duplikatcheck, Push | schreiben | `python3`, `rmapi ls`, `pymupdf`, `material_to_pdf.py`, `rm_push.py` | **ja** (`--help` Exit 0) |
| [rm_rename.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/folienreihe-aufs-tablet/scripts/rm_rename.py) | Benennt Tablet-Dokumente per SSH direkt in `.metadata`/`.content` um + `xochitl`-Neustart | dateien | `ssh`/`scp`, `rmapi stat` (optional) | **ja** (`--help` Exit 0) |
| [lernseiten_bauen.py](file:///Users/samuelfleig/Projects/02_STUDIUM/skills/lernseiten/scripts/lernseiten_bauen.py) | Erzeugt Lernseiten-PDFs (5 Themen × 4 Stufen) mit Schreiblinien | erstellen | `python3`, Google Chrome headless | **ja** (`--help` Exit 0, Chrome da) |
| [sync.py](file:///Users/samuelfleig/Projects/02_STUDIUM/1.Semester-AKI-HNH/tools/studium_sync/sync.py) (+ `adapters.py`, `engine.py`) | Spiegelt reMarkable-Ordner via `rmapi` nach `_tablet/remarkable/` + Git-Manifest | dateien | `python3`, `rmapi`, `git` | **nein** (`studium_sync`-Suite: 5 Failures, 4 Errors von 13 Tests) |
| [uni.py](file:///Users/samuelfleig/Projects/02_STUDIUM/1.Semester-AKI-HNH/tools/uni.py) | Zeigt Studien-Sync-Status inkl. `rmapi account` | dateien | `python3`, `rmapi` | **ja** (`--help` Exit 0) |
| [abgleich.py](file:///Users/samuelfleig/Projects/02_STUDIUM/1.Semester-AKI-HNH/_welle3/abgleich.py) | Live-Soll-Ist-Abgleich `rmapi ls -l` vs. lokale Manifeste | lesen | `python3`, `rmapi`, `studium_sync` | **nein** (kein CLI-Parser, läuft sofort los / Timeout bei `--help`) |
| [live_mirror.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/keepitsimple/live_mirror.py) | Streamt Live-Stift-Events (`evdev` via SSH) oder `.bin`-Replay → `StrokeBuilder` + PNG | lesen | `python3`, `Pillow`, `ssh` | **ja** (`--help` Exit 0, `keepitsimple` Funktions-Tests 440/440 grün) |
| [tutor_console.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/keepitsimple/tutor_console.py) | Live-Konsole Port 8765: `live_mirror` → Ink-Crop → Ollama-VLM-OCR | lesen | `live_mirror`, `transcript`, `trigger`, `Pillow`, Ollama | **ja** (`--help` Exit 0, Crop-Tests grün, Ollama live) |
| [read_stream.sh](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/keepitsimple/read_stream.sh) | Pollt `.rm`-Seite per SSH und speichert byte-exakte Snapshots + `index.tsv` | lesen | `bash`, `ssh`, `sha256` auf Tablet | **ja** (`bash -n` ok) |
| [rm2json.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/keepitsimple/rm2json.py) | Konvertiert `.rm` per `algebra-agent`-`.venv` in Fixture-JSON + Probe-PNGs | erstellen | `algebra-agent/.venv`, `rmscene` | **ja** (`--help` Exit 0, `algebra-agent` 9/9 Verträge grün) |
| [compare_strokes.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/keepitsimple/compare_strokes.py) | Vergleicht gespeicherte `.rm`-Seite vs. Live-`evdev`-Stream | lesen | `live_mirror`, `algebra-agent`, `rmscene` | **ja** (`--help` Exit 0) |
| [bench/reader.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/keepitsimple/bench/reader.py) (+ `arena/run.py`) | Offline-OCR-Benchmark & Tutor-Arena (nur Host-Dryrun, kein Schreiben aufs Tablet) | lesen | `live_mirror`, `tutor_console`, Ollama | **ja** (`--help` Exit 0; nur `tests/test_layout.py` im Root rot wg. `.pytest_cache`/`.worktrees`) |
| [rm-usb-ui/server.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/rm-usb-ui/server.py) | Lokaler HTTP-Proxy & Browser-UI auf `http://10.11.99.1` (Dateiliste, PDF-Vorschau, Upload) | dateien | `python3` Stdlib, USB-Web `10.11.99.1` | **ja** (`4/4` Unittests grün, `10.11.99.1` HTTP 200) |
| [budget/device.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/budget/budget/device.py) (+ `delta.py`, `cli.py`) | Minimales Byte-Delta-Fetch/Push per SSH (`TX_SCRIPT`: `xochitl` stop/backup/append/verify) | schreiben | `python3` Stdlib, `ssh`/`scp`, `sha256sum` | **ja** (`41/41` Unittests grün mit `-t .`) |
| [pur/rmpage.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/pur/pur/rmpage.py) (+ `workflow.py`, `render.py`) | Liest v6 `.rm` (`read_page`/`read_text`) und hängt Text (`RootTextBlock`) byte-erhaltend an | schreiben | `rmscene>=0.8`, `Pillow`, optional Ollama | **ja** (`31/31` Unittests grün) |
| [underline_agent/write.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/underline/underline_agent/write.py) (+ `page.py`, `device.py`) | Parst `.rm`-Zeilen, plant Geometrie, hängt Unterstreichungen/Haken in Agent-Layer byte-erhaltend an | schreiben | `rmscene`, `Pillow`, `ssh` | **ja** (`54/54` Unittests grün) |
| [CherryPicking/transport.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/CherryPicking/src/cherry/transport.py) (+ `ink.py`, `render.py`, `pen.py`) | SSH-Fetch mit SHA-256-Gate, `rmscene`-Ink-Auslesen, PNG-Rendering (`--write` deaktiviert) | lesen | `rmscene>=0.8`, `Pillow`, `ssh` | **ja** (`201/201` pytest grün) |
| [algebra-agent/rm_page.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/algebra-agent/src/algebra_agent/rm_page.py) (+ `inject.py`, `rm_watch.py`) | `.rm`-Stroke-Append + `evdev`-Live-Injektion + Watch-Digest-Gate | schreiben | `algebra-agent/.venv`, `rmscene`, `ssh` | **ja** (`9/9` `contract_check.py` grün) |
| [SchlangebeißtinSchwanz/tablet_bridge.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/SchlangebeißtinSchwanz/tablet_bridge.py) (+ `proven_stack.py`, `vlm_reader.py`) | Live-`evdev` (`event2`), Delta-Append, TexTeller+GLM-Stack (`proven_stack.py`) | schreiben | `rmscene`, `ssh`, `MinimalreMarkableOCRPipeline` | **nein** (`pytest`: 1 Failed in `test_human_mode.py`, 17 Passed) |
| [MinimalreMarkableOCRPipeline/ocr/formula.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/MinimalreMarkableOCRPipeline/ocr/formula.py) (+ `pipeline.py`, `tablet/runonce.sh`) | Formel-OCR (TexTeller + Ollama `glm-ocr:q8_0` + SymPy-Coherence) und Fließtext-OCR (Tesseract) | lesen | `.venv_structure`, `.venv_tt`, `tesseract`, Ollama | **ja** (Imports in `.venv_structure`/`.venv_tt` & Syntax ok) |
| [papier-main-test/tools/rm-pull.sh](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/.agent-control/papier-main-test/tools/rm-pull.sh) (+ `rm-push.sh`, `rm-preview.sh`, `rm_svg_fit.py`) | SSH-Notebook-Pull, leer-seiten-geprüfter `.rm`-Push, Chrome-SVG-Vorschau | dateien | `ssh`, `rmc`, Google Chrome | **ja** (`bash -n` & `py_compile` ok) |
| [papier-main-test/tools/rm-draw.py](file:///Users/samuelfleig/Projects/01_WORK/Remarkable/.agent-control/papier-main-test/tools/rm-draw.py) | Malt Boxen, Pfeile und Hershey-Text in `.rm` | erstellen | `rmscene`, `HersheyFonts` | **nein** (`ModuleNotFoundError: No module named 'HersheyFonts'`) |

*(Hinweis: `keepitsimple`-Suite lief 440/441 grün; einziger Fehler ist der Governance-Test `tests/test_layout.py` wegen `.pytest_cache` und `.worktrees` im Ordner-Root. In `SchlangebeißtinSchwanz` scheiterte `test_two_turns_tutor_never_reads_itself_and_never_overwrites_ink`.)*

---

## 3. Prior-Art-Prüfung: Bestehende reMarkable-MCP-Server

Auf deinem System ist bereits **`remarkable-mcp` v2.1.0** (`SamMorrowDrums/remarkable-mcp`) unter `~/.local/bin/remarkable-mcp` per `uv tool` installiert (und taucht auch in `~/.hermes/spawn-ledger.json` und dem `remarkable-mitschrift`-Skill auf).

| Projekt (GitHub) | Stack & Lizenz | Stand | Paper Pro / SSH / Write | Deckt deine 5-Tool-Struktur ab? |
|---|---|---|---|---|
| **`SamMorrowDrums/remarkable-mcp`** | Python, `mcp>=2.3` (MIT) | Aktiv (Push 18.12.2026) | **Ja** (`rmscene`, `SceneInfo.paper_size`, append-only `.rm` in `strokes.py`, `xochitl`-Restart-Counter-Reset, PyMuPDF-Rendering, Tesseract/Google Vision, `remarkable_upload`, `remarkable_markdown_to_pdf`, `remarkable_mkdir/move/rename/delete`, `remarkable_author`) | **Teilweise** — Transport wird beim Start starr gewählt (`--ssh` vs. `--usb` vs. Cloud, keine automatische Kaskade USB → WLAN → Tailscale). Kein `health`-Precondition-Tool, stattdessen ~15 Einzeltools ohne `{ergebnis, methode, fehlgeschlagen}`-Strategie-Fallback, kein Live-`evdev`/TexTeller/`arbeitsblatt.py`. |
| **`wavyrai/rm-mcp`** | Python, `mcp>=2.3` (MIT) | Aktiv (Push 01.12.2026) | **Nein** (nur reMarkable Cloud API; kein SSH/USB-Kabel, kein natives `.rm`-Schreiben, kein Löschen) | **Nein** — fällt ohne Cloud-Sync aus. |
| **`praveensehgal/remarkable-mcp`** | Python (MIT) | Älter (Push 01.07.2026) | Älterer Fork von SamMorrowDrums (`remarkable-mcp-rw`), noch mit `cairosvg`/`weasyprint` | **Nein** — durch `SamMorrowDrums/remarkable-mcp` überholt. |
| **`iniphi/remarkable-mcp`** | Python | Push 01.11.2026 | **Nein** — README warnt explizit: nur reMarkable 2 (`1404x1872`), skaliert auf Paper Pro falsch, nur `rmapi` Cloud | **Nein**. |

**Entscheidung (`ADAPT` / `INTEGRATE`, kein blinder Neubau):**
Wir können **`SamMorrowDrums/remarkable-mcp` (aktuelle Version) nicht 1:1 als fertigen Server übernehmen**, weil dir drei Kernforderungen fehlen (Transport-Kaskade `health`, genau 5 FastMCP-Tools mit geordneten Fallback-Strategien und dein `{ergebnis, methode, fehlgeschlagen}`-Vertrag sowie deine lokalen Skripte wie `live_mirror`, `rm_pull`, `arbeitsblatt`, `material_to_pdf`, `budget`/`pur`/`underline`).
Aber wir **integrieren/importieren** bewährte Bausteine daraus (z. B. USB-Web-Client, `xochitl`-Restart-Schutz, `rmscene`/PyMuPDF-PDF-Rendering) bzw. nutzen deine bereits grünen lokalen Skripte direkt als Strategien unter einer dünnen **FastMCP-Schicht** in `atlas/mcp/`.

---

## 4. Vorschlag für die 5 Tools & Strategien (nur aus `ja`-Einträgen)

1. **`health` (Voraussetzung + Transport-Resolver)**
   - Testet nacheinander mit kurzem Timeout (~2–3 s):
     1. **USB-Kabel (`10.11.99.1`)**: SSH (`remarkable-usb` / `root@10.11.99.1`) + USB-Web (`http://10.11.99.1/documents/`).
     2. **SSH im WLAN**: konfigurierter WLAN-Host/IP (z. B. `REMARKABLE_WLAN_HOST`, sofern gesetzt/erreichbar).
     3. **Tailscale**: SSH auf `remarkable-ts` (`100.68.206.97:2022`).
     *(Optionaler Status-Hinweis zu `rmapi` Cloud für reine Datei-Fallbacks, ohne die 3er-Kette aufzuweichen).*
   - Gibt den ersten funktionierenden Transportweg + Detailstatus aller geprüften Wege zurück; alle anderen Tools nutzen diesen aktiven Transport.

2. **`read_page`** (max. 4 Strategien, je mit Timeout → `{ergebnis, methode, fehlgeschlagen}`):
   1. **`.rm` direkt (`rmscene` / Live-Snapshot)**: `CherryPicking.ink` / `pur.rmpage` (Typed Text + Strich-Struktur direkt aus `.rm`, ggf. kombiniert mit `live_mirror` für Live-Buffer).
   2. **PDF-/Streifen-Export (`rmc` + `rsvg-convert` / PyMuPDF)**: `rm_pull.py` bzw. `papier-main-test/tools/rm-pull.sh` → gerenderte PNG-Streifen + Textlayer.
   3. **OCR (lokal)**: `MinimalreMarkableOCRPipeline` (`ocr.formula` mit TexTeller + `glm-ocr:q8_0` für Mathe / `ocr.pipeline` mit Tesseract für Text).
   4. **VLM (lokal)**: Ollama Vision (`qwen2.5vl:7b` / `gemma4:26b` via `tutor_console`/`pur.llm`-Muster).

3. **`write_page`** (max. 4 Strategien):
   1. **Byte-erhaltender Strich-/Marker-Append**: `underline_agent` (`write.py` + `budget/device.py` TX-Guard).
   2. **Byte-erhaltender Textblock-Append**: `pur` (`pur.rmpage.append_text` + `budget/device.py`).
   3. **Dokument-Upload direkt in `xochitl` via SSH**: `rm_push.py` (kopiert PDF + Metadaten + `xochitl`-Restart + Byte-Verifikation).
   4. **USB-Web / Cloud-Upload-Fallback**: `rm-usb-ui` HTTP-POST auf `10.11.99.1` (bei USB) bzw. `rmapi put` (wenn kein SSH-Writeback greift).

4. **`manage_files`** (max. 4 Strategien):
   1. **Direkt über aktiven SSH-Transport (`xochitl`)**: Auflisten, Suchen, Metadaten lesen, Umbenennen (`rm_rename.py`), Verschieben/Löschen.
   2. **USB-Webinterface (`10.11.99.1`)**: `rm-usb-ui`-Client-Logik (Listen, Download, Upload – Firmware bietet kein Move/Mkdir/Rename).
   3. **Cloud (`rmapi`)**: `ls`, `stat`, `get`, `mv`, `mkdir`, `rm` über `rmapi`.

5. **`create_document`** (max. 4 Strategien):
   1. **Übungsblatt mit Schreiblinien**: `arbeitsblatt.py` (Markdown → PDF mit Pflicht-Linien).
   2. **Lernseiten (Themen × Stufen)**: `lernseiten_bauen.py` (HTML/Chrome → PDF).
   3. **Allgemeines Lernmaterial / Folien**: `material_to_pdf.py` (HTML-Foliensatz, MD, Bilder, PDF-Auszug, Office → PDF).
   4. **Leeres/getipptes natives `.rm`-Notizbuch**: `rmscene` `simple_text_document` (analog `SamMorrowDrums/notebooks.py`), falls ein natives `.rm`-Notizbuch statt PDF gewünscht ist.

---

**Nächster Schritt:** Wenn du mit dieser Inventur, dem `ADAPT`-Ansatz (keine Übernahme eines fremden Servers als Ganzes, sondern dünne `FastMCP`-Hülle um deine funktionierenden Skripte + `rmscene`/USB-Web) und den 5 Strategien-Ketten einverstanden bist, sag kurz Bescheid (und gern auch, falls es für **WLAN-SSH** bereits einen bestimmten Hostnamen/eine feste IP gibt), dann baue ich `mcp/` in `remarkable-atlas`.total 27816
drwxr-xr-x@ 52 samuelfleig  staff     1664 Dec 18 20:01 .
drwxr-xr-x@  5 samuelfleig  staff      160 Dec 18 16:08 ..
-rw-r--r--@  1 samuelfleig  staff     7240 Dec 18 18:05 brief_1.txt
-rw-r--r--@  1 samuelfleig  staff     5842 Dec 18 18:05 brief_2.txt
-rw-r--r--@  1 samuelfleig  staff     6452 Dec 18 19:13 brief_2a_1.txt
-rw-r--r--@  1 samuelfleig  staff     4686 Dec 18 19:13 brief_2a_2.txt
-rw-r--r--@  1 samuelfleig  staff     3332 Dec 18 19:13 brief_2a_3.txt
-rw-r--r--@  1 samuelfleig  staff     3573 Dec 18 19:13 brief_2b_1.txt
-rw-r--r--@  1 samuelfleig  staff     3923 Dec 18 19:13 brief_2b_2.txt
-rw-r--r--@  1 samuelfleig  staff     7603 Dec 18 18:05 brief_3.txt
-rw-r--r--@  1 samuelfleig  staff     7478 Dec 18 19:18 brief_grok_integrate.txt
-rw-r--r--@  1 samuelfleig  staff     6000 Dec 18 20:01 brief_grok_wave3.txt
-rw-r--r--@  1 samuelfleig  staff     3946 Dec 18 19:08 brief_model_v3.txt
-rw-------@  1 samuelfleig  staff   268860 Dec 18 18:40 claude.json.bak
-rw-r--r--@  1 samuelfleig  staff     2795 Dec 18 18:41 claude_mcp_test.json
-rw-r--r--@  1 samuelfleig  staff     2598 Dec 18 19:31 claude_wave2_test.json
-rw-r--r--@  1 samuelfleig  staff    61024 Dec 18 16:14 decoded_inventories.txt
-rw-r--r--@  1 samuelfleig  staff    12685 Dec 18 17:55 freeze_corpus_20.py
-rw-------@  1 samuelfleig  staff     6998 Dec 18 18:40 hermes_config.yaml.bak
-rw-r--r--@  1 samuelfleig  staff      530 Dec 18 18:44 hermes_mcp_test.txt
-rw-r--r--@  1 samuelfleig  staff    34161 Dec 18 16:14 inv_atlas_siblings.json
-rw-r--r--@  1 samuelfleig  staff    32276 Dec 18 16:14 inv_keepitsimple.json
-rw-r--r--@  1 samuelfleig  staff    17480 Dec 18 16:14 inv_studium.json
drwxr-xr-x@  9 samuelfleig  staff      288 Dec 18 17:50 previews
-rw-r--r--@  1 samuelfleig  staff    12757 Dec 18 18:40 read_20_report.json
-rw-r--r--@  1 samuelfleig  staff     5950 Dec 18 17:25 review_canonical.json
-rw-r--r--@  1 samuelfleig  staff     1319 Dec 18 17:57 review_v2.json
-rw-r--r--@  1 samuelfleig  staff    18459 Dec 18 19:52 run_20_composer_extractors.py
-rw-r--r--@  1 samuelfleig  staff     5307 Dec 18 17:45 survey_candidates.py
drwxr-xr-x@  4 samuelfleig  staff      128 Dec 18 18:53 tablet_probe
-rw-r--r--@  1 samuelfleig  staff     8296 Dec 18 17:22 verify_canonical_model.py
-rw-r--r--@  1 samuelfleig  staff    11874 Dec 18 18:00 verify_corpus_20.py
-rw-r--r--@  1 samuelfleig  staff     7202 Dec 18 18:36 verify_live_20_read_page.py
drwxr-xr-x@ 43 samuelfleig  staff     1376 Dec 18 20:00 wave3_composer
-rw-r--r--@  1 samuelfleig  staff      624 Dec 18 18:18 worker_1.json
-rw-r--r--@  1 samuelfleig  staff   337170 Dec 18 18:29 worker_1.jsonl
-rw-r--r--@  1 samuelfleig  staff       21 Dec 18 18:07 worker_2.json
-rw-r--r--@  1 samuelfleig  staff  1456842 Dec 18 18:28 worker_2.jsonl
-rw-r--r--@  1 samuelfleig  staff    48523 Dec 18 18:30 worker_2_fix1.jsonl
-rw-r--r--@  1 samuelfleig  staff   593219 Dec 18 19:16 worker_2a_1.jsonl
-rw-r--r--@  1 samuelfleig  staff   365717 Dec 18 19:15 worker_2a_2.jsonl
-rw-r--r--@  1 samuelfleig  staff   390607 Dec 18 19:15 worker_2a_3.jsonl
-rw-r--r--@  1 samuelfleig  staff   439381 Dec 18 19:17 worker_2b_1.jsonl
-rw-r--r--@  1 samuelfleig  staff   372448 Dec 18 19:17 worker_2b_2.jsonl
-rw-r--r--@  1 samuelfleig  staff      728 Dec 18 18:20 worker_3.json
-rw-r--r--@  1 samuelfleig  staff   752636 Dec 18 18:31 worker_3.jsonl
-rw-r--r--@  1 samuelfleig  staff   394869 Dec 18 18:33 worker_3_fix1.jsonl
-rw-r--r--@  1 samuelfleig  staff   193951 Dec 18 18:35 worker_3_fix2.jsonl
-rw-r--r--@  1 samuelfleig  staff   228611 Dec 18 18:39 worker_3_fix3.jsonl
-rw-r--r--@  1 samuelfleig  staff  1660718 Dec 18 19:28 worker_grok_integrate.jsonl
-rw-r--r--@  1 samuelfleig  staff  5846582 Dec 18 20:23 worker_grok_wave3.jsonl
-rw-r--r--@  1 samuelfleig  staff   492172 Dec 18 19:11 worker_neon_model_v3.jsonl