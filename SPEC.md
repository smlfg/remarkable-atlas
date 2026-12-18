# SPEC — Verbindliche Tool-Verträge (`remarkable-mcp`)

## 0. Reflexion: Fehler → Ursache → Regel

| # | Befund aus Real-Test | Konkrete Ursache (Entscheidung + Datei) | Verbindliche Regel |
|---|---|---|---|
| 1 | `read_page` lieferte ~506k Zeichen (voller Seiten-Dump statt Zusammenfassung) | Welle-1-Orchestration fror nur `CanonicalPage`-Klassen ein, aber keinen Tool-Antwortvertrag; `server.py` (`read_page_impl`) und `read_adapter.py:585` dumpten `page.model_dump()` inkl. aller Punkt-Tripel (`strokes`). Selbst nach `compact_dump` (14,8 KB) blieben redundante `stroke_ids` + Textduplikate. | Standard-Antwort von `read_page` ist ein begrenztes **Summary** (`include_strokes=false` default, `stroke_ids` in Zusammenfassung kürzen/weglassen). Volle Roh-Striche nur bei explizitem Opt-in. |
| 2 | OCR ohne Warnung: erste nicht-leere Engine gewann, Confidence fest verdrahtet (`0.85`/`0.78`), kein Ehrlichkeits-Flag | Orchestration übernahm `if text.strip(): return ...` in `read_adapter.py:476` sowie hart codierte Zahlen `0.85`/`0.78` in `read_adapter.py:328,389` und `ocr_engines.py:319,437`. Apple Vision lieferte Buchstabensalat und stoppte damit `glm_ocr`/`qwen2_5vl` vorab. | Confidence darf **nur gemessen** oder **`null`** sein. Ungeprüfter/unsicherer Text muss `uncertain: true` tragen und darf nicht als Fakt ausgegeben werden. |
| 3 | Ziele nur in `paper_px`-Koordinaten; `"Zeile 3"` / Wort-Text nicht auflösbar | Orchestration übernahm `ElementRef(element_id=...)` / `FreeRect` / `FreePoint` aus `canonical_model.py` (`CanonicalPage.resolve`) + `server.py` (`_parse_target`) ohne Zeilen-Index- oder Textsuch-Auflösung. | Ziele müssen per `element_id`, **Zeilen-Index**, **Textsuche** und freiem Rechteck/Punkt auflösbar sein. `read_page` liefert dafür stabile, direkt auffindbare IDs. |
| 4 | Dry-Run ohne Vorschau-Bild; Geometrie-Verengung ohne Begründung in `metrics` | `annotate_page_impl` (`server.py:376-386`) gibt bei `dry_run=True` nur `strokes` + rohe `metrics` zurück (kein gerendertes Vorschau-PNG, keine Begründung für Verkleinerung/Schrittweite/Abbruch). | `annotate_page(dry_run=True)` liefert zwingend ein **Vorschau-PNG** der geplanten Striche plus begründete `metrics` je Geometrie-Entscheidung. |
| 5 | Tablet nur in `health`; Lesen/Schreiben nur auf lokalen `.rm`-Dateien | Stillschweigendes Orchestration-Descope: Transport-Resolver (`transport.py`) wurde nur in `health` verdrahtet; `read_page`/`annotate_page` arbeiteten ohne Transport-Kopplung nur auf lokalem `rm_path`. | `health` ist Vorbedingung für alle Tablet-Tools; Transport-Auflösung, Lesen, Schreiben und Upload greifen über denselben aktiven Transport zusammen (Schreiben/Upload getrennt). |
| 6 | Grüne Modul-Tests, aber echte Wege (Datei schreiben, `tick`/`circle`, Gerät) + Konsens-Ehrlichkeit ungetestet | Orchestration nahm Teil-Adapter anhand gemockter Modul-Tests ab (`test_server.py`, `test_read_adapter.py`) statt per Chat-E2E am echten Tool-Aufruf. **Zusatzbefund `ocr_consensus.py:57,316,333`:** `SequenceMatcher >= 0.80` setzt `agreed: true` und stützt `confidence` — String-Ähnlichkeit ≠ Richtigkeit (zwei halluzinierende Engines wirken sicher). | Modul-Tests genügen nie. Abnahme je Tool nur über frischen **Chat-E2E**. `agreement` ist strikt von `confidence` getrennt; Konsens gilt nur bei exakt/normalisiert gleichem Text. |

**Orchestrierungs-Ursachen auf einen Blick:**
1. Vertrag galt nur fürs Datenmodell (`canonical_model.py`), nicht fürs MCP-Antwortformat (Größenlimit, Summary-Sicht, Vorschau-PNG).
2. Abnahme stützte sich auf isolierte Modul-Tests mit Mocks statt auf frische Chat-E2E-Durchläufe.
3. Transport-/Tablet-Anbindung wurde zwischen `health` und `read_page`/`annotate_page`/`push_page_safe` stillschweigend abgekoppelt.

### Anhang: Methoden M01–M20

