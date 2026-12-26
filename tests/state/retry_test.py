import argparse
import importlib.machinery
import io
import pathlib
import shlex
import shutil
import sys
import types

import pytest

import pyfltr.cli.parser
import pyfltr.run_options
import pyfltr.state.retry
from tests.conftest import make_command_result as _make_result
from tests.conftest import make_error_location as _make_error

_VALUE_ACTIONS = [
    action
    for action in pyfltr.cli.parser.make_common_parent()._actions  # pylint: disable=protected-access
    if action.option_strings and action.nargs != 0 and action.dest not in {"commands", "from_run"}
]


def _parse(argv: list[str]) -> argparse.Namespace:
    return pyfltr.cli.parser.build_parser().parse_args(argv)


def _retry_from_cli(argv: list[str], tmp_path: pathlib.Path) -> argparse.Namespace:
    options = pyfltr.run_options.RunOptions.from_values(vars(_parse(argv)))
    retry = pyfltr.state.retry.build_retry_command(
        pyfltr.state.retry.build_retry_args_template(options.retry_arguments()),
        ["pyfltr"],
        tool="mypy",
        target_files=[pathlib.Path("failed.py")],
        target_base_cwd=str(tmp_path),
    )
    return _parse(shlex.split(retry)[1:])


@pytest.mark.parametrize("action", _VALUE_ACTIONS, ids=lambda action: action.dest)
def test_retry_command_keeps_every_value_option(action: argparse.Action, tmp_path: pathlib.Path) -> None:
    value = next(iter(action.choices)) if action.choices else "5"
    argv = ["run", action.option_strings[0], value, "src"]

    retried = _retry_from_cli(argv, tmp_path)

    assert getattr(retried, action.dest) == getattr(_parse(argv), action.dest)
    assert retried.commands == ["mypy"]
    assert retried.targets == [(tmp_path / "failed.py").resolve()]


@pytest.mark.parametrize("commands", [[], ["--commands", "ruff-check,mypy"], ["--commands=ruff-check", "--commands=mypy"]])
def test_retry_command_selects_failed_tool_without_archive_reference(commands: list[str], tmp_path: pathlib.Path) -> None:
    retried = _retry_from_cli(["ci", *commands, "--only-failed", "--from-run", "01ABCDEF", "--no-exclude", "src"], tmp_path)

    assert retried.subcommand == "ci"
    assert retried.commands == ["mypy"]
    assert retried.no_exclude
    assert not retried.only_failed
    assert retried.from_run is None
    assert retried.targets == [(tmp_path / "failed.py").resolve()]


def test_filter_failed_files_empty_errors_returns_empty():
    result = _make_result(
        "mypy",
        returncode=0,
        target_files=[pathlib.Path("src/a.py"), pathlib.Path("src/b.py")],
    )
    assert not pyfltr.state.retry.filter_failed_files(result, start_cwd=pathlib.Path.cwd())


def test_filter_failed_files_intersects_target_files():
    errors = [
        _make_error("mypy", "src/c.py", 1, "err"),
        _make_error("mypy", "src/a.py", 2, "err"),
    ]
    result = _make_result(
        "mypy",
        returncode=1,
        errors=errors,
        target_files=[
            pathlib.Path("src/a.py"),
            pathlib.Path("src/b.py"),
            pathlib.Path("src/c.py"),
        ],
    )
    filtered = pyfltr.state.retry.filter_failed_files(result, start_cwd=pathlib.Path.cwd())
    assert filtered == [pathlib.Path("src/a.py"), pathlib.Path("src/c.py")]


def test_filter_failed_files_outside_target_files_returns_empty():
    errors = [_make_error("mypy", "src/other.py", 1, "err")]
    result = _make_result(
        "mypy",
        returncode=1,
        errors=errors,
        target_files=[pathlib.Path("src/a.py")],
    )
    assert not pyfltr.state.retry.filter_failed_files(result, start_cwd=pathlib.Path.cwd())


def test_filter_failed_files_matches_targets_with_dot_dot_and_outside_relative(tmp_path: pathlib.Path) -> None:
    start = tmp_path / "proj"
    outside = (tmp_path / "outside" / "out.md").as_posix()
    errors = [
        _make_error("markdownlint", "a.md", 1, "err"),
        _make_error("markdownlint", outside, 1, "err"),
    ]
    targets = [pathlib.Path("sub/../a.md"), pathlib.Path("../outside/out.md")]
    result = _make_result("markdownlint", returncode=1, errors=errors, target_files=targets)
    assert pyfltr.state.retry.filter_failed_files(result, start_cwd=start) == targets


def test_populate_retry_command_uses_filtered_files(tmp_path):
    errors = [_make_error("mypy", "src/b.py", 1, "err")]
    result = _make_result(
        "mypy",
        returncode=1,
        errors=errors,
        target_files=[pathlib.Path("src/a.py"), pathlib.Path("src/b.py")],
    )
    template = pyfltr.state.retry.build_retry_args_template(["run", "--commands=mypy"])
    pyfltr.state.retry.populate_retry_command(
        result,
        retry_args_template=template,
        launcher_prefix=["pyfltr"],
        target_base_cwd=str(tmp_path),
    )
    assert result.retry_command is not None
    assert "b.py" in result.retry_command
    assert "a.py" not in result.retry_command


