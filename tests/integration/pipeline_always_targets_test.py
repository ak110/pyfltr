from __future__ import annotations

import collections.abc
import json
import pathlib
import subprocess

import pytest

import pyfltr.cli.main
import pyfltr.cli.mcp_run_tools
from tests.conftest import make_error_location as _make_error
from tests.conftest import seed_archive_run as _seed_run

ALWAYS_CONFIG = 'pytest = true\npytest-always-targets = ["*_invariant_test.py"]\n'


def _write_project(path: pathlib.Path, *, extra: str) -> None:
    (path / "pyproject.toml").write_text(f'[project]\nname = "proj"\n[tool.pyfltr]\n{extra}', encoding="utf-8")
    (path / "tests").mkdir()
    (path / "tests" / "repo_invariant_test.py").write_text("def test_invariant(): pass\n", encoding="utf-8")
    (path / "tests" / "selected_test.py").write_text("def test_selected(): pass\n", encoding="utf-8")
    (path / "tests" / "other_test.py").write_text("def test_other(): pass\n", encoding="utf-8")
    (path / "README.md").write_text("# doc\n", encoding="utf-8")


def _pytest_file_args(mock_run) -> list[list[str]]:
    result: list[list[str]] = []
    for call in mock_run.call_args_list:
        commandline = call.args[0] if call.args else []
        if commandline and "pytest" in " ".join(commandline):
            result.append(sorted(pathlib.PurePath(arg).name for arg in commandline if str(arg).endswith(".py")))
    return result


def _fail_invariant(commandline, *_args, **_kwargs):
    failed = any(str(arg).endswith("repo_invariant_test.py") for arg in commandline)
    output = "FAILED tests/repo_invariant_test.py::test_invariant\n" if failed else ""
    return subprocess.CompletedProcess(commandline, returncode=1 if failed else 0, stdout=output)


def _run(tmp_path: pathlib.Path, *argv: str) -> int:
    return pyfltr.cli.main.run([*argv, "--work-dir", str(tmp_path), "--no-archive", "--no-cache", "--no-gitignore"])


@pytest.mark.parametrize("subcommand", ["run", "run-for-agent", "ci"])
def test_run_adds_always_targets_and_reports_failure(tmp_path: pathlib.Path, mocker, subcommand: str) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG)
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", side_effect=_fail_invariant)

    rc = _run(tmp_path, subcommand, "--commands=pytest", str(tmp_path / "tests" / "selected_test.py"))

    assert rc == 1
    assert _pytest_file_args(mock_run) == [["repo_invariant_test.py", "selected_test.py"]]


@pytest.mark.asyncio
async def test_mcp_run_adds_always_targets_and_reports_failure(tmp_path: pathlib.Path, mocker) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG + "respect-gitignore = false\n")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", side_effect=_fail_invariant)

    result = await pyfltr.cli.mcp_run_tools.tool_run(
        paths=["tests/selected_test.py"], commands=["pytest"], work_dir=str(tmp_path)
    )

    assert result.exit_code == 1
    assert "pytest" in result.failed
    assert _pytest_file_args(mock_run) == [["repo_invariant_test.py", "selected_test.py"]]


def test_non_python_only_and_changed_since_reach_always_targets(
    tmp_path: pathlib.Path, mocker, commit_initial_snapshot: collections.abc.Callable[[], None]
) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG)
    commit_initial_snapshot()
    (tmp_path / "README.md").write_text("# changed\n", encoding="utf-8")
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "run", "--commands=pytest", str(tmp_path / "README.md"))
    _run(tmp_path, "run", "--commands=pytest", "--changed-since=HEAD")

    assert _pytest_file_args(mock_run) == [["repo_invariant_test.py"], ["repo_invariant_test.py"]]


