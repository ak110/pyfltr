import json
import pathlib
import shlex
import subprocess

import pytest

import pyfltr.cli.main
import pyfltr.cli.output_format
import pyfltr.command.only_failed
import pyfltr.command.runner
import pyfltr.output.logging_
import pyfltr.run_options
import pyfltr.state.archive
import pyfltr.state.only_failed
import pyfltr.warnings_


@pytest.mark.parametrize("name", ["check.docs", "lint:api"])
def test_only_failed_with_custom_command(tmp_path: pathlib.Path, mocker, name: str) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.pyfltr.custom-commands."{name}"]\ntype="linter"\npath="check"\ntargets=["*.txt"]\n', encoding="utf-8"
    )
    (tmp_path / "a.txt").touch()
    proc = subprocess.CompletedProcess(["check"], returncode=1, stdout="failure")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)
    args = ["run", "--work-dir", str(tmp_path), f"--commands={name}", "--no-cache", "--no-gitignore"]
    assert pyfltr.cli.main.run(args) == 1
    mock_run.reset_mock()
    assert pyfltr.cli.main.run([*args, "--only-failed"]) == 1
    assert mock_run.call_count == 1


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("layout", ["same", "parallel", "nested", "separate-project"])
def test_only_failed_from_another_directory(tmp_path: pathlib.Path, mocker, layout: str, reverse: bool) -> None:
    root = tmp_path / "root"
    child = (tmp_path if layout == "parallel" else root) / "child"
    root.mkdir()
    child.mkdir()
    if layout != "separate-project":
        (root / ".git").mkdir()
    if layout in ("parallel", "nested"):
        (child / ".git").write_text("gitdir: ../.git/worktrees/child\n", encoding="utf-8")
    for cwd in (root, child):
        (cwd / "pyproject.toml").write_text(
            '[tool.pyfltr]\nmypy=true\nmypy-runner="direct"\nmypy-subproject-aware=false\n', encoding="utf-8"
        )
        (cwd / "bad.py").touch()
        (cwd / "good.py").touch()
    source, destination = (child, root) if reverse else (root, child)
    source_file = "child/bad.py" if layout == "same" and not reverse else "bad.py"
    expected = "child/bad.py" if layout == "same" and reverse else "bad.py"
    proc = subprocess.CompletedProcess(["mypy"], returncode=1, stdout=f"{source_file}:1: error: bad  [assignment]\n")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)
    args = ["run", "--commands=mypy", "--no-cache", "--no-gitignore", "--output-format=jsonl"]
    assert pyfltr.cli.main.run([*args, "--work-dir", str(source), str(source / source_file)]) == 1
    run_id = pyfltr.state.archive.ArchiveStore().list_runs()[0].run_id

    def retry() -> None:
        mock_run.reset_mock()
        assert pyfltr.cli.main.run([*args, "--work-dir", str(destination), "--only-failed", "--from-run", run_id]) == 1
        files = [pathlib.Path(arg).as_posix() for arg in mock_run.call_args.args[0] if arg.endswith(".py")]
        assert files == [expected]

    retry()
    if reverse and layout in ("nested", "separate-project"):
        child.rename(tmp_path / "moved")
        retry()


