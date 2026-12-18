"""Fehler -> GitHub-Issue. `gh` ist immer ein Fake, es entsteht nie ein echtes Issue."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from remarkable_atlas_mcp import device_adapter as da
from remarkable_atlas_mcp import issue_reporter as ir
from remarkable_atlas_mcp import server as srv
from remarkable_atlas_mcp import transport

REPO = "test-owner/test-repo"
MCP_DIR = Path(__file__).resolve().parents[1]
NOTEBOOK = "cccccccc-cccc-cccc-cccc-cccccccccccc"
PAGE = "11111111-1111-1111-1111-111111111111"
DEVICE_PATH = f"{da.XOCHITL_DIR}/{NOTEBOOK}/{PAGE}.rm"

FAKE_GH = r'''#!{python}
import json, os, pathlib, sys, time
root = pathlib.Path(os.environ["FAKE_GH_DIR"])
args = sys.argv[1:]
with open(root / "calls.log", "a") as log:
    log.write(json.dumps(args) + "\n")
store = root / "issues"
if args[:2] == ["repo", "view"]:
    print(json.dumps({{"visibility": (root / "visibility").read_text()}}))
elif args[:2] == ["issue", "list"]:
    print(json.dumps([json.loads(p.read_text()) for p in sorted(store.glob("*.json"))]))
elif args[:2] == ["issue", "create"]:
    time.sleep(0.3)
    body = sys.stdin.read()
    issue = dict(number=time.time_ns(), state="OPEN", stateReason="", body=body,
                 title=args[args.index("--title") + 1], label=args[args.index("--label") + 1])
    (store / f"{{issue['number']}}-{{os.getpid()}}.json").write_text(json.dumps(issue))
    print("https://example.invalid/issues/1")
elif args[0] == "api":
    if (root / "api_broken").exists():
        sys.exit("gh: kaputt (HTTP 500)")
    method, path = args[2], args[3].split("/git/")[1]
    data = json.loads(sys.stdin.read()) if "--input" in args else None
    ref = root / "ref"
    if method == "GET" and path.startswith("ref/"):
        if not ref.exists():
            sys.exit("gh: Not Found (HTTP 404)")
        print(json.dumps({{"object": {{"sha": ref.read_text()}}}}))
    elif method == "GET":
        print(json.dumps({{"tree": {{"sha": "t0"}}}}))
    else:
        n = len(list(root.glob("api-*"))) + 1
        (root / f"api-{{n:03d}}.json").write_text(json.dumps([method, path, data]))
        if "refs" in path:
            ref.write_text(data["sha"])
        print(json.dumps({{"sha": f"{{n:040x}}"}}))
else:
    sys.exit(2)
'''


class Gh:
    def __init__(self, root: Path) -> None:
        self.root = root

    def issues(self) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted((self.root / "issues").glob("*.json"))]

    def calls(self) -> list[list[str]]:
        log = self.root / "calls.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def update(self, **fields) -> None:
        for path in (self.root / "issues").glob("*.json"):
            path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))


@pytest.fixture
def gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Gh:
    root = tmp_path / "gh"
    (root / "issues").mkdir(parents=True)
    (root / "visibility").write_text("PRIVATE")
    binary = root / "gh"
    binary.write_text(FAKE_GH.format(python=sys.executable))
    binary.chmod(0o755)
    monkeypatch.setenv("FAKE_GH_DIR", str(root))
    monkeypatch.setenv(ir.ENV_GH, str(binary))
    monkeypatch.setenv(ir.ENV_REPO, REPO)
    monkeypatch.setenv(ir.ENV_STATE_DIR, str(tmp_path / "state"))
    return Gh(root)


@pytest.fixture
def inline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Versand im Testprozess statt losgelöst, damit nichts nachläuft."""
    monkeypatch.setattr(ir, "_spawn_sender", lambda _base: ir.drain())


def base() -> Path:
    return ir.state_dir(REPO)


def spooled() -> list[Path]:
    return list((base() / "spool").glob("*.json"))


def state() -> dict:
    return json.loads((base() / "state.json").read_text())