def test_explicit_always_target_is_passed_once(tmp_path: pathlib.Path, mocker) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG)
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "run", "--commands=pytest", str(tmp_path / "tests" / "repo_invariant_test.py"))

    assert _pytest_file_args(mock_run) == [["repo_invariant_test.py"]]


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        pytest.param("pytest = true\n", [["selected_test.py"]], id="unset"),
        pytest.param(ALWAYS_CONFIG + 'pytest-exclude = ["*_invariant_test.py"]\n', [["selected_test.py"]], id="excluded"),
        pytest.param('pytest = false\npytest-always-targets = ["*_invariant_test.py"]\n', [], id="pytest-disabled"),
    ],
)
def test_boundaries_keep_existing_selection(tmp_path: pathlib.Path, mocker, extra: str, expected: list[list[str]]) -> None:
    _write_project(tmp_path, extra=extra)
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "run", str(tmp_path / "tests" / "selected_test.py"))

    assert _pytest_file_args(mock_run) == expected


def test_fast_merges_fast_targets_and_always_targets(tmp_path: pathlib.Path, mocker) -> None:
    _write_project(
        tmp_path,
        extra='pytest = true\npytest-fast-targets = ["selected_test.py"]\npytest-always-targets = ["*_invariant_test.py"]\n',
    )
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "fast", str(tmp_path / "README.md"))

    assert _pytest_file_args(mock_run) == [["repo_invariant_test.py", "selected_test.py"]]


def test_fast_does_not_add_pytest_by_always_targets_only(tmp_path: pathlib.Path, mocker) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG)
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "fast", str(tmp_path / "README.md"))

    assert not _pytest_file_args(mock_run)


@pytest.mark.parametrize(
    ("extra_args", "expected"),
    [
        pytest.param([], [["repo_invariant_test.py"]], id="default"),
        pytest.param(["--no-always-targets"], [], id="no-always-targets"),
    ],
)
def test_only_failed_limits_candidates_to_failed_always_target(
    tmp_path: pathlib.Path, mocker, monkeypatch: pytest.MonkeyPatch, extra_args: list[str], expected: list[list[str]]
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    _write_project(project, extra=ALWAYS_CONFIG)
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(cache_root))
    _seed_run(
        cache_root,
        commands=["pytest"],
        exit_code=1,
        tool_results=[("pytest", 1, "", [_make_error("pytest", "tests/repo_invariant_test.py", 1, "failed")])],
        cwd=project,
    )
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    pyfltr.cli.main.run(
        [
            "run",
            "--commands=pytest",
            "--only-failed",
            *extra_args,
            "--work-dir",
            str(project),
            "--no-cache",
            "--no-gitignore",
            str(project / "tests" / "selected_test.py"),
        ]
    )

    assert _pytest_file_args(mock_run) == expected


def test_monorepo_reaches_each_subproject_always_targets(tmp_path: pathlib.Path, mocker) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "root"\n[tool.pyfltr]\n', encoding="utf-8")
    for name, globs in [("pkg_a", '["*_invariant_test.py"]'), ("pkg_b", '"check_*.py"'), ("pkg_c", None)]:
        sub = tmp_path / name
        sub.mkdir()
        extra = f"pytest-always-targets = {globs}\n" if globs else ""
        (sub / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\n[tool.pyfltr]\npytest = true\n{extra}', encoding="utf-8"
        )
    (tmp_path / "pkg_a" / "repo_invariant_test.py").write_text("def test_a(): pass\n", encoding="utf-8")
    (tmp_path / "pkg_a" / "other_test.py").write_text("def test_o(): pass\n", encoding="utf-8")
    (tmp_path / "pkg_b" / "check_layout.py").write_text("def test_b(): pass\n", encoding="utf-8")
    (tmp_path / "pkg_b" / "b_test.py").write_text("def test_b2(): pass\n", encoding="utf-8")
    (tmp_path / "pkg_c" / "c_test.py").write_text("def test_c(): pass\n", encoding="utf-8")
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "run", "--commands=pytest", str(tmp_path / "pkg_b" / "b_test.py"))

    files_by_cwd: dict[pathlib.Path, list[str]] = {}
    for call in mock_run.call_args_list:
        commandline = call.args[0] if call.args else []
        if commandline and "pytest" in " ".join(commandline):
            cwd = pathlib.Path(call.kwargs["cwd"]).resolve()
            files_by_cwd[cwd] = sorted(pathlib.PurePath(arg).name for arg in commandline if str(arg).endswith(".py"))
    assert files_by_cwd == {
        (tmp_path / "pkg_a").resolve(): ["repo_invariant_test.py"],
        (tmp_path / "pkg_b").resolve(): ["b_test.py", "check_layout.py"],
    }


