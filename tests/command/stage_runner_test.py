import collections.abc
import concurrent.futures
import contextlib
import dataclasses
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import typing

import psutil
import pytest

import pyfltr.command.core_
import pyfltr.command.execution_slot
import pyfltr.command.process
import pyfltr.command.stage_runner
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.diagnostics
import pyfltr.warnings_
from tests.conftest import StageExecutorControl, make_command_result, make_execution_context


def test_stages_hold_slot_until_all_tools_finish(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "1")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pyfltr.custom-commands.first]\ntype="formatter"\npath="first"\ntargets="*.txt"\n'
        '[tool.pyfltr.custom-commands.second]\ntype="formatter"\npath="second"\ntargets="*.txt"\n',
        encoding="utf-8",
    )
    target = tmp_path / "input.txt"
    target.write_text("x", encoding="utf-8")
    config = pyfltr.config.config.load_config(config_dir=tmp_path)
    waiting = threading.Event()
    events: list[str] = []

    def _other() -> None:
        def _on_wait(owner: pyfltr.command.execution_slot.SlotOwner | None) -> None:
            del owner
            waiting.set()

        with pyfltr.command.execution_slot.hold(on_wait=_on_wait):
            events.append("other")

    thread = threading.Thread(target=_other)

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        del fix_stage
        events.append(command)
        if command == "first":
            thread.start()
            assert waiting.wait(30)
        return make_command_result(command, returncode=0)

    try:
        results = pyfltr.command.stage_runner.run_stages(
            ["first", "second"],
            make_execution_context(config, [target], start_cwd=tmp_path).base,
            _execute,
        )
    finally:
        if thread.ident is not None:
            thread.join(30)
    assert not thread.is_alive()
    assert events == ["first", "second", "other"]
    assert [result.command for result in results] == ["first", "second"]


def test_make_skipped_result_status_is_skipped():
    config = pyfltr.config.config.create_default_config()
    result = pyfltr.command.stage_runner.make_skipped_result("mypy", config)
    assert result.status == "skipped"
    assert result.returncode is None


def test_make_skipped_result_is_not_failed():
    config = pyfltr.config.config.create_default_config()
    result = pyfltr.command.stage_runner.make_skipped_result("mypy", config)
    assert result.failed is False


def _make_pending_future() -> concurrent.futures.Future:
    f: concurrent.futures.Future = concurrent.futures.Future()
    return f


def _make_done_future() -> concurrent.futures.Future:
    f: concurrent.futures.Future = concurrent.futures.Future()
    f.set_result(None)
    return f


def test_cancel_pending_futures_cancels_pending_only():
    aborted: set[str] = set()

    done_future = _make_done_future()
    pending_future = _make_pending_future()

    future_to_command = {
        done_future: "done-cmd",
        pending_future: "pending-cmd",
    }

    pyfltr.command.stage_runner.cancel_pending_futures(future_to_command, aborted)

    assert "done-cmd" not in aborted
    assert "pending-cmd" in aborted


def test_cancel_pending_futures_adds_cancelled_commands():
    aborted: set[str] = set()

    pending1 = _make_pending_future()
    pending2 = _make_pending_future()

    future_to_command = {
        pending1: "cmd-a",
        pending2: "cmd-b",
    }

    pyfltr.command.stage_runner.cancel_pending_futures(future_to_command, aborted)

    assert "cmd-a" in aborted
    assert "cmd-b" in aborted


def test_cancel_pending_futures_does_not_add_failed_cancel():
    aborted: set[str] = set()

    started = threading.Event()
    can_finish = threading.Event()

    def _blocking_task():
        started.set()
        can_finish.wait()

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        running_future = executor.submit(_blocking_task)
        started.wait()

        future_to_command = {running_future: "running-cmd"}
        pyfltr.command.stage_runner.cancel_pending_futures(future_to_command, aborted)

        can_finish.set()

    assert "running-cmd" not in aborted


