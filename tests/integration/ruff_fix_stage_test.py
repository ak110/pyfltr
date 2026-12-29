import dataclasses
import json
import pathlib
import subprocess
import sys
import typing

import pytest

import pyfltr.cli.main
import pyfltr.state.archive

_WRAPPABLE = f"print({', '.join(str(10**10 + index) for index in range(13))})\n"
_UNWRAPPABLE = f'x = "{"a" * 160}"\n'
_RUN_ID_WITH_E501 = "01MAV56QE501TD3C59EXKV7E38"


@dataclasses.dataclass(frozen=True)
class _RunResult:
    returncode: int
    command: dict[str, typing.Any]
    lines: list[int]
    records: list[dict[str, typing.Any]]
    output: str


def _jsonl_contains_code(records: list[dict[str, typing.Any]], code: str) -> bool:
    return any(
        code in json.dumps(record, ensure_ascii=False) for record in records if record.get("kind") not in {"header", "summary"}
    )


def _text_contains_code(output: str, code: str) -> bool:
    return any(code in line for line in output.splitlines() if not line.startswith("run_id:"))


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


def _run(tmp_path: pathlib.Path, *args: str) -> _RunResult:
    proc = _execute(tmp_path, *args, output_format="jsonl")
    records = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    command = next(
        record
        for record in records
        if record.get("kind") == "command" and record.get("command") == "ruff-check" and record.get("status") != "running"
    )
    lines = [message["line"] for record in records if record.get("kind") == "diagnostic" for message in record["messages"]]
    return _RunResult(proc.returncode, command, lines, records, proc.stdout)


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
    result = _run(tmp_path, subcommand)
    assert result.returncode == 0, result.output
    assert result.command["status"] == "succeeded"
    assert not result.lines
    assert not _jsonl_contains_code(result.records, "E501")
    assert max(len(line) for line in target.read_text(encoding="utf-8").splitlines()) <= 128


@pytest.mark.parametrize("subcommand", ["run", "fast"])
def test_text_output_omits_violation_resolved_by_formatter(tmp_path: pathlib.Path, subcommand: str) -> None:
    _project(tmp_path, _WRAPPABLE)
    proc = _execute(tmp_path, subcommand, output_format="text")
    assert proc.returncode == 0, proc.stdout
    assert not _text_contains_code(proc.stdout + proc.stderr, "E501")


@pytest.mark.parametrize("output_format", ["jsonl", "text"])
@pytest.mark.parametrize("expected_violation", [False, True])
def test_run_id_containing_rule_code_does_not_affect_violation_check(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
    expected_violation: bool,
) -> None:
    target = _project(tmp_path, _UNWRAPPABLE if expected_violation else _WRAPPABLE)
    monkeypatch.setattr(pyfltr.state.archive, "generate_run_id", lambda: _RUN_ID_WITH_E501)
    returncode = pyfltr.cli.main.run(
        [
            "run",
            "--work-dir",
            str(tmp_path),
            "--commands=ruff-format,ruff-check",
            "--no-quiet",
            "--no-cache",
            f"--output-format={output_format}",
            str(target),
        ]
    )
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert returncode == (1 if expected_violation else 0), combined
    assert _RUN_ID_WITH_E501 in combined
    if output_format == "jsonl":
        records = [json.loads(line) for line in captured.out.splitlines() if line.startswith("{")]
        assert _jsonl_contains_code(records, "E501") is expected_violation
    else:
        assert _text_contains_code(combined, "E501") is expected_violation


def test_only_violation_left_after_formatting_is_reported(tmp_path: pathlib.Path) -> None:
    target = _project(tmp_path, _WRAPPABLE + _UNWRAPPABLE)
    for _ in range(2):
        result = _run(tmp_path, "run")
        formatted = target.read_text(encoding="utf-8").splitlines()
        assert result.returncode == 1
        assert result.command["status"] == "failed"
        assert result.lines == [formatted.index(_UNWRAPPABLE.rstrip()) + 1]
        assert _jsonl_contains_code(result.records, "E501")


def test_autofix_with_violation_resolved_by_formatter_is_reported_as_formatted(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, "import os\n" + _WRAPPABLE)
    result = _run(tmp_path, "run")
    assert result.returncode == 0, result.output
    assert result.command["status"] == "formatted"
    assert result.command["type"] == "linter"
    assert result.command["rc"] == 0
    meta = pyfltr.state.archive.ArchiveStore().read_tool_meta(result.records[0]["run_id"], "ruff-check")
    assert (meta["type"], meta["returncode"], meta["status"]) == ("linter", 0, "formatted")
    assert not result.lines


def test_fail_fast_reports_fix_stage_violation(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, _WRAPPABLE)
    result = _run(tmp_path, "run", "--fail-fast")
    assert result.returncode == 1
    assert result.command["status"] == "failed"
    assert result.lines == [1]