def wait_for(condition, timeout_s: float = 20.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if value := condition():
            return value
        time.sleep(0.02)
    pytest.fail("Bedingung nicht rechtzeitig erfüllt")


def call(tool_name: str, /, **arguments):
    return asyncio.run(srv.server.call_tool(tool_name, arguments))


def result_tool(monkeypatch, result) -> None:
    """Registriertes Tool liefert ein festes dict, wie ein Adapter."""
    tool = srv.server._tool_manager.get_tool("find_notebook_pages")
    monkeypatch.setattr(tool, "fn", lambda **_: result)


def failure(methode: str, grund: str, result_methode: str = "ssh.find_notebook") -> dict:
    return {
        "ergebnis": {},
        "methode": result_methode,
        "fehlgeschlagen": [{"methode": methode, "grund": grund}],
    }


# --- meldepflichtig ----------------------------------------------------------------------
def test_exception_becomes_issue_and_is_reraised(gh, inline):
    with pytest.raises(Exception, match="No such file"):
        call("read_page", rm_path="/Users/geheim/Tagebuch.rm")
    (issue,) = gh.issues()
    assert issue["label"] == "bug"
    assert "read_page" in issue["title"] and "FileNotFoundError" in issue["title"]
    assert "No such file or directory" in issue["body"]
    assert "server.py:" in issue["body"] and "`rm_path`" in issue["body"]
    assert srv._SERVER_META["git_commit"] in issue["body"]
    assert "geheim" not in json.dumps(issue) and "Tagebuch" not in json.dumps(issue)


def test_is_error_becomes_issue_and_result_is_unchanged(gh, inline):
    result = call("read_page")
    assert result.is_error
    (issue,) = gh.issues()
    assert "**Art:** `is_error`" in issue["body"]
    assert "ist erforderlich" in issue["body"]


def test_real_failure_entry_in_dict_result_becomes_issue(gh, inline, monkeypatch):
    result_tool(monkeypatch, failure("ssh.list_notebooks", "Permission denied (publickey)."))
    assert call("find_notebook_pages", name="x").is_error is False
    (issue,) = gh.issues()
    assert "ssh.list_notebooks" in issue["title"] and "Permission denied" in issue["title"]


def test_argument_error_names_field_but_not_value(gh, inline):
    with pytest.raises(Exception):
        call("health", timeout_s="Geheimwert")
    (issue,) = gh.issues()
    assert "timeout_s: float_parsing" in issue["body"]
    assert "Geheimwert" not in json.dumps(issue)


# --- nicht meldepflichtig ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("methode", "grund"),
    [
        ("usb", "ssh: connect to host remarkable-usb port 22: Connection refused"),
        ("ssh.sha256", "ssh timeout"),
        ("scp", "lost connection"),
        ("scroll_gate", "evdev bildet Overscan/Scroll nicht ab"),
        ("schreibsperre", "Schreibsperre aktiv"),
        ("budget.delta.split", "Präfix weicht ab"),
        ("budget.device.ConflictError", "Auf dem Geraet liegt inzwischen etwas anderes"),
        ("plan", "uncertain_line"),
        ("plan", "no_free_space"),
        ("output_rm_path", "Ausgabepfad darf kein Live-Tablet-Pfad sein (Marker: 'xochitl')."),
        ("append_text", "Auf der Seite existiert bereits ein RootTextBlock; ein zweiter"),
        ("find_notebook", "kein Notizbuch für 'Tagebuch'"),
        ("ambiguity", "mehr als ein exakter Treffer"),
        ("WriteRequest", "text_query ohne Treffer: 'x'"),
        ("glm_ocr", "Leerer PNG-Ausschnitt (keine Striche im Ziel)"),
    ],
)
def test_expected_rejection_creates_nothing(gh, inline, monkeypatch, methode, grund):
    result_tool(monkeypatch, failure(methode, grund))
    call("find_notebook_pages", name="x")
    assert gh.calls() == [] and not base().exists()


@pytest.mark.parametrize(
    ("methode", "grund"),
    [
        ("plan", "unknown_line"),
        ("digest_gate", "Präfix der Ausgabedatei weicht von der Quelle ab"),
        ("budget.device.VerifyError", "SHA weicht ab"),
        ("append_text", "list index out of range"),
        ("output_rm_path", "output_rm_path ist bei dry_run=False erforderlich."),
        ("glm_ocr", "Timeout nach 45.0s"),
    ],
)
def test_neighbours_of_expected_rejections_are_reported(gh, inline, monkeypatch, methode, grund):
    result_tool(monkeypatch, failure(methode, grund))
    call("find_notebook_pages", name="x")
    assert len(gh.issues()) == 1


