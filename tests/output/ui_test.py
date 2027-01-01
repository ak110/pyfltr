import asyncio
import inspect
import pathlib
import sys
import time
import typing
import unittest.mock

import pytest
import textual.widgets

import pyfltr.command.core_
import pyfltr.command.process
import pyfltr.command.slow_tests
import pyfltr.command.stage_runner
import pyfltr.config.config
import pyfltr.config.validation
import pyfltr.diagnostics
import pyfltr.output.render
import pyfltr.output.ui
import pyfltr.run_options
import pyfltr.warnings_


def test_ctrl_c_operation_sequence(monkeypatch: pytest.MonkeyPatch) -> None:
    args = pyfltr.run_options.RunOptions.from_values({})
    app = pyfltr.output.ui.UIApp(
        ["black"],
        args,
        pyfltr.command.core_.ExecutionBaseContext(
            config=pyfltr.config.config.create_default_config(), all_files=[], cache_store=None, cache_run_id=None
        ),
    )
    event = unittest.mock.Mock(key="ctrl+c")
    clock = unittest.mock.Mock(side_effect=[0.0, 2.0, 2.5, 2.6, 2.7])
    monkeypatch.setattr(pyfltr.output.ui, "time", unittest.mock.Mock(wraps=time, monotonic=clock))
    terminate = unittest.mock.Mock()
    monkeypatch.setattr(pyfltr.command.process, "terminate_active_processes", terminate)
    notify = unittest.mock.Mock()
    exit_app = unittest.mock.Mock()
    call = unittest.mock.Mock()
    monkeypatch.setattr(app, "notify", notify)
    monkeypatch.setattr(app, "exit", exit_app)
    monkeypatch.setattr(app, "call_from_thread", call)
    # pylint: disable=protected-access  # 公開イベントの前後で内部フェーズを観測する。
    legal = {("_Running", "_Stopping"), ("_Stopping", "_Exited")}
    for phase, stops in [("_Running", 0), ("_Running", 0), ("_Stopping", 1), ("_Stopping", 1), ("_Exited", 2)]:
        before = type(app._phase).__name__
        app.on_key(event)
        after = type(app._phase).__name__
        assert before == after or (before, after) in legal
        assert after == phase
        assert terminate.call_count == stops
        if after != "_Exited":
            exit_app.assert_not_called()
    exit_app.assert_called_once_with(return_code=130)
    assert app.interruption == "unconfirmed"
    app._safe_call_from_thread(notify, "反映されない")
    call.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("action_quit", [False, True])
async def test_closing_finished_ui_does_not_interrupt_run(monkeypatch: pytest.MonkeyPatch, action_quit: bool) -> None:
    args = pyfltr.run_options.RunOptions.from_values({"keep_ui": True})
    app = pyfltr.output.ui.UIApp(
        [],
        args,
        pyfltr.command.core_.ExecutionBaseContext(
            config=pyfltr.config.config.create_default_config(), all_files=[], cache_store=None, cache_run_id=None
        ),
    )
    monkeypatch.setattr(pyfltr.command.stage_runner, "run_stages", unittest.mock.Mock())
    monkeypatch.setattr(pyfltr.output.ui, "time", unittest.mock.Mock(wraps=time, monotonic=lambda: 1.0))
    monkeypatch.setattr(app, "notify", unittest.mock.Mock())
    exit_app = unittest.mock.Mock()
    monkeypatch.setattr(app, "exit", exit_app)

    app._run_in_background()  # pylint: disable=protected-access  # 完了後にキー入力する順序を固定する。
    if action_quit:
        await app.action_quit()
    else:
        event = unittest.mock.Mock(key="ctrl+c")
        app.on_key(event)
        app.on_key(event)
    assert app.interruption is None
    exit_app.assert_called_once_with()


@pytest.mark.asyncio
async def test_ctrl_c_shows_only_pyfltr_guidance(monkeypatch: pytest.MonkeyPatch) -> None:
    args = pyfltr.run_options.RunOptions.from_values({"keep_ui": True})
    app = pyfltr.output.ui.UIApp(
        [],
        args,
        pyfltr.command.core_.ExecutionBaseContext(
            config=pyfltr.config.config.create_default_config(), all_files=[], cache_store=None, cache_run_id=None
        ),
    )
    monkeypatch.setattr(pyfltr.command.stage_runner, "run_stages", unittest.mock.Mock())
    notify = unittest.mock.Mock()
    monkeypatch.setattr(app, "notify", notify)

    async with app.run_test() as pilot:
        await pilot.press("ctrl+c")
        await pilot.pause()

    notify.assert_called_once_with("終了するには 1 秒以内にもう一度 Ctrl+C を押してください。")


