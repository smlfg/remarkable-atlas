Gleiche den MCP gegen die Inventur-Tabelle mit 28 Bausteinen ab: Welche funktionierenden Skripte stecken noch in keinem Tool? Ordne den MCP in fünf Kategorien: health, lesen, schreiben, dateien, erstellen. Binde die fehlenden Skripte aus dateien und erstellen als Tools ein, unverändert, nur als Hülle mit Dry-Run als Standard. Das Lesen wird dabei nicht angefasst.
Fertig, wenn jede der 28 Inventur-Zeilen mit „funktioniert: ja“ einem Tool zugeordnet ist oder bewusst ausgelassen wird, mit einem Satz Begründung.# Anforderungen an den MCP `remarkable-atlas` (aus Außen-Test, 18.12.2026)

Keine Umsetzung, kein Code. Jede Anforderung hat einen Beleg aus einem echten Aufruf und eine
Abnahme von außen (Aufruf über den MCP, Urteil durch jemanden, der den Weg nicht kennt).
Priorität: **MUSS** = ohne das nicht brauchbar, **SOLL** = deutlich besser, **BLEIBT** = funktioniert, nicht kaputtmachen.

## 0. Vision (ENTWURF, von Samuel zu korrigieren)

Ein Agent sieht zuverlässig, was Samuel auf dem reMarkable geschrieben hat, und kann darauf
antworten (anstreichen, anhängen), ohne dass etwas Unsicheres als sicher auftritt und ohne dass
das Original beschädigt wird. Lesen ist der Kern: Das Bild der Seite kommt zuerst, lokale OCR ist
nur eine Zusatzinformation mit ehrlicher Unsicherheit. Schreiben geschieht nur auf Kopien, der Weg
aufs Gerät ist ein eigener, bewusst gesicherter Schritt.

## 1. Stand und Grenzen dieses Tests

- Getestet über die MCP-Tools, auf lokalen Korpusseiten (`corpus/pages/`), nicht auf dem Tablet. Gerät erreichbar (`health`: usb).
- **Server war veraltet:** laufender Prozess gestartet 20:18, `server.py` und `read_adapter.py` danach geändert (20:24). Ein Nachlauf nach `/mcp reconnect remarkable-atlas` steht aus (siehe MCP-R16).
- Nicht getestet: `tick`, `circle`, `live_inject`, echter Push aufs Gerät, Sichtbarkeit von angehängtem Text auf dem Gerät, andere Seiten als `01` im neuen `read_page`.
- Die Stichprobe der OCR ist klein (ein Wort hier, fünf Zeilen in `bench/results.md`). Sie reicht für Fehlersuche, nicht für Ranglisten.

## 2. Testprotokoll (je Tool)

| Tool | Ergebnis | Kernbefund |
|---|---|---|
| `health` | läuft | Meldet Transport und Erreichbarkeit, nichts zum Serverstand |
| `read_page` | läuft (neue Fassung) | Bild zuerst, Antwort klein, `uncertain` immer wahr, `text_confidence` leer; die ganze Seite ist eine einzige „Zeile“ |
| `render_crop` | läuft | Gut; rendert nur Striche (getippter Text fehlt); warnt nicht bei abgeschnittenem Rand |
| `ocr_target` | läuft | Text „Market“ statt „Marketing“, Confidence 0,9175 |
| `ocr_consensus` | läuft | Drei Engines, drei verschiedene Wörter, `agreed: false`, trotzdem „bester Text“ mit 0,9175 |
| `list_ocr_engines` | läuft (früher getestet) | Zehn Engines verfügbar, ehrlich beschrieben, ohne Empfehlung |
| `annotate_page` | läuft (Schreiben auf Kopie) | Präfix bitgleich, eigene Ebene; Strich deckt das Ziel nicht ab (siehe R09) |
| `append_text` | läuft (früher getestet) | Original unverändert, 122 Bytes angehängt; Dry-Run ohne Position; Text im Bild unsichtbar |
| `push_page_safe` | **defekt** | Dry-Run bricht zweimal gleich ab (UTF-8-Fehler beim Ergebnis) |

## 3. Anforderungen

**MCP-R01 · MUSS · `push_page_safe`-Dry-Run darf nicht abstürzen**
Der Standardmodus muss ein lesbares Ergebnis liefern: Längen, Prüfsummen, Zielpfad, „nichts geschrieben“. Rohe Bytes gehören nie ins Ergebnis, nur ihre Länge.
Beleg: zweimal `invalid utf-8 sequence … index 34`; Ursache im Code gelesen (`push_adapter.py:97`, Rohbytes statt Länge).
Abnahme: Dry-Run mit der `append_text`-Kopie von Seite `01` liefert Längen und Hashes, kein Fehler, kein Schreiben.

