import json
import pathlib
import subprocess
import sys
import typing

import pyfltr.state.archive


def _cli(cwd: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyfltr", *args],
        cwd=cwd,
        encoding="utf-8",
        errors="backslashreplace",
        capture_output=True,
        check=False,
        timeout=40,
    )


def _json_cli(cwd: pathlib.Path, *args: str) -> dict[str, typing.Any]:
    result = _cli(cwd, *args)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_plan_reports_static_check_tools_and_subproject_targets_without_running(tmp_path: pathlib.Path) -> None:
    project = tmp_path / "project"
    app = project / "app"
    library = project / "lib"
    for sub in (app, library):
        sub.mkdir(parents=True)
        (sub / "pyproject.toml").write_text(
            "[tool.pyfltr]\nrespect-gitignore = false\nruff-check = true\nruff-check-exclude = ['omitted.py']\n",
            encoding="utf-8",
        )
        for name in ("selected.py", "omitted.py", "other.txt"):
            (sub / name).touch()
    (project / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nruff-check = true\nshellcheck = true\nmypy = false\npytest = true\n",
        encoding="utf-8",
    )
    store = pyfltr.state.archive.ArchiveStore()
    before = store.list_runs()

    plan = _json_cli(
        project,
        "run",
        "--commands=ruff-check,shellcheck,mypy,pytest",
        "--no-fix",
        "--no-cache",
        "--disable=pytest",
        "--plan",
        "app",
        "lib",
    )

    assert store.list_runs() == before
    assert plan["kind"] == "static_check_plan"
    assert set(plan["tools"]) == {"ruff-check", "shellcheck"}
    assert plan["tools"]["shellcheck"][0]["outcome"] == "no_targets"
    expected = plan["tools"]["ruff-check"]
    assert [unit["outcome"] for unit in expected] == ["planned", "planned"]
    assert [unit["stage"] for unit in expected] == ["lint", "lint"]
    assert [unit["selected_files"] for unit in expected] == [["app/selected.py"], ["lib/selected.py"]]
    assert [unit["cwd"] for unit in expected] == [app.as_posix(), library.as_posix()]


def test_plan_includes_ruff_check_and_taplo_check_stages(tmp_path: pathlib.Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "target.py").touch()
    (project / "config.toml").write_text("a = 1\n", encoding="utf-8")
    (project / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nruff-format = true\ntaplo = true\n",
        encoding="utf-8",
    )

    plan = _json_cli(project, "run", "--commands=ruff-format,taplo", "--plan", "target.py", "config.toml")

    assert set(plan["tools"]) == {"ruff-format", "taplo"}
    assert plan["tools"]["ruff-format"][0]["stage"] == "check"
    assert plan["tools"]["ruff-format"][0]["outcome"] == "planned"
    assert plan["tools"]["taplo"][0]["stage"] == "check"
    assert plan["tools"]["taplo"][0]["outcome"] == "planned"