def _run_fail_fast_stage(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, run_on_submit: set[str]
) -> tuple[dict[str, str], list[str]]:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pyfltr]
jobs = 2

[tool.pyfltr.custom-commands.failing]
type = "linter"
path = "failing"
targets = ["*.txt"]

[tool.pyfltr.custom-commands.follow-up]
type = "linter"
path = "follow-up"
targets = ["*.txt"]
""".lstrip(),
        encoding="utf-8",
    )
    target = tmp_path / "input.txt"
    target.write_text("x\n", encoding="utf-8")
    config = pyfltr.config.config.load_config(config_dir=tmp_path)
    control = StageExecutorControl(run_on_submit=run_on_submit)
    control.install(monkeypatch)

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        del fix_stage
        return make_command_result(command, returncode=1 if command == "failing" else 0)

    results = pyfltr.command.stage_runner.run_stages(
        ["failing", "follow-up"],
        make_execution_context(config, [target], start_cwd=tmp_path).base,
        _execute,
        fail_fast=True,
    )
    return {result.command: result.status for result in results}, control.executed


def test_run_stages_fail_fast_skips_pending_follow_up(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    statuses, executed = _run_fail_fast_stage(tmp_path, monkeypatch, run_on_submit={"failing"})

    assert statuses == {"failing": "failed", "follow-up": "skipped"}
    assert executed == ["failing"]


def test_run_stages_fail_fast_keeps_completed_follow_up(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    statuses, executed = _run_fail_fast_stage(tmp_path, monkeypatch, run_on_submit={"failing", "follow-up"})

    assert statuses == {"failing": "failed", "follow-up": "succeeded"}
    assert sorted(executed) == ["failing", "follow-up"]


def _run_fix_failure_stages(
    tmp_path: pathlib.Path,
    *,
    fail_fast: bool,
    normal_returncode: int | None,
    progress: list[tuple[str, int, int]] | None = None,
) -> tuple[list[pyfltr.command.core_.CommandResult], list[str], list[str]]:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pyfltr]
jobs = 1

[tool.pyfltr.custom-commands.fixable]
type = "linter"
path = "fixable"
targets = ["*.txt"]
fix-args = ["--fix"]

[tool.pyfltr.custom-commands.follow-up]
type = "linter"
path = "follow-up"
targets = ["*.txt"]
""".lstrip(),
        encoding="utf-8",
    )
    target = tmp_path / "input.txt"
    target.write_text("x\n", encoding="utf-8")
    config = pyfltr.config.config.load_config(config_dir=tmp_path)

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        if command == "fixable" and fix_stage:
            return make_command_result(command, returncode=1, output="fix failed")
        if command == "fixable":
            return make_command_result(command, returncode=normal_returncode, output="lint ok")
        return make_command_result(command, returncode=0)

    notified: list[str] = []
    archived: list[str] = []
    results = pyfltr.command.stage_runner.run_stages(
        ["fixable", "follow-up"],
        make_execution_context(config, [target], start_cwd=tmp_path).base,
        _execute,
        include_fix_stage=True,
        fail_fast=fail_fast,
        callbacks=pyfltr.command.stage_runner.StageCallbacks(
            archive=lambda result: archived.append(f"{result.command}:{result.status}"),
            on_result=lambda result: notified.append(f"{result.command}:{result.status}"),
            on_progress=(
                (lambda result, done, total: progress.append((f"{result.command}:{result.status}", done, total)))
                if progress is not None
                else None
            ),
        ),
    )
    return results, notified, archived


@pytest.mark.parametrize("fail_fast", [False, True])
def test_run_stages_reports_progress_once_per_command(tmp_path: pathlib.Path, fail_fast: bool) -> None:
    progress: list[tuple[str, int, int]] = []
    _run_fix_failure_stages(tmp_path, fail_fast=fail_fast, normal_returncode=0, progress=progress)

    assert [(done, total) for _, done, total in progress] == [(1, 2), (2, 2)]
    assert sorted(label for label, _, _ in progress) == (
        ["fixable:failed", "follow-up:skipped"] if fail_fast else ["fixable:failed", "follow-up:succeeded"]
    )