**MCP-R02 · MUSS · Eine „Zeile“ ist eine Schreibzeile**
Heute fasst die Zeilenfindung Absätze oder die ganze Seite als eine Zeile zusammen. Ohne echte Zeilen sind Zeilenziele, Zeilen-OCR und jede Kettenprüfung (ADR-007/009) nicht möglich.
Beleg: Seite `01`: sieben Schreibzeilen, eine „Zeile“; Seite `04`: vierzehn Zeilen in einer; Seite `03`: Mehrzeiler.
Abnahme: Auf den Gold-Seiten stimmt die Zeilenanzahl mit der von dir bestätigten überein.

**MCP-R03 · MUSS · Das Bild zeigt alles, was auf der Seite steht**
Überstand (x kleiner 0), Scroll-Höhe und getippter Text müssen im gelieferten Bild sichtbar sein, oder die Antwort muss ausdrücklich sagen, was fehlt.
Beleg: `render_crop` zeigt angehängten Text nicht (`stroke_count: 0`); bei Seite `05` fehlte der getippte Block im Bild; bei Seite `03` war links abgeschnitten (alter Server). Im neuen `read_page` ist der Überstand abgedeckt (`origin` −51,89 bei Seite `01`).
Abnahme: Nachlauf auf `03`, `04`, `05`: jede Zeile der Wahrheit ist im Bild erkennbar.

**MCP-R04 · BLEIBT · Bild-Mapping**
`image.origin` und `image.scale` erlauben, Bildpunkte in Seitenkoordinaten umzurechnen. Das hat die Rechteckwahl heute zuverlässig gemacht. Nicht entfernen.

**MCP-R05 · MUSS · Unsicherheit ist gemessen und hat einen Grund**
Heute ist jede Zeile pauschal `uncertain = true`. Das ist ehrlich, aber unbrauchbar zum Unterscheiden. Verlangt ist: Unsicherheit je Zeile mit Grund (zum Beispiel „Engines uneinig“, „repariert“, „Kette falsch“), nie Zeilen verwerfen, nur kennzeichnen (ADR-005/007).
Abnahme: Auf den Gold-Zeilen wird der Anteil „als sicher gemeldet und falsch“ berichtet, nur berichtet, nicht optimiert.

**MCP-R06 · MUSS · Keine Confidence, die wie Güte aussieht**
Beleg: `apple_vision` liefert konstant 0,9175 (viermal gesehen, auch bei falschem Text); `ocr_consensus` meldet 0,9175 bei `agreed: false`; Zeilen tragen weiterhin `provenance.confidence: 1`.
Anforderung: Engine-Werte sind als „unkalibriert“ gekennzeichnet oder entfallen; der Geometrie-Wert heißt nicht `confidence`.
Abnahme: Kein Feld in der Antwort legt nahe, dass ein falsch gelesenes Wort „zu 92 % sicher“ ist.

**MCP-R07 · MUSS · `ocr_consensus` liefert bei Uneinigkeit kein „bestes Ergebnis“**
Bei Uneinigkeit: Status „unsicher“, alle Lesarten als Alternativen behalten. Kein Mehrheitsentscheid (ADR-006: korrelierte Fehler, Vote schlechter als Oracle).
Beleg: glm_ocr „Markey“, apple_vision „Markets“, gemma4_26b „Marhefog“ (11,5 s), trotzdem `best_text: Markets`.
Abnahme: Derselbe Aufruf meldet „unsicher“ mit drei Alternativen und keinen Gütewert.

**MCP-R08 · SOLL · Ziele ohne Koordinatenschätzung, Rand-Warnung**
Zielwahl über „Zeile n“ oder Element-ID (hängt an R02). `render_crop` und OCR-Aufrufe warnen, wenn Striche die Ausschnittkante schneiden.
Beleg: Rechteck 0..290 schnitt „M“ und „g“ ab (Wort reicht von etwa −52 bis 268); erst −60..290 × 100..330 war vollständig. Die Antwort meldete beide Male nur „ok“.
Abnahme: Das zu knappe Rechteck erzeugt eine Warnung „Striche an der Kante“.

