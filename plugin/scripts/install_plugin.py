#!/usr/bin/env python3
"""Validate and install the remarkable-atlas Gemini/Antigravity plugin bundle (stdlib only)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import select
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

CANONICAL_SHA256 = (
    "abefd7bb5778aaaf2ee44f877119df758fdba0964912fa853b3cf4d511e91517"
)

PLUGIN_NAME = "remarkable-atlas"

PLUGIN_JSON_ALLOWED_KEYS = frozenset(
    {
        "name",
        "displayName",
        "description",
        "logo",
        "suggestedPrompts",
        "version",
        "author",
        "homepage",
        "repository",
        "disabled",
    }
)

REQUIRED_SKILLS = (
    "remarkable-workflow",
    "remarkable-read",
    "remarkable-write",
    "remarkable-files",
    "remarkable-create",
)

EXPECTED_TOOL_NAMES = frozenset(
    {
        "health",
        "read_page",
        "list_ocr_engines",
        "ocr_target",
        "ocr_consensus",
        "render_crop",
        "annotate_page",
        "append_text",
        "push_page_safe",
        "draw_live_evdev",
        "find_notebook_pages",
        "watch_pen_start",
        "watch_pen_read",
        "watch_pen_stop",
        "report_issue",
    }
)

PROBE_CLIENT_INFO = {
    "name": "install-plugin-probe",
    "version": "0.1.0",
}

READ_TIMEOUT_S = 15.0


def _default_source_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def _default_target_dir() -> Path:
    return Path.home() / ".gemini" / "config" / "plugins" / PLUGIN_NAME


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json_file(path: Path, label: str, errors: list[str]) -> Any | None:
    if not path.is_file():
        errors.append(f"{label}: fehlende Datei {path}")
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"{label}: ungültiges JSON ({exc})")
        return None


def _parse_yaml_frontmatter(
    text: str, label: str, errors: list[str]
) -> dict[str, str] | None:
    if not text.startswith("---"):
        errors.append(f"{label}: YAML-Frontmatter fehlt (muss mit --- beginnen)")
        return None
    end = text.find("\n---", 3)
    if end == -1:
        errors.append(f"{label}: YAML-Frontmatter nicht abgeschlossen")
        return None
    block = text[3:end].strip()
    meta: dict[str, str] = {}
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            errors.append(f"{label}: ungültige Frontmatter-Zeile: {line!r}")
            continue
        key, _, value = stripped.partition(":")
        meta[key.strip()] = value.strip().strip("\"'")
    return meta


def _command_argv(command: Any, args: Any, errors: list[str], label: str) -> list[str] | None:
    if isinstance(command, str):
        argv = [command]
    elif isinstance(command, list) and command and all(isinstance(x, str) for x in command):
        argv = list(command)
    else:
        errors.append(f"{label}: mcpServers[{PLUGIN_NAME!r}].command fehlt oder ist ungültig")
        return None
    extra: list[str] = []
    if args is None:
        extra = []
    elif isinstance(args, list) and all(isinstance(x, str) for x in args):
        extra = list(args)
    else:
        errors.append(f"{label}: mcpServers[{PLUGIN_NAME!r}].args muss eine String-Liste sein")
        return None
    return argv + extra


def _read_json_line(stream: Any, timeout: float) -> dict[str, Any] | None:
    if timeout <= 0:
        return None
    if hasattr(select, "select"):
        ready, _, _ = select.select([stream], [], [], timeout)
        if not ready:
            return None
    else:
        holder: list[dict[str, Any] | None] = [None]
        exc_holder: list[BaseException] = []

        def _reader() -> None:
            try:
                line = stream.readline()
                if not line:
                    holder[0] = None
                    return
                holder[0] = json.loads(line)
            except BaseException as exc:  # pragma: no cover - defensive
                exc_holder.append(exc)

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            return None
        if exc_holder:
            return None
        parsed = holder[0]
        return parsed if isinstance(parsed, dict) else None

    line = stream.readline()
    if not line:
        return None
    try:
        parsed = json.loads(line)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _await_jsonrpc_response(
    stream: Any, msg_id: int, timeout: float
) -> dict[str, Any] | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        message = _read_json_line(stream, remaining)
        if message is None:
            return None
        if message.get("id") == msg_id:
            if message.get("error"):
                return None
            result = message.get("result")
            return result if isinstance(result, dict) else {}
    return None


def _send_json_line(stream: Any, payload: dict[str, Any]) -> None:
    stream.write(json.dumps(payload, separators=(",", ":")) + "\n")
    stream.flush()


def _cleanup_process(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass


def probe_mcp_stdio(
    launcher_argv: list[str],
    *,
    cwd: Path | None = None,
    timeout_s: float = READ_TIMEOUT_S,
) -> dict[str, Any]:
    """Start MCP launcher and verify initialize + tools/list handshake."""
    result: dict[str, Any] = {
        "ok": False,
        "cwd": str(cwd) if cwd else None,
        "command": launcher_argv,
        "tools": [],
        "error": None,
    }
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            launcher_argv,
            cwd=str(cwd) if cwd else None,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert proc.stdin is not None
        assert proc.stdout is not None
        _send_json_line(
            proc.stdin,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": PROBE_CLIENT_INFO,
                },
            },
        )
        init_result = _await_jsonrpc_response(proc.stdout, 1, timeout_s)
        if init_result is None:
            err = proc.stderr.read() if proc.stderr else ""
            result["error"] = f"initialize timeout or error (stderr: {err[:500]!r})"
            return result
        _send_json_line(proc.stdin, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send_json_line(
            proc.stdin,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        tools_result = _await_jsonrpc_response(proc.stdout, 2, timeout_s)
        if tools_result is None:
            err = proc.stderr.read() if proc.stderr else ""
            result["error"] = f"tools/list timeout or error (stderr: {err[:500]!r})"
            return result
        tools = tools_result.get("tools") or []
        names = sorted(
            {
                t.get("name")
                for t in tools
                if isinstance(t, dict) and isinstance(t.get("name"), str)
            }
        )
        result["tools"] = names
        missing = sorted(EXPECTED_TOOL_NAMES - set(names))
        if missing:
            result["error"] = f"fehlende Tools: {missing}"
            return result
        result["ok"] = True
        return result
    except OSError as exc:
        result["error"] = str(exc)
        return result
    finally:
        if proc is not None:
            _cleanup_process(proc)


def validate_bundle(
    source_dir: Path,
    *,
    run_probe: bool = True,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Validate plugin bundle layout, manifests, skills, canonical hash, optional MCP probe."""
    source_dir = source_dir.resolve()
    errors: list[str] = []
    report: dict[str, Any] = {
        "valid": False,
        "source": str(source_dir),
        "errors": errors,
        "checks": {},
        "probe": None,
    }

    plugin_path = source_dir / "plugin.json"
    plugin_data = _load_json_file(plugin_path, "plugin.json", errors)
    if isinstance(plugin_data, dict):
        unknown = sorted(set(plugin_data) - PLUGIN_JSON_ALLOWED_KEYS)
        if unknown:
            errors.append(f"plugin.json: unbekannte Top-Level-Keys: {unknown}")
        if plugin_data.get("name") != PLUGIN_NAME:
            errors.append(
                f'plugin.json: name muss {PLUGIN_NAME!r} sein (ist {plugin_data.get("name")!r})'
            )
        prompts = plugin_data.get("suggestedPrompts")
        if prompts is not None:
            if not isinstance(prompts, list):
                errors.append("plugin.json: suggestedPrompts muss eine Liste sein")
            elif len(prompts) > 3:
                errors.append("plugin.json: suggestedPrompts darf höchstens 3 Einträge haben")

    mcp_path = source_dir / "mcp_config.json"
    mcp_data = _load_json_file(mcp_path, "mcp_config.json", errors)
    launcher_argv: list[str] | None = None
    if isinstance(mcp_data, dict):
        servers = mcp_data.get("mcpServers")
        if not isinstance(servers, dict) or PLUGIN_NAME not in servers:
            errors.append(f"mcp_config.json: mcpServers[{PLUGIN_NAME!r}] fehlt")
        else:
            entry = servers[PLUGIN_NAME]
            if not isinstance(entry, dict):
                errors.append("mcp_config.json: Server-Eintrag ist kein Objekt")
            else:
                launcher_argv = _command_argv(
                    entry.get("command"),
                    entry.get("args", []),
                    errors,
                    "mcp_config.json",
                )
                if launcher_argv:
                    executable = launcher_argv[0]
                    if not os.access(executable, os.X_OK):
                        errors.append(
                            f"mcp_config.json: command nicht ausführbar: {executable}"
                        )

    agents_path = source_dir / "rules" / "AGENTS.md"
    if not agents_path.is_file():
        errors.append(f"rules/AGENTS.md fehlt: {agents_path}")
    else:
        agents_text = agents_path.read_text(encoding="utf-8")
        if agents_text.startswith("---"):
            errors.append("rules/AGENTS.md darf nicht mit YAML-Frontmatter (---) beginnen")

    for skill_name in REQUIRED_SKILLS:
        skill_md = source_dir / "skills" / skill_name / "SKILL.md"
        label = f"skills/{skill_name}/SKILL.md"
        if not skill_md.is_file():
            errors.append(f"{label} fehlt")
            continue
        meta = _parse_yaml_frontmatter(skill_md.read_text(encoding="utf-8"), label, errors)
        if meta is None:
            continue
        if meta.get("name") != skill_name:
            errors.append(
                f"{label}: Frontmatter name muss {skill_name!r} sein (ist {meta.get('name')!r})"
            )
        description = (meta.get("description") or "").strip()
        if not description:
            errors.append(f"{label}: description im Frontmatter fehlt oder ist leer")

    root = (repo_root or source_dir.parent).resolve()
    canonical_path = root / "canonical_model.py"
    report["checks"]["canonical_model"] = {"path": str(canonical_path)}
    if not canonical_path.is_file():
        errors.append(f"canonical_model.py fehlt im Repo-Root: {canonical_path}")
    else:
        digest = _sha256_file(canonical_path)
        report["checks"]["canonical_model"]["sha256"] = digest
        if digest != CANONICAL_SHA256:
            errors.append(
                f"canonical_model.py SHA-256 mismatch: erwartet {CANONICAL_SHA256}, ist {digest}"
            )

    if run_probe and launcher_argv and not errors:
        probe = probe_mcp_stdio(launcher_argv, cwd=root)
        report["probe"] = probe
        if not probe.get("ok"):
            errors.append(f"MCP-Probe fehlgeschlagen: {probe.get('error')}")
    elif run_probe and launcher_argv is None:
        report["probe"] = {"ok": False, "error": "kein Launcher aus mcp_config.json"}
    else:
        report["probe"] = None

    report["valid"] = len(errors) == 0
    return report