def test_run_stages_keeps_fix_failure_when_normal_stage_succeeds(tmp_path: pathlib.Path) -> None:
    results, notified, archived = _run_fix_failure_stages(tmp_path, fail_fast=False, normal_returncode=0)

    fixable = [result for result in results if result.command == "fixable"]
    assert len(fixable) == 1
    assert fixable[0].status == "failed"
    assert fixable[0].output == "fix failed\nlint ok"
    assert notified.count("fixable:failed") == 1
    assert "fixable:succeeded" not in notified
    assert archived.count("fixable:failed") == 1
    assert "fixable:succeeded" not in archived


def test_run_stages_fail_fast_records_fix_failure_once(tmp_path: pathlib.Path) -> None:
    results, notified, archived = _run_fix_failure_stages(tmp_path, fail_fast=True, normal_returncode=0)

    statuses = {result.command: result.status for result in results}
    assert statuses == {"fixable": "failed", "follow-up": "skipped"}
    assert [result.command for result in results].count("fixable") == 1
    assert notified.count("fixable:failed") == 1
    assert archived.count("fixable:failed") == 1


def test_merge_fix_failure_keeps_fix_diagnostics_when_normal_stage_has_none() -> None:
    config = pyfltr.config.config.create_default_config()
    diagnostic = pyfltr.diagnostics.ErrorLocation(file="x.py", line=1, col=None, command="ruff-check", message="F821")
    fix_result = make_command_result("ruff-check", returncode=1, errors=[diagnostic])

    skipped = pyfltr.command.stage_runner.merge_fix_failure(
        fix_result, pyfltr.command.stage_runner.make_skipped_result("ruff-check", config)
    )
    succeeded = pyfltr.command.stage_runner.merge_fix_failure(fix_result, make_command_result("ruff-check", returncode=0))

    assert skipped.status == "failed"
    assert skipped.errors == [diagnostic]
    assert succeeded.status == "failed"
    assert succeeded.errors == [diagnostic]


def test_merge_fix_failure_does_not_duplicate_normal_stage_diagnostics() -> None:
    diagnostic = pyfltr.diagnostics.ErrorLocation(file="x.py", line=1, col=None, command="ruff-check", message="F821")
    fix_result = make_command_result("ruff-check", returncode=1, errors=[diagnostic])
    normal_result = make_command_result("ruff-check", returncode=1, errors=[diagnostic])

    merged = pyfltr.command.stage_runner.merge_fix_failure(fix_result, normal_result)

    assert merged.status == "failed"
    assert merged.errors == [diagnostic]


def test_run_stages_sets_body_interval_only_for_executed_results(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "".join(
            f'[tool.pyfltr.custom-commands.{name}]\ntype="formatter"\npath="{name}"\ntargets="*.txt"\n'
            for name in ("ran", "skipped", "unresolved", "cached")
        ),
        encoding="utf-8",
    )
    target = tmp_path / "input.txt"
    target.write_text("x", encoding="utf-8")
    config = pyfltr.config.config.load_config(config_dir=tmp_path)

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        del fix_stage
        if command == "ran":
            return make_command_result(command, returncode=0)
        if command == "skipped":
            return make_command_result(command, returncode=None, files=0)
        if command == "unresolved":
            return make_command_result(command, returncode=1, resolution_failed=True)
        return make_command_result(command, returncode=0, cached=True, cached_from="01ABC")

    results = pyfltr.command.stage_runner.run_stages(
        ["ran", "skipped", "unresolved", "cached"], make_execution_context(config, [target], start_cwd=tmp_path).base, _execute
    )
    by_command = {result.command: result for result in results}
    ran = by_command["ran"]
    assert ran.started_at is not None
    assert ran.finished_at is not None
    assert ran.started_at <= ran.finished_at
    for command in ("skipped", "unresolved", "cached"):
        assert (by_command[command].started_at, by_command[command].finished_at) == (None, None)


