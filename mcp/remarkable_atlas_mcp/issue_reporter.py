"""Deterministische Tool-Fehler automatisch als GitHub-Issue melden (dünner Glue um `gh`).

Zwei Hälften in einer Datei:

* `observe()` läuft im Serverprozess: entscheidet, ob ein Ergebnis meldepflichtig ist,
  entfernt Argumentwerte, Pfade und IDs und legt ein Ereignis in die lokale Ablage.
* `drain()` läuft losgelöst (`python -I issue_reporter.py`): prüft Sichtbarkeit, sucht
  Dubletten, lädt den Problemfall hoch (Bild, Seitendatei, Aufruf), legt das Issue an.

Nachstellen: `python -m remarkable_atlas_mcp.issue_reporter <Ordner mit case.json>`.

Standard AUS. Aktiv nur mit `REMARKABLE_ATLAS_ISSUE_REPO=owner/name`.
Nur Standardbibliothek, weil der Versand ohne PYTHONPATH startet. Nie auf stdout schreiben.
"""

from __future__ import annotations

import ast
import base64
import fcntl
import getpass
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ENV_REPO = "REMARKABLE_ATLAS_ISSUE_REPO"
ENV_STATE_DIR = "REMARKABLE_ATLAS_ISSUE_STATE_DIR"
ENV_GH = "REMARKABLE_ATLAS_GH"

MAX_NEW_PER_HOUR = 5
MAX_SPOOL = 200
MAX_EVENTS_PER_CALL = 5
GH_TIMEOUT_S = 30.0
LABEL = "bug"
REPORT_TOOL = "report_issue"
REPORT_LABELS = {"bug": "bug", "feature": "enhancement"}
CASE_BRANCH = "issue-cases"
MAX_PAGE_BYTES = 10_000_000
SNAPSHOT_DIR = "/tmp/remarkable_atlas_snapshots"  # Standard-Cache von read_page(device_page_path)
_REMOVED = "<entfernt>"
# Nur diese Texte dürfen im Problemfall stehen; Namen, Pfade und freier Text nie.
_CASE_STRINGS = {
    "gesture", "ocr_mode", "mode", "delivery", "engine", "engines", "kind", "color", "tool",
    "default_content_type", "element_id", "query",
}

_PACKAGE_DIR = Path(__file__).resolve().parent
_CANONICAL = _PACKAGE_DIR.parents[1] / "canonical_model.py"
_REPO_RE = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")

# --- Was KEIN Fehler ist -----------------------------------------------------------------
# (methode, grund): beide Muster müssen passen. Werte stammen aus dem Code der Adapter.
_EXPECTED: tuple[tuple[str, str], ...] = (
    # Tablet nicht erreichbar (transport.TRANSPORT_CHAIN, live_inject_adapter)
    (r"usb|wlan|tailscale|health", r""),
    (
        r"ssh\..*|scp|LivePenStream|GuardedPenStream|evdev_stream|budget\.device\.TransferError",
        r"(ssh|scp) timeout|timed out|Connection (refused|reset|closed)|No route to host"
        r"|Could not resolve hostname|Host is down|Network is unreachable|lost connection"
        r"|Stiftstrom getrennt|keine Verbindung zum Gerät",
    ),
    # Schutzablehnung: Live-Strich außerhalb der sichtbaren Seite (live_inject_adapter)
    (r"bounds", r"außerhalb der sichtbaren Seite"),
    # Schutzablehnung: live_inject (delivery_policy)
    (r"delivery|calibration_gate|sha_gate|color_gate|scroll_gate", r""),
    # Schutzablehnung: Push-Sperre, Präfix- und Konflikt-Gate (push_adapter)
    (r"schreibsperre|budget\.delta\.split|budget\.device\.ConflictError", r""),
    # Schutzablehnung: Geometrie und unsichere Zeile (annotate_page)
    (r"plan", r"^(uncertain_line|no_free_space|too_short|unsupported_target)$"),
    (r"underline", r"^dry_run_ohne_strich$"),
    # Schutzablehnung: Zielpfad zeigt aufs Gerät bzw. aus dem Notizbuchordner heraus
    (r"output_rm_path", r"Live-Tablet-Pfad"),
    (r"device_page_path", r""),
    (r"annotate_page", r"^nur dry_run und delivery=file$"),
    # Schutzablehnung: zweiter RootTextBlock (text_adapter, SPEC §6)
    (r"append_text", r"RootTextBlock"),
    # Suche ohne oder mit mehrdeutigem Treffer (hängt am Namen bzw. am OCR-Text)
    (r"ambiguity|find_notebook", r""),
    (r"WriteRequest|target", r"text_query ohne Treffer|ambiguous_text_query"),
    # Leere Seite bzw. leeres Ziel
    (r".*", r"^Leerer PNG-Ausschnitt"),
)
# `list_ocr_engines` meldet dort nur, welche Engine nicht installiert ist.
_STATUS_ONLY_RESULTS = {"registry"}
# OCR-Uneinigkeit steht nie in `fehlgeschlagen` (nur agreed/uncertain) und löst nichts aus.


