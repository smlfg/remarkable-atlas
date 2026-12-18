# UPSTREAM_SEARCH — MCP-Fehler automatisch als GitHub-Issue (2026-12-18)

Bedarf: Fehler aller MCP-Tools dedupliziert als Issue in ein privates Repo, ohne Notizinhalte, auch wenn der Harness den Server sofort beendet.

| Kandidat | URL | Passung | Entscheidung |
|---|---|---|---|
| Sentry (`MCPIntegration` + GitHub-Alert-Aktion) | https://docs.sentry.io/platforms/python/integrations/mcp/ · https://docs.sentry.io/organization/integrations/source-code-mgmt/github/ | Erfasst MCP-Toolfehler und kann Issues per Alert-Regel anlegen. Braucht SDK-Installation, Konto und Fremddienst; `fehlgeschlagen`-Einträge kennt es nicht. | Abgelehnt: zu groß, Daten gehen an Dritte |
| GlitchTip | https://glitchtip.com/documentation/integrations | Sentry-kompatibel, selbst hostbar. Die Integrationsseite nennt keine GitHub-Issue-Erstellung. | Abgelehnt: eigener Dienst, Kernfunktion nicht belegt |
| py-splat 1.0.0 (MIT) | https://pypi.org/project/py-splat/ | Exception → Issue, aber Middleware für Flask/FastAPI/Django; sendet laut Beschreibung Traceback und Logs. | Abgelehnt: kein MCP, Datenschutz |
| exc2issue 0.7.0 | https://pypi.org/project/exc2issue/ | Decorator je Funktion, Dublettenschutz über Titel. Abhängigkeit `google-genai`, Beschreibungstexte über Gemini. | Abgelehnt: je Tool einzeln, Daten an Google |
| MCP-SDK 2.0.0 `middleware` / `Extension.intercept_tool_call` (installiert) | https://github.com/modelcontextprotocol/python-sdk | Zentrale Stelle, sitzt aber über `_handle_call_tool`: Exception ist dort schon zu Text geworden, Typ und Traceback fehlen. | Teilweise: stattdessen öffentliche Methode `MCPServer.call_tool` überschrieben |
| `gh` CLI (installiert, angemeldet) | https://cli.github.com/manual/gh_issue_create | Anmeldung, Sichtbarkeit, Suche und Anlegen vorhanden. | **Gewählt** |

Ergebnis: nichts installiert. Glue in `mcp/remarkable_atlas_mcp/issue_reporter.py`. Quellen sind Paket- und Doku-Seiten, der Fremdcode wurde nicht geprüft.
