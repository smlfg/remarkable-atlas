# Handschrift · Stufe 3 · 18.12.2026

Fünf von Samuel transkribierte Zeilen aus vier Seiten. Je Engine und Bild ein serieller Aufruf, ohne Nachtraining oder Wiederholung. Die Stichprobe erlaubt keine allgemeine Rangfolge für Handschrift.

## Gesamtvergleich

| Engine | Edits / Zeichen | Gesamt-CER | Exakt | Median ms | Summe ms | Leer / Fehler |
|---|---:|---:|---:|---:|---:|---:|
| apple_vision | 13 / 81 | 16,05 % | 2/5 | 245 | 1226 | 0 |
| gemma4_26b | 15 / 81 | 18,52 % | 2/5 | 1239 | 14240 | 0 |
| glm_ocr | 16 / 81 | 19,75 % | 1/5 | 565 | 3858 | 0 |
| lfm3_vl | 17 / 81 | 20,99 % | 1/5 | 667 | 7135 | 0 |
| qwen3_6_35b | 20 / 81 | 24,69 % | 1/5 | 1197 | 17802 | 0 |
| qwen2_5vl | 21 / 81 | 25,93 % | 1/5 | 6068 | 31916 | 0 |
| qwen4_35b | 22 / 81 | 27,16 % | 1/5 | 1095 | 15797 | 0 |
| inkling_2_mini | 50 / 81 | 61,73 % | 1/5 | 14779 | 98439 | 3 |
| tesseract | 54 / 81 | 66,67 % | 0/5 | 177 | 871 | 1 |
| texteller_formula | 105 / 81 | 129,63 % | 0/5 | 7994 | 43504 | 0 |

## Befund

Apple Vision hat die niedrigste CER (13 Fehler auf 81 Zeichen), erreicht aber wie Gemma nur zwei exakte Zeilen. Z1 gelingt Apple und GLM, Z3 sieben Engines, Z5 allein Gemma. Bei Z2 fügen vier Engines dasselbe Leerzeichen ein. Gemma setzt einen Bindestrich. Nach der vorab festgelegten Wertung sind diese Varianten jeweils ein Fehler.

Z4 bleibt die größte gemeinsame Schwierigkeit. Selbst GLM hat sechs Änderungen auf 21 Zeichen. TexTeller produziert dort Formelnotation mit 67 Änderungen. Der Vergleich betrifft ausschließlich Textzeilen. Die [Formelstudie](../../MinimalreMarkableOCRPipeline/docs/adr/ADR-006-ocr-backbone-formeln.md) prüft mathematische Gleichheit an anderen Eingaben.

## Messverfahren

- NFC, Unicode casefold, Leerraum zusammengefasst und außen entfernt. Satzzeichen und Wortgrenzen zählen. Nur null Änderungen gelten als exakt. Leere oder technisch unlesbare Antworten zählen als vollständige Löschung.
- Gesamt-CER = Summe der Levenshtein-Distanzen geteilt durch die Summe der Goldzeichen. Zusätzliche Zeichen können die CER über 100 % treiben.
- Atlas run_single_ocr mit absolutem PNG-Pfad, mode=text und 120 s Zeitlimit. Die vorhandenen Engines verwenden ihre eigenen Prompts und Vorverarbeitung. Modellladezeit ist enthalten, der Cachezustand kann sich unterscheiden. TexTeller startet pro Aufruf neu und verwendet intern auch GLM-OCR. Die Formel-Pipeline erzeugt teils LaTeX.
- Alle 50 Distanzen separat mit dem Myers-Algorithmus geprüft. Die Atlas-Confidence fließt nicht ein. Die interne Apple-Modellversion ist UNKNOWN.

[Gold](gold.json) · [Konfiguration](runs/2026-12-18/stufe-3/config.json) · [Manifest](runs/2026-12-18/stufe-3/manifest.json) · [Mutationstest](runs/2026-12-18/stufe-3/mutations.json) · [Stichprobe](runs/2026-12-18/stufe-3/stichprobe.md) · [Gegenrechnung](runs/2026-12-18/stufe-3/audit.json)

Jede Zeit verlinkt den Rohdatensatz. ↵ markiert einen Zeilenwechsel.

## [Z1](runs/2026-12-18/stufe-2/Z1.png) · Marketing