def _custom_formatters(tmp_path: pathlib.Path, *specs: tuple[str, str]) -> pyfltr.config.model.Config:
    body = "".join(
        f'[tool.pyfltr.custom-commands.{name}]\ntype="formatter"\npath="{name}"\ntargets="{targets}"\n'
        for name, targets in specs
    )
    (tmp_path / "pyproject.toml").write_text(body, encoding="utf-8")
    return pyfltr.config.config.load_config(config_dir=tmp_path)


def test_run_stages_runs_idle_commands_without_slot(tmp_path: pathlib.Path) -> None:
    config = _custom_formatters(tmp_path, ("md-only", "*.md"), ("rst-only", "*.rst"))
    target = tmp_path / "input.txt"
    target.write_text("x", encoding="utf-8")
    holding = threading.Event()
    release = threading.Event()

    def _holder() -> None:
        with pyfltr.command.execution_slot.hold(label="other"):
            holding.set()
            release.wait(30)

    thread = threading.Thread(target=_holder)
    thread.start()
    waits: list[pyfltr.command.execution_slot.SlotWait] = []
    try:
        assert holding.wait(30)
        results = pyfltr.command.stage_runner.run_stages(
            ["md-only", "rst-only"],
            make_execution_context(config, [target], start_cwd=tmp_path).base,
            lambda command, _fix: make_command_result(command, returncode=None),
            callbacks=pyfltr.command.stage_runner.StageCallbacks(on_slot_wait=waits.append),
        )
    finally:
        release.set()
        thread.join(30)
    assert [result.command for result in results] == ["md-only", "rst-only"]
    assert not waits


def test_slot_wait_reporter_reports_waiting_and_resume() -> None:
    messages: list[str] = []
    notified = threading.Event()

    def notify(message: str) -> None:
        messages.append(message)
        notified.set()

    reporter = pyfltr.command.stage_runner.SlotWaitReporter(notify, lambda: (2, 5), delay=0.0, interval=30.0)
    started = pyfltr.command.execution_slot.SlotWait(kind="initial", sequence=0, started_at="2026-11-10T00:00:00+00:00")
    finished = dataclasses.replace(started, finished_at="2026-11-10T00:00:01+00:00", elapsed=0.3, outcome="acquired")
    # pylint: disable=protected-access  # 実イベントの前後で待機状態の遷移辺を観測する。
    legal = {("NoneType", "_Waiting"), ("_Waiting", "NoneType")}

    def apply(wait: pyfltr.command.execution_slot.SlotWait, expected: str) -> None:
        before = type(reporter._wait).__name__
        reporter(wait)
        after = type(reporter._wait).__name__
        assert before == after or (before, after) in legal
        assert after == expected

    apply(started, "_Waiting")
    try:
        assert notified.wait(5)
    finally:
        apply(finished, "NoneType")
    assert "実行枠の取得を待っています" in messages[0]
    assert "完了したツール: 2/5件" in messages[0]
    assert "残り時間の見込みは" in messages[0]
    assert messages[-1].startswith("実行枠を取得しました")
    count = len(messages)

    reporter._delay = 30.0
    apply(started, "_Waiting")
    apply(started, "_Waiting")
    apply(finished, "NoneType")
    assert len(messages) == count


def _finished_process_owner() -> pyfltr.command.execution_slot.SlotOwner:
    with subprocess.Popen([sys.executable, "-c", "pass"]) as proc:
        create_time = psutil.Process(proc.pid).create_time()
        proc.wait(30)
    return pyfltr.command.execution_slot.SlotOwner(
        pid=proc.pid, create_time=create_time, cwd="/tmp/held", acquired_at="2026-11-10T00:00:00+00:00", label="dead"
    )


