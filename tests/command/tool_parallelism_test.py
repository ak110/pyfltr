import pathlib

import pytest

import pyfltr.command.tool_parallelism


@pytest.mark.parametrize(
    ("command", "argv", "expected"),
    [
        ("pytest", ["-n", "4"], 4),
        ("pytest", ["--numprocesses=8"], 8),
        ("pytest", ["-n4"], 4),
        ("pytest", ["-n", "auto"], None),
        ("pytest", ["-n", "logical"], None),
        ("pylint", ["-j", "2"], 2),
        ("pylint", ["--jobs=3"], 3),
        ("pylint", ["--jobs=0"], None),
        ("pytest", ["-q"], 1),
        ("pytest", [], 1),
        ("mypy", ["--jobs=4"], 1),
    ],
)
def test_estimate_from_args(tmp_path: pathlib.Path, command: str, argv: list[str], expected: int | None) -> None:
    values = {f"{command}-args": argv}
    actual = pyfltr.command.tool_parallelism.estimate_tool_workers(command, values, tmp_path)
    assert actual == (pyfltr.command.tool_parallelism.cpu_count() if expected is None else expected)


def test_extend_args_are_included(tmp_path: pathlib.Path) -> None:
    values = {"pytest-args": ["-q"], "pytest-extend-args": ["-n", "6"]}
    assert pyfltr.command.tool_parallelism.estimate_tool_workers("pytest", values, tmp_path) == 6


def test_unparsable_value_falls_back_to_one(tmp_path: pathlib.Path) -> None:
    values = {"pytest-args": ["-n", "many"]}
    assert pyfltr.command.tool_parallelism.estimate_tool_workers("pytest", values, tmp_path) == 1


def test_estimate_from_pytest_ini_options(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = "-q -n 3"\n',
        encoding="utf-8",
    )
    assert pyfltr.command.tool_parallelism.estimate_tool_workers("pytest", {}, tmp_path) == 3


def test_estimate_from_pytest_ini_options_list(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = ["-q", "--numprocesses", "5"]\n',
        encoding="utf-8",
    )
    assert pyfltr.command.tool_parallelism.estimate_tool_workers("pytest", {}, tmp_path) == 5


def test_estimate_from_pylint_table(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pylint]\njobs = 4\n", encoding="utf-8")
    assert pyfltr.command.tool_parallelism.estimate_tool_workers("pylint", {}, tmp_path) == 4


def test_args_take_precedence_over_config_file(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = "-n 8"\n',
        encoding="utf-8",
    )
    values = {"pytest-args": ["-n", "2"]}
    assert pyfltr.command.tool_parallelism.estimate_tool_workers("pytest", values, tmp_path) == 2


def test_missing_pyproject_returns_one(tmp_path: pathlib.Path) -> None:
    assert pyfltr.command.tool_parallelism.estimate_tool_workers("pytest", {}, tmp_path) == 1


@pytest.mark.parametrize(
    ("command", "content"),
    [
        ("pylint", "[tool.pylint.main]\njobs = 4\n"),
        ("pylint", "[tool.pylint.MASTER]\njobs = 4\n"),
        ("pylint", "[tool.pylint]\njobs = 2\n[tool.pylint.main]\njobs = 4\n"),
        ("pytest", '[tool.pytest]\naddopts = ["-n", "4"]\n'),
    ],
)
def test_estimate_from_other_sections(tmp_path: pathlib.Path, command: str, content: str) -> None:
    (tmp_path / "pyproject.toml").write_text(content, encoding="utf-8")
    assert pyfltr.command.tool_parallelism.estimate_tool_workers(command, {}, tmp_path) == 4
