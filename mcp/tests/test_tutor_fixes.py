"""Regression für Normalisierung, typisierte Fehler und Import-Cache."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_MCP = _REPO / "mcp"
for _path in (_REPO, _MCP):
    if str(_path) not in sys.path:
        sys.path.append(str(_path))

from remarkable_atlas_mcp import tutor_adapter as ta  # noqa: E402


class _Line:
    def __init__(self, line_id: str) -> None:
        self.id = line_id


class _Page:
    def all_lines(self):
        return [_Line("L1")]


def _tutor(page: Path) -> dict:
    return {
        "page_sha256": ta.file_sha256(page),
        "task": "x²=1",
        "steps": [{"id": "L1", "step": 1, "text": "x·x−1×y³=0"}],
    }


def test_normalize_before_safe_and_check(tmp_path, monkeypatch):
    page = tmp_path / "p.rm"
    page.write_bytes(b"rm")
    seen: dict = {}
    tutor = _tutor(page)
    original_task = tutor["task"]
    original_step = tutor["steps"][0]["text"]

    def safe(text: str) -> bool:
        seen.setdefault("safe", []).append(text)
        return True

    def check(texts):
        seen["check"] = list(texts)
        return "ok", None, "chain_bench.judge", []

    monkeypatch.setattr(ta, "load_page", lambda _path: _Page())
    monkeypatch.setattr(ta, "text_is_safe", safe)
    monkeypatch.setattr(ta, "_check", check)
    out = ta.tutor_dry_run(str(page), tutor)
    expected = ["x^2=1", "x*x-1*y^3=0"]
    assert seen["safe"] == expected
    assert seen["check"] == expected
    assert tutor["task"] == original_task
    assert tutor["steps"][0]["text"] == original_step
    assert out["checker"] == "chain_bench.judge"


def test_typed_import_and_checker_errors(monkeypatch):
    def judge():
        raise ImportError("secret-judge")

    class _Checker:
        def check(self, _problem):
            raise RuntimeError("secret-checker")

    monkeypatch.setattr(ta, "_import_judge", judge)
    monkeypatch.setattr(ta, "_import_checker", lambda: (_Checker, lambda **_k: object()))
    kind, index, checker, failed = ta._check(["x=1", "x=2"])
    assert (kind, index, checker) == ("unknown", None, "AlgebraAgentChecker")
    assert failed == [
        {"methode": "chain_bench.judge", "grund": "ImportError"},
        {"methode": "AlgebraAgentChecker", "grund": "RuntimeError"},
    ]
    assert all("secret" not in item["grund"] for item in failed)


def test_checker_import_failure_once(monkeypatch):
    monkeypatch.setattr(ta, "_import_judge", lambda: None)
    def checker():
        raise ModuleNotFoundError("secret-mod")

    monkeypatch.setattr(ta, "_import_checker", checker)
    _kind, _index, name, failed = ta._check(["x=1"])
    assert name is None
    assert failed == [
        {"methode": "chain_bench.judge", "grund": "not_importable"},
        {"methode": "AlgebraAgentChecker", "grund": "ModuleNotFoundError"},
    ]


def test_load_page_exception_type(tmp_path, monkeypatch):
    page = tmp_path / "p.rm"
    page.write_bytes(b"rm")

    def boom(_path):
        raise OSError("secret-page")

    monkeypatch.setattr(ta, "load_page", boom)
    out = ta.tutor_dry_run(str(page), _tutor(page))
    assert out["fehlgeschlagen"] == [{"methode": "load_page", "grund": "OSError"}]
    assert out["befund"]["reason"] == "page_unreadable"


def test_judge_import_retries_only_after_failure(monkeypatch):
    monkeypatch.setattr(ta, "_JUDGE", None)
    calls = {"n": 0}

    class _Loader:
        def create_module(self, _spec):
            return None

        def exec_module(self, module):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ImportError("first")
            module.judge = "cached"

    import importlib.machinery

    monkeypatch.setattr(ta, "_append", lambda _path: None)
    monkeypatch.setattr(
        ta.importlib.util,
        "spec_from_file_location",
        lambda *_a, **_k: importlib.machinery.ModuleSpec("judge", _Loader()),
    )
    try:
        ta._import_judge()
    except ImportError:
        pass
    else:
        raise AssertionError("first import must fail")
    assert ta._JUDGE is None
    assert ta._import_judge() == "cached"
    assert ta._import_judge() == "cached"
    assert calls["n"] == 2