def test_describe_slot_owner_marks_finished_owner() -> None:
    alive = pyfltr.command.execution_slot.SlotOwner(
        pid=os.getpid(),
        create_time=psutil.Process().create_time(),
        cwd="/tmp/alive",
        acquired_at="2026-11-10T00:00:00+00:00",
        label="tests/a_test.py " * 500,
    )
    assert (
        pyfltr.command.stage_runner.describe_slot_owner(alive)
        == f"pid={os.getpid()}、cwd=/tmp/alive、取得={dt.datetime.fromisoformat(alive.acquired_at).astimezone().isoformat()}"
    )
    dead = _finished_process_owner()
    assert "このプロセスは終了しており" in pyfltr.command.stage_runner.describe_slot_owner(dead)
    assert pyfltr.command.stage_runner.describe_slot_owner(None) == "保持者の記録を読めません"


@pytest.mark.timeout(60)
def test_finished_owner_is_not_reported_as_running(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "1")
    config = _custom_formatters(tmp_path, ("first", "*.txt"))
    target = tmp_path / "input.txt"
    target.write_text("x", encoding="utf-8")
    monkeypatch.setattr(pyfltr.command.stage_runner, "_SLOT_PROGRESS_DELAY", 0.2)
    monkeypatch.setattr(pyfltr.command.stage_runner, "_SLOT_PROGRESS_INTERVAL", 0.2)
    holding = threading.Event()
    release = threading.Event()

    def _holder() -> None:
        with pyfltr.command.execution_slot.hold(label="other"):
            holding.set()
            release.wait(30)

    thread = threading.Thread(target=_holder)
    thread.start()
    progress: list[str] = []
    marked = threading.Event()

    def _on_progress(message: str) -> None:
        progress.append(message)
        if "このプロセスは終了しており" in message:
            marked.set()

    warned = threading.Event()
    notify_slot_wait = pyfltr.command.stage_runner._notify_slot_wait  # pylint: disable=protected-access  # 警告の完了を同期点にする

    def _notify(owner: pyfltr.command.execution_slot.SlotOwner | None) -> None:
        notify_slot_wait(owner)
        warned.set()

    monkeypatch.setattr(pyfltr.command.stage_runner, "_notify_slot_wait", _notify)

    def _release_after_marked() -> None:
        # 途中経過は最初の取得の試みより先に出ることがあり、その時点で解放すると待たずに取得できて警告が出ない。 pyfltr: allow-comment
        marked.wait(30)
        warned.wait(30)
        release.set()

    releaser = threading.Thread(target=_release_after_marked)
    pyfltr.warnings_.clear()
    try:
        assert holding.wait(30)
        owner_path = pyfltr.command.execution_slot.default_lock_dir() / "execution.owner.json"
        owner_path.write_text(json.dumps(dataclasses.asdict(_finished_process_owner())), encoding="utf-8")
        releaser.start()
        results = pyfltr.command.stage_runner.run_stages(
            ["first"],
            make_execution_context(config, [target], start_cwd=tmp_path).base,
            lambda command, _fix: make_command_result(command, returncode=0),
            callbacks=pyfltr.command.stage_runner.StageCallbacks(on_slot_progress=_on_progress),
        )
    finally:
        marked.set()
        warned.set()
        release.set()
        if releaser.ident is not None:
            releaser.join(30)
        thread.join(30)
    assert [result.command for result in results] == ["first"]
    warnings = [w for w in pyfltr.warnings_.collected_warnings() if w["source"] == "execution-slot"]
    assert len(warnings) == 1
    assert "このプロセスは終了しており" in warnings[0]["message"]
    finished_reports = [
        message for message in progress if "実行枠の取得を待っています" in message and "cwd=/tmp/held" in message
    ]
    assert finished_reports
    assert all("このプロセスは終了しており" in message for message in finished_reports), finished_reports
    pyfltr.warnings_.clear()