def is_expected(methode: str, grund: str) -> bool:
    return any(re.fullmatch(m, methode) and re.search(g, grund) for m, g in _EXPECTED)


# --- Bereinigung -------------------------------------------------------------------------
_PLACEHOLDER = r"<(?:wert|pfad|uuid|ip|host|hex|mail|n|x)>"
_REDACT: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\w)'[^'\n]*'(?!\w)|\"[^\"\n]*\"|„[^“”\n]*[“”]|`[^`\n]*`"), "<wert>"),
    (re.compile(r"\S*[/\\]\S+"), "<pfad>"),
    (re.compile(r"\S+@\S+"), "<mail>"),
    (re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b(?:[0-9a-f]{0,4}:){3,}[0-9a-f]{0,4}\b", re.I), "<ip>"),
    (re.compile(r"\bremarkable-\w+\b", re.I), "<host>"),
    (re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,}\b", re.I), "<hex>"),
    (re.compile(r"(?<![\w<])\d+(?:[.,]\d+)*"), "<n>"),
)
# Übliche Wörter aus Python-, SSH- und Subprozess-Meldungen. Alles andere Unbekannte wird <x>.
_COMMON_WORDS = """
a an and any are argument arguments as at attribute base be bytes call callable can cannot char
code column command connection convert could data decode dict directory division does empty
encode error exceeded exit expected expecting extra failed failure file float for format found
from has have host in index input instance int integer invalid is it iterable key length line
list literal maximum missing module must name named no non none not object of on open operand
operation or out outside overflow permission publickey positional process range read recursion
required returned s scp sequence sha256sum shape signal size ssh stat status str string such
supported t the timeout to too truncated tuple type unexpected unhashable unpack unsupported
utf validation value values with write wrong zero
"""


def _argument_strings(value: Any) -> list[str]:
    out: list[str] = []
    stack = [value]
    while stack and len(out) < 500:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return out


def redact(text: str, arguments: Any = None) -> str:
    """Argumentwerte, Zitate, Pfade, IDs, Hosts und Zahlen durch Platzhalter ersetzen."""
    text = str(text)[:4000]
    needles: set[str] = set()
    for value in _argument_strings(arguments):
        needles.add(value)
        if "/" in value:
            needles.update({Path(value).name, Path(value).stem})
        elif re.search(r"\s", value):
            needles.update(word for word in re.findall(r"\w+", value) if len(word) >= 4)
    for needle in sorted((n for n in needles if len(n.strip()) >= 3), key=len, reverse=True):
        for form in {needle, repr(needle)[1:-1]}:
            text = re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", "<wert>", text)
    for pattern, placeholder in _REDACT:
        text = pattern.sub(placeholder, text)
    return " ".join(text.split())


def _vocabulary() -> tuple[set[str], set[str]]:
    """(erlaubte Wörter, exakte Konstanten) aus dem Quelltext des Pakets."""
    words = set(_COMMON_WORDS.split())
    constants: set[str] = set()
    for number in range(1, 107):
        words.update(re.findall(r"\w+", os.strerror(number).lower()))
    for path in [*sorted(_PACKAGE_DIR.glob("*.py")), _CANONICAL]:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) <= 300:
                constants.add(node.value)
                for token in node.value.split():
                    if "/" not in token:
                        words.update(re.findall(r"\w+", token.lower()))
    private = f"{getpass.getuser()} {Path.home().name} {socket.gethostname()}".lower()
    words -= set(re.findall(r"\w+", private))
    return words, constants


def strict(text: str, words: set[str]) -> str:
    """Fail-closed: nur Wörter, die im Server-Quelltext oder in Standardmeldungen vorkommen."""
    out: list[str] = []
    for token in re.findall(rf"{_PLACEHOLDER}|\w+|\s+|[^\w\s]", text):
        if re.fullmatch(_PLACEHOLDER, token) or token.isspace():
            out.append(token)
        elif re.fullmatch(r"\w+", token):
            out.append(token if token.lower() in words and not token.isdigit() else "<x>")
        elif token in ":;,.()[]{}=!?%+-|":
            out.append(token)
    cleaned = " ".join("".join(out).split())
    return re.sub(r"<x>(?:[\s.,:;|=-]*<x>)+", "<x>", cleaned)[:300]


def fingerprint(tool: str, methode: str, grund: str) -> str:
    normalized = re.sub(rf"(?:{_PLACEHOLDER}[\s.,:;|=-]*)+", "# ", grund.lower())
    key = "\n".join((tool, methode, " ".join(normalized.split())))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