| Engine | Ausgabe | Edits | CER | ms |
|---|---|---:|---:|---:|
| apple_vision | <code>Marketing</code> | 0 | 0,00 % | [278](runs/2026-12-18/stufe-3/apple_vision-Z1.json) |
| gemma4_26b | <code>Marhefog</code> | 4 | 44,44 % | [9736](runs/2026-12-18/stufe-3/gemma4_26b-Z1.json) |
| glm_ocr | <code>Marketing</code> | 0 | 0,00 % | [376](runs/2026-12-18/stufe-3/glm_ocr-Z1.json) |
| lfm3_vl | <code>Markety</code> | 3 | 33,33 % | [4002](runs/2026-12-18/stufe-3/lfm3_vl-Z1.json) |
| qwen3_6_35b | <code>Mackey</code> | 5 | 55,56 % | [12024](runs/2026-12-18/stufe-3/qwen3_6_35b-Z1.json) |
| qwen2_5vl | <code>Marhefy</code> | 5 | 55,56 % | [8254](runs/2026-12-18/stufe-3/qwen2_5vl-Z1.json) |
| qwen4_35b | <code>Marchand</code> | 5 | 55,56 % | [10562](runs/2026-12-18/stufe-3/qwen4_35b-Z1.json) |
| inkling_2_mini | <code>∅</code> | 9 | 100,00 % | [51763](runs/2026-12-18/stufe-3/inkling_2_mini-Z1.json) |
| tesseract | <code>A ae</code> | 7 | 77,78 % | [164](runs/2026-12-18/stufe-3/tesseract-Z1.json) |
| texteller_formula | <code>Marheby</code> | 5 | 55,56 % | [11569](runs/2026-12-18/stufe-3/texteller_formula-Z1.json) |

## [Z2](runs/2026-12-18/stufe-2/Z2.png) · Rechnerarchitektur

| Engine | Ausgabe | Edits | CER | ms |
|---|---|---:|---:|---:|
| apple_vision | <code>Rechner Architektur</code> | 1 | 5,56 % | [245](runs/2026-12-18/stufe-3/apple_vision-Z2.json) |
| gemma4_26b | <code>Rechner-Architektur</code> | 1 | 5,56 % | [798](runs/2026-12-18/stufe-3/gemma4_26b-Z2.json) |
| glm_ocr | <code>Rechner Architectur</code> | 2 | 11,11 % | [454](runs/2026-12-18/stufe-3/glm_ocr-Z2.json) |
| lfm3_vl | <code>Rechner Architektur</code> | 1 | 5,56 % | [504](runs/2026-12-18/stufe-3/lfm3_vl-Z2.json) |
| qwen3_6_35b | <code>Rechner Architektur</code> | 1 | 5,56 % | [862](runs/2026-12-18/stufe-3/qwen3_6_35b-Z2.json) |
| qwen2_5vl | <code>Rechner Architektur</code> | 1 | 5,56 % | [6389](runs/2026-12-18/stufe-3/qwen2_5vl-Z2.json) |
| qwen4_35b | <code>Rechner Architekt</code> | 3 | 16,67 % | [737](runs/2026-12-18/stufe-3/qwen4_35b-Z2.json) |
| inkling_2_mini | <code>∅</code> | 18 | 100,00 % | [16517](runs/2026-12-18/stufe-3/inkling_2_mini-Z2.json) |
| tesseract | <code>Rechne- Aduikto—</code> | 9 | 50,00 % | [177](runs/2026-12-18/stufe-3/tesseract-Z2.json) |
| texteller_formula | <code>Redume-Architeinfuit</code> | 9 | 50,00 % | [8482](runs/2026-12-18/stufe-3/texteller_formula-Z2.json) |

## [Z3](runs/2026-12-18/stufe-2/Z3.png) · Arpanet + Nachfolger

| Engine | Ausgabe | Edits | CER | ms |
|---|---|---:|---:|---:|
| apple_vision | <code>ARPANET + Nachfolger</code> | 0 | 0,00 % | [237](runs/2026-12-18/stufe-3/apple_vision-Z3.json) |
| gemma4_26b | <code>ARPANET + Nachfolger</code> | 0 | 0,00 % | [1143](runs/2026-12-18/stufe-3/gemma4_26b-Z3.json) |
| glm_ocr | <code>ARPANET + NachyPolge</code> | 3 | 15,00 % | [823](runs/2026-12-18/stufe-3/glm_ocr-Z3.json) |
| lfm3_vl | <code>ARPANET + Nachfolger</code> | 0 | 0,00 % | [667](runs/2026-12-18/stufe-3/lfm3_vl-Z3.json) |
| qwen3_6_35b | <code>ARPANET + Nachfolger</code> | 0 | 0,00 % | [1197](runs/2026-12-18/stufe-3/qwen3_6_35b-Z3.json) |
| qwen2_5vl | <code>ARPANET + Nachfolger</code> | 0 | 0,00 % | [6068](runs/2026-12-18/stufe-3/qwen2_5vl-Z3.json) |
| qwen4_35b | <code>ARPANET + Nachfolger</code> | 0 | 0,00 % | [1095](runs/2026-12-18/stufe-3/qwen4_35b-Z3.json) |
| inkling_2_mini | <code>ARPANET + Nachfolger</code> | 0 | 0,00 % | [8450](runs/2026-12-18/stufe-3/inkling_2_mini-Z3.json) |
| tesseract | <code>ARTANET 4 Nac Poly</code> | 7 | 35,00 % | [187](runs/2026-12-18/stufe-3/tesseract-Z3.json) |
| texteller_formula | <code>ARFANET+Nachylolyc</code> | 8 | 40,00 % | [7977](runs/2026-12-18/stufe-3/texteller_formula-Z3.json) |