def test_real_live_inject_rejection_and_engine_registry_create_nothing(gh, inline):
    rm = next((MCP_DIR.parent / "corpus/pages").glob("17_*.rm"))
    result = call(
        "annotate_page",
        rm_path=str(rm),
        gesture="underline",
        target={"kind": "line_index", "index": 0},
        delivery="live_inject",
    )
    assert "calibration_gate" in result.content[0].text
    call("list_ocr_engines")
    assert gh.calls() == []


def test_removed_tool_is_not_reported(gh, inline):
    with pytest.raises(Exception, match="Unknown tool"):
        call("gibt_es_nicht")
    assert gh.calls() == []


# --- Dubletten, Grenzen ------------------------------------------------------------------
def test_same_error_with_other_values_is_only_counted(gh, inline):
    for name in ("eins", "zwei"):
        with pytest.raises(Exception):
            call("read_page", rm_path=f"/tmp/{name}-{time.time_ns()}.rm")
    assert len(gh.issues()) == 1
    (record,) = state()["fehler"].values()
    assert record["anzahl"] == 2


def test_open_issue_from_elsewhere_prevents_duplicate(gh, inline, monkeypatch, tmp_path):
    call("read_page")
    monkeypatch.setenv(ir.ENV_STATE_DIR, str(tmp_path / "anderer_rechner"))
    call("read_page")
    assert len(gh.issues()) == 1


@pytest.mark.parametrize(("reason", "expected"), [("COMPLETED", 2), ("NOT_PLANNED", 1)])
def test_closed_issue(gh, inline, reason, expected):
    call("read_page")
    gh.update(state="CLOSED", stateReason=reason)
    data = state()
    for record in data["fehler"].values():
        record["angelegt"] -= 3600
    (base() / "state.json").write_text(json.dumps(data))
    call("read_page")
    assert len(gh.issues()) == expected


def test_two_parallel_server_processes_create_one_issue(gh):
    script = (
        "import asyncio, sys\n"
        "from remarkable_atlas_mcp import server as s\n"
        "print('bereit', flush=True); sys.stdin.readline()\n"
        "asyncio.run(s.server.call_tool('read_page', {}))\n"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        for _ in range(2)
    ]
    for proc in procs:
        assert proc.stdout.readline() == "bereit\n"
    for proc in procs:
        proc.stdin.write("los\n")
        proc.stdin.flush()
    for proc in procs:
        proc.communicate(timeout=30)
        assert proc.returncode == 0

    def both_counted():
        try:
            return sum(r["anzahl"] for r in state()["fehler"].values()) == 2 and not spooled()
        except OSError:
            return False

    wait_for(both_counted)
    assert len(gh.issues()) == 1


def test_hourly_limit_defers_the_rest(gh, inline, monkeypatch):
    monkeypatch.setattr(ir, "MAX_NEW_PER_HOUR", 2)
    for methode in ("preview_png", "digest_gate", "evdev_codec", "local.read"):
        result_tool(monkeypatch, failure(methode, "unbekannter Fehler"))
        call("find_notebook_pages", name="x")
    assert len(gh.issues()) == 2 and len(spooled()) == 2


# --- Datenschutz -------------------------------------------------------------------------
def test_sensitive_values_never_leave_the_machine(gh, inline, monkeypatch):
    secret_reason = (
        f"cat: can't open '{DEVICE_PATH}': kaputt; root@10.11.99.1 remarkable-usb fe80::1:2:3 "
        f"/Users/samuelfleig/Meine Notizen/Therapie.rm {PAGE} deadbeef1234 "
        "Notizbuch „Liebesbrief“ gelesen: Liebling Mitternacht Passwort Hunter2 "
        "input_value={'text': 'Diagnose"
    )
    result_tool(monkeypatch, failure("ssh.sha256", secret_reason))
    call("find_notebook_pages", name="Liebling Mitternacht", host="10.11.99.1")
    (issue,) = gh.issues()
    sent = json.dumps([issue, gh.calls()], ensure_ascii=False)
    local = "".join(p.read_text() for p in base().rglob("*") if p.is_file())
    for secret in (
        NOTEBOOK, PAGE, "samuelfleig", "/Users/", "/home/", "10.11.99.1", "remarkable-usb", "fe80",
        "deadbeef", "Therapie", "Liebesbrief", "Liebling", "Mitternacht", "Passwort", "Hunter2",
        "Diagnose",
    ):
        assert secret.lower() not in sent.lower(), secret
    assert PAGE not in local and "Mitternacht" not in local