def _custom_commands(tmp_path: pathlib.Path, *specs: tuple[str, str]) -> pyfltr.config.model.Config:
    body = "".join(
        f'[tool.pyfltr.custom-commands.{name}]\ntype="{kind}"\npath="{name}"\ntargets="*.txt"\n' for name, kind in specs
    )
    (tmp_path / "pyproject.toml").write_text(body, encoding="utf-8")
    return pyfltr.config.config.load_config(config_dir=tmp_path)


@pytest.mark.parametrize("include_fix_stage", [False, True])
def test_run_stages_does_not_wait_for_second_boundary_after_format(
    tmp_path: pathlib.Path, mocker: typing.Any, include_fix_stage: bool
) -> None:
    config = _custom_commands(tmp_path, ("fmt", "formatter"), ("test-ok", "tester"))
    target = tmp_path / "input.txt"
    target.write_text("x", encoding="utf-8")

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        del fix_stage
        return make_command_result(command, returncode=0)

    stage_runner_time = mocker.patch.object(pyfltr.command.stage_runner, "time", wraps=time)
    results = pyfltr.command.stage_runner.run_stages(
        ["fmt", "test-ok"],
        make_execution_context(config, [target], start_cwd=tmp_path).base,
        _execute,
        include_fix_stage=include_fix_stage,
    )
    assert [result.command for result in results] == ["fmt", "test-ok"]
    stage_runner_time.sleep.assert_not_called()


def test_run_stages_requests_termination_before_waiting_for_running_tools(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\njobs = 2\n"
        + "".join(
            f'[tool.pyfltr.custom-commands.{name}]\ntype="linter"\npath="{name}"\ntargets="*.txt"\n'
            for name in ("quick", "slow")
        ),
        encoding="utf-8",
    )
    target = tmp_path / "input.txt"
    target.write_text("x", encoding="utf-8")
    config = pyfltr.config.config.load_config(config_dir=tmp_path)
    stopped = threading.Event()
    monkeypatch.setattr(pyfltr.command.process, "terminate_active_processes", stopped.set)
    slow_started = threading.Event()
    slow_saw_stop: list[bool] = []

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        del fix_stage
        if command == "slow":
            slow_started.set()
            slow_saw_stop.append(stopped.wait(timeout=10))
        else:
            assert slow_started.wait(timeout=10)
        return make_command_result(command, returncode=0)

    def _on_result(result: pyfltr.command.core_.CommandResult) -> None:
        if result.command == "quick":
            raise KeyboardInterrupt

    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        pyfltr.command.stage_runner.run_stages(
            ["quick", "slow"],
            make_execution_context(config, [target], start_cwd=tmp_path).base,
            _execute,
            callbacks=pyfltr.command.stage_runner.StageCallbacks(on_result=_on_result),
        )
    assert slow_saw_stop == [True]
    assert time.monotonic() - started < 5


def test_is_short_static_command_uses_tool_def_and_config(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pyfltr]
textlint = true
markdownlint = true
gitleaks = true
gitleaks-short-static = true

[tool.pyfltr.custom-commands.fast-scan]
type = "linter"
path = "fast-scan"
targets = "*.md"
pass-filenames = false
short-static = true

