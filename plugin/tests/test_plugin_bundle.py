"""Tests für install_plugin.py (Unit mit tmp_path, Integration gegen echtes plugin/)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE_ROOT = Path(__file__).resolve().parents[1]
INSTALLER_PATH = BUNDLE_ROOT / "scripts" / "install_plugin.py"
CANONICAL_SRC = REPO_ROOT / "canonical_model.py"

_SKILL_NAMES = (
    "remarkable-workflow",
    "remarkable-read",
    "remarkable-write",
    "remarkable-files",
    "remarkable-create",
)

_MINIMAL_PLUGIN_JSON = {
    "name": "remarkable-atlas",
    "displayName": "reMarkable Atlas",
    "description": "Test bundle",
    "version": "0.1.0",
    "author": "test",
    "suggestedPrompts": ["one"],
}

_INTEGRATION_SKIP = not (BUNDLE_ROOT / "plugin.json").is_file()
_INTEGRATION_REASON = "W1/W2 bundle not merged yet"


def load_install_plugin():
    spec = importlib.util.spec_from_file_location("install_plugin", INSTALLER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def install_plugin():
    return load_install_plugin()


def _write_skill(bundle: Path, name: str, *, description: str = "Skill description") -> None:
    skill_dir = bundle / "skills" / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n",
        encoding="utf-8",
    )


def _stub_launcher(bundle: Path) -> Path:
    scripts = bundle / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    launcher = scripts / "run_mcp_stub.sh"
    launcher.write_text("#!/usr/bin/env bash\necho stub\n", encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def make_minimal_bundle(
    tmp_path: Path,
  *,
    repo_root: Path | None = None,
    include_canonical: bool = True,
    launcher: Path | None = None,
) -> tuple[Path, Path]:
    """Return (bundle_dir, repo_root)."""
    root = repo_root or tmp_path / "atlas"
    root.mkdir(parents=True, exist_ok=True)
    if include_canonical and CANONICAL_SRC.is_file():
        shutil.copy2(CANONICAL_SRC, root / "canonical_model.py")

    bundle = root / "plugin"
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "plugin.json").write_text(
        json.dumps(_MINIMAL_PLUGIN_JSON, indent=2), encoding="utf-8"
    )
    launcher_path = launcher or _stub_launcher(bundle)
    (bundle / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "remarkable-atlas": {
                        "command": str(launcher_path),
                        "args": [],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (bundle / "rules").mkdir(parents=True, exist_ok=True)
    (bundle / "rules" / "AGENTS.md").write_text("# Agent rules\n", encoding="utf-8")
    for skill in _SKILL_NAMES:
        _write_skill(bundle, skill)
    return bundle, root


class TestValidateBundleUnit:
    def test_valid_minimal_bundle(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        result = install_plugin.validate_bundle(
            bundle, run_probe=False, repo_root=root
        )
        assert result["valid"] is True
        assert result["errors"] == []

    def test_missing_plugin_json(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        (bundle / "plugin.json").unlink()
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert result["valid"] is False
        assert any("plugin.json" in e for e in result["errors"])

    def test_unknown_plugin_json_keys(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        data = json.loads((bundle / "plugin.json").read_text(encoding="utf-8"))
        data["extraField"] = True
        (bundle / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert any("unbekannte" in e for e in result["errors"])

    def test_wrong_plugin_name(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        data = json.loads((bundle / "plugin.json").read_text(encoding="utf-8"))
        data["name"] = "other-plugin"
        (bundle / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert any("name muss" in e for e in result["errors"])

    def test_too_many_suggested_prompts(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        data = json.loads((bundle / "plugin.json").read_text(encoding="utf-8"))
        data["suggestedPrompts"] = ["a", "b", "c", "d"]
        (bundle / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert any("suggestedPrompts" in e for e in result["errors"])

    def test_agents_md_frontmatter_rejected(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        (bundle / "rules" / "AGENTS.md").write_text("---\ntitle: bad\n---\n", encoding="utf-8")
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert any("AGENTS.md" in e for e in result["errors"])

    def test_skill_missing_frontmatter(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        (bundle / "skills" / "remarkable-read" / "SKILL.md").write_text(
            "# no frontmatter\n", encoding="utf-8"
        )
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert any("remarkable-read" in e and "Frontmatter" in e for e in result["errors"])

    def test_skill_wrong_name_in_frontmatter(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        _write_skill(bundle, "remarkable-read", description="ok")
        path = bundle / "skills" / "remarkable-read" / "SKILL.md"
        path.write_text(
            "---\nname: wrong\ndescription: ok\n---\n", encoding="utf-8"
        )
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert any("Frontmatter name" in e for e in result["errors"])

    def test_skill_empty_description(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        (bundle / "skills" / "remarkable-write" / "SKILL.md").write_text(
            "---\nname: remarkable-write\ndescription:\n---\n",
            encoding="utf-8",
        )
        result = install_plugin.validate_bundle(bundle, run_probe=False, repo_root=root)
        assert any("remarkable-write" in e and "description" in e for e in result["errors"])


def _probe_ok(install_plugin):
    return {
        "ok": True,
        "tools": sorted(install_plugin.EXPECTED_TOOL_NAMES),
        "error": None,
    }


class TestInstallerCliUnit:
    def test_dry_run_creates_no_symlink(self, install_plugin, tmp_path, monkeypatch):
        bundle, root = make_minimal_bundle(tmp_path)
        target = tmp_path / "plugins" / "remarkable-atlas"
        monkeypatch.setattr(
            install_plugin, "validate_bundle", lambda *a, **k: {"valid": True, "errors": []}
        )
        rc = install_plugin.main(
            ["--source", str(bundle), "--target", str(target)],
        )
        assert rc == 0
        assert not target.exists()

    def test_apply_creates_symlink(self, install_plugin, tmp_path, monkeypatch):
        monkeypatch.setattr(
            install_plugin, "probe_mcp_stdio", lambda *a, **k: _probe_ok(install_plugin)
        )
        bundle, root = make_minimal_bundle(tmp_path)
        target = tmp_path / "plugins" / "remarkable-atlas"
        rc = install_plugin.main(
            ["--source", str(bundle), "--target", str(target), "--apply"],
        )
        assert rc == 0
        assert target.is_symlink()
        assert target.resolve() == bundle.resolve()

    def test_apply_refuses_existing_directory(self, install_plugin, tmp_path):
        bundle, root = make_minimal_bundle(tmp_path)
        target = tmp_path / "plugins" / "remarkable-atlas"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.mkdir()
        rc = install_plugin.main(
            ["--source", str(bundle), "--target", str(target), "--apply"],
        )
        assert rc == 1
        assert target.is_dir() and not target.is_symlink()

    def test_apply_replaces_existing_symlink_without_touching_old_target(
        self, install_plugin, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            install_plugin, "probe_mcp_stdio", lambda *a, **k: _probe_ok(install_plugin)
        )
        old_dir = tmp_path / "old_plugin"
        old_dir.mkdir()
        sentinel = old_dir / "keep.txt"
        sentinel.write_text("keep", encoding="utf-8")
        bundle, _ = make_minimal_bundle(tmp_path)
        target = tmp_path / "plugins" / "remarkable-atlas"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(old_dir)
        rc = install_plugin.main(
            ["--source", str(bundle), "--target", str(target), "--apply"],
        )
        assert rc == 0
        assert target.is_symlink()
        assert target.resolve() == bundle.resolve()
        assert sentinel.exists()

    def test_apply_refuses_existing_regular_file(self, install_plugin, tmp_path):
        bundle, _ = make_minimal_bundle(tmp_path)
        target = tmp_path / "plugins" / "remarkable-atlas"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("do-not-delete", encoding="utf-8")
        rc = install_plugin.main(
            ["--source", str(bundle), "--target", str(target), "--apply"],
        )
        assert rc == 1
        assert target.is_file() and not target.is_symlink()
        assert target.read_text(encoding="utf-8") == "do-not-delete"

    def test_never_touches_config_json(self, install_plugin, tmp_path, monkeypatch):
        monkeypatch.setattr(
            install_plugin, "probe_mcp_stdio", lambda *a, **k: _probe_ok(install_plugin)
        )
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        config_path = home / ".gemini" / "config" / "config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text('{"plugins":[]}', encoding="utf-8")
        before = config_path.read_text(encoding="utf-8")

        bundle, root = make_minimal_bundle(tmp_path)
        target = home / ".gemini" / "config" / "plugins" / "remarkable-atlas"
        rc = install_plugin.main(
            ["--source", str(bundle), "--target", str(target), "--apply"],
        )
        assert rc == 0
        assert config_path.read_text(encoding="utf-8") == before


def test_install_plugin_help_exit_zero():
    proc = subprocess.run(
        [sys.executable, str(INSTALLER_PATH), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--apply" in proc.stdout


@pytest.mark.skipif(_INTEGRATION_SKIP, reason=_INTEGRATION_REASON)
class TestBundleIntegration:
    def test_plugin_json_schema(self, install_plugin):
        data = json.loads((BUNDLE_ROOT / "plugin.json").read_text(encoding="utf-8"))
        allowed = install_plugin.PLUGIN_JSON_ALLOWED_KEYS
        assert set(data) <= allowed
        assert data["name"] == "remarkable-atlas"
        assert len(data.get("suggestedPrompts", [])) <= 3

    def test_mcp_config_and_configs(self, install_plugin):
        mcp = json.loads((BUNDLE_ROOT / "mcp_config.json").read_text(encoding="utf-8"))
        cmd = mcp["mcpServers"]["remarkable-atlas"]["command"]
        assert cmd.endswith("/plugin/scripts/run_mcp.sh")
        local_launcher = BUNDLE_ROOT / "scripts" / "run_mcp.sh"
        assert os.access(local_launcher, os.X_OK)
        if Path(cmd).exists():
            assert os.access(cmd, os.X_OK)
        configs = BUNDLE_ROOT / "configs"
        for path in configs.iterdir():
            if path.suffix == ".json":
                json.loads(path.read_text(encoding="utf-8"))
            elif path.suffix == ".toml":
                try:
                    import tomllib
                except ModuleNotFoundError:  # pragma: no cover
                    pytest.skip("tomllib nicht verfügbar")
                tomllib.loads(path.read_text(encoding="utf-8"))

    def test_rules_and_skills(self, install_plugin):
        agents = (BUNDLE_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        assert not agents.startswith("---")
        result = install_plugin.validate_bundle(
            BUNDLE_ROOT,
            run_probe=False,
            repo_root=REPO_ROOT,
        )
        skill_errors = [e for e in result["errors"] if "skills/" in e]
        assert skill_errors == []

    def test_skill_absolute_paths_exist(self):
        pattern = re.compile(r"/Users/samuelfleig/[^\s\)`\"']+")
        for skill in _SKILL_NAMES:
            text = (BUNDLE_ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
            for match in pattern.findall(text):
                path = match.rstrip(".,;]")
                assert Path(path).exists(), f"{skill}: Pfad fehlt: {path}"

    def test_canonical_model_sha256(self, install_plugin):
        result = install_plugin.validate_bundle(
            BUNDLE_ROOT, run_probe=False, repo_root=REPO_ROOT
        )
        assert result["checks"]["canonical_model"]["sha256"] == install_plugin.CANONICAL_SHA256

    def test_mcp_probe_repo_root_and_tmp(self, install_plugin):
        local_launcher = BUNDLE_ROOT / "scripts" / "run_mcp.sh"
        cmd = [str(local_launcher)]
        for cwd in (REPO_ROOT, Path("/tmp")):
            probe = install_plugin.probe_mcp_stdio(cmd, cwd=cwd)
            assert probe["ok"], probe.get("error")
            assert set(probe["tools"]) == set(install_plugin.EXPECTED_TOOL_NAMES)

    def test_full_validate_with_probe(self, install_plugin, tmp_path):
        mcp_path = BUNDLE_ROOT / "mcp_config.json"
        mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
        configured = Path(mcp["mcpServers"]["remarkable-atlas"]["command"])
        if configured.exists():
            result = install_plugin.validate_bundle(
                BUNDLE_ROOT, run_probe=True, repo_root=REPO_ROOT
            )
            assert result["valid"] is True
            assert result["probe"]["ok"] is True
        else:
            # Pre-merge worktree check: validate static bundle + live probe against local launcher.
            result = install_plugin.validate_bundle(
                BUNDLE_ROOT, run_probe=False, repo_root=REPO_ROOT
            )
            static_errors = [
                e for e in result["errors"] if str(configured) not in e
            ]
            assert static_errors == []
            probe = install_plugin.probe_mcp_stdio(
                [str(BUNDLE_ROOT / "scripts" / "run_mcp.sh")], cwd=REPO_ROOT
            )
            assert probe["ok"], probe.get("error")