import ast
import contextlib
import os
import pathlib
import signal
import subprocess
import sys

import psutil
import pytest


def _launches(tree: ast.Module) -> list[tuple[int, str]]:
    modules = {"subprocess"}
    functions: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.asname or alias.name for alias in node.names if alias.name == "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            functions.update((alias.asname or alias.name, alias.name) for alias in node.names)
    calls = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in modules:
            name = func.attr
        elif isinstance(func, ast.Name):
            name = functions.get(func.id, "")
        else:
            continue
        if name in {"Popen", "run"}:
            calls.append((node.lineno, name))
    return calls


def test_detect_direct_launches() -> None:
    tree = ast.parse("import subprocess as sp\nfrom subprocess import Popen as spawn\nsp.run([])\nspawn([])")
    assert _launches(tree) == [(3, "run"), (4, "Popen")]


def test_process_launches_use_registry() -> None:
    package = pathlib.Path(__file__).resolve().parents[2] / "pyfltr"
    allowed = {
        ("verification_sync.py", "git"),
        ("verification_sync.py", "find_root"),
        ("cli/pipeline.py", "_initialize_output"),
    }
    violations = []
    for path in package.rglob("*.py"):
        relative = path.relative_to(package).as_posix()
        if relative == "command/process.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for line, name in _launches(tree):
            owner = next(
                (
                    node.name
                    for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.lineno <= line <= (node.end_lineno or node.lineno)
                ),
                "",
            )
            if name == "run" and (relative, owner) in allowed:
                allowed.remove((relative, owner))
            else:
                violations.append(f"{relative}:{line}: subprocess.{name}")
    assert not violations, "\n".join(violations)


@pytest.mark.skipif(os.name != "posix", reason="POSIXのSIGTERMを送る")
def test_sigterm_during_git_probe(tmp_path: pathlib.Path) -> None:
    git = tmp_path / "git"
    git.write_text('#!/bin/sh\necho $$ > git.pid\nkill -TERM "$PPID"\nexec sleep 30\n', encoding="utf-8")
    git.chmod(0o755)
    (tmp_path / "sample.py").touch()
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"])
    result = subprocess.run(
        [sys.executable, "-m", "pyfltr", "run", "--work-dir", str(tmp_path), "--commands=pytest", "--no-archive", "--no-cache"],
        env=env,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == -signal.SIGTERM, result.stderr
    pid = int((tmp_path / "git.pid").read_text())
    try:
        probe = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    try:
        assert probe.status() == psutil.STATUS_ZOMBIE
    finally:
        with contextlib.suppress(psutil.NoSuchProcess):
            if probe.cwd() == str(tmp_path):
                probe.kill()