def test_spool_is_redacted_before_sending(gh, monkeypatch):
    monkeypatch.setattr(ir, "_spawn_sender", lambda _base: None)
    result_tool(monkeypatch, failure("ssh.sha256", f"can't open '{DEVICE_PATH}' Tagebuch"))
    call("find_notebook_pages", name="Tagebuch")
    (path,) = spooled()
    assert PAGE not in path.read_text() and "Tagebuch" not in path.read_text()


@pytest.mark.parametrize("visibility", ["PUBLIC", "INTERNAL"])
def test_non_private_repo_gets_nothing(gh, inline, visibility):
    (gh.root / "visibility").write_text(visibility)
    call("read_page")
    assert gh.issues() == []
    assert [c[:2] for c in gh.calls()] == [["repo", "view"]]
    assert len(spooled()) == 1


# --- aus, kaputt, beendet ----------------------------------------------------------------
@pytest.mark.parametrize("value", [None, "", "kein-repo"])
def test_without_variable_nothing_happens(gh, monkeypatch, tmp_path, value):
    if value is None:
        monkeypatch.delenv(ir.ENV_REPO)
    else:
        monkeypatch.setenv(ir.ENV_REPO, value)
    monkeypatch.setattr(ir.subprocess, "Popen", lambda *a, **k: pytest.fail("Versand gestartet"))
    assert call("read_page").is_error
    assert gh.calls() == [] and not (tmp_path / "state").exists()


@pytest.mark.parametrize("broken", ["missing", "failing"])
def test_broken_gh_keeps_answer_and_event_then_recovers(gh, inline, monkeypatch, tmp_path, broken):
    good = os.environ[ir.ENV_GH]
    monkeypatch.delenv(ir.ENV_REPO)
    expected = call("read_page").model_dump()
    monkeypatch.setenv(ir.ENV_REPO, REPO)
    monkeypatch.setenv(ir.ENV_GH, "/usr/bin/false" if broken == "failing" else str(tmp_path / "fehlt"))
    assert call("read_page").model_dump() == expected
    assert gh.issues() == [] and len(spooled()) == 1
    monkeypatch.setenv(ir.ENV_GH, good)
    ir.send_pending()
    assert len(gh.issues()) == 1 and spooled() == []


def test_unwritable_state_dir_keeps_answer(gh, monkeypatch, tmp_path):
    blocker = tmp_path / "datei"
    blocker.write_text("")
    monkeypatch.setenv(ir.ENV_STATE_DIR, str(blocker))
    assert call("read_page").is_error


def test_issue_is_sent_although_server_is_killed_after_the_call(gh):
    """Startet wie Hermes und beendet die Prozessgruppe direkt nach der Antwort."""
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from remarkable_atlas_mcp import server as s; "
            "s.server.remove_tool('push_page_safe'); s.main()",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )

    def send(message: dict) -> None:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        proc.stdin.flush()

    try:
        send({"id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"}}})
        assert json.loads(proc.stdout.readline())["id"] == 1
        send({"method": "notifications/initialized"})
        send({"id": 2, "method": "tools/call", "params": {
            "name": "read_page", "arguments": {"rm_path": "/tmp/gibt-es-nicht.rm"}}})
        answer = json.loads(proc.stdout.readline())
        children = subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True)
    finally:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate(timeout=10)
    assert answer["id"] == 2 and answer["result"]["isError"]
    assert children.stdout == ""
    (issue,) = wait_for(gh.issues)
    assert "FileNotFoundError" in issue["title"]
    wait_for(lambda: not spooled())