**MCP-R09 · MUSS · Unterstreichung deckt das Ziel ab und erklärt Abweichungen**
Beleg: Ziel −60..290 (Wort etwa −52..268); Strich von x = 11 bis 290. Links bleiben etwa 63 px unbedeckt (das „M“), rechts ragt er etwa 22 px über. Bei ähnlicher Box lief er früher nur von 11 bis 150. Die Antwort nennt keinen Grund (`metrics.reason: null`). Die Höhe (345, unter dem „g“) ist dagegen gut.
Anforderung: Strich beginnt an der Wortkante auch bei negativem x; jede Verkürzung wird in `metrics` begründet; im Dry-Run gibt es eine Bildvorschau.
Abnahme: Auf `01` überdeckt der Strich das Wort ohne Überstand rechts, sichtbar im gerenderten Bild.

**MCP-R10 · BLEIBT · Schreib-Sicherheit**
Schreiben nur auf Kopien, Präfix bitgleich (`prefix_identical: true`), eigene Ebene „Underline Agent“, `live_inject` abgelehnt, `push_page_safe` standardmäßig Dry-Run. Nicht aufweichen.

**MCP-R11 · SOLL · `append_text` ist nachvollziehbar**
Der Dry-Run nennt die Position (heute `null`). Angehängter Text ist im gerenderten Bild sichtbar oder die Antwort sagt „im Bild nicht dargestellt“. Offen: Sichtbarkeit auf dem Gerät.
Abnahme: Dry-Run nennt Position und Breite; der Befund zur Bilddarstellung steht in der Antwort.

**MCP-R12 · SOLL · Tablet-Anbindung klären**
Heute spricht nur `health` mit dem Gerät. Entweder eine Seite vom Gerät holen oder referenzieren können, oder die Doku sagt klar, dass dafür `remarkable-mcp` zuständig ist und wie die Übergabe läuft.
Abnahme: Ein Ablauf „Seite vom Gerät → `read_page`“ ist beschrieben und einmal von außen durchgespielt.

**MCP-R13 · SOLL · Engine-Empfehlung mit Beleg**
`list_ocr_engines` verweist je Inhaltstyp auf die letzte Messung samt Stichprobengröße. Derzeit (5 Zeilen, `bench/results.md`): apple_vision 16,1 % Gesamt-CER, nur 2 von 5 exakt; texteller_formula auf Textzeilen 129,6 %. Das ist eine Stichprobe, keine Rangliste.

**MCP-R14 · BLEIBT · Kleine Antwort**
Der neue `read_page` liefert Bild plus kompakte Struktur (etwa 3 KB statt 506k Zeichen). Striche nur auf Anfrage.

**MCP-R15 · MUSS · Abnahme getrennt vom Bauen**
Der entwickelnde Agent reproduziert den Fehler vorher und nachher über den MCP. Die Abnahme macht ein frischer Agent oder du. Ein guter Wert allein gibt nichts frei (Mess-Regeln aus `FLYWHEEL.md`).

**MCP-R16 · SOLL · Veralteter Server ist erkennbar**
Heute lief der Server mit altem Stand, ohne dass ein Aufruf das verriet. `health` meldet Startzeit und Code-Stand, damit „reload nötig“ sichtbar wird.
Beleg: Server gestartet 20:18, Code geändert 20:24, nicht erkennbar über den MCP.

## 4. Reihenfolge der Prüfung nach Reload

1. R16 (Stand sichtbar?), 2. R01, 3. R03 (Seiten `03`, `04`, `05`, `07`), 4. R02, 5. R05 bis R07, 6. R08, R09, R11, 7. R12, R13.

## 5. Staging (ENTWURF, von Samuel zu korrigieren)

Jede Stufe gilt erst als erreicht, wenn die Abnahme von außen (MCP-R15) bestanden ist. Keine Stufe
wird übersprungen, und eine spätere Stufe darf eine frühere nie schwächen.

| Stufe | Kategorie | Inhalt | Sicherheitsgrenze |
|---|---|---|---|
| 1 | health | Gerät erreichbar, Serverstand sichtbar (R16) | nur Lesen |
| 2 | lesen | Bild zuerst, echte Zeilen (R02, R03), ehrliche Unsicherheit (R05 bis R07) | nur Lesen |
| 3 | schreiben | Anstreichen und Anhängen auf Kopien (R09, R10, R11) | nur Kopien, Präfix bitgleich |
| 4 | dateien | Push als Dry-Run (R01), danach gesicherter Delta-Push, Tablet-Weg geklärt (R12) | Standard Dry-Run, Backup vor jedem echten Push |
| 5 | erstellen | Neue Seiten und Dokumente anlegen | Standard Dry-Run, erst nach Stufe 4 |

