import json
import logging
import pathlib
import types
import unittest.mock

import pytest

import pyfltr.cli.main
import pyfltr.cli.output_format
import pyfltr.cli.pipeline
import pyfltr.command.dispatcher
import pyfltr.command.process
import pyfltr.config.config
import pyfltr.output.heartbeat
import pyfltr.output.ui
import pyfltr.run_options
import pyfltr.state.archive
from tests import conftest as _testconf


def test_interrupted_pytest_selection_is_skipped(tmp_path: pathlib.Path, mocker) -> None:
    config = pyfltr.config.config.create_default_config()
    config.values.update({"pytest": True, "pytest-impact-selection": True, "respect-gitignore": False})
    for name in ("first_test.py", "README.md"):
        (tmp_path / name).touch()
    base = _testconf.make_execution_context(config, [], start_cwd=tmp_path).base
    base.pytest_base = _testconf.make_execution_context(config, [pathlib.Path("README.md")], start_cwd=tmp_path).base
    mocker.patch("shutil.which", return_value=str(tmp_path / "pytest"))
    launch = mocker.patch("pyfltr.executable.launch_arguments", side_effect=AssertionError("unexpected launch"))
    args = pyfltr.run_options.RunOptions(changed_since="HEAD")

    dispatch = pyfltr.command.dispatcher.execute_command

    def execute(*args, **kwargs):
        pyfltr.command.process.terminate_active_processes()
        return dispatch(*args, **kwargs)

    mocker.patch("pyfltr.command.dispatcher.execute_command", side_effect=execute)
    results = pyfltr.cli.pipeline.run_commands_with_cli(["pytest"], args, base, per_command_log=False)
    assert results[0].execution_interrupted
    launch.assert_not_called()


def test_run_reports_subproject_toml_error(tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nsubproject-use-gitignore = false\n", encoding="utf-8"
    )
    child = tmp_path / "child"
    child.mkdir()
    invalid = child / "pyproject.toml"
    invalid.write_text("[tool.pyfltr\n", encoding="utf-8")
    target = child / "sample.py"
    target.write_text("value = 1\n", encoding="utf-8")
    with caplog.at_level(logging.ERROR):
        code = pyfltr.cli.main.run(["run", str(target), "--work-dir", str(tmp_path), "--commands=mypy", "--no-cache"])
    assert code == 1
    assert str(invalid) in caplog.text
    assert "該当位置をTOMLの構文に直し" in caplog.text
    assert "Traceback" not in caplog.text


def _make_args(tmp_path: pathlib.Path, *, commands: list[str] | None) -> pyfltr.run_options.RunOptions:
    target = tmp_path / "sample.md"
    target.write_text("# Title\n", encoding="utf-8")
    return pyfltr.run_options.RunOptions.from_values(
        {
            "output_format": "jsonl",
            "output_file": None,
            "format_source": None,
            "stream": False,
            "no_clear": True,
            "no_ui": True,
            "ui": False,
            "targets": [target],
            "commands": commands,
            "exit_zero_even_if_formatted": True,
            "include_fix_stage": False,
            "fail_fast": False,
            "jobs": None,
            "no_exclude": False,
            "no_gitignore": True,
            "allow_external_paths": False,
            "human_readable": False,
            "shuffle": False,
            "verbose": False,
            "ci": False,
            "only_failed": False,
            "from_run": None,
            "changed_since": None,
            "no_archive": True,
            "no_cache": True,
            "subcommand": "run",
        }
    )


@pytest.mark.parametrize(
    ("output_format", "is_terminal", "no_clear", "agent_indicator", "expected_calls"),
    [
        ("text", False, False, None, 0),
        ("text", True, False, None, 1),
        ("text", True, True, None, 0),
        ("jsonl", True, False, None, 0),
        *[("text", True, False, env, 0) for env in pyfltr.cli.output_format.AGENT_INDICATOR_ENVS],
    ],
)
def test_initialize_output_clears_only_non_agent_interactive_text_terminal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    output_format: str,
    is_terminal: bool,
    no_clear: bool,
    agent_indicator: str | None,
    expected_calls: int,
) -> None:
    args = _make_args(tmp_path, commands=None)
    args.output_format = output_format
    args.no_clear = no_clear
    monkeypatch.setattr("sys.stdout.isatty", lambda: is_terminal)
    if agent_indicator is not None:
        monkeypatch.setenv(agent_indicator, "1")
    clear = unittest.mock.Mock()
    monkeypatch.setattr(pyfltr.cli.pipeline, "subprocess", types.SimpleNamespace(run=clear))

    result = pyfltr.cli.pipeline.run_pipeline(args, [], pyfltr.config.config.create_default_config(), start_cwd=tmp_path)

    assert result.exit_code == 0
    assert clear.call_count == expected_calls