@pytest.mark.asyncio
async def test_quit_requests_stop_without_claiming_worker_finished(monkeypatch: pytest.MonkeyPatch) -> None:
    args = pyfltr.run_options.RunOptions.from_values({})
    app = pyfltr.output.ui.UIApp(
        ["black"],
        args,
        pyfltr.command.core_.ExecutionBaseContext(
            config=pyfltr.config.config.create_default_config(), all_files=[], cache_store=None, cache_run_id=None
        ),
    )
    terminate = unittest.mock.Mock()
    monkeypatch.setattr(pyfltr.command.process, "terminate_active_processes", terminate)
    exit_app = unittest.mock.Mock()
    monkeypatch.setattr(app, "exit", exit_app)

    await app.action_quit()

    assert app.interruption == "unconfirmed"
    terminate.assert_called_once_with()
    exit_app.assert_called_once_with(return_code=130)


@pytest.mark.parametrize("interrupt_after_end", [False, True])
@pytest.mark.parametrize("key", ["Ctrl+C", "Ctrl+Q"])
def test_interrupt_preserves_completed_results(monkeypatch: pytest.MonkeyPatch, interrupt_after_end: bool, key: str) -> None:
    pyfltr.warnings_.clear()
    args = pyfltr.run_options.RunOptions.from_values({})
    args.targets = []
    args.verbose = False
    args.keep_ui = False
    args.include_fix_stage = False

    config = pyfltr.config.config.create_default_config()
    for name in config.command_names:
        info = config.commands[name]
        if info.type == "linter" and name in ("pylint", "mypy", "ruff-check"):
            config.values[name] = True
        else:
            config.values[name] = False
    config.values["jobs"] = 1

    base_ctx = pyfltr.command.core_.ExecutionBaseContext(config=config, all_files=[], cache_store=None, cache_run_id=None)
    app = pyfltr.output.ui.UIApp(["pylint", "mypy", "ruff-check"], args, base_ctx)

    call_order: list[str] = []

    def _fake_execute_command(command, _args, ctx):
        assert ctx.on_subprocess_start is not None
        assert ctx.on_subprocess_end is not None
        ctx.on_subprocess_start()
        call_order.append(command)
        if command == "pylint":
            ctx.on_subprocess_end()
            return pyfltr.command.core_.CommandResult(
                command=command,
                command_type="linter",
                commandline=[],
                returncode=0,
                formatter_failed=False,
                files=0,
                output="",
                elapsed=0.1,
            )
        event = unittest.mock.Mock(key="ctrl+c")
        if interrupt_after_end:
            ctx.on_subprocess_end()
        if key == "Ctrl+Q":
            asyncio.run(app.action_quit())
        else:
            app.on_key(event)
            app.on_key(event)
        if not interrupt_after_end:
            ctx.on_subprocess_end()
        return pyfltr.command.core_.CommandResult(
            command=command,
            command_type="linter",
            commandline=[],
            returncode=0,
            formatter_failed=False,
            files=0,
            output="",
            elapsed=0.1,
        )

    monkeypatch.setattr(pyfltr.output.ui, "time", unittest.mock.Mock(wraps=time, monotonic=lambda: 1.0))
    monkeypatch.setattr(pyfltr.command.process, "terminate_active_processes", lambda: None)
    monkeypatch.setattr(app, "notify", unittest.mock.Mock())
    monkeypatch.setattr("pyfltr.command.dispatcher.execute_command", _fake_execute_command)
    call = unittest.mock.Mock()
    monkeypatch.setattr(app, "exit", unittest.mock.Mock())
    monkeypatch.setattr(app, "call_from_thread", call)

    app._run_in_background()  # pylint: disable=protected-access  # タイミング制御困難

    by_command = {r.command: r for r in app.results}
    assert by_command["pylint"].status == "succeeded"
    assert by_command["mypy"].status == ("succeeded" if interrupt_after_end else "skipped")
    assert by_command["ruff-check"].status == "skipped"
    assert call_order == ["pylint", "mypy"]
    assert f"{key} により中断しました" in by_command["ruff-check"].output
    text_logs: list[str] = []
    monkeypatch.setattr(pyfltr.output.render.text_logger, "info", text_logs.append)
    pyfltr.output.render.render_results(
        app.results, config, include_details=True, exit_code=130, warnings=pyfltr.warnings_.collected_warnings()
    )
    text = "\n".join(text_logs)
    assert text.count(f"{key} により中断しました") == 1
    assert "再実行" in text
    assert "returncode: None" not in text
    if key == "Ctrl+Q":
        assert app.interruption == "unconfirmed"
        return
    call.assert_called_with(app.exit, return_code=130)
    assert app.interruption == "confirmed"

    warning_messages = [w["message"] for w in pyfltr.warnings_.collected_warnings()]
    assert any("Ctrl+C により中断しました" in m for m in warning_messages)
    assert any("ruff-check" in m for m in warning_messages)
    assert any("mypy" in m for m in warning_messages) is not interrupt_after_end


