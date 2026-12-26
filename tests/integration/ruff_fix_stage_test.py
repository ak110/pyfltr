import json
import pathlib
import subprocess
import sys

import pytest

_WRAPPABLE = f"print({', '.join(str(10**10 + index) for index in range(13))})\n"
_UNWRAPPABLE = f'x = "{"a" * 160}"\n'


def _execute(tmp_path: pathlib.Path, *args: str, output_format: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pyfltr",
            *args,
            "--work-dir",
            str(tmp_path),
            "--commands=ruff-format,ruff-check",
            "--no-quiet",
            "--no-cache",
            f"--output-format={output_format}",
            "sample.py",
        ],
        capture_output=True,
        encoding="utf-8",
        errors="backslashreplace",
        check=False,
        timeout=60,
        cwd=tmp_path,
    )


def _run(tmp_path: pathlib.Path, *args: str) -> tuple[int, dict, list[int], str]:
    proc = _execute(tmp_path, *args, output_format="jsonl")
    records = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    command = next(
        record
        for record in records
        if record.get("kind") == "command" and record.get("command") == "ruff-check" and record.get("status") != "running"
    )
    lines = [message["line"] for record in records if record.get("kind") == "diagnostic" for message in record["messages"]]
    return proc.returncode, command, lines, proc.stdout


def _project(tmp_path: pathlib.Path, source: str) -> pathlib.Path:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nruff-format = true\nruff-check = true\n"
        '[tool.ruff]\nline-length = 128\n[tool.ruff.lint]\nselect = ["E", "F"]\n',
        encoding="utf-8",
    )
    target = tmp_path / "sample.py"
    target.write_text(source, encoding="utf-8")
    return target


@pytest.mark.parametrize("subcommand", ["run", "fast"])
def test_violation_resolved_by_formatter_succeeds_on_first_run(tmp_path: pathlib.Path, subcommand: str) -> None:
    target = _project(tmp_path, _WRAPPABLE)
    returncode, command, lines, output = _run(tmp_path, subcommand)
    assert returncode == 0, output
    assert command["status"] == "succeeded"
    assert not lines
    assert "E501" not in output
    assert max(len(line) for line in target.read_text(encoding="utf-8").splitlines()) <= 128


@pytest.mark.parametrize("subcommand", ["run", "fast"])
def test_text_output_omits_violation_resolved_by_formatter(tmp_path: pathlib.Path, subcommand: str) -> None:
    _project(tmp_path, _WRAPPABLE)
    proc = _execute(tmp_path, subcommand, output_format="text")
    assert proc.returncode == 0, proc.stdout
    assert "E501" not in proc.stdout + proc.stderr


def test_only_violation_left_after_formatting_is_reported(tmp_path: pathlib.Path) -> None:
    target = _project(tmp_path, _WRAPPABLE + _UNWRAPPABLE)
    for _ in range(2):
        returncode, command, lines, _output = _run(tmp_path, "run")
        formatted = target.read_text(encoding="utf-8").splitlines()
        assert returncode == 1
        assert command["status"] == "failed"
        assert lines == [formatted.index(_UNWRAPPABLE.rstrip()) + 1]


def test_autofix_with_violation_resolved_by_formatter_is_reported_as_formatted(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, "import os\n" + _WRAPPABLE)
    returncode, command, lines, output = _run(tmp_path, "run")
    assert returncode == 0, output
    assert command["status"] == "formatted"
    assert not lines


def test_fail_fast_reports_fix_stage_violation(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, _WRAPPABLE)
    returncode, command, lines, _ = _run(tmp_path, "run", "--fail-fast")
    assert returncode == 1
    assert command["status"] == "failed"
    assert lines == [1]