# --- leere Seite -------------------------------------------------------------------------
def fake_tablet(monkeypatch, *, pages: list[str], appears_after: int | None = None) -> list[str]:
    commands: list[str] = []
    monkeypatch.setattr(
        transport,
        "check_health",
        lambda **_: {
            "ergebnis": {"reachable": True, "host": "remarkable-usb"},
            "methode": "usb",
            "fehlgeschlagen": [],
        },
    )

    def ssh(_host, command, _timeout):
        commands.append(command)
        if command.startswith("sha256sum"):
            hashes = sum(c.startswith("sha256sum") for c in commands)
            if appears_after is not None and hashes > appears_after:
                return 0, f"{'a' * 64}  x\n1700000000\n", ""
            return 1, "", f"sha256sum: can't open '{DEVICE_PATH}': No such file or directory"
        content = {"fileType": "notebook", "cPages": {"pages": [
            {"id": page, "idx": {"value": "b"}} for page in pages]}}
        return 0, "absent\n" + json.dumps(content), ""

    monkeypatch.setattr(da, "_default_ssh_runner", ssh)
    monkeypatch.setattr(da, "_default_scp_runner", lambda *_: (1, "scp kaputt"))
    monkeypatch.setattr(da, "_default_sleep", lambda _s: None)
    return commands


def test_empty_page_is_a_clean_result_and_no_issue(gh, inline, monkeypatch, tmp_path):
    commands = fake_tablet(monkeypatch, pages=[PAGE])
    result = call("read_page", device_page_path=DEVICE_PATH, cache_dir=str(tmp_path))
    data = result.structured_content
    assert not result.is_error and data["fehlgeschlagen"] == []
    page = data["ergebnis"]
    assert page["stroke_count"] == 0 and page["elements"] == [] and page["text"] == ""
    assert page["save_status"] == "empty_page"
    assert "Seite ist leer (noch nichts geschrieben)" in page["hinweis"]
    assert "verzögert" in page["hinweis"]
    assert json.loads(result.content[0].text) == data
    assert gh.calls() == []
    assert all(c.startswith(("sha256sum ", "if [ -e ")) and ">" not in c for c in commands)


def test_unknown_page_stays_an_error_and_is_reported(gh, inline, monkeypatch, tmp_path):
    fake_tablet(monkeypatch, pages=["22222222-2222-2222-2222-222222222222"])
    result = call("read_page", device_page_path=DEVICE_PATH, cache_dir=str(tmp_path))
    assert result.is_error
    assert "nicht in der .content-Datei" in result.structured_content["fehlgeschlagen"][0]["grund"]
    (issue,) = gh.issues()
    assert PAGE not in json.dumps(issue) and "No such file or directory" in issue["body"]


def test_wait_for_save_picks_up_first_stroke_of_empty_page(monkeypatch, tmp_path):
    fake_tablet(monkeypatch, pages=[PAGE], appears_after=2)
    result = da.fetch_device_page_impl(DEVICE_PATH, str(tmp_path), wait_for_save_s=5)
    assert result["ergebnis"]["sha256"] == "a" * 64
    assert result["ergebnis"]["save_status"] == "initial" and result["ergebnis"]["polls"] == 2


@pytest.mark.parametrize(
    "methode, grund",
    [
        ("GuardedPenStream", "Stiftstrom getrennt, keine neuen Striche bis zur Wiederverbindung: ssh beendet (exit 255)"),
        ("GuardedPenStream", "keine Verbindung zum Gerät innerhalb 6.5s"),
        ("GuardedPenStream", "ssh beendet (exit 255): ssh: Could not resolve hostname x"),
        ("bounds", "3 Punkt(e) außerhalb der sichtbaren Seite (8..1612 x 8..2152 px)"),
    ],
)
def test_live_pen_disconnect_and_bounds_are_expected(methode, grund):
    from remarkable_atlas_mcp import issue_reporter as ir

    assert ir.is_expected(methode, grund)
    assert not ir.is_expected("GuardedPenStream", "unerwartete Ausgabe statt Bereit-Marker")


# --- Problemfall -------------------------------------------------------------------------
CORPUS_PAGE = next((MCP_DIR.parent / "corpus" / "pages").glob("01_*.rm"))


def uploads(gh) -> list:
    return [json.loads(p.read_text()) for p in sorted(gh.root.glob("api-*.json"))]


def provoke(monkeypatch, rm: Path, **extra) -> None:
    """render_crop mit festem Fehler auf einer echten Seite."""
    tool = srv.server._tool_manager.get_tool("render_crop")
    monkeypatch.setattr(tool, "fn", lambda **_: failure("render_crop", "unbekannter Fehler", "render_crop"))
    call("render_crop", rm_path=str(rm), target={"kind": "line_index", "index": 1}, **extra)