def test_tester_failure_writes_raw_output_in_addition_to_diagnostics(monkeypatch) -> None:
    args = pyfltr.run_options.RunOptions.from_values({})
    args.targets = []
    args.verbose = False
    args.keep_ui = False
    args.include_fix_stage = False

    config = pyfltr.config.config.create_default_config()
    for name in config.command_names:
        config.values[name] = name == "pytest"
    config.values["jobs"] = 1

    base_ctx = pyfltr.command.core_.ExecutionBaseContext(config=config, all_files=[], cache_store=None, cache_run_id=None)
    app = pyfltr.output.ui.UIApp(["pytest"], args, base_ctx)

    written: list[tuple[str, str]] = []

    def _call_from_thread(fn, *a, **kw):
        result = fn(*a, **kw)
        if inspect.iscoroutine(result):
            result.close()
            return None
        return result

    monkeypatch.setattr(app, "call_from_thread", _call_from_thread)
    monkeypatch.setattr(app, "_write_log", lambda command, text: written.append((command, text)))

    error = pyfltr.diagnostics.ErrorLocation(file="tests/a.py", line=0, col=None, command="pytest", message="test_a: crashed")

    def _fake_execute_command(command, *_a, **_kw):
        del _a, _kw
        return pyfltr.command.core_.CommandResult(
            command=command,
            command_type="tester",
            commandline=[],
            returncode=1,
            files=1,
            output="RAW CRASH OUTPUT",
            elapsed=0.1,
            errors=[error],
            slow_tests=[pyfltr.command.slow_tests.SlowTest("tests/a.py::test_a", "call", 1.5)],
        )

    monkeypatch.setattr("pyfltr.command.dispatcher.execute_command", _fake_execute_command)
    app._run_in_background()  # pylint: disable=protected-access  # タイミング制御困難

    log_texts = [text for command, text in written if command == "pytest"]
    assert any("RAW CRASH OUTPUT" in t for t in log_texts)
    assert any("test_a: crashed" in t for t in log_texts)
    assert any("1.50s call tests/a.py::test_a" in t for t in log_texts)


def test_tester_success_writes_slow_tests(monkeypatch) -> None:
    args = pyfltr.run_options.RunOptions.from_values(
        {"targets": [], "verbose": False, "keep_ui": False, "include_fix_stage": False}
    )
    config = pyfltr.config.config.create_default_config()
    for name in config.command_names:
        config.values[name] = name == "pytest"
    config.values["jobs"] = 1
    base_ctx = pyfltr.command.core_.ExecutionBaseContext(config=config, all_files=[], cache_store=None, cache_run_id=None)
    app = pyfltr.output.ui.UIApp(["pytest"], args, base_ctx)
    written: list[tuple[str, str]] = []

    monkeypatch.setattr(app, "call_from_thread", lambda fn, *args, **kwargs: fn(*args, **kwargs))
    monkeypatch.setattr(app, "_write_log", lambda command, text: written.append((command, text)))
    result = pyfltr.command.core_.CommandResult(
        command="pytest",
        command_type="tester",
        commandline=[],
        returncode=0,
        formatter_failed=False,
        files=1,
        output="1 passed in 1.50s",
        elapsed=1.5,
        slow_tests=[pyfltr.command.slow_tests.SlowTest("tests/a.py::test_a", "call", 1.5)],
    )
    monkeypatch.setattr("pyfltr.command.dispatcher.execute_command", lambda *_args, **_kwargs: result)

    app._run_in_background()  # pylint: disable=protected-access  # Textual起動無しで完了表示を検証する

    log_texts = [text for command, text in written if command == "pytest"]
    assert any("1.50s call tests/a.py::test_a" in text for text in log_texts)