Kompakte Übersicht der Wave-3-Methoden. Bestehender §0-Text bleibt gültig. Chat-E2E bleibt die Abnahme; diese Tabelle ist der Methodenindex.

| ID | Methode | Anker | Modul |
|---|---|---|---|
| M01 | Summary statt Dump (`summary=True`, ohne Roh-Striche und ohne `stroke_ids`-Listen) | §2 | `read_adapter.py`, `server.py` |
| M02 | Run-Manifest mit SHA-256, optional `run_dir` | §2 | `read_adapter.py` |
| M03 | `token_estimate` aus PNG-IHDR, Byte/Request-Meter | §2 | `read_adapter.py`, `render_crop.py`, `ocr_engines.py` |
| M04 | Ungemessene Confidence ist `null` (keine fest verdrahteten Konstanten) | §3 | `ocr_engines.py`, `read_adapter.py` |
| M05 | Kohärenz-Reparatur nur mit Beweis und `repair`-Spur, erzwingt `uncertain` | §3 | `ocr_coherence.py` |
| M06 | `status=undetermined`, `alt`, bis zu 3 `candidates` mit BBox | §3 | `ocr_consensus.py`, `read_adapter.py` |
| M07 | `agreement` getrennt von `confidence`; `agreed` nur bei normalisiert gleichem Text | §3 | `ocr_consensus.py`, `read_adapter.py` |
| M08 | Gold-Metriken (`sympy_equal`, `must_not_claim`) getrennt von Agreement | §3, §6 | `gold_benchmark.py` |
| M09 | Elemente `{id, index, kind, text, uncertain, legible, bbox, ocr_attempts}` | §2 | `read_adapter.py` |
| M10 | `line_index` und `render_crop(indexed=True)` | §4 | `target_resolve.py`, `render_crop.py` |
| M11 | `normalized_box` 0..1 nach paper_px | §4 | `target_resolve.py` |
| M12 | Crop = Vereinigung der Zielstriche plus pad; Formelhöhe 128 für `glm_ocr` und `texteller_formula` | §4 | `read_adapter.py`, `render_crop.py`, `ocr_engines.py` |
| M13 | `annotate_page(dry_run=True)` schreibt `preview_png_path`, kein `.rm` | §5 | `server.py`, `read_adapter.py` |
| M14 | `metrics`: `fraction`, `step_down`, `pad_x`, `pad_y`, `min_clearance`, `decision_reason` | §5 | `server.py` |
| M15 | Overlay-QA `iou`/`coverage`; kein grüner Haken auf unsicherer Zeile | §5 | `server.py` |
| M16 | `push_page_safe` koppelt an `health()` und deklariert `maturity=host_only` | §1, §5 | `push_adapter.py` |
| M17 | Einheitliches SHA-Präfix-Gate für `append_text` und `annotate_page` | §5 | `digest_gate.py` |
| M18 | `read_page(device_page_path=...)` holt einen Read-only-Snapshot über `health()` | §1 | `transport.py`, `server.py` |
| M19 | `live_inject` abgelehnt mit Kalibrierungs- und SHA-Begründung | §5 | `delivery_policy.py` |
| M20 | Host-Abnahme in `mcp/tests/test_wave3_spec_compliance.py`; Chat-E2E bleibt Owner-Schritt | §6 | `mcp/tests/` |

Chat-E2E-Skripte bleiben der Owner-Schritt aus §6. Die mechanische Vorprüfung ist `pytest mcp/tests`.

---

## 1. `health` — Transport-Vorbedingung

- Prüft geordnet: `usb` (`10.11.99.1` / `remarkable-usb`) → `remarkable-wlan` → `remarkable-ts`.
- Erster erfolgreicher Probe-Weg definiert den aktiven Transport für alle übrigen Tools.
- Kein Schreib- oder Tablet-Tool darf Transport stillschweigend umgehen. Schlagen alle 3 Wege fehl, gibt `health` `reachable: false` plus `fehlgeschlagen: [{methode, grund}]` zurück; Tablet-Aktionen brechen sauber ab.

## 2. `read_page` — Antwortvertrag & Größenlimit

- **Standardmodus = Summary:**
  - `include_strokes: false` ist verbindlicher Default.
  - Liefert kompakte Struktur: `text`, `regions`/`blocks`/`lines` mit stabilen `element_id`s, 0-basiertem `index`, `bbox`, `ocr_attempts`, `uncertain`-Flag und optional `png_path`.
  - Redundante Rohdaten (`strokes`, volle Punktlisten, doppelte Textblöcke, unnötige 150er-`stroke_ids`-Listen im Chat-Standard) werden weggelassen oder auf `stroke_count` gekürzt; **hartes Größenlimit im Summary-Modus (`<= 30 KB`)**.
- **Rohdaten-Modus:** `include_strokes: true` nur bei explizitem Aufruf, nie als Chat-Default.

## 3. Confidence- & Konsens-Regel (Ehrlichkeitspflicht)

