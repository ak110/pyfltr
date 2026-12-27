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


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    "command,suffix,fix_stage",
    [
        ("markdownlint", ".md", False),
        ("markdownlint", ".md", True),
        ("textlint", ".md", False),
        ("textlint", ".md", True),
        ("lychee", ".md", False),
        ("taplo", ".toml", False),
    ],
)
def test_glob_operands_name_the_file_itself(
    tmp_path: pathlib.Path, mocker, command: str, suffix: str, fix_stage: bool, nested: bool
) -> None:
    names = [f"{stem}{suffix}" for stem in ("!x", "#x", "(app)/page", "[id]/page", "a{b,c}", "e(f)", "plain")]
    cwd = tmp_path / "sub(1)" if nested else tmp_path
    targets = []
    for name in names:
        (cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (cwd / name).write_bytes(b"")
        targets.append((cwd / name).relative_to(tmp_path))
    config = pyfltr.config.config.create_default_config()
    config.values[command] = True
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config,
        cache_store=None,
        cache_run_id=None,
        start_cwd=tmp_path,
        all_files=targets,
        subproject_files={cwd: targets},
    )
    ctx = pyfltr.command.core_.ExecutionContext(base=base, subproject_cwd=cwd if nested else None, fix_stage=fix_stage)
    run = mocker.patch(
        "pyfltr.command.process.run_subprocess",
        return_value=subprocess.CompletedProcess([command], returncode=0, stdout=""),
    )

    result = pyfltr.command.dispatcher.execute_command(command, _testconf.make_args(), ctx)

    expected = [
        "./!x",
        "./#x",
        "[(]app)/page",
        "[[]id]/page",
        "a[z-${]b,c}" if command == "textlint" else "a[{]b,c}",
        "e[(]f)",
        "plain",
    ]
    assert run.call_count > 0
    for call in run.call_args_list:
        assert call.args[0][-len(names) :] == [f"{stem}{suffix}" for stem in expected]
    assert result.target_files == targets