def test_run_commands_with_ui_failure_guides_no_ui(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:

    def _raise(_self: object, *_args: object, **_kwargs: object) -> None:
        raise RuntimeError("terminal unsupported")

    monkeypatch.setattr(pyfltr.output.ui.UIApp, "run", _raise)
    args = pyfltr.run_options.RunOptions.from_values({"targets": [], "verbose": False})
    base_ctx = pyfltr.command.core_.ExecutionBaseContext(
        config=pyfltr.config.config.create_default_config(), all_files=[], cache_store=None, cache_run_id=None
    )
    with pytest.raises(SystemExit) as exc_info:
        pyfltr.output.ui.run_commands_with_ui(["mypy"], args, base_ctx)
    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert "terminal unsupported" in err
    assert "`--no-ui`" in err


def test_run_commands_with_ui_uses_textual_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    def exit_app(app: pyfltr.output.ui.UIApp) -> None:
        app.exit(return_code=130)

    monkeypatch.setattr(pyfltr.output.ui.UIApp, "run", exit_app)
    args = pyfltr.run_options.RunOptions.from_values({})
    base_ctx = pyfltr.command.core_.ExecutionBaseContext(
        config=pyfltr.config.config.create_default_config(), all_files=[], cache_store=None, cache_run_id=None
    )
    outcome = pyfltr.output.ui.run_commands_with_ui([], args, base_ctx)
    assert outcome.returncode == 130


@pytest.mark.asyncio
async def test_completion_does_not_block_screen_while_it_reads_state(monkeypatch: pytest.MonkeyPatch) -> None:
    config = pyfltr.config.config.create_default_config()
    config.values["pylint"] = True
    base_ctx = pyfltr.command.core_.ExecutionBaseContext(config=config, all_files=[], cache_store=None, cache_run_id=None)
    app = pyfltr.output.ui.UIApp(["pylint"], pyfltr.run_options.RunOptions.from_values({"keep_ui": True}), base_ctx)
    result = pyfltr.command.core_.CommandResult(
        command="pylint", command_type="linter", commandline=[], returncode=0, files=0, output="", elapsed=0.1
    )
    monkeypatch.setattr("pyfltr.command.dispatcher.execute_command", lambda *_args, **_kwargs: result)
    monkeypatch.setattr(app, "_run_commands", lambda: None)
    held: list[bool] = []
    update_summary = app._update_summary  # pylint: disable=protected-access  # 完了表示の最中に画面側から状態を読む順序を固定する。

    def update_while_reading(*args: typing.Any) -> None:
        held.append(app.lock.locked())
        update_summary(*args)

    monkeypatch.setattr(app, "_update_summary", update_while_reading)
    async with app.run_test():
        await _run_until_finished(app)
    assert held == [False, False]


async def _run_until_finished(app: pyfltr.output.ui.UIApp) -> None:
    # 完了表示までの処理を画面のスレッドとは別に動かし、終了を待つ。 pyfltr: allow-comment
    await asyncio.to_thread(app._run_in_background)  # pylint: disable=protected-access


def test_elapsed_update_tolerates_tools_starting_and_finishing(monkeypatch: pytest.MonkeyPatch) -> None:
    base_ctx = pyfltr.command.core_.ExecutionBaseContext(
        config=pyfltr.config.config.create_default_config(), all_files=[], cache_store=None, cache_run_id=None
    )
    app = pyfltr.output.ui.UIApp([], pyfltr.run_options.RunOptions.from_values({}), base_ctx)
    start_times = app._start_times  # pylint: disable=protected-access  # 反復の途中に別のツールの開始を割り込ませる。
    start_times.update({"pylint": 0.0, "mypy": 0.0})
    updated: list[str] = []

    def update_cell(command: str, *_args: object) -> None:
        updated.append(command)
        start_times.pop("mypy", None)
        start_times["ruff-check"] = 0.0

    monkeypatch.setattr(app, "query_one", lambda *_args: unittest.mock.Mock(update_cell=update_cell))
    app._update_elapsed_times()  # pylint: disable=protected-access  # 上と同じ理由。
    assert updated == ["pylint", "mypy"]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["ruff-check", "errors"])