## [Z4](runs/2026-12-18/stufe-2/Z4.png) · ein Nutzen darstellen

| Engine | Ausgabe | Edits | CER | ms |
|---|---|---:|---:|---:|
| apple_vision | <code>etwe↵Noten↵darstela</code> | 8 | 38,10 % | [254](runs/2026-12-18/stufe-3/apple_vision-Z4.json) |
| gemma4_26b | <code>rue Noter darbella</code> | 10 | 47,62 % | [1323](runs/2026-12-18/stufe-3/gemma4_26b-Z4.json) |
| glm_ocr | <code>erwe Nötzen Darstellt</code> | 6 | 28,57 % | [1639](runs/2026-12-18/stufe-3/glm_ocr-Z4.json) |
| lfm3_vl | <code>ere Witten Dandeli</code> | 11 | 52,38 % | [1316](runs/2026-12-18/stufe-3/lfm3_vl-Z4.json) |
| qwen3_6_35b | <code>erue Ntfer lambella</code> | 12 | 57,14 % | [2654](runs/2026-12-18/stufe-3/qwen3_6_35b-Z4.json) |
| qwen2_5vl | <code>Erne Nwofor Darbell</code> | 11 | 52,38 % | [5409](runs/2026-12-18/stufe-3/qwen2_5vl-Z4.json) |
| qwen4_35b | <code>Erwin Wigner Langhella</code> | 13 | 61,90 % | [2411](runs/2026-12-18/stufe-3/qwen4_35b-Z4.json) |
| inkling_2_mini | <code>∅</code> | 21 | 100,00 % | [14779](runs/2026-12-18/stufe-3/inkling_2_mini-Z4.json) |
| tesseract | <code>∅</code> | 21 | 100,00 % | [161](runs/2026-12-18/stufe-3/tesseract-Z4.json) |
| texteller_formula | <code>&#124;_{{e^{j_{n}}e}}N_{n}^{j_{n}}T_{ &#92;sigma}^{j_{n}} &#92;Pr_{d_{n+2}}d_{n}^{j_{n}}</code> | 67 | 319,05 % | [7994](runs/2026-12-18/stufe-3/texteller_formula-Z4.json) |

## [Z5](runs/2026-12-18/stufe-2/Z5.png) · Lazy Learning

| Engine | Ausgabe | Edits | CER | ms |
|---|---|---:|---:|---:|
| apple_vision | <code>- Learning</code> | 4 | 30,77 % | [212](runs/2026-12-18/stufe-3/apple_vision-Z5.json) |
| gemma4_26b | <code>Lazy Learning</code> | 0 | 0,00 % | [1239](runs/2026-12-18/stufe-3/gemma4_26b-Z5.json) |
| glm_ocr | <code>learning</code> | 5 | 38,46 % | [565](runs/2026-12-18/stufe-3/glm_ocr-Z5.json) |
| lfm3_vl | <code>Lucy Learning</code> | 2 | 15,38 % | [646](runs/2026-12-18/stufe-3/lfm3_vl-Z5.json) |
| qwen3_6_35b | <code>Crazy Learning</code> | 2 | 15,38 % | [1065](runs/2026-12-18/stufe-3/qwen3_6_35b-Z5.json) |
| qwen2_5vl | <code>Luzy Leurniaj</code> | 4 | 30,77 % | [5795](runs/2026-12-18/stufe-3/qwen2_5vl-Z5.json) |
| qwen4_35b | <code>Luzy Learning</code> | 1 | 7,69 % | [992](runs/2026-12-18/stufe-3/qwen4_35b-Z5.json) |
| inkling_2_mini | <code>Lucy Learning</code> | 2 | 15,38 % | [6931](runs/2026-12-18/stufe-3/inkling_2_mini-Z5.json) |
| tesseract | <code>dry ec</code> | 10 | 76,92 % | [182](runs/2026-12-18/stufe-3/tesseract-Z5.json) |
| texteller_formula | <code>&#92;log{ &#92;mathrm{L}^ earning}</code> | 16 | 123,08 % | [7481](runs/2026-12-18/stufe-3/texteller_formula-Z5.json) |

## Gültigkeit

Vor Wiederverwendung aus dem Atlas-Root prüfen mit `python3 -B runs/2026-12-18/stufe-3/report.py --check`. Bei Abweichung von Commit, Quellen, Modellen, Eingaben oder Resultaten ist der Bericht veraltet. Keine automatische Freigabe.
