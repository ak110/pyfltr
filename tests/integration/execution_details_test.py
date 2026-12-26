import collections.abc
import json
import pathlib
import subprocess
import sys
import typing

import pytest

import pyfltr.cli.main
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


def _run_id(cwd: pathlib.Path, *args: str, returncode: int = 0) -> str:
    result = _cli(cwd, *args, "--output-format=jsonl", "--no-ui")
    assert result.returncode == returncode, (result.stdout, result.stderr)
    records = [json.loads(line) for line in result.stdout.splitlines()]
    return next(record["run_id"] for record in records if record["kind"] == "header")


def _helper(tmp_path: pathlib.Path, script_suffix: str = "") -> pathlib.Path:
    helper = tmp_path / "capture.py"
    helper.write_text(
        "import json, pathlib, sys\n"
        "with pathlib.Path('received.jsonl').open('a', encoding='utf-8') as stream:\n"
        "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n" + script_suffix,
        encoding="utf-8",
    )
    return helper


def _tool(name: str, helper: pathlib.Path, *args: str) -> str:
    return f"{name} = true\n{name}-path = {json.dumps(sys.executable)}\n{name}-args = {json.dumps([str(helper), *args])}\n"


def test_plan_and_archive_preserve_subproject_units_and_isolate_diagnostics(tmp_path: pathlib.Path) -> None:
    helper = _helper(tmp_path)
    secret = "synthetic-token-for-redaction"
    project = tmp_path / "project"
    app = project / "app"
    library = project / "lib"
    projects = [(app, "F"), (library, "E")]
    for sub, rule in projects:
        sub.mkdir(parents=True)
        (sub / "pyproject.toml").write_text(
            "[tool.pyfltr]\nrespect-gitignore = false\nruff-check-exclude = ['omitted.py']\n"
            + _tool("ruff-check", helper, f"--select={rule}", f"--token={secret}"),
            encoding="utf-8",
        )
        for name in ("selected.py", "omitted.py", "other.txt"):
            (sub / name).touch()
    (project / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nruff-check = true\nshellcheck = true\nmypy = false\npytest = true\n",
        encoding="utf-8",
    )
    store = pyfltr.state.archive.ArchiveStore()
    run_args = (
        "run",
        "--commands=ruff-check,shellcheck,mypy,pytest",
        "--no-fix",
        "--no-cache",
        "--disable=pytest",
        "--ruff-check-args=--preview",
        "app",
        "lib",
    )

    before = store.list_runs()
    plan = _json_cli(project, *run_args, "--plan")
    assert store.list_runs() == before
    assert not any((sub / "received.jsonl").exists() for sub, _ in projects)
    assert set(plan["tools"]) == {"ruff-check", "shellcheck"}
    assert plan["tools"]["shellcheck"][0]["outcome"] == "no_targets"
    expected = plan["tools"]["ruff-check"]
    assert [unit["selected_files"] for unit in expected] == [["app/selected.py"], ["lib/selected.py"]]
    assert [unit["settings"]["cwd"] for unit in expected] == [app.as_posix(), library.as_posix()]

    run_id = _run_id(project, *run_args)
    details = _json_cli(project, "show-run", run_id, "--execution-details")
    assert details["tools"]["shellcheck"]["units"][0]["outcome"] == "no_targets"
    actual = details["tools"]["ruff-check"]["units"]
    assert [unit["file_arguments"] for unit in actual] == [unit["file_arguments"] for unit in expected]
    assert all(unit["outcome"] == "executed" and unit["file_scope_confirmed"] for unit in actual)
    assert [unit["settings"] for unit in actual] == [unit["settings"] for unit in expected]
    for unit, (sub, rule) in zip(actual, projects, strict=True):
        assert f"--select={rule}" in unit["settings"]["arguments"]
        assert "--preview" in unit["settings"]["arguments"]
        assert "arguments" in unit["settings"]["redacted"]
        received = [json.loads(line) for line in (sub / "received.jsonl").read_text(encoding="utf-8").splitlines()]
        assert len(received) == 1
        assert received[0][-1] == "selected.py"
    assert actual[0]["settings"]["arguments"] != actual[1]["settings"]["arguments"]
    details_path = store.runs_dir / run_id / "execution-details" / "tool-ruff-check.json"
    assert secret not in details_path.read_text(encoding="utf-8")
    assert secret not in json.dumps(plan)
    assert secret not in json.dumps(details)

    (app / "pyproject.toml").write_text("[tool.pyfltr]\nruff-check = false\n", encoding="utf-8")
    assert _json_cli(project, "show-run", run_id, "--execution-details", "--output-format=jsonl") == details
    metadata = store.runs_dir / run_id / "tools" / "ruff-check" / "tool.json"
    stored = json.loads(metadata.read_text(encoding="utf-8"))
    stored["other_version"] = {"value": True}
    metadata.write_text(json.dumps(stored), encoding="utf-8")
    for fmt in ("json", "jsonl"):
        result = _cli(project, "show-run", run_id, "--commands=ruff-check", f"--output-format={fmt}")
        assert result.returncode == 0, result.stderr
        assert '"other_version"' in result.stdout
        assert '"selected_files"' not in result.stdout
        assert '"settings"' not in result.stdout