def test_only_failed_early_exit_emits_jsonl_summary_with_reason(
    _only_failed_cache: pathlib.Path,
    _isolated_target: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    returncode = pyfltr.cli.main.run(
        [
            "run",
            "--only-failed",
            "--output-format=jsonl",
            "--work-dir",
            str(_isolated_target),
            str(_isolated_target / "sample.py"),
        ]
    )

    assert returncode == 0
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    kinds = [record["kind"] for record in records]
    assert kinds[0] == "header"
    assert kinds[-1] == "summary"
    only_failed_warnings = [r for r in records if r["kind"] == "warning" and r["source"] == "only-failed"]
    assert len(only_failed_warnings) == 1
    assert "直前の run が無い" in only_failed_warnings[0]["msg"]
    assert "--only-failed を外して" in only_failed_warnings[0]["hint"]
    assert records[-1]["exit"] == 0
    assert records[-1]["warnings"] == kinds.count("warning")


@pytest.mark.parametrize(
    ("target", "entity"),
    [
        ("sub/../a.py", "proj/a.py"),
        ("../outside/out.py", "outside/out.py"),
    ],
)
def test_retry_command_and_only_failed_keep_target_written_with_dot_dot(
    tmp_path: pathlib.Path,
    mocker,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    target: str,
    entity: str,
) -> None:
    work_dir = tmp_path / "proj"
    (work_dir / "sub").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    (work_dir / "pyproject.toml").write_text('[tool.pyfltr]\nmypy = true\nmypy-runner = "direct"\n', encoding="utf-8")
    (tmp_path / entity).write_text("x = 1\n", encoding="utf-8")
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(cache_root))
    monkeypatch.chdir(work_dir)

    def fake_run(commandline, *args, **kwargs):
        del args, kwargs
        files = [arg for arg in commandline if str(arg).endswith(".py")]
        stdout = "".join(f"{file}:1: error: 型が違う  [assignment]\n" for file in files)
        return subprocess.CompletedProcess(commandline, returncode=1 if files else 0, stdout=stdout)

    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", side_effect=fake_run)
    base_args = ["run", "--work-dir", str(work_dir), "--commands=mypy", "--no-cache", "--no-gitignore", "--output-format=jsonl"]
    assert pyfltr.cli.main.run([*base_args, target]) == 1

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    command = next(record for record in records if record["kind"] == "command")
    assert shlex.split(command["retry_command"])[-1] == str((tmp_path / entity).resolve())

    mock_run.reset_mock()
    assert pyfltr.cli.main.run([*base_args, "--only-failed", target]) == 1
    assert not [w for w in pyfltr.warnings_.collected_warnings() if w["source"] == "only-failed"]
    mypy_calls = [call for call in mock_run.call_args_list if "mypy" in " ".join(call.args[0])]
    assert len(mypy_calls) == 1


@pytest.mark.parametrize("unresolved", ["a", "b"])
def test_retry_includes_unresolved_subproject(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], unresolved: str
) -> None:
    monkeypatch.chdir(tmp_path)
    for root in (tmp_path, tmp_path / "a", tmp_path / "b"):
        root.mkdir(exist_ok=True)
        (root / "pyproject.toml").write_text(
            '[tool.pyfltr]\nrespect-gitignore=false\nruff-check=true\nruff-check-runner="direct"\n', encoding="utf-8"
        )
    paths = [tmp_path / name / "bad.py" for name in ("a", "b")]
    for path in paths:
        path.write_text("print(bad)\n", encoding="utf-8")
    original = pyfltr.command.runner.build_commandline

    def resolve(*args, **kwargs):
        if kwargs["cwd"] == tmp_path / unresolved:
            raise FileNotFoundError("ruff")
        return original(*args, **kwargs)

    args = ["run", "--commands=ruff-check", "--no-fix", "--no-cache", "--output-format=jsonl", "--no-quiet"]
    with monkeypatch.context() as patch:
        patch.setattr(pyfltr.command.runner, "build_commandline", resolve)
        assert pyfltr.cli.main.run([*args, *map(str, paths)]) == 1
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records[-1]["completion"] == "incomplete"
    assert any("all original targets" in item for item in records[-1]["guidance"])
    retry = next(r["retry_command"] for r in records if r["kind"] == "command")
    for path in paths:
        assert str(path) in retry
        if path.parent.name != unresolved:
            path.write_text("print(1)\n", encoding="utf-8")
    assert pyfltr.cli.main.run([*args, "--only-failed"]) == 1
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records[-1]["completion"] == "completed"
    assert any(r["kind"] == "diagnostic" and r["file"].endswith(f"{unresolved}/bad.py") for r in records)