@pytest.mark.parametrize("subcommand", ["run", "ci"])
def test_no_always_targets_drops_only_always_targets(tmp_path: pathlib.Path, mocker, subcommand: str) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG)
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)
    target = str(tmp_path / "tests" / "selected_test.py")

    _run(tmp_path, subcommand, "--commands=pytest", target)
    _run(tmp_path, subcommand, "--commands=pytest", "--no-always-targets", target)

    assert _pytest_file_args(mock_run) == [["repo_invariant_test.py", "selected_test.py"], ["selected_test.py"]]


def test_no_always_targets_skips_pytest_when_only_always_targets_match(tmp_path: pathlib.Path, mocker) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG)
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "run", "--commands=pytest", "--no-always-targets", str(tmp_path / "README.md"))

    assert not _pytest_file_args(mock_run)


def test_fast_no_always_targets_keeps_fast_targets(tmp_path: pathlib.Path, mocker) -> None:
    _write_project(
        tmp_path,
        extra='pytest = true\npytest-fast-targets = ["selected_test.py"]\npytest-always-targets = ["*_invariant_test.py"]\n',
    )
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    _run(tmp_path, "fast", "--no-always-targets", str(tmp_path / "README.md"))

    assert _pytest_file_args(mock_run) == [["selected_test.py"]]


@pytest.mark.asyncio
async def test_mcp_run_no_always_targets(tmp_path: pathlib.Path, mocker) -> None:
    _write_project(tmp_path, extra=ALWAYS_CONFIG + "respect-gitignore = false\n")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", side_effect=_fail_invariant)

    result = await pyfltr.cli.mcp_run_tools.tool_run(
        paths=["tests/selected_test.py"], commands=["pytest"], work_dir=str(tmp_path), no_always_targets=True
    )

    assert result.exit_code == 0
    assert _pytest_file_args(mock_run) == [["selected_test.py"]]


def _archived_input(cache_root: pathlib.Path) -> dict[str, object]:
    metas = list(cache_root.rglob("meta.json"))
    assert len(metas) == 1
    meta = json.loads(metas[0].read_text(encoding="utf-8"))
    assert "argv" not in meta
    return meta["verification_input"]


@pytest.mark.parametrize(
    ("options", "supplied", "known"),
    [
        ([], False, True),
        (["--ty-args=--python-version 3.12"], True, True),
        (["--ty-args="], True, True),
        (["--pytest-args=--maxfail=1"], False, True),
        (["--ty-args=synthetic-ty-marker"], True, False),
        (["--no-exclude"], False, False),
    ],
)
def test_show_run_distinguishes_non_pytest_options(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker,
    options: list[str],
    supplied: bool,
    known: bool,
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    _write_project(project, extra="pytest = true\npytest-args = ['-q']\nty-args = ['--quiet']\n")
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(cache_root))
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    assert pyfltr.cli.main.run(["run", "--commands=pytest", "--work-dir", str(project), "--no-cache", *options]) == 0
    capsys.readouterr()
    assert pyfltr.cli.main.run(["show-run", "latest", "--output-format=json"]) == 0

    overview = json.loads(capsys.readouterr().out)
    record = overview["meta"]["verification_input"]
    assert record == _archived_input(cache_root)
    assert record["non_pytest_tool_options_supplied"] is supplied
    assert record["additional_options_known"] is known
    assert "ty" not in overview["meta"]["commands"]
    (meta_path,) = cache_root.rglob("meta.json")
    (tool_path,) = cache_root.rglob("tool.json")
    for path in (meta_path, tool_path):
        assert "synthetic-ty-marker" not in path.read_text(encoding="utf-8")
    assert "synthetic-ty-marker" not in json.dumps(overview)