def test_ruff_check_and_aggregate_hooks_report_actual_arguments(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PRE_COMMIT", raising=False)
    helper = _helper(
        tmp_path,
        'if sys.argv[1] == "run" and not pathlib.Path("hook-ran").exists():\n'
        '    pathlib.Path("hook-ran").touch()\n'
        "    sys.exit(1)\n",
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "target.py").touch()
    (project / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    (project / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\n"
        + _tool("ruff-format", helper, "format")
        + f"ruff-format-check-args = [{json.dumps(str(helper))}, 'check']\n"
        + _tool("prek", helper, "run", "--files")
        + "prek-auto-skip = false\n"
        + "[tool.pyfltr.custom-commands.scan]\n"
        + f"path = {json.dumps(sys.executable)}\nargs = [{json.dumps(str(helper))}, 'scan']\n"
        + 'type = "linter"\ntargets = ["*.py"]\npass-filenames = false\n',
        encoding="utf-8",
    )
    args = ("run", "--commands=ruff-format,prek,scan", "--no-fix", "target.py")
    plan = _json_cli(project, *args, "--plan")
    assert not (project / "received.jsonl").exists()
    assert plan["tools"]["ruff-format"][0]["file_arguments"] == ["target.py"]
    assert plan["tools"]["prek"][0]["file_arguments"] == ["target.py"]
    assert plan["tools"]["scan"][0]["file_arguments"] == []
    run_id = _run_id(project, *args)
    tools = _json_cli(project, "show-run", run_id, "--execution-details")["tools"]
    (ruff_check,) = tools["ruff-format"]["units"]
    first_hooks, hooks = tools["prek"]["units"]
    (scan,) = tools["scan"]["units"]
    assert (ruff_check["stage"], hooks["stage"], scan["stage"]) == ("check", "hooks", "lint")
    assert all(unit["outcome"] == "executed" for unit in (ruff_check, hooks, scan))
    assert first_hooks["outcome"] == "failed"
    assert first_hooks["file_arguments"] == hooks["file_arguments"] == ["target.py"]
    assert not hooks["file_scope_confirmed"]
    assert scan["selected_files"] == ["target.py"]
    assert scan["file_arguments"] == []
    assert not scan["file_scope_confirmed"]
    received = [json.loads(line) for line in (project / "received.jsonl").read_text(encoding="utf-8").splitlines()]
    assert received == [
        ["check", "target.py"],
        ["format", "target.py"],
        ["run", "--files", "target.py"],
        ["run", "--files", "target.py"],
        ["scan"],
    ]

    (project / ".pre-commit-config.yaml").unlink()
    skipped_id = _run_id(project, "run", "--commands=prek", "target.py")
    (skipped,) = _json_cli(project, "show-run", skipped_id, "--execution-details")["tools"]["prek"]["units"]
    assert (skipped["outcome"], skipped["selected_files"], skipped["file_arguments"]) == ("not_started", ["target.py"], [])


def test_archived_execution_distinguishes_old_and_interrupted_run(tmp_path: pathlib.Path) -> None:
    store = pyfltr.state.archive.ArchiveStore()
    run_id = store.start_run(commands=["ruff-check"])
    store.record_interruption(run_id, "keyboard_interrupt", finished_at="2026-11-29T01:00:00+00:00")
    store.release_run(run_id)
    details = _json_cli(tmp_path, "show-run", run_id, "--execution-details")
    assert details["status"] == "interrupted"
    assert details["tools"]["ruff-check"] == {"command": "ruff-check", "status": "unavailable", "units": None}


def test_tool_resolution_is_not_attempted_by_plan(tmp_path: pathlib.Path) -> None:
    (tmp_path / "target.py").touch()
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pyfltr]\nruff-check = true\nrespect-gitignore = false\nruff-check-path = "missing-linter-path"\n',
        encoding="utf-8",
    )
    args = ("fast", "--commands=ruff-check", "--no-fix", "target.py")
    plan = _json_cli(tmp_path, *args, "--plan")
    assert plan["tools"]["ruff-check"][0]["selected_files"] == ["target.py"]
    assert not pyfltr.state.archive.ArchiveStore().list_runs()
    run_id = _run_id(tmp_path, *args, returncode=1)
    (unit,) = _json_cli(tmp_path, "show-run", run_id, "--execution-details")["tools"]["ruff-check"]["units"]
    assert unit["outcome"] in {"not_started", "resolution_failed"}
    assert unit["file_arguments"] == []
    assert not unit["file_scope_confirmed"]


