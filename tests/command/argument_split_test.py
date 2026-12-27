import json
import pathlib
import typing

import pytest

import pyfltr.command.argument_split
import pyfltr.command.dispatcher
import pyfltr.command.process
import pyfltr.config.config
import pyfltr.tools
from tests import conftest as _testconf

_CMD_LIMIT = 8191


def _prepare(
    tmp_path: pathlib.Path, mocker: typing.Any, runner: str, *, bad: str | None = None
) -> tuple[list[pathlib.Path], list[list[str]], typing.Any]:
    mocker.patch.object(pyfltr.command.argument_split, "os").name = "nt"
    bin_dir = tmp_path / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    for name in ("textlint", "textlint.cmd"):
        (bin_dir / name).touch()
    files = [pathlib.Path(f"docs/ガイド {index:04}.md") for index in range(405)]
    launched: list[list[str]] = []

    def run(
        commandline: list[str], *_args: typing.Any, **kwargs: typing.Any
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        launched.append(commandline)
        if kwargs["on_subprocess_start"] is not None:
            kwargs["on_subprocess_start"]()
        found = bad is not None and bad in commandline
        message = {"ruleId": "example", "message": "違反", "line": 1, "column": 1, "severity": 2}
        report = [{"filePath": bad, "messages": [message]}] if found else []
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=commandline, returncode=int(found), stdout=json.dumps(report)
        )

    mocker.patch("pyfltr.command.process.run_process_loop", side_effect=run)
    config = pyfltr.config.config.create_default_config()
    config.values.update({"textlint": True, "js-runner": runner})
    if runner == "direct":
        # `.cmd`を選ぶ分岐はWindowsでだけ動くため、同じ形のパスを明示する。 pyfltr: allow-comment
        config.values["textlint-path"] = str(bin_dir / "textlint.cmd")
    return files, launched, _testconf.make_execution_context(config, files, start_cwd=tmp_path)


@pytest.mark.parametrize("runner", pyfltr.tools.JS_RUNNERS)
def test_long_arguments_are_split_and_merged(tmp_path: pathlib.Path, mocker: typing.Any, runner: str) -> None:
    bad = str(pathlib.Path("docs/ガイド 0000.md"))
    files, launched, ctx = _prepare(tmp_path, mocker, runner, bad=bad)

    result = pyfltr.command.dispatcher.execute_command("textlint", _testconf.make_args(), ctx)

    assert len(launched) > 1
    assert all(len(" ".join(f'"{argument}"' for argument in line)) < _CMD_LIMIT for line in launched)
    assert [argument for line in launched for argument in line if argument.endswith(".md")] == [str(file) for file in files]
    assert result.status == "failed"
    assert result.returncode == 1
    assert [(error.file, error.rule) for error in result.errors] == [(pathlib.Path(bad).as_posix(), "example")]
    assert result.files == len(files)
    assert result.target_files == files
    assert result.execution_units is not None
    assert [name for unit in result.execution_units for name in unit.file_arguments] == [file.as_posix() for file in files]


def test_arguments_within_limit_start_once(tmp_path: pathlib.Path, mocker: typing.Any) -> None:
    files, launched, ctx = _prepare(tmp_path, mocker, "pnpx")
    ctx.base.all_files = files[:20]

    result = pyfltr.command.dispatcher.execute_command("textlint", _testconf.make_args(), ctx)

    assert result.status == "succeeded"
    assert len(launched) == 1
