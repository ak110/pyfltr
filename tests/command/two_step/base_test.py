import dataclasses
import os
import pathlib
import subprocess
import time
import typing

import pytest

import pyfltr.command.dispatcher
import pyfltr.command.process
import pyfltr.command.two_step.base
import pyfltr.config.config
import pyfltr.run_options
import tests.execution_request_helper
from tests import conftest as _testconf


def test_expanduser_expands_check_and_write_args(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    monkeypatch.setenv("HOME", "/tmp/fake-home")
    monkeypatch.setenv("USERPROFILE", "/tmp/fake-home")

    config = pyfltr.config.config.create_default_config()
    config.values["taplo-check-args"] = ["fmt", "--check", "--config=~/taplo.toml"]
    config.values["taplo-write-args"] = ["fmt", "--config=~/write.toml"]

    captured: list[list[str]] = []

    def _fake_run(
        commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        captured.append(list(commandline))
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=list(commandline), returncode=1 if len(captured) == 1 else 0, stdout="", timeout_exceeded=False
        )

    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", _fake_run)

    target = tmp_path / "x.toml"
    target.write_text("")
    command_info = config.commands["taplo"]
    args_ns = pyfltr.run_options.RunOptions.from_values({"verbose": False})
    pyfltr.command.two_step.base.execute_check_write_two_step(
        tests.execution_request_helper.make_request(
            command="taplo",
            command_info=command_info,
            commandline_prefix=["taplo"],
            config=config,
            targets=[target],
            additional_args=[],
            fix_mode=False,
            env={},
            on_output=None,
            start_time=time.perf_counter(),
            args=args_ns,
        )
    )

    assert captured, "expected at least the check step to run"
    assert len(captured) == 2
    assert "--config=/tmp/fake-home/taplo.toml" in captured[0]
    assert "--config=/tmp/fake-home/write.toml" in captured[1]


@pytest.mark.parametrize("command", ["shfmt", "taplo"])
def test_two_step_base_includes_extend_args(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, command: str) -> None:
    config = pyfltr.config.config.create_default_config()
    config.values[f"{command}-args"] = ["--base"]
    config.values[f"{command}-extend-args"] = ["--extra"]

    captured: list[list[str]] = []

    def _fake_run(
        commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        captured.append(list(commandline))
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=list(commandline), returncode=1, stdout="", timeout_exceeded=False
        )

    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", _fake_run)

    target = tmp_path / ("x.toml" if command == "taplo" else "x.sh")
    target.write_text("")
    command_info = config.commands[command]
    args_ns = pyfltr.run_options.RunOptions.from_values({"verbose": False})
    pyfltr.command.two_step.base.execute_check_write_two_step(
        tests.execution_request_helper.make_request(
            command=command,
            command_info=command_info,
            commandline_prefix=[command],
            config=config,
            targets=[target],
            additional_args=[],
            fix_mode=False,
            env={},
            on_output=None,
            start_time=time.perf_counter(),
            args=args_ns,
        )
    )

    assert len(captured) == 2, f"expected both check and write steps, got {captured}"
    for step in captured:
        assert "--extra" in step
        assert step.index("--extra") > step.index("--base")


@pytest.mark.parametrize("command,check,write", [("shfmt", "-l", "-w"), ("prettier", "--check", "--write")])
@pytest.mark.parametrize("code,timeout,status", [(0, False, "succeeded"), (-9, False, "failed"), (0, True, "failed")])
def test_check_only_result(
    mocker, tmp_path: pathlib.Path, command: str, check: str, write: str, code: int, timeout: bool, status: str
) -> None:
    target = tmp_path / ("sample.sh" if command == "shfmt" else "sample.js")
    target.write_bytes(b"")
    config = pyfltr.config.config.create_default_config()
    config.commands[command] = dataclasses.replace(
        config.commands[command], error_pattern=r"(?P<file>sample):(?P<line>3): (?P<message>issue)"
    )
    proc = pyfltr.command.process.CompletedProcessWithTimeoutInfo(
        args=[],
        returncode=code,
        stdout="sample:3: issue\n",
        timeout_exceeded=timeout,
        retry_count=2,
    )
    run = mocker.patch("pyfltr.command.process.run_process", return_value=proc)
    result = pyfltr.command.dispatcher.execute_command(
        command, _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )
    run.assert_called_once()
    assert check in run.call_args.args[1]
    assert write not in run.call_args.args[1]
    assert result.commandline == run.call_args.args[1]
    assert result.status == status
    assert result.returncode == (1 if timeout else code)
    assert result.formatter_failed is (status == "failed")
    assert result.output == "sample:3: issue"
    assert [(e.file, e.line, e.message) for e in result.errors] == ([("sample", 3, "issue")] if command == "prettier" else [])
    assert result.files == 1
    assert result.timeout_exceeded is timeout
    assert result.retry_count == 2
    assert not result.fixed_files


@pytest.mark.parametrize("command,check,write", [("shfmt", "-l", "-w"), ("prettier", "--check", "--write")])
@pytest.mark.parametrize("write_code", [0, 2])
def test_write_after_check(mocker, tmp_path: pathlib.Path, command: str, check: str, write: str, write_code: int) -> None:
    target = tmp_path / ("sample.sh" if command == "shfmt" else "sample.js")
    target.write_bytes(b"x=1")
    config = pyfltr.config.config.create_default_config()

    def run(_request, cmdline):
        if check in cmdline:
            return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
                args=cmdline, returncode=1, stdout="check\n", retry_count=1
            )
        assert write in cmdline
        target.write_bytes(b"x=1\n")
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=cmdline, returncode=write_code, stdout="write\n", retry_count=2
        )

    process = mocker.patch("pyfltr.command.process.run_process", side_effect=run)
    result = pyfltr.command.dispatcher.execute_command(
        command, _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )
    assert process.call_count == 2
    assert result.status == ("failed" if write_code else "formatted")
    assert result.returncode == (write_code or 1)
    assert result.formatter_failed is bool(write_code)
    assert result.output == ("check\nwrite" if command == "prettier" else ("write" if write_code else "check"))
    assert result.retry_count == 3
    assert result.fixed_files == ([] if write_code else [target.as_posix()])


