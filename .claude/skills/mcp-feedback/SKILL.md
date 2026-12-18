---
name: mcp-feedback
description: Testet einen MCP-Server von außen über seine Tools, hält die Befunde als Anforderungen ohne Code fest (Beleg, Abnahme, Priorität) und ordnet jeden Befund einem Entwicklungsstand des Servers zu (Serverstart, Commit, Status). Use when der Nutzer "mcp feedback", "mcp testen", "Feedback als Anforderungen", "Nachlauf nach Reload" oder eine Bewertung eines MCP-Stands verlangt. Nicht für das Bauen oder Reparieren des MCP.
---

# MCP-Feedback (Außen-Test → Anforderungen → Stand)

Ergebnis ist **eine Datei**: `bench/MCP-ANFORDERUNGEN.md` im Repo. Kein Code, keine Lösungsvorschläge in
Code-Form. Reparieren macht ein anderer Auftrag (Cursor, kleiner Auftrag mit Test).

## Ablauf

1. **Stand erfassen, bevor du das erste Tool aufrufst.** Notiere: Commit-Hash und `git status` (unversionierte
   Änderungen), Startzeit des Serverprozesses (`ps`, Elternprozess prüfen) und Änderungszeit der Server-Dateien.
   Ist der Server älter als der Code: als „veraltet“ melden. Neu laden darf der Nutzer (`/mcp reconnect <name>`).
   Prozesse, die du nicht gestartet hast, beendest du nicht, außer der Nutzer verlangt es ausdrücklich.
2. **Jedes Tool einzeln aufrufen**, in dieser Reihenfolge: lesen, dann schreiben, dann Gerät.
   - Dry-Run zuerst. Schreiben nur auf Kopien im Scratchpad, nie live aufs Gerät ohne ausdrücklichen Auftrag.
   - Original vorher und nachher per Hash vergleichen.
   - Einen Fehler einmal wiederholen, um ihn zu bestätigen; beim zweiten gleichen Ausgang stoppen.
3. **Befund je Aufruf festhalten** (Format wie Skill `automation-verification`): erwartet, beobachtet,
   Zeitpunkt, Beleg (Pfad zur Ausgabe oder zum Bild), Urteil (bestanden / fehlgeschlagen / ungeprüft).
4. **Aus Befunden Anforderungen machen.** Je Anforderung: ID `MCP-Rnn`, Priorität (**MUSS** ohne das nicht
   brauchbar, **SOLL** deutlich besser, **BLEIBT** funktioniert und darf nicht kaputtgehen), was der MCP tun
   muss (nicht wie), Beleg aus einem echten Aufruf, Abnahme von außen (Aufruf und erwartetes Ergebnis).
5. **Stand zuordnen.** Tabelle der Stände (S1, S2 …: Serverstart, Code-Stand, sicher/unsicher). Jede
   Anforderung nennt „gefunden an“ und Status (offen, teilweise, bleibt, behoben). **Behoben** gilt erst nach
   einem Nachlauf gegen einen neuen Stand, mit Beleg. Alte Zeilen werden überschrieben, nicht gelöscht.
6. **Nicht Getestetes ausdrücklich auflisten**, mit Stichprobengröße. Engine-Werte wie `confidence` nie als
   Güte zitieren.

## Aufbau der Datei

0 Vision · 1 Stand und Grenzen · 2 Testprotokoll je Tool · 3 Anforderungen · 4 Reihenfolge der Nachprüfung ·
5 Staging (Stufen mit Sicherheitsgrenze) · 6 Zuordnung der Befunde zum Stand.
Vision und Staging sind Entwürfe, der Nutzer korrigiert sie. Erfinde keine Inhalte, die du nicht gesehen hast.

## Abnahme

Wer baut, reproduziert den Fehler vorher und nachher über den MCP. Wer abnimmt, ist ein frischer Agent oder
der Nutzer (Chat-E2E, siehe `SPEC.md` §6). Ein guter Wert gibt nichts frei.

## Nicht tun

- Keinen Code, keine Funktionsnamen als Lösung. Ursachen im Code dürfen als **Beleg** genannt werden.
- Nicht auf dem Gerät schreiben, nichts committen ohne OK des Nutzers.
- Keine Anforderung ohne Beleg und ohne Abnahme.

Vorlage und Begründung der Entscheidung: `references/prior-art.md`.