- `confidence` muss **gemessen** (z. B. kalibriertes Token-/Logprob-/Char-Maß einer Engine) oder **`null`** sein. Fest verdrahtete Konstanten (`0.85`, `0.78`) sind verboten.
- `agreement` (Ähnlichkeit zwischen Engines) ist ein **separates Feld** (`float | null`) und **hebt `confidence` niemals an**.
- `agreed: true` ("mindestens 2 Engines gleich") gilt ausschließlich bei **exakt bzw. whitespace-/case-normalisiert identischem Text** von mindestens 2 unabhängigen Engines — nicht bei fuzzy `SequenceMatcher >= 0.80`.
- Fehlt ein gültiger Konsens oder liegt kein gemessener Wert über Schwelle vor, ist **`uncertain: true`** Pflicht. Text mit `uncertain: true` darf im Tool-Output und vom Agenten niemals als gesicherter Fakt ausgegeben werden.

## 4. Ziele & Crop-BBoxen

- **Unterstützte Zielangaben** (in `read_page` auffindbar, in `ocr_target`, `ocr_consensus`, `render_crop`, `annotate_page`, `append_text` direkt verwendbar):
  1. `element_id` (aus dem `read_page`-Baum),
  2. Zeilen-Index (`index`, z. B. `"Zeile 3"` / `line_index=3`),
  3. Textsuche (`query` auf erkanntem `Line.text` inkl. sauberer Fehler bei fehlender/mehrdeutiger Übereinstimmung),
  4. Notausgang `rect` (`FreeRect`) / `point` (`FreePoint`).
- **Crop-BBox-Regel:**
  - Eine Crop-BBox wird stets als **Vereinigung (Union) aller zugehörigen Ziel-Striche plus `pad`** berechnet — niemals gegen fixe Seiten-/Zeilen-Höhenwerte (`y1`) abgeschnitten.
  - Striche innerhalb des Ziel-Satzes dürfen am Rand des gerenderten Crops nicht beschnitten werden.

## 5. `annotate_page`, `append_text`, `push_page_safe`

- `delivery="file"` ist Standard; `live_inject` (`evdev`) nur explizit und ohne Farbe/Scroll.
- **Dry-Run (`dry_run=True`):**
  - Liefert immer ein **Vorschau-PNG** (`preview_png_path`) mit gezeichneten Bestandsstrichen + geplantem Agentenstrich.
  - Liefert in `metrics` eine **explizite Begründung** für jede Geometrie-Entscheidung (z. B. gewählte `fraction`, `step_down`, Padding-Stufe, Abstand `min_clearance` oder Ablehnungsgrund `no_free_space`).
- **Trennung Schreiben vs. Upload:**
  - `annotate_page` / `append_text` erzeugen ausschließlich eine lokale Ausgabedatei.
  - Gerätetransfer läuft getrennt über `push_page_safe` (`budget` `push_delta`, `dry_run=True` default, Präfix-Gate + SHA-256-Konflikt-Gate + Backup auf dem Gerät) bzw. Bibliotheksverwaltung über `SamMorrowDrums/remarkable-mcp`.

## 6. Fertig-Kriterien je Tool (Chat-E2E Pflicht)

Kein Tool gilt allein wegen grüner Unit-Tests als fertig. Jedes Tool benötigt einen bestandenen **Chat-E2E-Test** mit einem frischen Agenten (Claude Code / Hermes) gegen eine eingefrorene Corpus-Seite:

| Tool | Chat-E2E-Abnahme (frischer Agent) |
|---|---|
| `health` | Frischer Agent ruft `health` auf, erhält aktiven Transport (`usb`/`wlan`/`tailscale`) oder saubere Fehlerliste ohne Absturz. |
| `read_page` | Aufruf auf Corpus-Seite liefert kompaktes Summary (`<= 30 KB`, `strokes=[]`), echte `ocr_attempts`, korrektes `uncertain`-Flag ohne Scheinkonfidenz, nutzbare Zeilen-IDs. |
| `list_ocr_engines` | Liefert alle 10 lokalen Engines mit real geprüftem Verfügbarkeitsstatus; `texteller_formula` ohne Importfehler auf `05_pur_typed_math.rm`. |
| `ocr_target` & `ocr_consensus` | Zielwahl per Zeilen-Index und Textsuche funktioniert; `agreed: true` nur bei normalisiert gleichem Text, `confidence` gemessen oder `null`. |
| `render_crop` | Ziel-Crop als PNG öffnen/inspizieren: enthält alle Zielstriche vollständig (Union + `pad`), auch bei Overscan/Scroll. |
| `annotate_page` (`underline`/`tick`/`circle`) | Ziel per Text/Index auf Kopie benennen → `dry_run=True` liefert Vorschau-PNG + Geometrie-Begründung → `dry_run=False` schreibt gültige `.rm`-Schicht `"Underline Agent"`. |
| `append_text` | Schreibt Text per `pur` auf Kopie; lehnt zweiten `RootTextBlock` und `live_inject` klar ab. |
| `push_page_safe` | `dry_run=True` zeigt Delta-Bytes + SHA-256-Gates; Live-Run auf freigegebenes Test-Notizbuch legt Backup am Gerät an und hält Original-Tinte byte-identisch. |