@pytest.mark.parametrize(
    ("validation_code", "changed", "expected"),
    [(0, False, "succeeded"), (0, True, "formatted"), (1, False, "failed"), (1, True, "failed")],
)
def test_taplo_validates_then_formats(
    mocker, tmp_path: pathlib.Path, validation_code: int, changed: bool, expected: str
) -> None:
    target = tmp_path / "Cargo.toml"
    target.write_text('[package]\nname="foo"\n')

    def fake_run(cmdline, env, on_output, **_kwargs):
        del env, on_output
        if "check" in cmdline:
            return subprocess.CompletedProcess(cmdline, returncode=validation_code, stdout="validation output")
        if changed:
            target.write_text('[package]\nname = "foo"\n')
        return subprocess.CompletedProcess(cmdline, returncode=0, stdout="")

    mocker.patch("pyfltr.command.process.run_subprocess", side_effect=fake_run)
    config = pyfltr.config.config.create_default_config()
    result = pyfltr.command.dispatcher.execute_command(
        "taplo", _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )
    assert result.status == expected
    assert result.fixed_files == ([target.as_posix()] if changed else [])
    assert ("validation output" in result.output) == (validation_code != 0)


def test_taplo_two_step_step2_failure_marks_failed(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "Cargo.toml"
    target.write_text('[package]\nname="foo"\n')

    def fake_run(cmdline, env, on_output, **_kwargs):
        del env, on_output
        if "check" in cmdline:
            return subprocess.CompletedProcess(cmdline, returncode=1, stdout="")
        return subprocess.CompletedProcess(cmdline, returncode=1, stdout="format error")

    mocker.patch("pyfltr.command.process.run_subprocess", side_effect=fake_run)

    config = pyfltr.config.config.create_default_config()
    config.values["taplo"] = True
    result = pyfltr.command.dispatcher.execute_command(
        "taplo", _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )

    assert result.status == "failed"
    assert result.formatter_failed is True


def test_taplo_fix_mode_skips_check_step(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "Cargo.toml"
    target.write_text('[package]\nname="foo"\n')
    os.utime(target, (1000000000, 1000000000))

    def fake_run(cmdline, env, on_output, **_kwargs):
        del env, on_output
        target.write_text('[package]\nname = "foo"\n')
        os.utime(target, (2000000000, 2000000000))
        return subprocess.CompletedProcess(cmdline, returncode=0, stdout="")

    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", side_effect=fake_run)

    config = pyfltr.config.config.create_default_config()
    config.values["taplo"] = True
    result = pyfltr.command.dispatcher.execute_command(
        "taplo", _testconf.make_args(), _testconf.make_execution_context(config, [target], fix_stage=True)
    )

    assert mock_run.call_count == 1
    cmdline = mock_run.call_args_list[0][0][0]
    assert "format" in cmdline
    assert "check" not in cmdline
    assert result.status == "formatted"
    assert result.fixed_files is not None and target.as_posix() in result.fixed_files


def test_taplo_fix_mode_no_change_succeeds(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "Cargo.toml"
    target.write_text('[package]\nname = "foo"\n')

    proc = subprocess.CompletedProcess(["taplo"], returncode=0, stdout="")
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    config = pyfltr.config.config.create_default_config()
    config.values["taplo"] = True
    result = pyfltr.command.dispatcher.execute_command(
        "taplo", _testconf.make_args(), _testconf.make_execution_context(config, [target], fix_stage=True)
    )

    assert result.status == "succeeded"
    assert result.fixed_files == []


def test_taplo_fix_mode_process_error_fails(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "Cargo.toml"
    target.write_text('[package]\nname = "foo"\n')

    proc = subprocess.CompletedProcess(["taplo"], returncode=1, stdout="syntax error")
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    config = pyfltr.config.config.create_default_config()
    config.values["taplo"] = True
    result = pyfltr.command.dispatcher.execute_command(
        "taplo", _testconf.make_args(), _testconf.make_execution_context(config, [target], fix_stage=True)
    )

    assert result.status == "failed"
    assert result.formatter_failed is True
