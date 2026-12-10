import pathlib
import shutil
import subprocess
import sys

import pytest

import pyfltr.launch_command


@pytest.mark.parametrize(
    ("shell", "expected"),
    [
        ("posix", "'/space path/python' -m pyfltr show-run abc"),
        ("powershell", "& '/space path/python' -m pyfltr show-run abc"),
        ("cmd", '"/space path/python" -m pyfltr show-run abc'),
    ],
)
def test_format_module_command(monkeypatch: pytest.MonkeyPatch, shell: str, expected: str) -> None:
    monkeypatch.setattr(pyfltr.launch_command, "_launcher_shell", lambda: shell)
    assert pyfltr.launch_command.format_command(["/space path/python", "-m", "pyfltr", "show-run", "abc"]) == expected


def test_format_module_command_quotes_cmd_executable_without_spaces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pyfltr.launch_command, "_launcher_shell", lambda: "cmd")
    executable = r"C:\Alpha&Beta\Scripts\python.exe"
    command = pyfltr.launch_command.format_command([executable, "-m", "pyfltr", "show-run", "abc"])
    assert command == f'"{executable}" -m pyfltr show-run abc'


def test_existing_launcher_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pyfltr.launch_command, "_launcher_shell", lambda: "powershell")
    assert pyfltr.launch_command.format_command(["uvx", "pyfltr", "show-run", "abc"]) == "uvx pyfltr show-run abc"


@pytest.mark.skipif(sys.platform == "win32", reason="一時スクリプトをPOSIXの実行権限で作る")
@pytest.mark.parametrize(("shell", "mode", "option"), [("sh", "posix", "-c"), ("pwsh", "powershell", "-Command")])
def test_command_with_spaces_runs_in_the_shell(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, shell: str, mode: str, option: str
) -> None:
    executable = shutil.which(shell)
    if executable is None:
        pytest.skip(f"{shell}がインストールされていない")
    script = tmp_path / "with space"
    script.write_text('#!/bin/sh\nprintf "%s\\n" "$*"\n', encoding="utf-8")
    script.chmod(0o700)
    monkeypatch.setattr(pyfltr.launch_command, "_launcher_shell", lambda: mode)
    command = pyfltr.launch_command.format_command([str(script), "-m", "pyfltr", "show-run", "abc"])
    flags = ["-NoProfile", "-NonInteractive"] if shell == "pwsh" else []
    result = subprocess.run(
        [executable, *flags, option, command],
        capture_output=True,
        encoding="utf-8",
        errors="backslashreplace",
        check=True,
        timeout=10,
    )
    assert result.stdout.strip() == "-m pyfltr show-run abc"
