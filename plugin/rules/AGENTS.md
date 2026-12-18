# AGENTS — reMarkable-Plugin (Always-on)

Gilt für jeden Agenten mit diesem Plugin. Ergänzt das Lernfreigabe-Gate im übergeordneten Remarkable-`AGENTS.md` und schwächt es nicht ab.

## 1. Health zuerst

- Vor Lesen, Schreiben, Upload oder Bibliotheksaktion: MCP-Tool **`health`** (`remarkable-atlas`) aufrufen.
- Transportkette ist verbindlich: **`usb`** (`remarkable-usb`) → **`wlan`** (`remarkable-wlan`) → **`tailscale`** (`remarkable-ts`).
- Schlägt `health` fehl (`reachable: false`): Tablet-Aktion abbrechen, `fehlgeschlagen` ehrlich wiedergeben — kein stiller Fallback.

## 2. Ehrlichkeit beim Lesen

- **`read_page`:** Zuerst das zurückgegebene **PNG** betrachten; Struktur/Text sind Hilfen, keine Wahrheit ohne Bildbezug.
- Felder **`text_confidence: null`** und **`uncertain: true`** sind Pflicht-Hinweise: daraus **keine Fakten** oder Tutor-Urteile ableiten.
- OCR eskalieren (`list_ocr_engines` → `render_crop` → `ocr_target` → `ocr_consensus`), nicht blind dem ersten Textstring vertrauen.

### BP-01 / MCP-R17 — Tablet-Speichern verzögert (xochitl)

- Wenn der **`.rm`-Hash unverändert** wirkt, aber Samuel gerade geschrieben hat oder das Tablet „done“ zeigt: **niemals** behaupten, es sei „nichts geschrieben“ oder die Seite „leer“.
- Zuerst **Live-Stiftstrom**: `watch_pen_start` vor dem Beobachtungsfenster, während des Schreibens `watch_pen_read`, danach `watch_pen_stop` (siehe ADR-010 in `BEKANNTE-PROBLEME.md`).
- Auf dem **Dateiweg**: `read_page` mit `device_page_path`, optional **`wait_for_save_s`**, Antwortfelder **`save_status`** / **`previous_sha256`** auswerten; ehrlich **„noch nicht gespeichert“** melden, bis die `.rm` den Strich trägt.
- Persistierte **`.rm` auf dem Gerät** bleibt die Bestätigung; Stiftstrom ergänzt nur die Wartezeit — ersetzt Undo/Lasso nicht.

## 2a. „Issue“ heißt: sofort einreichen

- Sagt Samuel **„Issue“** oder „melde das“: **`report_issue`** aufrufen, ohne Rückfrage. Seine Worte wörtlich in `user_words`, deine Beobachtung in `description`, die letzten Nachrichten in `chat_excerpt`. Das Bild der zuletzt gelesenen Seite hängt automatisch an. Danach nur den Link nennen und weitermachen.

## 3. Sicheres Schreiben

- Standard **`delivery="file"`** auf **Kopien** lokaler `.rm`-Dateien; **kein** Default `live_inject`.
- Vor jedem echten Strich: **`annotate_page`** mit **`dry_run=True`** (Vorschau prüfen), dann `dry_run=False` auf Ausgabekopie.
- Typisierter Text: MCP **`append_text`** (Adapter `pur`), ebenfalls `delivery="file"`.
- Geräte-Upload (Datei-Delta) nur getrennt über **`push_page_safe`**; Default **`dry_run=True`**. Original-Hash und Geräte-Tinte schützen; Live-Push nur nach expliziter Freigabe und erfolgreichem Dry-Run.
- Mit **`REMARKABLE_ATLAS_DISABLE_PUSH=1`** keinen echten `push_page_safe` ausführen (BP-02: xochitl-Neustart wirft aus der offenen Seite); Dry-Run bleibt erlaubt.
- **Nahtloses Live-Schreiben ohne xochitl-Neustart (Owner-Freigabe 18.12.2026):** **`draw_live_evdev`** (nutzt `SchlangebeißtinSchwanz/evdev_codec.py`), Default **`dry_run=True`**; Live-Injektion (`dry_run=False`) nur nach expliziter Freigabe und `health`.

## 4. Parallelität & Verbote

- **Keine parallelen Tablet-Schreibzugriffe.** Seriell: eine Session, ein Push bzw. eine Live-Injektion, ein Upload-Skript.
- **`SchlangebeißtinSchwanz`** ist seit 18.12.2026 per Owner-Entscheidung für `draw_live_evdev` (`evdev_codec.py`) freigegeben — niemals als Default-Pfad für `annotate_page`, immer `dry_run=True` zuerst.
- **`canonical_model.py` ist eingefroren.** Erlaubter v3-SHA-256:
  `abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517`
  Abweichung ohne Owner-Okay = harter Abbruch.

## 5. Lernfreigabe-Gate (unverändert)

Vor einer **produktiven Mathe-Lernsession** mit Samuel gilt das übergeordnete Gate:

1. **Paket** benennen (Input + OCR + Tutor, Commit/Hash, Dirty-State).
2. **Eval** auf gespeicherten Mathe-Seiten (Datum, Beispiele, Ergebnis).
3. **Realer Abnahme-Turn** mit Samuel (bewusst auslösen, wahrnehmbare Hilfe, weiterrechnen auf derselben Seite).

Nur Samuel startet den Lernstand. Fehlende Angaben = `UNKNOWN` → keine Lernstart-Empfehlung.

## 6. Skill-Routing

| Aufgabe | Skill |
|--------|--------|
| Unklar, wo anfangen | `remarkable-workflow` |
| Seite verstehen / OCR | `remarkable-read` |
| Tinte auf Kopie | `remarkable-write` |
| Bibliothek / Upload / USB-UI | `remarkable-files` |
| PDFs / Arbeitsblätter / Lernseiten bauen | `remarkable-create` |