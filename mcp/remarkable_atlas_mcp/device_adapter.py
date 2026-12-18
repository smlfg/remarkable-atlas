"""Geräte-Notizbücher auflisten, Seiten finden, .rm-Snapshots mit Save-Lag-Polling."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from remarkable_atlas_mcp import transport as transport_mod

XOCHITL_DIR = "/home/root/.local/share/remarkable/xochitl"
UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")

NOT_YET_SAVED_HINT = (
    "xochitl speichert verzögert (oft 10–79 s). Der unveränderte Hash bedeutet NICHT, "
    "dass nichts geschrieben wurde — nutze watch_pen_start/watch_pen_read "
    "(Live-Stiftstrom, ADR-010) oder warte bzw. schließe das Notizbuch kurz."
)

EMPTY_PAGE_HINT = (
    "Seite ist leer (noch nichts geschrieben): sie steht im Notizbuch, hat aber noch keine "
    ".rm-Datei. Falls gerade geschrieben wurde: xochitl speichert verzögert (oft 10–79 s, BP-01) — "
    "mit wait_for_save_s erneut lesen oder watch_pen_start/watch_pen_read nutzen."
)

SshRunner = Callable[[str, str, float], tuple[int, str, str]]
ScpRunner = Callable[[str, str, str, float], tuple[int, str]]
HealthRunner = Callable[..., dict[str, Any]]
SleepFn = Callable[[float], None]


def _default_sleep(seconds: float) -> None:
    time.sleep(seconds)


def _default_ssh_runner(host: str, command: str, timeout_s: float) -> tuple[int, str, str]:
    connect_timeout = max(1, int(timeout_s))
    try:
        proc = subprocess.run(
            [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                f"ConnectTimeout={connect_timeout}",
                host,
                command,
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_s + 2.0,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 1, "", "ssh timeout"
    except OSError as exc:
        return 1, "", str(exc)


def _default_scp_runner(host: str, remote_path: str, local_path: str, timeout_s: float) -> tuple[int, str]:
    connect_timeout = max(1, int(timeout_s))
    try:
        proc = subprocess.run(
            [
                "scp",
                "-q",
                "-o",
                "BatchMode=yes",
                "-o",
                f"ConnectTimeout={connect_timeout}",
                f"{host}:{remote_path}",
                local_path,
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s + 2.0,
        )
        return proc.returncode, proc.stderr or proc.stdout or ""
    except subprocess.TimeoutExpired:
        return 1, "scp timeout"
    except OSError as exc:
        return 1, str(exc)


def _is_notebook(doc: str, meta: dict, content: dict) -> bool:
    return (
        bool(UUID_RE.fullmatch(doc))
        and meta.get("type") == "DocumentType"
        and not meta.get("deleted")
        and meta.get("parent") != "trash"
        and content.get("fileType") in ("notebook", "pdf")
    )


def _page_ids(content: dict) -> list[str]:
    if "cPages" in content:
        rows = content.get("cPages", {}).get("pages", []) or []
        return [
            p["id"]
            for p in rows
            if isinstance(p, dict) and p.get("id") and (p.get("idx") or {}).get("value")
        ]
    pages = content.get("pages") or []
    return [p for p in pages if isinstance(p, str) and UUID_RE.fullmatch(p)]


def _notebook_pages_payload(doc_id: str, page_uuids: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for index, page_uuid in enumerate(page_uuids):
        out.append(
            {
                "page_index": index,
                "page_uuid": page_uuid,
                "device_page_path": f"{XOCHITL_DIR}/{doc_id}/{page_uuid}.rm",
            }
        )
    return out


def _list_remote_command() -> str:
    return (
        f"for f in {XOCHITL_DIR}/*.metadata; do "
        'printf "%s\\0" "$f"; cat "$f"; printf "\\0"; '
        'cat "${f%.metadata}.content" 2>/dev/null; printf "\\0"; done'
    )


def _parse_notebook_blob(out: str) -> list[dict[str, Any]]:
    fields = out.split("\0")
    books: list[dict[str, Any]] = []
    for i in range(0, len(fields) - 2, 3):
        path, meta_raw, content_raw = fields[i : i + 3]
        doc = Path(path).stem
        try:
            meta, content = json.loads(meta_raw), json.loads(content_raw)
        except ValueError:
            continue
        if not isinstance(meta, dict) or not isinstance(content, dict):
            continue
        if not _is_notebook(doc, meta, content):
            continue
        page_uuids = _page_ids(content)
        books.append(
            {
                "id": doc,
                "name": meta.get("visibleName") or doc,
                "page_count": len(page_uuids),
                "pages": _notebook_pages_payload(doc, page_uuids),
            }
        )
    books.sort(key=lambda b: (str(b["name"]).casefold(), b["id"]))
    return books


def _resolve_host(
    host: str | None,
    timeout_s: float,
    health_runner: HealthRunner | None,
) -> tuple[str | None, list[dict[str, str]]]:
    if host is not None:
        return host, []
    check = health_runner or transport_mod.check_health
    health = check(timeout_s=timeout_s)
    fehlgeschlagen = list(health.get("fehlgeschlagen") or [])
    ergebnis = health.get("ergebnis") or {}
    if not ergebnis.get("reachable"):
        return None, fehlgeschlagen
    selected = ergebnis.get("host")
    if not selected:
        fehlgeschlagen.append(
            {"methode": "transport.check_health", "grund": "kein host nach health-check"},
        )
        return None, fehlgeschlagen
    return str(selected), fehlgeschlagen


def _validate_device_page_path(device_page_path: str) -> str | None:
    if ".." in device_page_path:
        return "Pfad enthält '..'"
    if not device_page_path.endswith(".rm"):
        return "Pfad muss auf .rm enden"
    prefix = XOCHITL_DIR.rstrip("/") + "/"
    normalized = device_page_path if device_page_path.startswith("/") else f"/{device_page_path}"
    if not normalized.startswith(prefix):
        return f"Pfad muss unter {XOCHITL_DIR} liegen"
    return None


def _missing_page_state(
    device_page_path: str,
    run_ssh: Callable[[str], tuple[int, str, str]],
) -> str | None:
    """Nur lesend: 'empty' (in .content, keine .rm), 'unknown' (nicht in .content), sonst None."""
    page = Path(device_page_path)
    if not (UUID_RE.fullmatch(page.stem) and UUID_RE.fullmatch(page.parent.name)):
        return None
    content_path = shlex.quote(f"{page.parent}.content")
    code, out, _err = run_ssh(
        f"if [ -e {shlex.quote(device_page_path)} ]; then echo present; "
        f"else echo absent; cat {content_path}; fi"
    )
    state, _, raw = out.partition("\n")
    if code != 0 or state.strip() != "absent":
        return None
    try:
        content = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(content, dict):
        return None
    return "empty" if page.stem in _page_ids(content) else "unknown"


def _parse_sha_mtime(stdout: str) -> tuple[str | None, int | None]:
    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    if not lines:
        return None, None
    sha_line = lines[0]
    sha = sha_line.split()[0] if sha_line.split() else None
    mtime: int | None = None
    if len(lines) > 1 and lines[1].isdigit():
        mtime = int(lines[1])
    return sha, mtime


def list_notebooks_impl(
    host: str | None = None,
    timeout_s: float = 15.0,
    ssh_runner: SshRunner | None = None,
    health_runner: HealthRunner | None = None,
) -> dict[str, Any]:
    fehlgeschlagen: list[dict[str, str]] = []
    selected_host, health_failed = _resolve_host(host, timeout_s, health_runner)
    fehlgeschlagen.extend(health_failed)
    if selected_host is None:
        return {
            "ergebnis": {"host": None, "notebooks": []},
            "methode": "ssh.list_notebooks",
            "fehlgeschlagen": fehlgeschlagen,
        }

    run_ssh = ssh_runner or _default_ssh_runner
    code, out, err = run_ssh(selected_host, _list_remote_command(), timeout_s)
    if code != 0:
        detail = (err or out).strip()[:200]
        fehlgeschlagen.append({"methode": "ssh.list_notebooks", "grund": detail or "ssh fehlgeschlagen"})
        return {
            "ergebnis": {"host": selected_host, "notebooks": []},
            "methode": "ssh.list_notebooks",
            "fehlgeschlagen": fehlgeschlagen,
        }

    notebooks = _parse_notebook_blob(out)
    return {
        "ergebnis": {"host": selected_host, "notebooks": notebooks},
        "methode": "ssh.list_notebooks",
        "fehlgeschlagen": fehlgeschlagen,
    }


def find_notebook_pages_impl(
    name: str,
    host: str | None = None,
    timeout_s: float = 15.0,
    ssh_runner: SshRunner | None = None,
    health_runner: HealthRunner | None = None,
) -> dict[str, Any]:
    listed = list_notebooks_impl(
        host=host,
        timeout_s=timeout_s,
        ssh_runner=ssh_runner,
        health_runner=health_runner,
    )
    fehlgeschlagen = list(listed.get("fehlgeschlagen") or [])
    er = listed.get("ergebnis") or {}
    notebooks = list(er.get("notebooks") or [])
    host_out = er.get("host")

    needle = name.casefold()
    exact = [nb for nb in notebooks if str(nb.get("name", "")).casefold() == needle]
    if len(exact) == 1:
        nb = exact[0]
        pages = list(nb.get("pages") or [])
        return {
            "ergebnis": {
                "found": True,
                "ambiguous": False,
                "host": host_out,
                "notebook": nb,
                "pages": pages,
                "matches": [],
                "device_page_path": pages[0]["device_page_path"] if pages else None,
            },
            "methode": "ssh.find_notebook",
            "fehlgeschlagen": fehlgeschlagen,
        }
    if len(exact) > 1:
        matches = [{"id": n["id"], "name": n["name"]} for n in exact]
        fehlgeschlagen.append(
            {
                "methode": "ambiguity",
                "grund": f"mehr als ein exakter Treffer für {name!r}: {len(exact)}",
            },
        )
        return {
            "ergebnis": {
                "found": False,
                "ambiguous": True,
                "host": host_out,
                "notebook": None,
                "pages": [],
                "matches": matches,
                "device_page_path": None,
            },
            "methode": "ssh.find_notebook",
            "fehlgeschlagen": fehlgeschlagen,
        }

    partial = [nb for nb in notebooks if needle in str(nb.get("name", "")).casefold()]
    if len(partial) == 1:
        nb = partial[0]
        pages = list(nb.get("pages") or [])
        return {
            "ergebnis": {
                "found": True,
                "ambiguous": False,
                "host": host_out,
                "notebook": nb,
                "pages": pages,
                "matches": [],
                "device_page_path": pages[0]["device_page_path"] if pages else None,
            },
            "methode": "ssh.find_notebook",
            "fehlgeschlagen": fehlgeschlagen,
        }
    if len(partial) > 1:
        matches = [{"id": n["id"], "name": n["name"]} for n in partial]
        fehlgeschlagen.append(
            {
                "methode": "ambiguity",
                "grund": f"mehrdeutiger Teilstring-Treffer für {name!r}: {len(partial)}",
            },
        )
        return {
            "ergebnis": {
                "found": False,
                "ambiguous": True,
                "host": host_out,
                "notebook": None,
                "pages": [],
                "matches": matches,
                "device_page_path": None,
            },
            "methode": "ssh.find_notebook",
            "fehlgeschlagen": fehlgeschlagen,
        }

    fehlgeschlagen.append({"methode": "find_notebook", "grund": f"kein Notizbuch für {name!r}"})
    return {
        "ergebnis": {
            "found": False,
            "ambiguous": False,
            "host": host_out,
            "notebook": None,
            "pages": [],
            "matches": [],
            "device_page_path": None,
        },
        "methode": "ssh.find_notebook",
        "fehlgeschlagen": fehlgeschlagen,
    }


def fetch_device_page_impl(
    device_page_path: str,
    cache_dir: str,
    *,
    host: str | None = None,
    previous_sha256: str | None = None,
    wait_for_save_s: float = 0.0,
    poll_interval_s: float = 1.0,
    timeout_s: float = 15.0,
    ssh_runner: SshRunner | None = None,
    scp_runner: ScpRunner | None = None,
    health_runner: HealthRunner | None = None,
    sleep_fn: SleepFn | None = None,
) -> dict[str, Any]:
    fehlgeschlagen: list[dict[str, str]] = []
    sleep = sleep_fn or _default_sleep
    path_err = _validate_device_page_path(device_page_path)
    if path_err:
        fehlgeschlagen.append({"methode": "device_page_path", "grund": path_err})
        return {
            "ergebnis": {
                "local_rm_path": None,
                "device_page_path": device_page_path,
                "host": host,
                "sha256": None,
                "remote_mtime": None,
                "size_bytes": None,
                "save_status": None,
                "polls": 0,
                "waited_s": 0.0,
                "hinweis": None,
            },
            "methode": "ssh.snapshot",
            "fehlgeschlagen": fehlgeschlagen,
        }

    selected_host, health_failed = _resolve_host(host, timeout_s, health_runner)
    fehlgeschlagen.extend(health_failed)
    if selected_host is None:
        return {
            "ergebnis": {
                "local_rm_path": None,
                "device_page_path": device_page_path,
                "host": None,
                "sha256": None,
                "remote_mtime": None,
                "size_bytes": None,
                "save_status": None,
                "polls": 0,
                "waited_s": 0.0,
                "hinweis": None,
            },
            "methode": "ssh.snapshot",
            "fehlgeschlagen": fehlgeschlagen,
        }

    run_ssh = ssh_runner or _default_ssh_runner
    run_scp = scp_runner or _default_scp_runner

    quoted = shlex.quote(device_page_path)

    def _remote_meta() -> tuple[str | None, int | None, str]:
        cmd = f"sha256sum {quoted} && stat -c %Y {quoted}"
        code, out, err = run_ssh(selected_host, cmd, timeout_s)
        if code != 0:
            detail = (err or out).strip()[:200]
            return None, None, detail or "sha256/stat fehlgeschlagen"
        sha, mtime = _parse_sha_mtime(out)
        if not sha:
            return None, None, "sha256 nicht parsebar"
        return sha, mtime, ""

    polls = 0
    waited_s = 0.0
    remote_sha, remote_mtime, meta_err = _remote_meta()
    missing = None
    if meta_err:
        missing = _missing_page_state(
            device_page_path, lambda cmd: run_ssh(selected_host, cmd, timeout_s)
        )
    if missing == "empty" and wait_for_save_s > 0:
        # Der erste Strich kann noch ungespeichert sein (BP-01).
        deadline = time.monotonic() + wait_for_save_s
        while meta_err and time.monotonic() < deadline:
            sleep(poll_interval_s)
            waited_s += poll_interval_s
            polls += 1
            remote_sha, remote_mtime, meta_err = _remote_meta()
        if meta_err:
            # Die letzte Abfrage kann auch an der Verbindung gescheitert sein.
            missing = _missing_page_state(
                device_page_path, lambda cmd: run_ssh(selected_host, cmd, timeout_s)
            )
    if meta_err:
        if missing == "unknown":
            meta_err = f"{meta_err} (Seite steht nicht in der .content-Datei des Notizbuchs)"
        if missing != "empty":
            fehlgeschlagen.append({"methode": "ssh.sha256", "grund": meta_err})
        return {
            "ergebnis": {
                "local_rm_path": None,
                "device_page_path": device_page_path,
                "host": selected_host,
                "sha256": None,
                "remote_mtime": None,
                "size_bytes": None,
                "save_status": "empty_page" if missing == "empty" else None,
                "polls": polls,
                "waited_s": waited_s,
                "hinweis": EMPTY_PAGE_HINT if missing == "empty" else None,
            },
            "methode": "ssh.snapshot",
            "fehlgeschlagen": fehlgeschlagen,
        }

    hash_changed = False

    if previous_sha256 is not None and remote_sha == previous_sha256 and wait_for_save_s > 0:
        deadline = time.monotonic() + wait_for_save_s
        while time.monotonic() < deadline:
            sleep(poll_interval_s)
            waited_s += poll_interval_s
            polls += 1
            remote_sha, remote_mtime, meta_err = _remote_meta()
            if meta_err:
                fehlgeschlagen.append({"methode": "ssh.sha256.poll", "grund": meta_err})
                break
            if remote_sha != previous_sha256:
                hash_changed = True
                break
    elif previous_sha256 is not None and remote_sha != previous_sha256:
        hash_changed = True

    if previous_sha256 is None:
        save_status = "initial"
        hinweis = None
    elif hash_changed or remote_sha != previous_sha256:
        save_status = "updated"
        hinweis = None
    else:
        save_status = "not_yet_saved"
        hinweis = NOT_YET_SAVED_HINT

    stem = Path(device_page_path).stem
    local_name = f"{stem}_{remote_sha[:12]}.rm"
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    local_rm_path = str(cache_path / local_name)

    scp_code, scp_err = run_scp(selected_host, device_page_path, local_rm_path, timeout_s)
    if scp_code != 0:
        fehlgeschlagen.append({"methode": "scp", "grund": (scp_err or "scp fehlgeschlagen")[:200]})
        return {
            "ergebnis": {
                "local_rm_path": None,
                "device_page_path": device_page_path,
                "host": selected_host,
                "sha256": remote_sha,
                "remote_mtime": remote_mtime,
                "size_bytes": None,
                "save_status": save_status,
                "polls": polls,
                "waited_s": waited_s,
                "hinweis": hinweis,
            },
            "methode": "ssh.snapshot",
            "fehlgeschlagen": fehlgeschlagen,
        }

    try:
        data = Path(local_rm_path).read_bytes()
    except OSError as exc:
        fehlgeschlagen.append({"methode": "local.read", "grund": str(exc)})
        return {
            "ergebnis": {
                "local_rm_path": local_rm_path,
                "device_page_path": device_page_path,
                "host": selected_host,
                "sha256": remote_sha,
                "remote_mtime": remote_mtime,
                "size_bytes": None,
                "save_status": save_status,
                "polls": polls,
                "waited_s": waited_s,
                "hinweis": hinweis,
            },
            "methode": "ssh.snapshot",
            "fehlgeschlagen": fehlgeschlagen,
        }

    local_sha = hashlib.sha256(data).hexdigest()
    if local_sha != remote_sha:
        fehlgeschlagen.append(
            {
                "methode": "sha256.verify",
                "grund": f"lokal {local_sha[:12]} != remote {remote_sha[:12]}",
            },
        )

    return {
        "ergebnis": {
            "local_rm_path": local_rm_path,
            "device_page_path": device_page_path,
            "host": selected_host,
            "sha256": remote_sha,
            "remote_mtime": remote_mtime,
            "size_bytes": len(data),
            "save_status": save_status,
            "polls": polls,
            "waited_s": waited_s,
            "hinweis": hinweis,
        },
        "methode": "ssh.snapshot",
        "fehlgeschlagen": fehlgeschlagen,
    }