Offen (Samuel): Stufe 5 und die Zuordnung der 28 Inventur-Bausteine zu den Kategorien habe ich nicht
geprüft. Die Spalte „Inhalt“ von Stufe 4 und 5 ist eine Annahme aus dem Auftrag oben in der Datei.

## 6. Zuordnung der Befunde zum Entwicklungsstand (ENTWURF)

Regel: Jede Anforderung nennt den MCP-Stand, an dem sie gefunden wurde, und ihren Status. Nach jedem
Reload wird nachgeprüft und der Status mit dem neuen Stand überschrieben, nie gelöscht.

**Stände dieser Sitzung (18.12.2026)**

| Stand | Was lief | Sicher / unsicher |
|---|---|---|
| S1 | früher Server mit 3 Tools (`health`, `read_page`, `annotate_page`), vor dem ersten Reconnect | Startzeit nicht erfasst |
| S2 | 9-Tool-Server, Code-Stand Wave 2 (Commit `b22f52b`, Branch `codex/mcp-integration`), `read_page` noch mit voller OCR-Ausgabe | Startzeit nicht erfasst, vor 20:18 |
| S3 | Server gestartet 20:18:37; neuer `read_page` (Bild zuerst, kompakt, `uncertain` pauschal), Code vor den Änderungen von 20:24 | sicher (Prozessliste) |
| S4 | Server gestartet 20:46:43 nach meinem Neustart, mit den Änderungen von 20:24 und später | in der Sitzung nicht angebunden, **ungetestet** |

Unversioniert: `server.py` und `read_adapter.py` waren bei Testende geändert, aber nicht committet.

**Zuordnung**

| Anforderung | Gefunden an | Status |
|---|---|---|
| R01 `push_page_safe` Dry-Run | S2 und S3 (zweimal reproduziert); `push_adapter.py` seit 19:18 unverändert | offen |
| R02 echte Zeilen | S2 (`04`: 14 Zeilen in einer), S3 (`01`: sieben Zeilen in einer) | offen |
| R03 Bild vollständig | S2 (`03` links abgeschnitten, `05` ohne getippten Block); S3 (Überstand bei `01` im Bild, getippter Text fehlt weiter) | teilweise, Nachlauf auf `03`, `04`, `05` offen |
| R04 Bild-Mapping | S3 | bleibt |
| R05 Unsicherheit gemessen | S3 (pauschal `uncertain`) | offen |
| R06 keine Pseudo-Confidence | S2 und S3 (0,9175 konstant) | offen |
| R07 Konsens bei Uneinigkeit | S2 (`agreed: true` bei falschem Wort), S3 (`agreed: false`, aber „bester Text“ mit 0,9175) | teilweise besser, Kernforderung offen |
| R08 Ziele und Randwarnung | S2 und S3 | offen |
| R09 Unterstreichung | S3 (Strich 11 bis 290 für Wort −52 bis 268); S2 (11 bis 150, andere Box) | offen |
| R10 Schreib-Sicherheit | S3 (`prefix_identical: true`) | bleibt |
| R11 `append_text` | S2 und S3 | offen |
| R12 Tablet-Anbindung | alle Stände | offen |
| R13 Engine-Empfehlung | S2 | offen |
| R14 kleine Antwort | S3 | bleibt |
| R15 Abnahme getrennt | Prozessregel | gilt |
| R16 Serverstand sichtbar | S3 (Server veraltet, nicht erkennbar) | offen |

**Nachlauf S5 (18.12.2026, 20:53 bis 20:55)**

Stand S5: Commit `e7c8a38`, Änderungen unversioniert (`server.py` 20:52:38, `read_adapter.py` 20:24:06,
neu `tutor_adapter.py` 20:53:51). Zwei Serverprozesse starteten 20:52:35 (PID 86014) und 20:53:38
(PID 87980); welcher an diese Sitzung angebunden ist, war von außen nicht feststellbar. Gesichert:
`tutor_adapter.py` ist jünger als beide Prozesse, der Tutor-Modus ist daher **ungetestet**. Ein
Cursor-Agent (gestartet 20:45) schrieb während des Nachlaufs am Code; der Stand war nicht eingefroren.
Original `01_marketing_bullets.rm` vorher und nachher gleicher Hash (`999f8173…`). Alle Schreibläufe
nur nach `scratchpad/`.