def apply_symlink(source_dir: Path, target: Path) -> None:
    """Create or replace symlink target -> source_dir (never touches config.json)."""
    source = source_dir.resolve()
    target = Path(os.path.abspath(os.path.expanduser(str(target))))
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(target) and not target.is_symlink():
        raise RuntimeError(
            f"Ziel existiert und ist kein Symlink (nichts überschreiben): {target}"
        )
    if target.is_symlink():
        target.unlink()
    target.symlink_to(source)


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate and install the remarkable-atlas plugin bundle."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=_default_source_dir(),
        help="Plugin-Bundle-Verzeichnis (plugin/)",
    )
    parser.add_argument(
        "--target",
        type=Path,
        default=_default_target_dir(),
        help="Installations-Symlink-Ziel",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Nur validieren und MCP-Handshake prüfen, kein Symlink",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Nach Validierung Symlink am Ziel anlegen (sonst Dry-Run)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_cli_parser().parse_args(argv)
    source_dir: Path = args.source
    target_dir: Path = args.target
    repo_root = source_dir.parent

    validation = validate_bundle(source_dir, run_probe=True, repo_root=repo_root)

    if args.verify_only:
        print(
            json.dumps(
                {"verify_only": True, "validation": validation},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0 if validation["valid"] else 1

    if not args.apply:
        payload = {
            "dry_run": True,
            "planned_symlink": {
                "target": str(target_dir.expanduser()),
                "source": str(source_dir.resolve()),
            },
            "validation": validation,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0 if validation["valid"] else 1

    if not validation["valid"]:
        print(
            json.dumps(
                {"apply": False, "validation": validation},
                indent=2,
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    try:
        apply_symlink(source_dir, target_dir)
    except RuntimeError as exc:
        print(json.dumps({"apply": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(
        json.dumps(
            {
                "apply": True,
                "symlink": {
                    "target": str(target_dir.expanduser()),
                    "source": str(source_dir.resolve()),
                },
                "validation": validation,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())