def test_cached_static_check_is_saved_without_changing_diagnostics(
    tmp_path: pathlib.Path,
    cacheable_textlint: collections.abc.Callable[[pathlib.Path], str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    helper = _helper(tmp_path)
    (tmp_path / "target.md").write_text("value\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\ncache = true\n" + cacheable_textlint(helper), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    def run() -> str:
        assert pyfltr.cli.main.run(["run", "--commands=textlint", "--no-fix", "--output-format=jsonl", "target.md"]) == 0
        records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
        return next(record["run_id"] for record in records if record["kind"] == "header")

    first_id = run()
    second_id = run()
    (first,) = _json_cli(tmp_path, "show-run", first_id, "--execution-details")["tools"]["textlint"]["units"]
    (second,) = _json_cli(tmp_path, "show-run", second_id, "--execution-details")["tools"]["textlint"]["units"]
    assert first["outcome"] == "executed"
    assert second["outcome"] == "cached"
    assert second["selected_files"] == first["selected_files"]
    assert second["settings"] == first["settings"]
    assert second["file_arguments"] == []
    assert not second["file_scope_confirmed"]
    assert len((tmp_path / "received.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    store = pyfltr.state.archive.ArchiveStore()
    assert store.list_tools(first_id) == ["textlint"]
    assert not store.list_tools(second_id)


def test_custom_timeout_only_limits_selected_command(tmp_path: pathlib.Path) -> None:
    (tmp_path / "target.py").touch()
    command = f'type = "linter"\npath = {json.dumps(sys.executable)}\nargs = ["-c", "import time; time.sleep(2)"]\n'
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\ncommand-timeout = 7\n"
        f"[tool.pyfltr.custom-commands.short]\n{command}timeout = 1\n"
        f"[tool.pyfltr.custom-commands.other]\n{command}",
        encoding="utf-8",
    )
    run_id = _run_id(tmp_path, "run", "--commands=short,other", "target.py", returncode=1)
    tools = _json_cli(tmp_path, "show-run", run_id, "--execution-details")["tools"]
    assert tools["short"]["units"][0]["outcome"] == "timed_out"
    assert tools["other"]["units"][0]["outcome"] == "executed"


def test_timed_out_static_check_does_not_confirm_file_scope(tmp_path: pathlib.Path) -> None:
    helper = tmp_path / "wait.py"
    helper.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    (tmp_path / "target.py").touch()
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\ncommand-timeout = 2\n" + _tool("ruff-check", helper),
        encoding="utf-8",
    )
    run_id = _run_id(tmp_path, "ci", "--commands=ruff-check", "target.py", returncode=1)
    (unit,) = _json_cli(tmp_path, "show-run", run_id, "--execution-details")["tools"]["ruff-check"]["units"]
    assert unit["outcome"] == "timed_out"
    assert unit["file_arguments"] == ["target.py"]
    assert not unit["file_scope_confirmed"]


def test_fail_fast_archives_lint_fallback_but_not_fix_stage(tmp_path: pathlib.Path) -> None:
    helper = _helper(tmp_path, 'if "--fix" in sys.argv[1:]:\n    sys.exit(1)\n')
    (tmp_path / "target.md").touch()
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\n" + _tool("textlint", helper), encoding="utf-8"
    )
    run_id = _run_id(tmp_path, "run", "--commands=textlint", "--fail-fast", "--no-cache", "target.md", returncode=1)
    payload = _json_cli(tmp_path, "show-run", run_id, "--execution-details")
    (fallback,) = payload["tools"]["textlint"]["units"]
    assert fallback["stage"] == "fix_fallback_lint"
    assert fallback["outcome"] == "executed"
    assert fallback["file_arguments"] == ["target.md"]
    received = [json.loads(line) for line in (tmp_path / "received.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(received) == 2
    assert "--fix" in received[0] and "--fix" not in received[1]


def test_taplo_validation_but_not_formatter_diff_is_in_static_details(tmp_path: pathlib.Path) -> None:
    helper = _helper(tmp_path)
    (tmp_path / "target.toml").touch()
    (tmp_path / "target.sh").touch()
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\n" + _tool("taplo", helper) + _tool("shfmt", helper),
        encoding="utf-8",
    )
    args = ("run", "--commands=shfmt,taplo", "target.toml", "target.sh")
    plan = _json_cli(tmp_path, *args, "--plan")
    assert set(plan["tools"]) == {"taplo"}
    (planned,) = plan["tools"]["taplo"]
    assert planned["stage"] == "check"
    assert planned["file_arguments"] == ["target.toml"]

    run_id = _run_id(tmp_path, *args)
    tools = _json_cli(tmp_path, "show-run", run_id, "--execution-details")["tools"]
    (actual,) = tools["taplo"]["units"]
    assert actual["settings"] == planned["settings"]
    assert actual["outcome"] == "executed"
    assert actual["file_arguments"] == ["target.toml"]
    assert tools["shfmt"]["units"] is None
    received = [json.loads(line) for line in (tmp_path / "received.jsonl").read_text(encoding="utf-8").splitlines()]
    assert received == [["-l", "target.sh"], ["check", "target.toml"], ["format", "target.toml"]]


@pytest.mark.parametrize("launched", [False, True])
def test_lychee_exit_127_distinguishes_not_started_from_failed(tmp_path: pathlib.Path, launched: bool) -> None:
    (tmp_path / "target.md").touch()
    helper = _helper(tmp_path, "sys.exit(127)\n")
    config = _tool("lychee", helper) if launched else 'lychee = true\nlychee-path = "missing-lychee-executable"\n'
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nlychee-max-concurrency = 0\n" + config, encoding="utf-8"
    )

    run_id = _run_id(tmp_path, "run", "--commands=lychee", "target.md", returncode=1)
    (unit,) = _json_cli(tmp_path, "show-run", run_id, "--execution-details")["tools"]["lychee"]["units"]
    assert unit["outcome"] == ("failed" if launched else "not_started")
    assert unit["selected_files"] == ["target.md"]
    assert unit["file_arguments"] == (["target.md"] if launched else [])
    assert not unit["file_scope_confirmed"]
    assert (tmp_path / "received.jsonl").exists() is launched


def test_builtin_automatic_arguments_are_comparable_without_exposing_arbitrary_args(tmp_path: pathlib.Path) -> None:
    (tmp_path / "target.py").touch()
    (tmp_path / "target.md").touch()
    config = tmp_path / "pyproject.toml"
    base = "[tool.pyfltr]\nrespect-gitignore = false\nmypy = true\npylint = true\nlychee = true\n"
    args = ("run", "--commands=mypy,pylint,lychee", "target.py", "target.md", "--plan")
    config.write_text(base + "lychee-max-concurrency = 4\n", encoding="utf-8")
    first = _json_cli(tmp_path, *args)["tools"]
    config.write_text(base + "lychee-max-concurrency = 8\n", encoding="utf-8")
    second = _json_cli(tmp_path, *args)["tools"]
    for tools, concurrency in [(first, 4), (second, 8)]:
        for tool, expected in [
            ("mypy", "--enable-error-code=unused-awaitable"),
            ("pylint", "--load-plugins=pylint_pydantic"),
            ("lychee", f"--max-concurrency={concurrency}"),
        ]:
            (unit,) = tools[tool]
            assert expected in unit["settings"]["arguments"]
            assert not unit["settings"]["redacted"]
    assert first["lychee"][0]["settings"] != second["lychee"][0]["settings"]

    helper = _helper(tmp_path)
    config.write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nlychee-max-concurrency = 8\n"
        + _tool("lychee", helper, "--max-concurrency=8", "--token=synthetic-unapproved-value"),
        encoding="utf-8",
    )
    plan = _json_cli(tmp_path, "run", "--commands=lychee", "target.md", "--plan")
    run_id = _run_id(tmp_path, "run", "--commands=lychee", "target.md")
    archived = _json_cli(tmp_path, "show-run", run_id, "--execution-details")
    (expected,) = plan["tools"]["lychee"]
    (actual,) = archived["tools"]["lychee"]["units"]
    assert actual["settings"] == expected["settings"]
    assert "--max-concurrency=8" in actual["settings"]["arguments"]
    assert set(actual["settings"]["redacted"]) == {"arguments", "executable"}
    assert "synthetic-unapproved-value" not in json.dumps(archived)


def test_ty_archive_distinguishes_standard_invocation_and_supported_options(tmp_path, mocker) -> None:
    (tmp_path / "uv.lock").touch()
    (tmp_path / "chosen.py").touch()
    (tmp_path / "not-chosen.py").touch()
    (tmp_path / "lookup").mkdir()
    config = tmp_path / "pyproject.toml"
    config.write_text("[tool.pyfltr]\nrespect-gitignore = false\nty = true\n", encoding="utf-8")

    def tool(commandline, *_args, **kwargs):
        if kwargs["on_subprocess_start"] is not None:
            kwargs["on_subprocess_start"]()
        if kwargs["on_subprocess_end"] is not None:
            kwargs["on_subprocess_end"]()
        return subprocess.CompletedProcess(commandline, returncode=0, stdout="")

    mocker.patch("pyfltr.command.process.run_subprocess", side_effect=tool)
    for additional, expected in (
        ("--extra-search-path lookup", True),
        ("--extra-search-path ..", False),
        ("--project synthetic-unknown-location", False),
    ):
        assert (
            pyfltr.cli.main.run(
                [
                    "run",
                    "--work-dir",
                    str(tmp_path),
                    "--commands=ty",
                    "--no-fix",
                    "--no-cache",
                    f"--ty-args={additional}",
                    str(tmp_path / "chosen.py"),
                ]
            )
            == 0
        )
        run_id = pyfltr.state.archive.ArchiveStore().list_runs(limit=1)[0].run_id
        details = _json_cli(tmp_path, "show-run", run_id, "--execution-details")
        (unit,) = details["tools"]["ty"]["units"]
        assert unit["outcome"] == "executed"
        assert unit["file_scope_confirmed"]
        assert unit["file_arguments"] == ["chosen.py"]
        assert unit["settings"]["ty"] == {"standard_invocation": True, "options_known": expected}
        assert "synthetic-unknown-location" not in json.dumps(details)

    config.write_text("[tool.pyfltr]\nrespect-gitignore = false\n" + _tool("ty", _helper(tmp_path)), encoding="utf-8")
    run_id = _run_id(tmp_path, "run", "--commands=ty", "--no-cache", "--no-fix", "chosen.py")
    (unit,) = _json_cli(tmp_path, "show-run", run_id, "--execution-details")["tools"]["ty"]["units"]
    assert unit["settings"]["ty"] == {"standard_invocation": False, "options_known": False}