| Anforderung | Aufruf | Beobachtet | Status gegen S5 |
|---|---|---|---|
| R01 | `push_page_safe` Dry-Run, Basis `01`, Ausgabe `01_append.rm`, zweimal | beide Male `invalid utf-8 sequence of 1 bytes from index 34` | offen (bestätigt) |
| R02 | `read_page` auf `01` | eine Zeile (`line_471b7fe47c`), bbox fast die ganze Seite, sieben Schreibzeilen im Text zusammengeworfen | offen |
| R05 | `read_page` auf `01` | `uncertain: true` ohne Grund, `text_confidence: null` | offen |
| R06 | `read_page`, `ocr_consensus` | `provenance.confidence: 1` an Zeile, `confidence: 0.9175` bei `agreed: false` | offen |
| R07 | `ocr_consensus` apple_vision und tesseract | `agreed: false`, trotzdem `best_text: Markets` und `winning_engine` | offen |
| R09 | `annotate_page` underline, Ziel −60..290 | Strich 11 bis 290, `metrics.reason: null` | offen |
| R10 | `annotate_page`, `append_text` | `prefix_identical: true`, Ebene „Underline Agent“, Original-Hash gleich | bleibt |
| R11 | `append_text` Dry-Run | `pos_x`/`pos_y` weiter `null`; echter Lauf nennt `text_box` (x −468, y 884,56) | teilweise: Position erst nach dem Schreiben |
| R14 | `read_page` | Bild plus kompakte Struktur, keine Striche | bleibt |
| R03/R04 | `read_page` auf `01` | `image.origin [-51.89, 0]`, `scale 0.5`; Überstand im Bild sichtbar. `03`, `04`, `05` nicht erneut geprüft | R04 bleibt, R03 teilweise |

Hinweis zur Bedienung: `render_crop`, `ocr_*` und `annotate_page` verlangen
`{"kind":"rect","bbox":{x0,y0,x1,y1}}`. Mein erster Versuch mit `{"rect":…}` scheiterte mit
„Unbekanntes target.kind: None“; die Fehlermeldung nennt die erlaubten Formen nicht (Vorschlag für
R08: Meldung mit Beispiel).

**Nicht getestet im Nachlauf S5:** `health` (nur Erreichbarkeit: usb, ok), `list_ocr_engines`,
`ocr_target`, der `tutor`-Parameter von `read_page`, Seiten `03`, `04`, `05`, `07`, R12, R13, R16
(`health` meldet weiterhin keine Startzeit, siehe Aufruf). Stichprobe: eine Seite, ein Wort.

**Befund zur Arbeitsweise:** Während der Abnahme lief ein Entwicklungsagent am selben Code. R15
verlangt, dass Bauen und Abnehmen getrennt sind; dafür muss der Stand für den Nachlauf eingefroren
(committet) sein.

**Nachlauf S6 (18.12.2026, 21:00), nach `/mcp reconnect remarkable-atlas`**

Stand S6: Server PID 9219, gestartet 20:59:52, jünger als alle Dateien (neueste: `tutor_adapter.py`
20:53:51). Commit weiter `e7c8a38`, gleiche unversionierte Änderungen, kein Cursor-Agent mehr aktiv.
Damit ist der Server erstmals aktuell und der Stand eingefroren. Original-Hash von `01` unverändert.

| Anforderung | Aufruf | Beobachtet | Status gegen S6 |
|---|---|---|---|
| R01 | `push_page_safe` Dry-Run | gleicher UTF-8-Fehler, Index 34 | offen |
| R02, R05, R06 | `read_page` (`ocr_mode: none`) | weiter eine Zeile, `uncertain: true`, `provenance.confidence: 1` | offen |
| R07 | `ocr_consensus` | unverändert: `agreed: false`, `best_text: Markets`, 0,9175 | offen |
| R09 | `annotate_page` Dry-Run | Strich weiter 11 bis 290, `reason: null` | offen |

Ergebnis S6: **keine Veränderung gegenüber S5.** Ungetestet bleibt der `tutor`-Parameter.

Status gegen S4, S5 und S6 gelten nur für die oben aufgeführten Aufrufe. Alle anderen Status stammen aus S3.

## 7. Außen-Lauf 2 (18.12.2026, Tablet, Notizbuch „Branch“)