@pytest.mark.parametrize(
    ("interruption", "status", "has_finished_at"),
    [("confirmed", "interrupted", True), ("unconfirmed", "unknown", False)],
)
def test_ui_interrupt_does_not_archive_process_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    interruption: pyfltr.output.ui.UIInterruption,
    status: str,
    has_finished_at: bool,
) -> None:
    args = _make_args(tmp_path, commands=["textlint"])
    args.output_format = "text"
    args.no_ui = False
    args.ui = True
    args.no_archive = False
    config = pyfltr.config.config.create_default_config()
    config.values["textlint"] = True
    config.values["respect-gitignore"] = False
    monkeypatch.setattr(
        pyfltr.output.ui,
        "run_commands_with_ui",
        lambda *_args, **_kwargs: pyfltr.output.ui.UIExecutionResult([], 130, interruption),
    )

    result = pyfltr.cli.pipeline.run_pipeline(args, ["textlint"], config, start_cwd=tmp_path)
    assert result.exit_code == 130
    assert result.run_id is not None
    meta = pyfltr.state.archive.ArchiveStore().read_meta(result.run_id)
    assert meta["status"] == status
    assert (meta.get("finished_at") is not None) is has_finished_at
    assert "exit_code" not in meta


def _run_and_read_jsonl(
    monkeypatch,
    capsys,
    tmp_path: pathlib.Path,
    commands: list[str],
    *,
    args_commands: list[str] | None,
    enabled: set[str] | None = None,
) -> list[dict]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("pyfltr.cli.pipeline.run_commands_with_cli", lambda *args, **kwargs: [])
    config = pyfltr.config.config.create_default_config()
    config.values["respect-gitignore"] = False
    config.values["subproject-use-gitignore"] = False
    for command in enabled or set():
        config.values[command] = True

    pyfltr.cli.pipeline.run_pipeline(_make_args(tmp_path, commands=args_commands), commands, config)

    captured = capsys.readouterr()
    records = [json.loads(line) for line in captured.out.splitlines() if line.strip()]
    for record in records:
        if record.get("kind") == "warning":
            assert record["msg"] not in captured.err
    return records


def _summary_warning_count(records: list[dict]) -> int:
    summary = next(record for record in records if record.get("kind") == "summary")
    return summary.get("warnings", 0)


def test_unmet_commands_warning_emitted_when_commands_explicit(monkeypatch, capsys, tmp_path) -> None:
    records = _run_and_read_jsonl(
        monkeypatch,
        capsys,
        tmp_path,
        ["textlint"],
        args_commands=["textlint"],
    )

    warnings = [record for record in records if record.get("kind") == "warning"]
    assert warnings == [
        {
            "kind": "warning",
            "source": "commands",
            "msg": "--commandsで指定されたが有効化されていないため未実行のコマンドがあります: textlint",
            "hint": (
                "--enable=textlint または pyproject.toml [tool.pyfltr] で指定したコマンドを true に設定して有効化してください。"
            ),
        }
    ]
    assert _summary_warning_count(records) == len(warnings)


def test_unmet_commands_warning_not_emitted_without_explicit_commands(monkeypatch, capsys, tmp_path) -> None:
    records = _run_and_read_jsonl(monkeypatch, capsys, tmp_path, ["textlint"], args_commands=None)

    assert not [record for record in records if record.get("source") == "commands"]
    warnings = [record for record in records if record.get("kind") == "warning"]
    assert _summary_warning_count(records) == len(warnings)


def test_unmet_commands_warning_not_emitted_when_all_enabled(monkeypatch, capsys, tmp_path) -> None:
    records = _run_and_read_jsonl(
        monkeypatch,
        capsys,
        tmp_path,
        ["textlint"],
        args_commands=["textlint"],
        enabled={"textlint"},
    )

    assert not [record for record in records if record.get("source") == "commands"]


def test_unmet_commands_warning_groups_multiple_commands(monkeypatch, capsys, tmp_path) -> None:
    records = _run_and_read_jsonl(
        monkeypatch,
        capsys,
        tmp_path,
        ["textlint", "markdownlint", "typos"],
        args_commands=["textlint,markdownlint,typos"],
        enabled={"typos"},
    )

    warning = next(record for record in records if record.get("source") == "commands")
    assert warning["msg"].endswith("textlint, markdownlint")
    assert warning["hint"].startswith("--enable=textlint,markdownlint")


