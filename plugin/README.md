# reMarkable Atlas — Plugin-Hülle

Dieses Verzeichnis ist die **harness-agnostische Hülle** um den bestehenden MCP-Server unter `../mcp/`. Der Server-Code, Adapter und Tests in `mcp/` bleiben unverändert; hier liegen nur Manifest, Launcher und Drop-in-Konfigurationen.

## Paketstruktur

| Pfad | Zweck |
|------|--------|
| `plugin.json` | Manifest (Name, Version, Starter-Prompts) für Antigravity-kompatible Installer |
| `mcp_config.json` | Standard-MCP-Eintrag für dieses Repo |
| `scripts/run_mcp.sh` | Symlink-sicherer Launcher (`PYTHONPATH` nur `mcp/`, CWD nie Atlas-Root) |
| `configs/` | Drop-in-Snippets für Claude Code, Cursor und Codex |

## MCP-Tools (14) — Kategorien

1. **health** — Transport und Erreichbarkeit des Tablets  
2. **lesen** — `read_page` (optional `device_page_path`, `wait_for_save_s` für BP-01), `list_ocr_engines`, `ocr_target`, `ocr_consensus`, `render_crop`, `find_notebook_pages`  
3. **schreiben** — `annotate_page` (`underline`/`tick`/`checkbox_tick`/`circle`/`strikethrough`, `preview_png_path` bei Dry-Run), `append_text` (Standard: `delivery=file`), `draw_live_evdev` (nahtloses Live-Schreiben ohne `xochitl`-Neustart, `dry_run=true` default); Stiftstrom: `watch_pen_start`, `watch_pen_read`, `watch_pen_stop` (BP-01 / MCP-R17)  
4. **dateien** — `push_page_safe` (Delta, SHA-256-Gates, Backup; `dry_run=true` default). Echter Push blockierbar mit **`REMARKABLE_ATLAS_DISABLE_PUSH=1`** (BP-02, xochitl-Neustart)  
5. **erstellen** — Workflow-Skills im Plugin (siehe `skills/`; nicht Teil dieser Manifest-Dateien)

Bekannte Baustein-Probleme: `BEKANNTE-PROBLEME.md` im Atlas-Worktree-Root.

## Installation

### Google Antigravity

Aus dem Atlas-Repo-Root (nach Merge von `plugin/`):

```bash
python3 plugin/scripts/install_plugin.py
```

Pfade in `mcp_config.json` / `configs/*` verweisen auf `atlas/plugin/scripts/run_mcp.sh`.

### Claude Code

Inhalt von `configs/claude-code.mcp.json` in die Claude-Code-MCP-Konfiguration übernehmen (oder Datei verlinken, je nach Harness-Doku).

### Cursor

Inhalt von `configs/cursor.mcp.json` in Cursor **MCP**-Einstellungen einfügen (`mcp.json`).

### Codex

Abschnitt aus `configs/codex.toml` in die Codex-Konfiguration (`[mcp_servers.remarkable-atlas]`) übernehmen.

### Hermes / andere stdio-MCP-Hosts

Gleicher Eintrag wie in `mcp_config.json`: `command` = absoluter Pfad zu `run_mcp.sh`, `args` = `[]`.

Umgebungsvariablen (optional):

- `REMARKABLE_ATLAS_MCP_DIR` — anderes `mcp/`-Verzeichnis  
- `REMARKABLE_ATLAS_PYTHON` — anderes Python (Default: `~/venvs/global/bin/python3`)  
- `REMARKABLE_ATLAS_DISABLE_PUSH=1` — **kein** echter Geräte-Push (Dry-Run weiter erlaubt); Schutz vor xochitl-Neustart und Rauswurf aus der offenen Seite (BP-02)

## Optionaler Companion

Für Bibliotheksverwaltung und komplementäre reMarkable-Workflows kann zusätzlich **[SamMorrowDrums/remarkable-mcp](https://github.com/SamMorrowDrums/remarkable-mcp)** eingerichtet werden. Atlas bleibt die Quelle für OCR, Canonical-Modell und sichere Schreib-/Push-Pfade.

## Abgrenzung

- **Nicht anfassen:** `mcp/`, `canonical_model.py`, interne Adapter-Tests.  
- **Diese Hülle** startet nur `python -m remarkable_atlas_mcp.server` mit Anti-Shadowing (kein Atlas-Root in `PYTHONPATH`).