def test_cli_no_always_targets_is_recorded_in_archive_input(
    tmp_path: pathlib.Path, mocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    _write_project(project, extra=ALWAYS_CONFIG)
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(cache_root))
    monkeypatch.setattr(
        "sys.argv",
        [
            "pyfltr",
            "run",
            "--commands=pytest",
            "--no-always-targets",
            "--work-dir",
            str(project),
            "--no-cache",
            "--pytest-args=-k synthetic-unused-marker",
        ],
    )
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    assert pyfltr.cli.main.run() == 0
    assert _archived_input(cache_root)["always_targets"] is False
    for path in (*cache_root.rglob("meta.json"), *cache_root.rglob("tool.json")):
        assert "synthetic-unused-marker" not in path.read_text(encoding="utf-8")
    assert _archived_input(cache_root)["additional_options_known"] is False


@pytest.mark.asyncio
async def test_mcp_no_always_targets_is_recorded_in_archive_input(
    tmp_path: pathlib.Path, mocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    _write_project(project, extra=ALWAYS_CONFIG + "respect-gitignore = false\n")
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(cache_root))
    proc = subprocess.CompletedProcess(["pytest"], returncode=0, stdout="")
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    result = await pyfltr.cli.mcp_run_tools.tool_run(
        paths=["tests/selected_test.py"],
        commands=["pytest"],
        work_dir=str(project),
        no_always_targets=True,
        exclude_fence_under=["synthetic-mcp-input-marker"],
    )
    assert result.exit_code == 0

    assert _archived_input(cache_root)["always_targets"] is False
    assert _archived_input(cache_root)["targets"] == ["tests/selected_test.py"]
    assert _archived_input(cache_root)["additional_options_known"] is False
    for path in (*cache_root.rglob("meta.json"), *cache_root.rglob("tool.json")):
        assert "synthetic-mcp-input-marker" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("args", "targets", "launched", "returncode", "known"),
    [
        ("", [], True, 0, True),
        ("--basetemp=.verify-fixtures -n 2 --maxfail=10", ["tests/selected_test.py"], True, 0, True),
        ("-n 3 --maxfail=1", [], True, 0, True),
        ("-k synthetic-filter", ["tests/selected_test.py"], True, 0, False),
        ("", ["tests/selected_test.py"], True, 1, True),
        ("", ["tests/selected_test.py"], False, 127, True),
    ],
)
def test_pytest_archive_separates_full_inputs_from_actual_executions(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker,
    args: str,
    targets: list[str],
    launched: bool,
    returncode: int,
    known: bool,
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (project / "uv.lock").touch()
    _write_project(project, extra="pytest = true\nrespect-gitignore = false\n")
    cache_root = tmp_path / "cache"
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(cache_root))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)

    def tool(commandline, *_args, **kwargs):
        assert commandline[:4] == ["uv", "run", "--frozen", "pytest"]
        if launched:
            kwargs["on_subprocess_start"]()
            kwargs["on_subprocess_end"]()
        return subprocess.CompletedProcess(commandline, returncode=returncode, stdout="")

    mocker.patch("pyfltr.command.process.run_subprocess", side_effect=tool)
    assert pyfltr.cli.main.run(
        [
            "run",
            "--commands=pytest",
            "--no-cache",
            "--work-dir",
            str(project),
            f"--pytest-args={args}",
            *(str(project / target) for target in targets),
        ]
    ) == bool(returncode)

    recorded_input = _archived_input(cache_root)
    assert recorded_input["targets"] == targets
    assert recorded_input["additional_options_known"] is known
    (tool_path,) = cache_root.rglob("tool.json")
    raw = json.loads(tool_path.read_text(encoding="utf-8"))
    assert raw["returncode"] == returncode
    if not launched:
        assert "pytest_executions" not in raw
        return
    (execution,) = raw["pytest_executions"]
    assert execution["started_at"] <= execution["finished_at"]
    assert execution["options"]["known"] is known
    assert execution["file_scope_confirmed"] is (known and returncode == 0)
    assert set(execution["files"]) == set(
        targets or ["tests/selected_test.py", "tests/other_test.py", "tests/repo_invariant_test.py"]
    )
    if "--basetemp" in args:
        assert execution["options"]["basetemp"] == str(project / ".verify-fixtures")
        assert execution["options"]["workers"] == 2
        assert execution["options"]["maxfail"] == 10
    if "-n 3" in args:
        assert execution["options"]["workers"] == 3
        assert execution["options"]["maxfail"] == 1