@pytest.mark.parametrize(
    ("only_violations", "normal_fails", "fail_fast", "failed"),
    [
        (True, True, False, True),
        (True, False, False, False),
        (False, False, False, True),
        (True, False, True, True),
    ],
)
async def test_fix_stage_displays_final_result(
    monkeypatch: pytest.MonkeyPatch, command: str, only_violations: bool, normal_fails: bool, fail_fast: bool, failed: bool
) -> None:
    config = pyfltr.config.config.create_default_config()
    if command == "errors":
        config.commands[command] = config.commands["ruff-check"]
        config.command_names.append(command)
        config.values["errors-fix-args"] = ["--fix"]
    config.values[command] = True
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config, all_files=[pathlib.Path("sample.py")], cache_store=None, cache_run_id=None
    )
    args = pyfltr.run_options.RunOptions.from_values({"keep_ui": True, "include_fix_stage": True})
    reported: list[pyfltr.command.core_.CommandResult] = []
    app = pyfltr.output.ui.UIApp([command], args, base, fail_fast=fail_fast, on_result=reported.append)
    stages: list[bool] = []

    def execute(
        name: str, _args: pyfltr.run_options.RunOptions, ctx: pyfltr.command.core_.ExecutionContext
    ) -> pyfltr.command.core_.CommandResult:
        stages.append(ctx.fix_stage)
        error = pyfltr.diagnostics.ErrorLocation("sample.py", 1, 7, name, "F821 Undefined name")
        has_error = ctx.fix_stage or normal_fails
        return pyfltr.command.core_.CommandResult(
            command=name,
            command_type="linter",
            commandline=["ruff", "check"],
            returncode=int(has_error),
            files=1,
            elapsed=0.1,
            output="",
            errors=[error] if has_error else [],
            only_violations_left=only_violations and has_error,
        )

    monkeypatch.setattr("pyfltr.command.dispatcher.execute_command", execute)
    monkeypatch.setattr(app, "_run_commands", lambda: None)
    monkeypatch.setattr(pyfltr.command.process, "terminate_active_processes", lambda: None)
    async with app.run_test() as pilot:
        await _run_until_finished(app)
        await pilot.pause()
        assert stages == ([True] if fail_fast else [True, False])
        assert reported == app.results
        assert len(reported) == 1
        assert reported[0].failed is failed
        table = app.query_one(textual.widgets.DataTable)
        assert ("failed" if failed else "done") in table.get_cell(command, "status")
        assert table.get_cell(command, "errors") == str(int(failed))
        tabs = app.query_one(textual.widgets.TabbedContent)
        pane = tabs.query_one(textual.widgets.Log).parent
        assert isinstance(pane, textual.widgets.TabPane)
        assert str(tabs.get_tab(pane).label) == (f"{command} *" if failed else command)
        if failed:
            assert str(tabs.get_tab("tab-errors").label) == "Errors (1)"
            lines = str(app.query_one("#errors-log", textual.widgets.Static).content).splitlines()
            assert len(lines) == 1 and "F821" in lines[0]
        else:
            assert not app.query("#errors-log")


@pytest.mark.asyncio
async def test_custom_command_tabs_keep_output_separate(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    sample = pathlib.Path("sample.py")
    sample.touch()
    checks = {"check.py": ("DOT", 1), "check-py": ("DASH", 0), "service:validate.api[red]": ("COLON", 1)}
    commands = {
        name: {"type": "linter", "path": sys.executable, "args": ["-c", f"print('{token}');raise SystemExit({code})"]}
        for name, (token, code) in checks.items()
    }
    config = pyfltr.config.config.create_default_config()
    pyfltr.config.validation.register_custom_commands(config, {"custom-commands": commands}, unittest.mock.Mock())
    base = pyfltr.command.core_.ExecutionBaseContext(config=config, all_files=[sample], cache_store=None, cache_run_id=None)
    app = pyfltr.output.ui.UIApp(list(checks), pyfltr.run_options.RunOptions(keep_ui=True), base)
    monkeypatch.setattr(app, "_run_commands", lambda: None)
    async with app.run_test(size=(60, 6)) as pilot:
        await _run_until_finished(app)
        await pilot.pause()
        table = app.query_one(textual.widgets.DataTable)
        tabs = app.query_one(textual.widgets.TabbedContent)
        tokens = {token for token, _ in checks.values()}
        logs = {}
        for log in tabs.query(textual.widgets.Log):
            assert isinstance(log.parent, textual.widgets.TabPane)
            logs[str(tabs.get_tab(log.parent).label)] = tokens.intersection(log.lines)
        assert logs == {"check.py *": {"DOT"}, "check-py": {"DASH"}, "service:validate.api[red] *": {"COLON"}}
        assert table.show_vertical_scrollbar
        assert "Time" in table.render_line(0).text
        for row, (name, (_, code)) in enumerate(checks.items(), start=1):
            line = table.render_line(row).text
            assert name.split("[")[0] in line
            assert ("failed" if code else "done") in line
            assert line.rstrip().endswith("s")
        assert "[red]" in table.render_line(4).text
