import pathlib
import subprocess

import pytest

import pyfltr.command.core_
import pyfltr.command.dispatcher
import pyfltr.config.config
from tests import conftest as _testconf


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    "command,name,steps",
    [
        ("ruff-check", "--output-file=destination.py", 1),
        ("ruff-format", "-draft.py", 2),
        ("prettier", "-draft.md", 2),
        ("shfmt", "-draft.sh", 2),
        ("textlint", "-draft.md", 1),
    ],
)
def test_dash_filename_is_an_operand(tmp_path: pathlib.Path, mocker, command: str, name: str, steps: int, nested: bool) -> None:
    cwd = tmp_path / "sub" if nested else tmp_path
    cwd.mkdir(exist_ok=True)
    target = (cwd / name).relative_to(tmp_path)
    (tmp_path / target).write_bytes(b"")
    config = pyfltr.config.config.create_default_config()
    config.values[command] = True
    config.values["ruff-format-by-check"] = True
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config,
        cache_store=None,
        cache_run_id=None,
        start_cwd=tmp_path,
        all_files=[target],
        subproject_files={cwd: [target]},
    )
    ctx = pyfltr.command.core_.ExecutionContext(
        base=base, subproject_cwd=cwd if nested else None, fix_stage=command == "textlint"
    )
    run = mocker.patch(
        "pyfltr.command.process.run_subprocess",
        side_effect=[subprocess.CompletedProcess([command], returncode=code, stdout="") for code in range(steps - 1, -1, -1)],
    )
    result = pyfltr.command.dispatcher.execute_command(command, _testconf.make_args(), ctx)
    assert [call.args[0][-1] for call in run.call_args_list] == [f"./{name}"] * steps
    assert result.target_files == [target]