**Stand:** Commit `1191267` (Entwicklungszweig `codex/basics-hardening` / Plugin-Doku-Worktree). Abnahme von außen über MCP; Bau und Nachlauf nach MCP-R15 getrennt.

| Schritt | Tool / Aktion | Beobachtet |
|---------|----------------|------------|
| Erreichbarkeit | `health` | `usb`, ok |
| Lesen vom Gerät | `read_page` mit `device_page_path` | Pfad ok; sichtbarer Handschrift-Inhalt u. a. „unterstreiche rot“ |
| OCR | `ocr_consensus` | `agreement` ≈ 0,61, **kein Konsens** |
| Unterstreichen (Kopie) | `annotate_page`, `fraction: 0.25` | Strich nur unter „unter“, nicht volle Wortbreite; `preview_png_path` außerhalb des erwarteten Lesebereichs (siehe BP-03) |
| Push Dry-Run | `push_page_safe`, `dry_run=true` | Lesbares Ergebnis (R01): UTF-8-Fehler **nicht** mehr; Index-Hinweis **135** in einer Protokollzeile |
| Push live | `push_page_safe`, `dry_run=false` | `device_sha == out_sha` nach Push; **xochitl-Neustart**, Nutzer aus offener Seite (BP-02) |
| Runde C (Speicherverzögerung) | Tablet „done“ → `read_page` → Datei-Hash | „done“ **21:35:05**, Seite geholt **21:35:09**, `.rm` gespeichert **21:35:18**; Hash wirkte **scheinbar unverändert** trotz frischer Tinte (BP-01) |

Protokoll der Baustein-Probleme: Repo-Root `BEKANNTE-PROBLEME.md` (BP-01 bis BP-03).

**MCP-R17 · MUSS · Verzögertes Tablet-Speichern (BP-01)**

Nach „done“ auf dem Tablet darf ein sofortiges `read_page` / Hash-Abgleich **nicht** als „nichts geschrieben“ interpretiert werden. Der MCP muss entweder auf persistiertes Speichern warten (`wait_for_save_s`, `save_status`, `previous_sha256`) oder den Live-Stiftstrom (`watch_pen_start` / `watch_pen_read` / `watch_pen_stop`) nutzen. Siehe ADR-010 und CherryPicking `pen.py`.

Beleg: Lauf 2 Runde C (Zeiten oben); früher 10,1 s (`CherryPicking/docs/STATUS.md`); 24/33/79 s (`keepitsimple/archiv/REPORT-xochitl.md`, Archiv).

Abnahme: Nach handschriftlichem Strich auf offener Geräteseite meldet ein frischer Außen-Agent innerhalb von 30 s korrekt „gespeichert“ oder „noch nicht gespeichert“ — nie „leer“, wenn Stiftstrom oder verzögertes `.rm` Tinte zeigt.

## 8. Status-Zuordnung nach Lauf 2 (ergänzend, 18.12.2026)

Regel: **Niemals „behoben“** schreiben, solange MCP-R15 (frischer Außen-Nachlauf) für den jeweiligen Stand offen ist.

| Anforderung | Stand Lauf 2 | Ehrlicher Status |
|-------------|--------------|------------------|
| R01 `push_page_safe` Dry-Run | Commit `1191267`, Lauf 2 Dry-Run | **im Code umgesetzt / in Vorbereitung** — Dry-Run auf Tablet lesbar (kein UTF-8-Absturz wie S3–S6); **frischer Außen-Nachlauf offen (R15)** |
| R09 Unterstreichung | Lauf 2 `fraction=0.25` | **im Code in Vorbereitung** (`underline_fix` / Metrics); **frischer Außen-Nachlauf offen (R15)** |
| R12 Tablet-Anbindung | `device_page_path` in Lauf 2 | **teilweise umgesetzt** (`read_page` vom Gerät); `find_notebook_pages` **in Vorbereitung**; **frischer Außen-Nachlauf offen (R15)** |
| R16 Serverstand sichtbar | Wave nach `1191267` | **im Code in Vorbereitung**; **frischer Außen-Nachlauf offen (R15)** |
| R17 verzögertes Speichern | BP-01, Lauf 2 Runde C | **im Code in Vorbereitung** (`wait_for_save_s`, `watch_pen_*`); **frischer Außen-Nachlauf offen (R15)** |

Alle übrigen Zeilen in Abschnitt 6 (Stände S1–S6 und Zuordnungstabelle) bleiben historisch gültig und werden **nicht** auf „behoben“ gesetzt.
