## Prior Art
Problem: Ein Agent testet einen Server mit Werkzeugen von außen, hält Befunde als Anforderungen ohne Code fest
und ordnet jeden Befund einem Entwicklungsstand des Servers zu.
Searched: intern ✓ · offiziell ✓ · extern ✓ (18.12.2026; „MCP Inspector testing“, „MCP server evaluation
framework test tools LLM agent“, „Claude Code project skills SKILL.md“)

Candidates:
- **MCP Inspector** (offiziell) — https://modelcontextprotocol.io/docs/tools/inspector — deckt manuelles Aufrufen,
  Schema-Ansicht, Verbindungstest; deckt nicht: Anforderungen, Stand-Zuordnung, Sicht eines Agenten.
  Läuft über Node (`npx`), der Proxy startet lokale Prozesse. Nur als optionale Ansicht nutzbar.
- **mcp-eval / `mcpevals`** (lastmile-ai) — https://pypi.org/project/mcpevals/ — echter LLM-Agent gegen echte
  MCP-Tools, Assertions und LLM-Judge; deckt nicht: Anforderungs-Dokument, Stand-Zuordnung. Braucht ein
  Agenten-Framework und LLM-Aufrufe, der LLM-Judge widerspricht der Regel „unabhängige Wahrheit“ (Mess-Regeln,
  `FLYWHEEL.md`). Nur Suchergebnis gesehen, Repository und Pflege nicht geöffnet.
- **Skill `mcp-builder`, Phase 4 (Evaluations)** — lokal installiert (`~/.claude/skills/synced/…/mcp-builder`) —
  deckt zehn prüfbare Fragen an einen MCP; deckt nicht: Außen-Feedback, Stand. Gehört zum Bauen, nicht zum Prüfen.
- Intern: `SPEC.md` §6 (Chat-E2E je Tool), Skills `automation-verification` (Evidenz-Format), `eval`,
  `skilleval`, `agentic-gate-verification`. Alle ohne Anforderungen und ohne Stand-Zuordnung.

Decision: **ADAPT** — dünner Projekt-Skill, nur Dokumentation. Evidenz-Format aus `automation-verification`,
Abnahme nach `SPEC.md` §6, Inspector optional. Nur die Verbindung „Befund → Anforderung → Stand“ ist neu.
Saved: kein eigenes Test-Framework, kein eigener Judge, kein Code.
Residual risk: mcp-eval nicht geöffnet (Pflegezustand unbekannt); der Skill ist an einem MCP erprobt
(remarkable-atlas) und noch nicht an einem zweiten; kein zweiter Agent hat ihn befolgt.