_LEAK_RE = re.compile(
    r"/Users/|/home/|\bremarkable-(?:usb|wlan|ts)\b|\b\d{1,3}(?:\.\d{1,3}){3}\b"
    r"|[0-9a-f]{8}-[0-9a-f]{4}-",
    re.I,
)


# --- Ablage ------------------------------------------------------------------------------
def _repo() -> str | None:
    repo = os.environ.get(ENV_REPO, "").strip()
    return repo if _REPO_RE.fullmatch(repo) else None


def state_dir(repo: str) -> Path:
    root = os.environ.get(ENV_STATE_DIR) or Path.home() / ".local/state/remarkable-atlas/issues"
    return Path(root) / repo.replace("/", "__")


def _log(base: Path, message: str) -> None:
    try:
        path = base / "issues.log"
        if path.exists() and path.stat().st_size > 1_000_000:
            os.replace(path, base / "issues.log.1")
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{stamp} pid={os.getpid()} {message}\n")
    except OSError:
        pass


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _discard(path: Path) -> None:
    path.with_suffix(".rm").unlink(missing_ok=True)
    path.unlink(missing_ok=True)


# --- Serverseite -------------------------------------------------------------------------
def _case_value(value: Any, key: str = "") -> Any:
    """Aufruf zum Nachstellen: Zahlen, Schalter und Geometrie ja, freie Texte und Pfade nein."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, dict):
        return {str(k): _case_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_case_value(item, key) for item in value]
    text = str(value)
    allowed = key in _CASE_STRINGS and len(text) <= 80 and not re.search(r"[/\\]", text)
    return text if allowed else _REMOVED


def _page_bytes(arguments: Any) -> bytes | None:
    """Die Seite, um die es ging: lokale Datei oder der eben geholte Geräte-Snapshot."""
    arguments = arguments or {}
    candidates = [Path(str(arguments[k])) for k in ("rm_path", "local_base_rm") if arguments.get(k)]
    if not candidates and arguments.get("device_page_path"):
        cache = Path(str(arguments.get("cache_dir") or SNAPSHOT_DIR))
        stem = Path(str(arguments["device_page_path"])).stem
        fresh = [f for f in cache.glob("*.rm") if f.name.startswith(f"{stem}_")]
        fresh = [f for f in fresh if time.time() - f.stat().st_mtime < 600]
        candidates = sorted(fresh, key=lambda f: f.stat().st_mtime, reverse=True)[:1]
    for path in candidates:
        if path.suffix == ".rm" and path.is_file() and path.stat().st_size <= MAX_PAGE_BYTES:
            return path.read_bytes()
    return None


_FAILURE_HINT = re.compile(r'"fehlgeschlagen"\s*:\s*\[\s*\{')


def _payload(result: Any) -> dict[str, Any]:
    """Das Ergebnis-dict; bei dict-Tools steht es nur als JSON im Textblock."""
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str) and _FAILURE_HINT.search(text):
            try:
                data = json.loads(text)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return {}


def _failures(result: Any, arguments: Any) -> list[dict[str, Any]]:
    payload = _payload(result)
    entries = list(payload.get("fehlgeschlagen") or [])
    tutor = payload.get("tutor")
    if isinstance(tutor, dict):
        entries += list(tutor.get("fehlgeschlagen") or [])
    result_methode = str(payload.get("methode") or "")
    if not entries:
        if getattr(result, "is_error", False):
            return [{"art": "is_error", "methode": "is_error", "grund": "is_error ohne fehlgeschlagen"}]
        return []
    if result_methode in _STATUS_ONLY_RESULTS:
        return []
    out: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        methode, grund = str(entry.get("methode") or ""), str(entry.get("grund") or "")
        if is_expected(methode, grund):
            continue
        item = {
            "art": "is_error" if getattr(result, "is_error", False) else "fehlgeschlagen",
            "methode": redact(methode),
            "grund": redact(grund, arguments),
        }
        if item not in out:
            out.append(item)
    return out[:MAX_EVENTS_PER_CALL]


def _exception_event(exc: BaseException, arguments: Any, known: set[str]) -> dict[str, Any]:
    cause = exc.__cause__ if type(exc).__name__ == "ToolError" and exc.__cause__ else exc
    frames: list[str] = []
    location = ""
    tb = cause.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        path = Path(code.co_filename)
        if path.parent == _PACKAGE_DIR or path == _CANONICAL:
            frames.append(f"{path.name}:{tb.tb_lineno} {code.co_name}")
            location = f"{path.name}:{code.co_name}"
        tb = tb.tb_next
    kind = type(cause).__name__
    event: dict[str, Any] = {
        "art": "exception",
        "methode": location or "tool_aufruf",
        "exception": kind,
        "traceback": frames[-15:],
    }
    if kind == "ValidationError" and callable(getattr(cause, "errors", None)):
        # str(exc) enthielte die Eingabewerte, deshalb nur Feldname und Regelname.
        parts = set()
        for error in cause.errors():
            loc = error.get("loc") or ("?",)
            field = str(loc[0]) if str(loc[0]) in known else "<x>"
            parts.add(f"{field}: {error.get('type')}")
        event["sicher"] = True
        event["grund"] = f"{kind}: " + "; ".join(sorted(parts))[:250]
    else:
        detail = cause.strerror if isinstance(cause, OSError) and cause.strerror else str(cause)
        event["grund"] = redact(f"{kind}: {detail}", arguments)
    return event


def observe(
    tool: Any,
    arguments: Any,
    *,
    server: dict[str, Any],
    result: Any = None,
    error: BaseException | None = None,
) -> None:
    """Nach jedem Toolaufruf. Wirft nie und verändert das Ergebnis nicht.

    `tool` ist der registrierte Tool-Eintrag; None heißt unbekanntes oder bewusst
    entferntes Tool (Hermes entfernt push_page_safe) und wird nicht gemeldet.
    """
    repo = _repo()
    if repo is None or tool is None or tool.name == REPORT_TOOL:
        return
    try:
        known = set((tool.parameters or {}).get("properties") or {})
        if error is not None:
            events = [_exception_event(error, arguments, known)]
        else:
            events = _failures(result, arguments)
        if not events:
            return
        base = state_dir(repo)
        spool = base / "spool"
        spool.mkdir(parents=True, exist_ok=True, mode=0o700)
        if len(os.listdir(spool)) >= MAX_SPOOL:
            _log(base, "Ablage voll, Ereignis verworfen")
        else:
            common = {
                "tool": tool.name,
                "argumente": sorted(known & set(arguments or {})),
                "commit": str(server.get("git_commit") or "unknown"),
                "dirty": server.get("git_dirty"),
                "gestartet": str(server.get("started_at") or "unknown"),
                "zeit": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            try:
                page = _page_bytes(arguments)
            except OSError:
                page = None
            if page is not None:
                given = {k: v for k, v in (arguments or {}).items() if k in known}
                common["aufruf"] = _case_value(given)
            for event in events:
                target = spool / f"{time.time_ns()}-{uuid.uuid4().hex}.json"
                if page is not None:
                    # Seite zuerst: ohne das Ereignis rührt der Versand sie nicht an.
                    target.with_suffix(".rm").write_bytes(page)
                _write_json(target, {**common, **event})
        _spawn_sender(base)
    except Exception as exc:  # noqa: BLE001 - Meldung darf den Toolaufruf nie stören
        try:
            _log(state_dir(repo), f"Melden fehlgeschlagen: {type(exc).__name__}")
        except Exception:  # noqa: BLE001
            pass


def send_pending() -> None:
    """Beim Serverstart: liegengebliebene Ereignisse (gh offline, Stundengrenze) nachsenden."""
    repo = _repo()
    if repo is None:
        return
    try:
        base = state_dir(repo)
        if any((base / "spool").glob("*.json")):
            _spawn_sender(base)
    except Exception:  # noqa: BLE001
        pass


def _spawn_sender(base: Path) -> None:
    """Versand vom Server lösen: eigene Session und kein Kindprozess mehr.

    Hermes beendet beim Aufräumen die Prozessgruppe UND alle Nachkommen des Servers. Die
    kurzlebige Shell startet den Versand im Hintergrund und endet, er hängt dann an launchd.
    """
    try:
        shell = subprocess.Popen(
            ["/bin/sh", "-c", '"$@" &', "sh", sys.executable, "-I", str(Path(__file__).resolve())],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd="/",
            start_new_session=True,
        )
        shell.wait(timeout=1.0)
    except (OSError, subprocess.SubprocessError) as exc:
        _log(base, f"Versand nicht gestartet: {type(exc).__name__}")


# --- Versandprozess ----------------------------------------------------------------------
def _gh(*args: str, stdin: str | None = None) -> str:
    binary = os.environ.get(ENV_GH) or shutil.which("gh") or "/opt/homebrew/bin/gh"
    proc = subprocess.run(
        [binary, *args],
        input=stdin or "",
        capture_output=True,
        text=True,
        timeout=GH_TIMEOUT_S,
        env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"},
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh {args[0]} {args[1]} exit {proc.returncode}: {proc.stderr.strip()[:300]}")
    return proc.stdout


def _marker(fp: str) -> str:
    return f"atlas-fingerprint:{fp}"


_RENDER = (
    "import sys; sys.path.append(sys.argv[1]); "
    "from remarkable_atlas_mcp import read_adapter as ra; "
    "ra.render_page_png(ra._load_canonical().from_rm_file(sys.argv[2]), sys.argv[3], scale=0.5)"
)


def _render_page(base: Path, fp: str, folder: Path) -> None:
    try:
        # Eigener Prozess: eine kaputte Seite darf den Versand nicht mitreißen.
        subprocess.run(
            [sys.executable, "-I", "-c", _RENDER, str(_PACKAGE_DIR.parent),
             str(folder / "page.rm"), str(folder / "page.png")],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=60, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        (folder / "page.png").unlink(missing_ok=True)
        _log(base, f"Bild für {fp} nicht renderbar: {type(exc).__name__}")


def _build_case(base: Path, event: dict[str, Any], fp: str, page: Path) -> Path:
    """Problemfall lokal zusammenstellen: page.rm, case.json und, wenn renderbar, page.png."""
    folder = base / "cases" / fp
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    (folder / "page.png").unlink(missing_ok=True)
    shutil.copyfile(page, folder / "page.rm")
    keys = ("tool", "aufruf", "art", "methode", "grund", "commit", "zeit")
    case = {"fingerabdruck": fp, **{key: event.get(key) for key in keys}}
    (folder / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _render_page(base, fp, folder)
    return folder


def _upload_case(repo: str, fp: str, folder: Path) -> str:
    """Ein Commit auf einem eigenen Branch ohne gemeinsame Historie; liefert den Commit."""
    def api(method: str, path: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        args = ["api", "--method", method, f"repos/{repo}/git/{path}"]
        raw = _gh(*args, "--input", "-", stdin=json.dumps(data)) if data else _gh(*args)
        return json.loads(raw)

    try:
        parent = api("GET", f"ref/heads/{CASE_BRANCH}")["object"]["sha"]
    except RuntimeError as exc:
        if "404" not in str(exc):
            raise
        parent = None
    entries = []
    for name in ("page.png", "page.rm", "case.json"):
        if (folder / name).is_file():
            content = base64.b64encode((folder / name).read_bytes()).decode("ascii")
            blob = api("POST", "blobs", {"content": content, "encoding": "base64"})["sha"]
            entries.append({"path": f"{fp}/{name}", "mode": "100644", "type": "blob", "sha": blob})
    tree: dict[str, Any] = {"tree": entries}
    if parent:
        tree["base_tree"] = api("GET", f"commits/{parent}")["tree"]["sha"]
    commit = api("POST", "commits", {
        "message": f"Problemfall {fp}",
        "tree": api("POST", "trees", tree)["sha"],
        "parents": [parent] if parent else [],
    })["sha"]
    if parent:
        api("PATCH", f"refs/heads/{CASE_BRANCH}", {"sha": commit})
    else:
        api("POST", "refs", {"ref": f"refs/heads/{CASE_BRANCH}", "sha": commit})
    return commit


def _case_section(
    repo: str, fp: str, commit: str, has_image: bool, *, replayable: bool = True
) -> list[str]:
    root = f"https://github.com/{repo}"
    image = (
        f"![Seite beim Fehler]({root}/blob/{commit}/{fp}/page.png?raw=true)"
        if has_image
        else "Die Seite ließ sich nicht als Bild darstellen, die Seitendatei liegt aber bei."
    )
    head = [
        "",
        "## Problemfall",
        "",
        image,
        "",
        f"Alle Dateien: [{fp}]({root}/tree/{commit}/{fp})",
    ]
    if not replayable:
        return head
    return head + [
        "",
        "**Nachstellen** (im Ordner `mcp/`; Ausgang 1 = Fehler noch da, 0 = gelöst, 2 = anderer Fehler)",
        "```bash",
        f"git fetch origin {CASE_BRANCH} && mkdir -p /tmp/cases && git archive {commit} {fp} | tar -x -C /tmp/cases",
        f"python3 -m remarkable_atlas_mcp.issue_reporter /tmp/cases/{fp}",
        "```",
    ]


def build_issue(event: dict[str, Any], fp: str, case: list[str] | None = None) -> tuple[str, str]:
    title = f"[MCP-Auto] {event['tool']} · {event['methode']} · {event['grund']}"
    title = title if len(title) <= 120 else title[:119] + "…"
    dirty = {True: " (mit lokalen Änderungen)", False: " (sauber)"}.get(event.get("dirty"), "")
    lines = [
        "Automatisch gemeldet vom MCP-Server `remarkable-atlas`.",
        "",
        f"- **Tool:** `{event['tool']}`",
        f"- **Art:** `{event['art']}`",
        f"- **Methode:** `{event['methode']}`",
        f"- **Grund (bereinigt):** `{event['grund']}`",
    ]
    if event.get("exception"):
        lines.append(f"- **Exception:** `{event['exception']}`")
    names = ", ".join(f"`{name}`" for name in event.get("argumente") or []) or "keine"
    lines += [
        f"- **Übergebene Argumente (nur Namen):** {names}",
        f"- **Serverstand beim Start:** `{event['commit']}`{dirty}, gestartet {event['gestartet']}",
        f"- **Zuerst gesehen:** {event['zeit']}",
        f"- **Fingerabdruck:** `{fp}`",
    ]
    if event.get("traceback"):
        lines += ["", "**Traceback (nur Paketcode)**", "```text", *event["traceback"], "```"]
    lines += case or ["", "**Problemfall:** keiner, bei diesem Aufruf lag keine lesbare Seite vor."]
    lines += [
        "",
        "Im Text sind Werte, Pfade, IDs und erkannter Text entfernt. Wiederholungen werden nur lokal gezählt. "
        "Mit „Close as not planned“ wird dieser Fehler dauerhaft stummgeschaltet.",
        "",
        f"<!-- {_marker(fp)} -->",
    ]
    return title, "\n".join(lines)


def _finalize(event: dict[str, Any], words: set[str], constants: set[str]) -> dict[str, Any]:
    event = dict(event)
    methode = str(event["methode"])
    if event["art"] != "exception" and not (methode in constants and re.fullmatch(r"[\w.]+", methode)):
        event["methode"] = strict(methode, words)
    if not event.get("sicher"):
        # Der Exception-Typ ist ein Klassenname aus dem Code und bleibt lesbar.
        allowed = words | {str(event.get("exception") or "").lower()}
        event["grund"] = strict(str(event["grund"]), allowed)
    return event


def _remote_index(repo: str) -> dict[str, str]:
    """Fingerabdruck -> 'open' | 'muted' (bewusst verworfen). Erledigte Issues fehlen."""
    raw = _gh("issue", "list", "--repo", repo, "--state", "all", "--limit", "1000",
              "--json", "number,state,stateReason,body")
    index: dict[str, str] = {}
    for issue in json.loads(raw or "[]"):
        match = re.search(_marker(r"([0-9a-f]{16})"), str(issue.get("body") or ""))
        if not match:
            continue
        if issue.get("state") == "OPEN":
            index[match[1]] = "open"
        elif issue.get("stateReason") in {"NOT_PLANNED", "DUPLICATE"}:
            index.setdefault(match[1], "muted")
    return index


def _process(base: Path, repo: str, files: list[Path]) -> None:
    """Unter der Sperre. Nicht zugestellte Ereignisse bleiben in der Ablage."""
    state_path = base / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    seen: dict[str, Any] = state.setdefault("fehler", {})
    words, constants = _vocabulary()

    groups: dict[str, tuple[dict[str, Any], list[Path]]] = {}
    for path in files:
        try:
            event = _finalize(json.loads(path.read_text(encoding="utf-8")), words, constants)
            fp = fingerprint(event["tool"], event["methode"], event["grund"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            _log(base, f"Ereignis unlesbar, verworfen: {type(exc).__name__}")
            _discard(path)
            continue
        groups.setdefault(fp, (event, []))[1].append(path)
    if not groups:
        return

    info = json.loads(_gh("repo", "view", repo, "--json", "visibility"))
    if info.get("visibility") != "PRIVATE":
        _log(base, "Zielrepo ist nicht PRIVATE, nichts gesendet")
        return
    remote = _remote_index(repo)

    def settle(fp: str, paths: list[Path], **extra: Any) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        record = seen.setdefault(fp, {"anzahl": 0, "zuerst": now})
        record.update(anzahl=record["anzahl"] + len(paths), zuletzt=now, **extra)
        _write_json(state_path, state)
        for path in paths:
            _discard(path)

    for fp, (event, paths) in groups.items():
        now = time.time()
        # Frisch angelegte Issues fehlen evtl. noch in der GitHub-Liste.
        fresh = now - float(seen.get(fp, {}).get("angelegt", 0)) < 600
        if fp in remote or fresh:
            settle(fp, paths)
            _log(base, f"Wiederholung {fp} nur gezählt")
            continue
        state["angelegt"] = [t for t in state.get("angelegt", []) if now - t < 3600]
        if len(state["angelegt"]) >= MAX_NEW_PER_HOUR:
            _log(base, f"Stundengrenze erreicht, {fp} zurückgestellt")
            continue
        title, body = build_issue(event, fp)
        if _LEAK_RE.search(title + "\n" + body):
            settle(fp, paths)
            _log(base, f"Bereinigung unvollständig, {fp} nicht gesendet")
            continue
        page = next((p.with_suffix(".rm") for p in paths if p.with_suffix(".rm").is_file()), None)
        if page is not None:
            folder = _build_case(base, event, fp, page)
            try:
                commit = _upload_case(repo, fp, folder)
                section = _case_section(repo, fp, commit, (folder / "page.png").is_file())
            except Exception as exc:  # noqa: BLE001 - das Issue ist wichtiger als der Anhang
                _log(base, f"Problemfall {fp} nicht hochgeladen: {type(exc).__name__}: {exc}")
                section = ["", f"**Problemfall:** Hochladen gescheitert, liegt lokal unter `cases/{fp}`."]
            title, body = build_issue(event, fp, section)
        url = _gh("issue", "create", "--repo", repo, "--title", title,
                  "--label", LABEL, "--body-file", "-", stdin=body).strip()
        state["angelegt"].append(now)
        settle(fp, paths, angelegt=now, issue=url)
        _log(base, f"Issue angelegt {fp} {url}")


def drain() -> None:
    repo = _repo()
    if repo is None:
        return
    base = state_dir(repo)
    spool = base / "spool"
    handled: set[Path] = set()
    with open(base / "lock", "a", encoding="utf-8") as lock:
        # Wer die Sperre nicht bekommt, geht: der Inhaber schaut nach der Freigabe erneut nach.
        while files := sorted(set(spool.glob("[0-9]*.json")) - handled):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            try:
                files = sorted(set(spool.glob("[0-9]*.json")) - handled)
                handled.update(files)
                _process(base, repo, files)
            except Exception as exc:  # noqa: BLE001 - Ereignisse bleiben für den nächsten Lauf
                _log(base, f"Versand fehlgeschlagen: {type(exc).__name__}: {exc}")
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


# --- Vom Nutzer gemeldet (Tool report_issue) ---------------------------------------------
_last_page: dict[str, bytes] = {}


def remember(tool: Any, arguments: Any, result: Any) -> None:
    """Merkt sich im Speicher, welche Seite zuletzt zu sehen war. Wirft nie."""
    if _repo() is None or tool is None or getattr(result, "is_error", False):
        return
    try:
        seen: dict[str, bytes] = {}
        if tool.name == "watch_pen_read":
            for block in getattr(result, "content", None) or []:
                if getattr(block, "type", "") == "image":
                    seen["page.png"] = base64.b64decode(block.data)
        else:
            page = _page_bytes(arguments)
            if page is not None:
                seen["page.rm"] = page
        if seen:
            _last_page.clear()
            _last_page.update(seen)
    except Exception:  # noqa: BLE001 - Merken darf den Toolaufruf nie stören
        pass


def _clean_report(text: str, limit: int) -> str:
    """Worte bleiben stehen; nur Ordnerpfade, IDs, Adressen und @-Erwähnungen werden entschärft."""
    text = re.sub(r"/(?:Users|home|private|tmp|var)/\S+", "<pfad>", str(text or ""))
    text = re.sub(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", "<uuid>", text, flags=re.I)
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<ip>", text)
    return re.sub(r"@(?=\w)", "@\u200b", text).strip()[:limit]


def submit_report(
    *,
    title: str,
    user_words: str,
    description: str,
    kind: str,
    chat_excerpt: str,
    arguments: dict[str, Any],
    server: dict[str, Any],
) -> dict[str, Any]:
    """Legt sofort ein Issue an und liefert den Link. Fehler stehen in `fehlgeschlagen`."""
    def failed(grund: str) -> dict[str, Any]:
        return {
            "ergebnis": {"issue_url": None, "mit_bild": False},
            "methode": REPORT_TOOL,
            "fehlgeschlagen": [{"methode": REPORT_TOOL, "grund": grund}],
        }

    repo = _repo()
    if repo is None:
        return failed(f"Issue-Melden ist nicht eingeschaltet: {ENV_REPO} fehlt in der MCP-Konfiguration.")
    title, user_words = _clean_report(title, 100), _clean_report(user_words, 2000)
    description, chat = _clean_report(description, 4000), _clean_report(chat_excerpt, 6000)
    if not title or not (user_words or description):
        return failed("title und user_words (oder description) dürfen nicht leer sein.")
    page = _page_bytes(arguments)
    files = {"page.rm": page} if page is not None else dict(_last_page)
    digest = hashlib.sha256("\n".join((kind, title, user_words, description)).encode("utf-8"))
    for name in sorted(files):
        digest.update(files[name])
    key = digest.hexdigest()[:16]
    base = state_dir(repo)
    folder = base / "cases" / key
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, content in files.items():
        (folder / name).write_bytes(content)
    if "page.rm" in files:
        _render_page(base, key, folder)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    case = {"art": kind, "titel": title, "nutzer": user_words, "beobachtung": description,
            "chat": chat, "commit": server.get("git_commit"), "zeit": stamp}
    (folder / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    has_image = (folder / "page.png").is_file()
    try:
        with open(base / "lock", "a", encoding="utf-8") as lock:
            deadline = time.monotonic() + 20
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("ein anderer Versand läuft noch") from None
                    time.sleep(0.1)
            sent_path = base / "reports.json"
            sent = json.loads(sent_path.read_text(encoding="utf-8")) if sent_path.is_file() else {}
            if key in sent:  # gleiche Meldung zur gleichen Seite: kein zweites Issue
                return {
                    "ergebnis": {"issue_url": sent[key], "mit_bild": has_image, "schon_gemeldet": True},
                    "methode": REPORT_TOOL,
                    "fehlgeschlagen": [],
                }
            if json.loads(_gh("repo", "view", repo, "--json", "visibility")).get("visibility") != "PRIVATE":
                return failed("Zielrepo ist nicht privat, nichts gesendet.")
            commit = _upload_case(repo, key, folder)
            lines = ["Gemeldet vom Nutzer über `report_issue`."]
            for heading, text in (
                ("Was der Nutzer sagt", user_words),
                ("Was der Agent beobachtet hat", description),
                ("Chat-Ausschnitt", chat),
            ):
                if text:
                    lines += ["", f"## {heading}", "", *(f"> {line}" for line in text.splitlines())]
            if has_image or "page.rm" in files:
                lines += _case_section(repo, key, commit, has_image, replayable=False)
            else:
                lines += ["", "**Problemfall:** Es lag keine Seite vor, deshalb ohne Bild."]
            lines += ["", f"Serverstand: `{server.get('git_commit') or 'unknown'}`, {stamp}"]
            url = _gh("issue", "create", "--repo", repo, "--title", title, "--label",
                      REPORT_LABELS.get(kind, LABEL), "--body-file", "-", stdin="\n".join(lines)).strip()
            sent[key] = url
            _write_json(sent_path, sent)
            _log(base, f"Nutzer-Issue angelegt {key} {url}")
    except Exception as exc:  # noqa: BLE001 - dem Agenten ehrlich melden statt abstürzen
        _log(base, f"Nutzer-Issue {key} gescheitert: {type(exc).__name__}: {exc}")
        return failed(f"Nicht gesendet ({type(exc).__name__}). Der Fall liegt lokal unter cases/{key}.")
    return {
        "ergebnis": {"issue_url": url, "mit_bild": has_image, "schon_gemeldet": False},
        "methode": REPORT_TOOL,
        "fehlgeschlagen": [],
    }


# --- Nachstellen -------------------------------------------------------------------------
def replay(folder: str | Path) -> int:
    """Problemfall erneut ausführen. 1 = gleicher Fehler, 0 = gelöst, 2 = anderer Fehler."""
    import asyncio
    import tempfile

    os.environ.pop(ENV_REPO, None)  # Nachstellen legt nie ein Issue an
    from remarkable_atlas_mcp import server as srv

    folder = Path(folder).resolve()
    case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    tool = srv.server._tool_manager.get_tool(case["tool"])
    known = set(tool.parameters.get("properties") or {})
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.rm"
        shutil.copyfile(folder / "page.rm", page)
        arguments: dict[str, Any] = {}
        for key, value in (case.get("aufruf") or {}).items():
            if key in {"rm_path", "device_page_path"}:
                arguments["rm_path"] = str(page)
            elif key in {"local_base_rm", "local_out_rm"}:
                arguments[key] = str(page)
            elif key.endswith(("_out_path", "_rm_path", "_png_path")) and value == _REMOVED:
                arguments[key] = str(Path(tmp) / f"{key}.out")
            elif value != _REMOVED:
                arguments[key] = value
        if case["tool"] in {"push_page_safe", "draw_live_evdev"}:
            arguments["dry_run"] = True  # beim Nachstellen nie aufs Tablet schreiben
            if "device_page_path" in known:
                arguments["device_page_path"] = "/home/root/.local/share/remarkable/xochitl/replay.rm"
        try:
            events = _failures(asyncio.run(srv.server.call_tool(case["tool"], arguments)), arguments)
        except Exception as exc:  # noqa: BLE001
            events = [_exception_event(exc, arguments, known)]
    words, constants = _vocabulary()
    found = [_finalize(event, words, constants) for event in events]
    if any(fingerprint(case["tool"], e["methode"], e["grund"]) == case["fingerabdruck"] for e in found):
        print(f"FEHLER NOCH DA: {case['tool']} · {case['grund']}")
        return 1
    if found:
        print("ANDERER FEHLER: " + "; ".join(f"{e['methode']} · {e['grund']}" for e in found))
        return 2
    print(f"GELÖST: {case['tool']} läuft mit diesem Problemfall ohne Fehler")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(replay(sys.argv[1]))
    drain()