[tool.pyfltr.custom-commands.slow-custom]
type = "linter"
path = "slow-custom"
targets = "*.md"
""".lstrip(),
        encoding="utf-8",
    )
    config = pyfltr.config.config.load_config(config_dir=tmp_path)
    target = tmp_path / "doc.md"
    target.write_text("# title\n", encoding="utf-8")
    base_ctx = make_execution_context(config, [target], start_cwd=tmp_path).base
    # pylint: disable=protected-access  # short-static許可判定の境界条件を直接検証する。
    is_short = pyfltr.command.stage_runner._is_short_static_command

    assert is_short("textlint", base_ctx) is True
    assert is_short("markdownlint", base_ctx) is True
    assert is_short("gitleaks", base_ctx) is True
    assert is_short("fast-scan", base_ctx) is True
    assert is_short("slow-custom", base_ctx) is False

    base_ctx.short_static = frozenset({"slow-custom"})
    assert is_short("slow-custom", base_ctx) is True

    config.values["textlint-extend-args"] = ["--quiet"]
    assert is_short("textlint", base_ctx) is True

    config.values["textlint-short-static"] = False
    assert is_short("textlint", base_ctx) is False


def _record_stage_slot_events(
    monkeypatch: pytest.MonkeyPatch,
    base_ctx: pyfltr.command.core_.ExecutionBaseContext,
    commands: list[str],
) -> list[str]:
    events: list[str] = []

    @contextlib.contextmanager
    def fake_hold(**_kwargs: typing.Any) -> collections.abc.Generator[None, None, None]:
        events.append("hold-enter")
        try:
            yield
        finally:
            events.append("hold-exit")

    monkeypatch.setattr(pyfltr.command.execution_slot, "hold", fake_hold)

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        del fix_stage
        events.append(f"run:{command}")
        return make_command_result(command, returncode=0)

    pyfltr.command.stage_runner.run_stages(commands, base_ctx, _execute)
    return events


def test_run_stages_uses_slot_when_execution_slots_is_one(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "1")
    config = pyfltr.config.config.create_default_config()
    config.values["comment-check"] = True
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n", encoding="utf-8")
    base_ctx = make_execution_context(config, [target], start_cwd=tmp_path).base
    base_ctx.short_static_scope = True

    assert _record_stage_slot_events(monkeypatch, base_ctx, ["comment-check"]) == [
        "hold-enter",
        "run:comment-check",
        "hold-exit",
    ]


def test_run_stages_keeps_order_when_slotted_formatter_remains(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pyfltr]
comment-check = true

[tool.pyfltr.custom-commands.slow-fmt]
type = "formatter"
path = "slow-fmt"
targets = "*.py"
""".lstrip(),
        encoding="utf-8",
    )
    config = pyfltr.config.config.load_config(config_dir=tmp_path)
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n", encoding="utf-8")
    base_ctx = make_execution_context(config, [target], start_cwd=tmp_path).base
    base_ctx.short_static_scope = True

    assert _record_stage_slot_events(monkeypatch, base_ctx, ["slow-fmt", "comment-check"]) == [
        "hold-enter",
        "run:slow-fmt",
        "run:comment-check",
        "hold-exit",
    ]


@pytest.mark.parametrize(
    ("fix_command_type", "fix_rc", "normal_rc", "expected_status"),
    [
        ("formatter", 1, 0, "formatted"),
        ("formatter", 1, 1, "failed"),
        ("linter", 1, 1, "failed"),
    ],
)
def test_run_stages_preserves_fix_stage_changes_and_formatted_status(
    tmp_path: pathlib.Path,
    fix_command_type: str,
    fix_rc: int,
    normal_rc: int,
    expected_status: str,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pyfltr]
jobs = 1

[tool.pyfltr.custom-commands.fixable]
type = "linter"
path = "fixable"
targets = ["*.txt"]
fix-args = ["--fix"]
""".lstrip(),
        encoding="utf-8",
    )
    target = tmp_path / "input.txt"
    target.write_text("x\n", encoding="utf-8")
    config = pyfltr.config.config.load_config(config_dir=tmp_path)

    def _execute(command: str, fix_stage: bool) -> pyfltr.command.core_.CommandResult:
        if fix_stage:
            fix_result = make_command_result(command, command_type=fix_command_type, returncode=fix_rc)
            fix_result.fixed_files = ["input.txt"]
            return fix_result
        return make_command_result(command, command_type="linter", returncode=normal_rc)

    results = pyfltr.command.stage_runner.run_stages(
        ["fixable"],
        make_execution_context(config, [target], start_cwd=tmp_path).base,
        _execute,
        include_fix_stage=True,
    )
    assert len(results) == 1
    assert results[0].status == expected_status
    assert results[0].fixed_files == ["input.txt"]