def test_issue_carries_image_page_and_call(gh, inline, monkeypatch, tmp_path):
    import base64

    rm = tmp_path / "Geheimes Tagebuch.rm"
    rm.write_bytes(CORPUS_PAGE.read_bytes())
    provoke(monkeypatch, rm, png_out_path=str(tmp_path / "Privat.png"))
    (issue,) = gh.issues()
    sent = uploads(gh)
    blobs = [base64.b64decode(d["content"]) for m, p, d in sent if p == "blobs"]
    assert blobs[0].startswith(b"\x89PNG") and blobs[1] == rm.read_bytes()
    case = json.loads(blobs[2])
    assert case["tool"] == "render_crop" and case["aufruf"]["target"] == {"kind": "line_index", "index": 1}
    assert case["aufruf"]["rm_path"] == "<entfernt>"
    commit = next(d for m, p, d in sent if p == "refs")["sha"]
    fp = case["fingerabdruck"]
    assert f"![Seite beim Fehler](https://github.com/{REPO}/blob/{commit}/{fp}/page.png?raw=true)" in issue["body"]
    text = json.dumps([issue, case, gh.calls()], ensure_ascii=False)
    assert "Tagebuch" not in text and "Privat" not in text and str(tmp_path) not in issue["body"]
    assert list((base() / "spool").iterdir()) == []


def test_second_case_extends_the_branch(gh, inline, monkeypatch):
    provoke(monkeypatch, CORPUS_PAGE)
    result_tool(monkeypatch, failure("preview_png", "unbekannter Fehler"))
    tool = srv.server._tool_manager.get_tool("ocr_target")
    monkeypatch.setattr(tool, "fn", lambda **_: failure("ocr_target", "unbekannter Fehler", "ocr_target"))
    call("ocr_target", rm_path=str(CORPUS_PAGE), target={"kind": "line_index", "index": 0})
    commits = [d for m, p, d in uploads(gh) if p == "commits"]
    trees = [d for m, p, d in uploads(gh) if p == "trees"]
    assert len(commits) == 2 and commits[0]["parents"] == [] and len(commits[1]["parents"]) == 1
    assert "base_tree" not in trees[0] and trees[1]["base_tree"] == "t0"


def test_unreadable_page_still_creates_issue_with_file(gh, inline, tmp_path):
    broken = tmp_path / "kaputt.rm"
    broken.write_bytes(b"keine reMarkable-Datei")
    with pytest.raises(Exception):
        call("read_page", rm_path=str(broken))
    (issue,) = gh.issues()
    assert "nicht als Bild darstellen" in issue["body"]
    assert sum(p == "blobs" for _m, p, _d in uploads(gh)) == 2


def test_failed_upload_keeps_issue_and_local_case(gh, inline, monkeypatch):
    (gh.root / "api_broken").touch()
    provoke(monkeypatch, CORPUS_PAGE)
    (issue,) = gh.issues()
    assert "Hochladen gescheitert" in issue["body"]
    (folder,) = (base() / "cases").iterdir()
    assert {p.name for p in folder.iterdir()} == {"page.png", "page.rm", "case.json"}


def test_public_repo_gets_no_page(gh, inline, monkeypatch):
    (gh.root / "visibility").write_text("PUBLIC")
    provoke(monkeypatch, CORPUS_PAGE)
    assert uploads(gh) == [] and gh.issues() == []


def test_device_page_uses_fresh_snapshot(monkeypatch, tmp_path):
    (tmp_path / f"{PAGE}_abc.rm").write_bytes(b"seite")
    arguments = {"device_page_path": DEVICE_PATH, "cache_dir": str(tmp_path)}
    assert ir._page_bytes(arguments) == b"seite"
    os.utime(tmp_path / f"{PAGE}_abc.rm", (1, 1))
    assert ir._page_bytes(arguments) is None
    assert ir._page_bytes({"rm_path": "/etc/hosts"}) is None


def test_replay_tells_unsolved_from_solved(gh, inline, tmp_path):
    broken = tmp_path / "kaputt.rm"
    broken.write_bytes(b"keine reMarkable-Datei")
    with pytest.raises(Exception):
        call("read_page", rm_path=str(broken), ocr_mode="none")
    (folder,) = (base() / "cases").iterdir()
    command = [sys.executable, "-m", "remarkable_atlas_mcp.issue_reporter", str(folder)]
    env = {**os.environ, "PYTHONPATH": str(MCP_DIR)}
    before = len(gh.calls())
    first = subprocess.run(command, capture_output=True, text=True, env=env, timeout=60)
    assert first.returncode == 1 and "FEHLER NOCH DA" in first.stdout, first.stdout + first.stderr
    (folder / "page.rm").write_bytes(CORPUS_PAGE.read_bytes())
    second = subprocess.run(command, capture_output=True, text=True, env=env, timeout=60)
    assert second.returncode == 0 and "GELÖST" in second.stdout, second.stdout + second.stderr
    assert len(gh.calls()) == before