@pytest.mark.parametrize("cached", [True, False])
def test_populate_retry_command_skips_for_cached(tmp_path, cached):
    result = _make_result("mypy", returncode=1, cached=cached, cached_from="01ABC" if cached else None)
    template = pyfltr.state.retry.build_retry_args_template(["run", "--commands=mypy"])
    pyfltr.state.retry.populate_retry_command(
        result,
        retry_args_template=template,
        launcher_prefix=["pyfltr"],
        target_base_cwd=str(tmp_path),
    )
    assert (result.retry_command is None) is cached


def test_populate_retry_command_skips_for_success(tmp_path):
    result = _make_result("mypy", returncode=0)
    template = pyfltr.state.retry.build_retry_args_template(["run", "--commands=mypy"])
    pyfltr.state.retry.populate_retry_command(
        result,
        retry_args_template=template,
        launcher_prefix=["pyfltr"],
        target_base_cwd=str(tmp_path),
    )
    assert result.retry_command is None


def test_populate_retry_command_skips_for_formatted(tmp_path):
    result = _make_result("ruff-format", returncode=1, formatter_failed=False, command_type="formatter")
    template = pyfltr.state.retry.build_retry_args_template(["run", "--commands=ruff-format"])
    pyfltr.state.retry.populate_retry_command(
        result,
        retry_args_template=template,
        launcher_prefix=["pyfltr"],
        target_base_cwd=str(tmp_path),
    )
    assert result.retry_command is None


@pytest.mark.parametrize(
    ("parent_command", "expected"),
    [
        (b"uv\0run\0pyfltr\0", ["uv", "run", "pyfltr"]),
        (b"uvx\0pyfltr\0", ["uvx", "--from", "pyfltr2", "pyfltr"]),
        (b"uvx\0--from\0pyfltr2\0pyfltr\0", ["uvx", "--from", "pyfltr2", "pyfltr"]),
        (b"/home/u/.local/bin/uv\0tool\0uvx\0--from\0pyfltr2\0pyfltr\0run\0", ["uvx", "--from", "pyfltr2", "pyfltr"]),
        (b"uv\0tool\0run\0--from\0pyfltr2\0pyfltr\0", ["uvx", "--from", "pyfltr2", "pyfltr"]),
        (None, ["pyfltr"]),
    ],
)
def test_detect_launcher_prefix(monkeypatch: pytest.MonkeyPatch, parent_command: bytes | None, expected: list[str]) -> None:
    def read_proc(path: str, mode: str = "r", **_kwargs: str) -> io.StringIO | io.BytesIO:
        if path == "/proc/self/status" and mode == "r":
            return io.StringIO("PPid:\t42\n")
        if path == "/proc/42/cmdline" and mode == "rb" and parent_command is not None:
            return io.BytesIO(parent_command)
        raise FileNotFoundError(path)

    monkeypatch.setattr(pyfltr.state.retry, "open", read_proc, raising=False)
    monkeypatch.setattr(sys, "argv", ["pyfltr"])
    assert pyfltr.state.retry.detect_launcher_prefix() == expected


@pytest.mark.parametrize(
    ("uv_env", "prefix", "receipt", "expected"),
    [
        ("uv", pathlib.Path("cache", "uv", "archive-v0", "abc"), False, ["uvx", "--from", "pyfltr2", "pyfltr"]),
        ("uv", pathlib.Path("tools", "pyfltr2"), True, ["uvx", "--from", "pyfltr2", "pyfltr"]),
        ("uv", pathlib.Path("cache", "uv", "builds-v0", ".tmpabc"), False, ["pyfltr"]),
        (None, pathlib.Path("cache", "uv", "archive-v0", "abc"), False, ["pyfltr"]),
        (None, pathlib.Path("tools", "pyfltr2"), True, ["pyfltr"]),
    ],
)
def test_detect_launcher_prefix_without_proc(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    uv_env: str | None,
    prefix: pathlib.Path,
    receipt: bool,
    expected: list[str],
) -> None:
    def no_proc(path: str, *_args: str, **_kwargs: str) -> io.StringIO:
        raise FileNotFoundError(path)

    env_dir = tmp_path / prefix
    env_dir.mkdir(parents=True)
    if receipt:
        (env_dir / "uv-receipt.toml").write_text("[tool]\n", encoding="utf-8")
    monkeypatch.setattr(pyfltr.state.retry, "open", no_proc, raising=False)
    monkeypatch.setattr(sys, "argv", ["pyfltr"])
    monkeypatch.setattr(sys, "prefix", str(env_dir))
    if uv_env is None:
        monkeypatch.delenv("UV", raising=False)
    else:
        monkeypatch.setenv("UV", uv_env)
    assert pyfltr.state.retry.detect_launcher_prefix() == expected


@pytest.mark.parametrize("on_path", [True, False])
def test_detect_module_launcher_prefix(monkeypatch: pytest.MonkeyPatch, on_path: bool) -> None:
    main = types.ModuleType("__main__")
    main.__spec__ = importlib.machinery.ModuleSpec("pyfltr.__main__", loader=None)
    monkeypatch.setitem(sys.modules, "__main__", main)
    monkeypatch.setattr(shutil, "which", lambda _: sys.executable if on_path else None)
    assert pyfltr.state.retry.detect_launcher_prefix() == [sys.executable, "-m", "pyfltr"]