def test_unmet_commands_warning_not_emitted_for_alias_with_any_enabled(monkeypatch, capsys, tmp_path) -> None:
    records = _run_and_read_jsonl(
        monkeypatch,
        capsys,
        tmp_path,
        ["uv-audit", "pnpm-audit", "npm-audit", "yarn-audit"],
        args_commands=["audit"],
        enabled={"pnpm-audit"},
    )

    assert not [record for record in records if record.get("source") == "commands"]


def test_unmet_commands_warning_emitted_for_alias_with_none_enabled(monkeypatch, capsys, tmp_path) -> None:
    records = _run_and_read_jsonl(
        monkeypatch,
        capsys,
        tmp_path,
        ["uv-audit", "pnpm-audit", "npm-audit", "yarn-audit"],
        args_commands=["audit"],
    )

    warning = next(record for record in records if record.get("source") == "commands")
    assert "uv-audit" in warning["msg"]
    assert "yarn-audit" in warning["msg"]


def test_unmet_commands_warning_emitted_for_explicit_command_with_alias(monkeypatch, capsys, tmp_path) -> None:
    records = _run_and_read_jsonl(
        monkeypatch,
        capsys,
        tmp_path,
        ["uv-audit", "pnpm-audit", "npm-audit", "yarn-audit"],
        args_commands=["audit,uv-audit"],
        enabled={"pnpm-audit"},
    )

    warning = next(record for record in records if record.get("source") == "commands")
    assert warning["msg"].endswith("uv-audit")


def test_can_use_ui() -> None:
    with (
        unittest.mock.patch("sys.stdin.isatty", return_value=True),
        unittest.mock.patch("sys.stdout.isatty", return_value=True),
    ):
        assert pyfltr.cli.pipeline.can_use_ui() is True

    with (
        unittest.mock.patch("sys.stdin.isatty", return_value=False),
        unittest.mock.patch("sys.stdout.isatty", return_value=True),
    ):
        assert pyfltr.cli.pipeline.can_use_ui() is False

    with (
        unittest.mock.patch("sys.stdin.isatty", return_value=True),
        unittest.mock.patch("sys.stdout.isatty", return_value=False),
    ):
        assert pyfltr.cli.pipeline.can_use_ui() is False


@pytest.mark.parametrize("agent_indicator", [None, *pyfltr.cli.output_format.AGENT_INDICATOR_ENVS])
@pytest.mark.parametrize("explicit_ui", [False, True])
def test_text_pipeline_selects_ui_on_terminal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, agent_indicator: str | None, explicit_ui: bool
) -> None:
    args = _make_args(tmp_path, commands=["textlint"])
    args.output_format = "text"
    args.no_ui = False
    args.ui = explicit_ui
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    if agent_indicator is not None:
        monkeypatch.setenv(agent_indicator, "1")
    config = pyfltr.config.config.create_default_config()
    config.values["textlint"] = True
    config.values["respect-gitignore"] = False
    ui = unittest.mock.Mock(return_value=pyfltr.output.ui.UIExecutionResult([], 0, None))
    cli = unittest.mock.Mock(return_value=[])
    monkeypatch.setattr(pyfltr.output.ui, "run_commands_with_ui", ui)
    monkeypatch.setattr(pyfltr.cli.pipeline, "run_commands_with_cli", cli)

    result = pyfltr.cli.pipeline.run_pipeline(args, ["textlint"], config, start_cwd=tmp_path)

    assert result.exit_code == 0
    expect_ui = explicit_ui or agent_indicator is None
    assert ui.called is expect_ui
    assert cli.called is not expect_ui


def test_text_pipeline_uses_cli_without_stdin(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    args = _make_args(tmp_path, commands=["textlint"])
    args.output_format = "text"
    args.no_ui = False
    monkeypatch.setattr("sys.stdin", None)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    config = pyfltr.config.config.create_default_config()
    config.values["textlint"] = True
    config.values["respect-gitignore"] = False
    ui = unittest.mock.Mock()
    cli = unittest.mock.Mock(return_value=[])
    monkeypatch.setattr(pyfltr.output.ui, "run_commands_with_ui", ui)
    monkeypatch.setattr(pyfltr.cli.pipeline, "run_commands_with_cli", cli)

    result = pyfltr.cli.pipeline.run_pipeline(args, ["textlint"], config, start_cwd=tmp_path)

    assert result.exit_code == 0
    ui.assert_not_called()
    cli.assert_called_once()