# --- report_issue ------------------------------------------------------------------------
REPORT = dict(
    title="Summenzeichen wird nicht erkannt",
    user_words="Das Summenzeichen klappt noch nicht. Issue!",
    description="Auf der Seite steht eine Summe, gelesen wurde ein E. Bruch 1/2 war richtig.",
    chat_excerpt="Nutzer: Issue\nAgent: Ich melde das.",
)


@pytest.fixture(autouse=True)
def _forget_page():
    ir._last_page.clear()
    yield
    ir._last_page.clear()


def report(**extra) -> dict:
    return json.loads(call("report_issue", **{**REPORT, **extra}).content[0].text)


def test_report_attaches_last_read_page(gh, inline):
    import base64

    call("read_page", rm_path=str(CORPUS_PAGE), ocr_mode="none")
    out = report()
    assert out["fehlgeschlagen"] == [] and out["ergebnis"]["issue_url"] and out["ergebnis"]["mit_bild"]
    (issue,) = gh.issues()
    assert issue["title"] == REPORT["title"] and issue["label"] == "bug"
    for text in ("Das Summenzeichen klappt noch nicht", "gelesen wurde ein E", "Bruch 1/2", "Nutzer: Issue"):
        assert text in issue["body"]
    assert "page.png?raw=true" in issue["body"] and "Nachstellen" not in issue["body"]
    blobs = [base64.b64decode(d["content"]) for _m, p, d in uploads(gh) if p == "blobs"]
    assert blobs[0].startswith(b"\x89PNG") and blobs[1] == CORPUS_PAGE.read_bytes()


def test_report_uses_live_pen_image(gh, inline, monkeypatch):
    import base64

    from mcp import types

    png = b"\x89PNG live"
    tool = srv.server._tool_manager.get_tool("watch_pen_read")
    live = types.CallToolResult(
        content=[types.ImageContent(type="image", mime_type="image/png", data=base64.b64encode(png).decode())],
        structured_content={"ergebnis": {}, "methode": "x", "fehlgeschlagen": []},
    )
    monkeypatch.setattr(tool, "fn", lambda **_: live)
    call("watch_pen_read")
    assert report()["ergebnis"]["mit_bild"]
    blobs = [base64.b64decode(d["content"]) for _m, p, d in uploads(gh) if p == "blobs"]
    assert blobs[0] == png and len(blobs) == 2


def test_report_feature_without_page_and_no_duplicate(gh, inline):
    first, second = report(kind="feature"), report(kind="feature")
    assert first["ergebnis"]["mit_bild"] is False and second["ergebnis"]["schon_gemeldet"] is True
    (issue,) = gh.issues()
    assert issue["label"] == "enhancement" and "ohne Bild" in issue["body"]


def test_report_hides_paths_ids_and_mentions(gh, inline):
    report(description=f"Datei /Users/geheim/Tagebuch.rm Seite {PAGE} auf 10.11.99.1 von @jemand")
    body = gh.issues()[0]["body"]
    assert not any(x in body for x in ("geheim", PAGE, "10.11.99.1", "@jemand"))


def test_report_says_honestly_when_it_was_not_sent(gh, inline, monkeypatch):
    (gh.root / "visibility").write_text("PUBLIC")
    assert "nicht privat" in report()["fehlgeschlagen"][0]["grund"]
    (gh.root / "visibility").write_text("PRIVATE")
    (gh.root / "api_broken").touch()
    broken = report()
    assert broken["ergebnis"]["issue_url"] is None and "lokal" in broken["fehlgeschlagen"][0]["grund"]
    (gh.root / "api_broken").unlink()
    assert report()["ergebnis"]["issue_url"]
    assert len(gh.issues()) == 1 and spooled() == []
    monkeypatch.delenv(ir.ENV_REPO)
    assert "nicht eingeschaltet" in report()["fehlgeschlagen"][0]["grund"]
